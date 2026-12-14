"""Разбор provisioning Grafana, dashboard и правила readiness (ЛР11, issue #105).

Тесты читают файлы репозитория и не запускают контейнеры: compose, datasource,
provider и dashboard должны ссылаться друг на друга и на метрики, которые
действительно экспортирует API.
"""

import json
import re
from pathlib import Path

import pytest
import yaml

from housing_price.observability import Metrics, ModelIdentity

ROOT = Path(__file__).resolve().parents[2]
GRAFANA = ROOT / "monitoring/grafana"
if not (ROOT / "compose.observability.yaml").is_file() or not GRAFANA.is_dir():
    # Стадия quality в Dockerfile копирует только src, tests, scripts и файлы сборки.
    pytest.skip("конфигурации наблюдаемости нет в контексте сборки", allow_module_level=True)
COMPOSE = yaml.safe_load((ROOT / "compose.observability.yaml").read_text(encoding="utf-8"))
SERVICE = COMPOSE["services"]["grafana"]
DATASOURCES = yaml.safe_load(
    (GRAFANA / "provisioning/datasources/prometheus.yaml").read_text(encoding="utf-8")
)["datasources"]
PROVIDERS = yaml.safe_load(
    (GRAFANA / "provisioning/dashboards/housing-price.yaml").read_text(encoding="utf-8")
)["providers"]
DASHBOARD = json.loads((GRAFANA / "dashboards/housing-price-api.json").read_text(encoding="utf-8"))
PANELS = DASHBOARD["panels"]
EXPECTED_PANELS = {
    "Request rate by route": "reqps",
    "5xx ratio on /predict": "percentunit",
    "p95 latency by route": "s",
    "Prediction outcomes by model version": "reqps",
    "Target up": "none",
    "Active model (model_info)": "none",
}


def mounts() -> dict[str, str]:
    """Каталог в контейнере -> каталог в репозитории для read-only volumes Grafana."""
    result = {}
    for volume in SERVICE["volumes"]:
        source, target, mode = volume.split(":")
        assert mode == "ro", volume
        result[target] = source
    return result


def exported_metric_names() -> set[str]:
    """Имена серий, которые API отдаёт на /metrics после одного запроса."""
    metrics = Metrics()
    metrics.set_model(ModelIdentity("model", "1", "a" * 40))
    metrics.observe("POST", "/predict", 200, 0.01, ModelIdentity("model", "1", "a" * 40))
    return {sample.name for family in metrics.registry.collect() for sample in family.samples}


def test_grafana_version_port_and_password_come_from_local_env():
    assert SERVICE["image"] == "grafana/grafana:13.2.4"
    assert all(port.startswith("127.0.0.1:") for port in SERVICE["ports"])
    assert SERVICE["ports"] == ["127.0.0.1:${GRAFANA_PORT:-3000}:3000"]
    environment = SERVICE["environment"]
    assert environment["GF_SECURITY_ADMIN_PASSWORD"].startswith("${GRAFANA_ADMIN_PASSWORD:?")
    assert environment["GF_AUTH_ANONYMOUS_ENABLED"] == "false"
    assert environment["GF_USERS_ALLOW_SIGN_UP"] == "false"
    assert "prometheus" in SERVICE["depends_on"]


def test_env_example_has_no_grafana_password():
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    assert "GRAFANA_ADMIN_PASSWORD=" in lines


def test_ci_passes_test_password_to_compose_config():
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    step = next(
        step
        for step in workflow["jobs"]["quality"]["steps"]
        if step.get("name") == "Validate observability configuration"
    )
    assert step["env"]["GRAFANA_ADMIN_PASSWORD"]
    assert "readiness-alerts.test.yml" in step["run"]


def test_provisioning_directories_are_mounted_from_repository():
    volumes = mounts()
    assert (ROOT / volumes["/etc/grafana/provisioning"]).resolve() == GRAFANA / "provisioning"
    [provider] = PROVIDERS
    dashboards = provider["options"]["path"]
    assert (ROOT / volumes[dashboards]).resolve() == GRAFANA / "dashboards"
    assert provider["type"] == "file"
    assert provider["allowUiUpdates"] is False


def test_datasource_points_to_prometheus_service():
    [datasource] = DATASOURCES
    assert datasource["type"] == "prometheus"
    assert datasource["uid"] == "prometheus"
    assert datasource["url"] == "http://prometheus:9090"
    assert datasource["isDefault"] is True
    prometheus = COMPOSE["services"]["prometheus"]
    assert any(port.endswith(":9090") for port in prometheus["ports"])


def test_dashboard_has_six_expected_panels_with_units():
    assert DASHBOARD["uid"] == "housing-price-api"
    units = {panel["title"]: panel["fieldConfig"]["defaults"]["unit"] for panel in PANELS}
    assert units == EXPECTED_PANELS
    assert len({panel["id"] for panel in PANELS}) == len(PANELS)


@pytest.mark.parametrize("panel", PANELS, ids=lambda panel: panel["title"])
def test_panel_queries_use_provisioned_datasource_legend_and_1m_window(panel):
    assert panel["datasource"]["uid"] == DATASOURCES[0]["uid"]
    assert panel["description"]
    for query in panel["targets"]:
        assert query["datasource"]["uid"] == DATASOURCES[0]["uid"]
        assert query["legendFormat"]
        assert 'job="housing-price-api"' in query["expr"]
        assert set(re.findall(r"\[(\w+)\]", query["expr"])) <= {"1m"}


def test_timeseries_legends_show_values():
    for panel in PANELS:
        if panel["type"] == "timeseries":
            legend = panel["options"]["legend"]
            assert legend["displayMode"] == "table", panel["title"]
            assert legend["calcs"], panel["title"]


def test_dashboard_queries_only_metrics_exported_by_api():
    exported = exported_metric_names() | {"up"}
    for panel in PANELS:
        for query in panel["targets"]:
            names = set(re.findall(r"\b([a-z_]+)\{", query["expr"]))
            assert names, panel["title"]
            assert names <= exported, (panel["title"], names - exported)


def test_readiness_alert_fires_on_unready_model_and_links_runbook():
    rules = yaml.safe_load(
        (ROOT / "monitoring/prometheus/alert-readiness.yml").read_text(encoding="utf-8")
    )
    [group] = rules["groups"]
    [rule] = group["rules"]
    assert rule["alert"] == "HousingPriceModelNotReady"
    assert rule["expr"] == 'housing_api_model_ready{job="housing-price-api"} == 0'
    assert rule["for"] == "1m"
    assert "housing_api_model_ready" in exported_metric_names()
    path, anchor = rule["annotations"]["runbook"].split("#")
    runbook = (ROOT / path).read_text(encoding="utf-8")
    assert f"## {rule['alert']}" in runbook
    assert anchor == rule["alert"].lower()


def test_readiness_rule_is_loaded_by_prometheus():
    config = yaml.safe_load(
        (ROOT / "monitoring/prometheus/prometheus.yml").read_text(encoding="utf-8")
    )
    assert "alert-*.yml" in config["rule_files"]
    unit_test = yaml.safe_load(
        (ROOT / "monitoring/prometheus/readiness-alerts.test.yml").read_text(encoding="utf-8")
    )
    assert unit_test["rule_files"] == ["alert-readiness.yml"]
