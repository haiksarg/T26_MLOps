"""Жизненный цикл модели (ЛР7, issue #65): отсутствие файла и повреждение различаются.

Без файла процесс жив, /readyz и /predict — 503. С существующим неисправным файлом
запуск прерывается через BundleError. Все файлы создаются в tmp_path.
"""

import logging
from collections.abc import Callable
from pathlib import Path

import joblib
import pytest
from fastapi.testclient import TestClient

from housing_price import api as api_module
from housing_price.api import NOT_READY, PredictionRequest, create_app
from housing_price.train import BundleError

EXAMPLE = PredictionRequest.model_config["json_schema_extra"]["examples"][0]


def corrupted_file(tmp_path: Path, bundle_path: Path) -> Path:
    path = tmp_path / "corrupted.joblib"
    path.write_bytes(b"not a model")
    return path


def empty_file(tmp_path: Path, bundle_path: Path) -> Path:
    path = tmp_path / "empty.joblib"
    path.write_bytes(b"")
    return path


def foreign_dict(tmp_path: Path, bundle_path: Path) -> Path:
    path = tmp_path / "foreign.joblib"
    joblib.dump({"model": 1}, path)
    return path


def not_a_dict(tmp_path: Path, bundle_path: Path) -> Path:
    path = tmp_path / "list.joblib"
    joblib.dump([1, 2, 3], path)
    return path


def other_format_version(tmp_path: Path, bundle_path: Path) -> Path:
    bundle = joblib.load(bundle_path)
    bundle["format_version"] = bundle["format_version"] + 1
    path = tmp_path / "other-version.joblib"
    joblib.dump(bundle, path)
    return path


BROKEN_MODELS = [
    pytest.param(corrupted_file, id="corrupted-bytes"),
    pytest.param(empty_file, id="empty-file"),
    pytest.param(foreign_dict, id="foreign-dict"),
    pytest.param(not_a_dict, id="not-a-dict"),
    pytest.param(other_format_version, id="other-format-version"),
]


@pytest.mark.parametrize(
    ("method", "endpoint"),
    [pytest.param("GET", "/readyz", id="readyz"),
     pytest.param("POST", "/predict", id="predict")],
)
def test_missing_model_is_not_ready(tmp_path: Path, method: str, endpoint: str):
    path = tmp_path / "absent" / "model.joblib"
    with TestClient(create_app(path)) as client:
        response = client.request(
            method, endpoint, json=EXAMPLE if method == "POST" else None,
            headers={"X-Request-ID": "lr7-missing-model"},
        )
        health = client.get("/healthz")

    assert response.status_code == 503
    body = response.json()
    assert body["error_code"] == "not_ready"
    assert body["message"] == NOT_READY
    assert body["request_id"] == response.headers["X-Request-ID"] == "lr7-missing-model"
    assert health.status_code == 200
    assert health.json()["status"] == "ok"


@pytest.mark.parametrize("make_model", BROKEN_MODELS)
def test_broken_model_stops_startup(
    make_model: Callable[[Path, Path], Path], tmp_path: Path, bundle_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    path = make_model(tmp_path, bundle_path)
    with caplog.at_level(logging.ERROR, logger="uvicorn.error"):
        with pytest.raises(BundleError) as error:
            with TestClient(create_app(path)):
                pass

    assert any(
        record.name == "uvicorn.error" and record.levelno == logging.ERROR
        and str(path) in record.getMessage() and str(error.value) in record.getMessage()
        for record in caplog.records
    )


def test_missing_model_is_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    path = tmp_path / "absent" / "model.joblib"

    with caplog.at_level("WARNING", logger="uvicorn.error"):
        with TestClient(create_app(path)):
            pass

    assert "модель не готова" in caplog.text
    assert str(path) in caplog.text


def test_working_model_is_ready(bundle_path: Path):
    with TestClient(create_app(bundle_path)) as client:
        response = client.get("/readyz")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_model_is_loaded_once(bundle_path: Path, monkeypatch: pytest.MonkeyPatch):
    loaded_paths = []
    original_load = api_module.load_bundle

    def record_load(path):
        loaded_paths.append(path)
        return original_load(path)

    monkeypatch.setattr(api_module, "load_bundle", record_load)
    with TestClient(create_app(bundle_path)) as client:
        for _ in range(2):
            assert client.get("/readyz").status_code == 200
            assert client.post("/predict", json=EXAMPLE).status_code == 200

    assert loaded_paths == [bundle_path]
