"""Готовность сервиса (ЛР6, issue #52): /readyz отвечает 200 только с рабочей моделью.

Без файла модели, с поврежденным файлом или файлом чужого формата сервис запускается
(/healthz — 200), но не готов: /readyz и /predict — 503. Все файлы создаются в tmp_path.
"""

from collections.abc import Callable
from pathlib import Path

import joblib
import pytest
from fastapi.testclient import TestClient

from housing_price.api import NOT_READY, PredictionRequest, create_app

EXAMPLE = PredictionRequest.model_config["json_schema_extra"]["examples"][0]


def missing_file(tmp_path: Path, bundle_path: Path) -> Path:
    return tmp_path / "absent" / "model.joblib"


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
    pytest.param(missing_file, id="missing-file"),
    pytest.param(corrupted_file, id="corrupted-bytes"),
    pytest.param(empty_file, id="empty-file"),
    pytest.param(foreign_dict, id="foreign-dict"),
    pytest.param(not_a_dict, id="not-a-dict"),
    pytest.param(other_format_version, id="other-format-version"),
]


@pytest.mark.parametrize("make_model", BROKEN_MODELS)
def test_broken_model_is_not_ready(
    make_model: Callable[[Path, Path], Path], tmp_path: Path, bundle_path: Path
):
    path = make_model(tmp_path, bundle_path)

    with TestClient(create_app(path)) as client:
        ready = client.get("/readyz")
        predict = client.post("/predict", json=EXAMPLE)
        health = client.get("/healthz")

    assert ready.status_code == 503
    assert ready.json()["error_code"] == "not_ready"
    assert ready.json()["message"] == NOT_READY
    assert predict.status_code == 503
    assert health.status_code == 200
    assert health.json()["status"] == "ok"


def test_broken_model_is_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture):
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
