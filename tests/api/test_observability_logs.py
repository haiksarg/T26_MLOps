"""JSON-логи запросов (ЛР11): одна строка на запрос, корреляция по request ID, отсутствие секретов.

Логи читаются из logger `housing_price.http`: именно его строки уходят в stdout контейнера.
"""

import json
import logging

import joblib
import pytest
from fastapi.testclient import TestClient

from housing_price.api import REQUEST_ID_HEADER, PredictionRequest, create_app

EXAMPLE = PredictionRequest.model_config["json_schema_extra"]["examples"][0]
LOG_FIELDS = {
    "event",
    "request_id",
    "method",
    "route",
    "status",
    "duration_ms",
    "model_name",
    "model_version",
    "source_commit",
}
IDENTITY = {
    "name": "team-04-housing-price-regressor",
    "version": "7",
    "source_commit": "a" * 40,
}
# Значения, которых не должно быть в логах: токены, cookie, payload и текст исключения.
SECRETS = {
    "authorization": "Bearer lr11-secret-token",
    "cookie": "session=lr11-secret-cookie",
    "exception": "lr11-secret-exception-text /app/models/model.joblib",
}


@pytest.fixture
def release_bundle(bundle_path):
    """Bundle с release identity, как после экспорта из Registry (ЛР10)."""
    bundle = joblib.load(bundle_path)
    joblib.dump({**bundle, "release_identity": IDENTITY}, bundle_path)
    return bundle_path


@pytest.fixture
def client(release_bundle):
    with TestClient(create_app(release_bundle), raise_server_exceptions=False) as test_client:
        yield test_client


class BrokenModel:
    def predict(self, frame):
        raise RuntimeError(SECRETS["exception"])


def break_model(client):
    client.app.state.bundle = {**client.app.state.bundle, "model": BrokenModel()}
    return client


@pytest.fixture
def target(client, case):
    """Клиент для сценария: при case=error модель ломается и /predict отвечает 500."""
    return break_model(client) if case == "error" else client


@pytest.fixture
def logs(caplog):
    """Все записи, которые видит обработчик; INFO включается только для logger запросов."""
    caplog.set_level(logging.INFO, logger="housing_price.http")
    return caplog


def request_lines(caplog) -> list[dict]:
    """Каждая запись http_request обязана быть одной строкой с валидным JSON."""
    lines = []
    for record in caplog.records:
        if record.name != "housing_price.http":
            continue
        message = record.getMessage()
        assert "\n" not in message
        lines.append(json.loads(message))
    return lines


def only_line(caplog) -> dict:
    lines = request_lines(caplog)
    assert len(lines) == 1
    return lines[0]


def call(client, case: str):
    """Три сценария ЛР11: 200, 422 и 500."""
    headers = {
        REQUEST_ID_HEADER: f"lr11-{case}",
        "Authorization": SECRETS["authorization"],
        "Cookie": SECRETS["cookie"],
    }
    if case == "invalid":
        return client.post("/predict", json={**EXAMPLE, "unexpected": True}, headers=headers)
    return client.post("/predict", json=EXAMPLE, headers=headers)


@pytest.mark.parametrize(
    ("case", "status"), [("ok", 200), ("invalid", 422), ("error", 500)], ids=str
)
def test_each_request_writes_one_parseable_line(target, logs, case, status):
    response = call(target, case)

    assert response.status_code == status
    line = only_line(logs)
    assert set(line) == LOG_FIELDS
    assert line["event"] == "http_request"
    assert (line["method"], line["route"], line["status"]) == ("POST", "/predict", status)
    assert isinstance(line["duration_ms"], int | float) and line["duration_ms"] >= 0


@pytest.mark.parametrize(
    ("case", "status"), [("ok", 200), ("invalid", 422), ("error", 500)], ids=str
)
def test_request_id_matches_header_body_and_log(target, logs, case, status):
    response = call(target, case)

    line = only_line(logs)
    assert response.status_code == status
    assert line["request_id"] == response.headers[REQUEST_ID_HEADER] == f"lr11-{case}"
    assert response.json()["request_id"] == line["request_id"]


