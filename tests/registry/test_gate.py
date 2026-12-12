"""Gate Registry (ЛР10): происхождение кандидата, порог MAE и сохранение champion при отказе.

Первая часть проверяет check_gate без MLflow. Вторая запускает настоящий CLI Registry в отдельном
процессе на временной SQLite: так не меняется глобальное состояние MLflow в процессе pytest, а код
выхода измеряется так же, как в ручной проверке. Без MLflow (extra tracking) вторая часть
пропускается.
"""

import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from housing_price.orchestration_stages import (
    evaluate_stage,
    preprocess_stage,
    train_stage,
    validate_stage,
)
from housing_price.registry_policy import GateRejected, check_gate
from housing_price.train import file_sha256

ROOT = Path(__file__).resolve().parents[2]
COMMIT = "a" * 40
MODEL_NAME = "team-04-housing-price-regressor"


@pytest.fixture
def summary():
    return {
        "git_commit": COMMIT,
        "git_dirty": "false",
        "prepared_sha256": "data",
        "model_sha256": "model",
        "passed": True,
        "metrics": {"mae": 50_000.0},
        "run_id": "prefect-run",
    }


def gate(summary, *, commit=COMMIT, data="data", model="model", maximum=100_000.0):
    return check_gate(summary, commit, data, model, maximum)


@pytest.mark.parametrize(
    "commit",
    ["", "abc", "A" * 40, "a" * 39, "a" * 41, "g" * 40, " " + "a" * 39, "a" * 40 + "\n"],
    ids=["empty", "short", "uppercase", "39", "41", "not-hex", "space", "newline"],
)
def test_gate_rejects_invalid_source_commit_even_if_summary_repeats_it(summary, commit):
    summary["git_commit"] = commit

    with pytest.raises(GateRejected, match="source_commit"):
        gate(summary, commit=commit)


def test_gate_rejects_valid_sha_that_differs_from_summary(summary):
    with pytest.raises(GateRejected, match="source_commit"):
        gate(summary, commit="b" * 40)


@pytest.mark.parametrize(
    "dirty", ["true", True, False, None], ids=["true", "bool-true", "bool-false", "none"]
)
def test_gate_requires_clean_checkout(summary, dirty):
    summary["git_dirty"] = dirty

    with pytest.raises(GateRejected, match="чистого Git"):
        gate(summary)


def test_gate_rejects_prepared_hash_that_differs_from_the_file(summary):
    with pytest.raises(GateRejected, match="подготовленных данных"):
        gate(summary, data="hash-of-another-file")


def test_gate_rejects_missing_prepared_hash_in_summary(summary):
    del summary["prepared_sha256"]

    with pytest.raises(GateRejected, match="подготовленных данных"):
        gate(summary)


def test_gate_message_has_actual_mae_and_threshold(summary):
    summary["metrics"]["mae"] = 53_722.5

    with pytest.raises(GateRejected) as error:
        gate(summary, maximum=0.0)

    assert str(error.value) == "MAE=53722.5 превышает порог Registry=0.0"


def test_gate_threshold_zero_rejects_any_positive_mae(summary):
    summary["metrics"]["mae"] = 1e-9

    with pytest.raises(GateRejected, match="превышает"):
        gate(summary, maximum=0.0)


def test_gate_threshold_zero_accepts_zero_mae(summary):
    summary["metrics"]["mae"] = 0.0

    assert gate(summary, maximum=0.0) == {"passed": True, "mae": 0.0, "maximum_mae": 0.0}


def test_gate_rejects_mae_one_step_above_threshold_and_accepts_the_threshold(summary):
    summary["metrics"]["mae"] = 50_000.0

    assert gate(summary, maximum=50_000.0)["passed"] is True
    with pytest.raises(GateRejected, match="превышает"):
        gate(summary, maximum=math.nextafter(50_000.0, 0))


def test_gate_reports_both_values_when_prefect_gate_failed(summary):
    summary["passed"] = False

    with pytest.raises(GateRejected, match=r"MAE=50000.0.*порог Registry=100000.0"):
        gate(summary)


@pytest.mark.parametrize(
    "mae",
    [True, "50000", None, -1.0, float("nan"), float("inf")],
    ids=["bool", "string", "none", "negative", "nan", "inf"],
)
def test_gate_rejects_invalid_mae_value(summary, mae):
    summary["metrics"]["mae"] = mae

    with pytest.raises(GateRejected, match="конечный неотрицательный"):
        gate(summary)


@pytest.mark.parametrize("metrics", [None, [], {}], ids=["none", "list", "empty"])
def test_gate_rejects_missing_metrics(summary, metrics):
    summary["metrics"] = metrics

    with pytest.raises(GateRejected, match="конечный неотрицательный"):
        gate(summary)


@pytest.mark.parametrize(
    "maximum", [-1.0, float("nan"), float("inf")], ids=["negative", "nan", "inf"]
)
def test_gate_rejects_invalid_threshold(summary, maximum):
    with pytest.raises(GateRejected, match="Порог MAE"):
        gate(summary, maximum=maximum)


@pytest.mark.parametrize("run_id", [None, "", 7], ids=["none", "empty", "number"])
def test_gate_requires_prefect_run_id(summary, run_id):
    summary["run_id"] = run_id

    with pytest.raises(GateRejected, match="ID Prefect run"):
        gate(summary)


# --- Registry-сценарий: настоящий CLI и MLflow на временной SQLite ---------------------------


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def prefect_like_run(tmp_path_factory):
    """Каталог, как после Prefect run: prepared.csv, model.joblib и run-summary.json."""
    pytest.importorskip("mlflow")
    run_dir = tmp_path_factory.mktemp("prefect-like")
    data = ROOT / "data/housing_sample.csv"
    params = yaml.safe_load((ROOT / "params.smoke.yaml").read_text(encoding="utf-8"))
    validation = validate_stage(data, ROOT / "data/contract.json", run_dir)
    preprocessing = preprocess_stage(data, validation, run_dir)
    training = train_stage(preprocessing, params, run_dir / "model.joblib", run_dir)
    evaluation = evaluate_stage(preprocessing, training, 100_000, run_dir)
    document = {
        **read_json(training),
        **read_json(evaluation),
        "git_commit": COMMIT,
        "git_dirty": "false",
        "run_id": "prefect-like-run",
    }
    (run_dir / "run-summary.json").write_text(
        json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n"
    )
    return run_dir


class Registry:
    """Отдельная SQLite-база и запуск CLI `python -m housing_price.registry` в ней."""

    def __init__(self, root: Path, run_dir: Path):
        self.root = root
        self.run = root / "run"
        shutil.copytree(run_dir, self.run, ignore=shutil.ignore_patterns("0*.json"))
        self.uri = f"sqlite:///{(root / 'mlflow.db').as_posix()}"
        self.summary = self.run / "run-summary.json"
        self.mae = read_json(self.summary)["metrics"]["mae"]

    def cli(self, command: str, *args: str, output: str) -> subprocess.CompletedProcess:
        env = {key: value for key, value in os.environ.items() if not key.startswith("MLFLOW_")}
        env.update(PYTHONIOENCODING="utf-8", MLFLOW_DISABLE_AGENT_HINT="1")
        return subprocess.run(
            [sys.executable, "-m", "housing_price.registry", command, "--tracking-uri", self.uri,
             *args, "--output", str(self.root / output)],
            cwd=self.root, env=env, capture_output=True, text=True, encoding="utf-8", timeout=300,
        )  # fmt: skip

    def register(self, *extra: str, output: str = "registered.json", commit: str = COMMIT):
        return self.cli(
            "register",
            "--model", str(self.run / "model.joblib"),
            "--data", str(self.run / "prepared.csv"),
            "--summary", str(self.summary),
            "--source-commit", commit,
            "--candidate-author", "author",
            *extra,
            output=output,
        )  # fmt: skip

    def promote(self, version: str, output: str = "released.json"):
        return self.cli(
            "promote", "--reviewed-version", version, "--approved-by", "reviewer", output=output
        )

    def report(self, name: str) -> dict:
        return read_json(self.root / name)

    def state(self) -> dict:
        """Версии, alias и статусы из самой базы, независимо от отчётов CLI."""
        from mlflow import MlflowClient

        from housing_price.registry import alias_version

        client = MlflowClient(tracking_uri=self.uri, registry_uri=self.uri)
        versions = client.search_model_versions(f"name = '{MODEL_NAME}'")
        return {
            "versions": sorted(str(record.version) for record in versions),
            "champion": alias_version(client, MODEL_NAME, "champion"),
            "candidate": alias_version(client, MODEL_NAME, "candidate"),
            "statuses": {str(r.version): r.tags.get("release_status") for r in versions},
        }