@pytest.mark.parametrize("case", ["ok", "invalid", "error"])
def test_log_carries_release_identity(target, logs, case):
    call(target, case)

    line = only_line(logs)
    assert line["model_name"] == IDENTITY["name"]
    assert line["model_version"] == IDENTITY["version"]
    assert line["source_commit"] == IDENTITY["source_commit"]


@pytest.mark.parametrize("case", ["ok", "invalid", "error"])
def test_logs_contain_no_body_features_headers_or_exception_text(target, logs, case):
    call(target, case)

    # Ничего кроме ожидаемых ключей: нет ни body, ни headers, ни message исключения.
    assert set(only_line(logs)) == LOG_FIELDS
    text = logs.text
    for secret in SECRETS.values():
        assert secret not in text
    for feature, value in EXAMPLE.items():
        assert f'"{feature}"' not in text
        if isinstance(value, str):
            assert value not in text
    assert "Traceback" not in text and "unexpected" not in text


def test_exception_is_logged_by_type_only(client, logs):
    response = call(break_model(client), "error")

    messages = [record.getMessage() for record in logs.records]
    assert any("RuntimeError" in message and "lr11-error" in message for message in messages)
    assert SECRETS["exception"] not in logs.text
    assert SECRETS["exception"] not in response.text


@pytest.mark.parametrize(
    "request_id", ["has space", "x" * 65, "{evil}", 'a"b', "a/b;c=d"], ids=repr
)
def test_unsafe_request_id_is_replaced_and_log_stays_one_line(client, logs, request_id):
    response = client.post("/predict", json=EXAMPLE, headers={REQUEST_ID_HEADER: request_id})

    line = only_line(logs)
    assert response.status_code == 200
    assert line["request_id"] == response.headers[REQUEST_ID_HEADER] != request_id
    assert request_id not in logs.text


def test_unknown_path_is_logged_as_unmatched_without_path(client, logs):
    response = client.get("/missing/lr11-private-path?token=lr11-secret-query")

    line = only_line(logs)
    assert response.status_code == 404
    assert (line["method"], line["route"], line["status"]) == ("GET", "unmatched", 404)
    assert "lr11-private-path" not in logs.text and "lr11-secret-query" not in logs.text


def test_one_line_per_request_in_order(client, logs):
    sent = [("GET", "/healthz"), ("GET", "/readyz"), ("POST", "/predict"), ("GET", "/metrics")]
    for index, (method, path) in enumerate(sent):
        client.request(
            method,
            path,
            headers={REQUEST_ID_HEADER: f"lr11-seq-{index}"},
            json=EXAMPLE if method == "POST" else None,
        )

    lines = request_lines(logs)
    assert [line["request_id"] for line in lines] == [f"lr11-seq-{i}" for i in range(4)]
    assert [line["route"] for line in lines] == ["/healthz", "/readyz", "/predict", "/metrics"]
    assert all(line["status"] == 200 for line in lines)


def test_log_without_model_has_null_identity(tmp_path, logs):
    with TestClient(create_app(tmp_path / "absent.joblib")) as client:
        response = client.post("/predict", json=EXAMPLE, headers={REQUEST_ID_HEADER: "lr11-503"})

    line = only_line(logs)
    assert response.status_code == 503
    assert line["request_id"] == "lr11-503"
    assert (line["model_name"], line["model_version"], line["source_commit"]) == (None,) * 3


def test_log_identity_follows_environment_without_release_identity(bundle_path, logs, monkeypatch):
    monkeypatch.setenv("MODEL_NAME", "env-model")
    monkeypatch.setenv("MODEL_VERSION", "env-9")
    monkeypatch.setenv("MODEL_SOURCE_COMMIT", "b" * 40)
    with TestClient(create_app(bundle_path)) as client:
        client.get("/healthz")

    line = only_line(logs)
    assert (line["model_name"], line["model_version"], line["source_commit"]) == (
        "env-model",
        "env-9",
        "b" * 40,
    )