@pytest.fixture
def registry(tmp_path, prefect_like_run):
    return Registry(tmp_path, prefect_like_run)


def test_rejected_candidate_keeps_champion_and_creates_no_version(registry):
    assert registry.register().returncode == 0
    assert registry.promote("1").returncode == 0
    before = registry.state()
    assert before == {
        "versions": ["1"],
        "champion": "1",
        "candidate": "1",
        "statuses": {"1": "approved"},
    }

    result = registry.register("--maximum-mae", "0", output="rejected.json")

    assert result.returncode != 0
    assert f"MAE={registry.mae} превышает порог Registry=0.0" in result.stderr
    report = registry.report("rejected.json")
    assert report["decision"] == {"status": "rejected"}
    assert report["quality_gate"]["passed"] is False
    assert report["quality_gate"]["maximum_mae"] == 0.0
    assert report["quality_gate"]["reason"] == f"MAE={registry.mae} превышает порог Registry=0.0"
    assert report["previous_champion_version"] == report["champion_version"] == "1"
    assert registry.state() == before  # ни новой версии, ни смены champion, candidate и статуса


def test_rejection_before_first_release_leaves_registry_empty(registry):
    result = registry.register("--maximum-mae", "0", output="rejected.json")

    assert result.returncode != 0
    report = registry.report("rejected.json")
    assert report["previous_champion_version"] is None
    assert report["champion_version"] is None
    assert registry.state() == {"versions": [], "champion": None, "candidate": None, "statuses": {}}


def test_invalid_source_commit_is_rejected_by_cli_without_registering(registry):
    result = registry.register(output="rejected.json", commit="abc")

    assert result.returncode != 0
    assert "source_commit" in registry.report("rejected.json")["quality_gate"]["reason"]
    assert registry.state()["versions"] == []


def test_prepared_csv_changed_after_prefect_run_is_rejected(registry):
    prepared = registry.run / "prepared.csv"
    prepared.write_bytes(prepared.read_bytes() + b"\n")

    result = registry.register(output="rejected.json")

    assert result.returncode != 0
    reason = registry.report("rejected.json")["quality_gate"]["reason"]
    assert reason == "SHA256 подготовленных данных не совпадает с summary"
    assert registry.state()["versions"] == []


def test_prepared_hash_in_summary_must_match_the_bundle_too(registry):
    """Summary и файл согласованы между собой, но bundle обучен на других данных."""
    prepared = registry.run / "prepared.csv"
    prepared.write_bytes(prepared.read_bytes() + b"\n")
    document = read_json(registry.summary)
    document["prepared_sha256"] = file_sha256(prepared)
    registry.summary.write_text(json.dumps(document), encoding="utf-8", newline="\n")

    result = registry.register(output="rejected.json")

    assert result.returncode != 0
    reason = registry.report("rejected.json")["quality_gate"]["reason"]
    assert reason == "Хеш подготовленных данных в bundle не совпадает"
    assert registry.state()["versions"] == []


@pytest.mark.parametrize("parameters", [None, "oops", []], ids=["null", "string", "list"])
def test_summary_without_training_parameters_object_is_rejected_by_report(registry, parameters):
    document = read_json(registry.summary)
    document["parameters"] = parameters
    registry.summary.write_text(json.dumps(document), encoding="utf-8", newline="\n")

    result = registry.register(output="rejected.json")

    assert result.returncode != 0
    assert "Traceback" not in result.stderr
    reason = registry.report("rejected.json")["quality_gate"]["reason"]
    assert reason == "Параметры обучения в bundle и summary различаются"
    assert registry.state()["versions"] == []
