"""OpenAPI-схема API 0.3.0 (ЛР7, issue #63): контракт /predict и /readyz и сохраненная схема.

Схема берется из кода: create_app().openapi() — без модели. Сохраненная схема
reports/openapi/lr7-openapi.json должна совпадать с кодом коммита.
"""

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from housing_price.api import create_app
from housing_price.features import FEATURES

ROOT = Path(__file__).resolve().parents[2]
SAVED_SCHEMA = ROOT / "reports" / "openapi" / "lr7-openapi.json"
COMPONENTS = "#/components/schemas/"


@pytest.fixture(scope="module")
def schema() -> dict:
    return create_app().openapi()


@pytest.fixture
def export(load_script):
    return load_script("export_openapi")


def component(schema: dict, name: str) -> dict:
    return schema["components"]["schemas"][name]


def test_api_version(schema):
    assert schema["info"]["version"] == "0.3.0"


def test_predict_is_post(schema):
    assert "post" in schema["paths"]["/predict"]


def test_predict_body_refers_to_prediction_request(schema):
    body = schema["paths"]["/predict"]["post"]["requestBody"]
    assert body["required"] is True
    assert body["content"]["application/json"]["schema"]["$ref"] == (
        COMPONENTS + "PredictionRequest"
    )


def test_prediction_request_forbids_unknown_fields(schema):
    assert component(schema, "PredictionRequest")["additionalProperties"] is False


def test_prediction_request_requires_all_nine_features(schema):
    request = component(schema, "PredictionRequest")
    assert len(FEATURES) == 9
    assert sorted(request["required"]) == sorted(FEATURES)
    assert set(request["properties"]) == set(FEATURES)


@pytest.mark.parametrize(
    ("path", "method", "status", "model"),
    [
        pytest.param("/predict", "post", "200", "PredictionResponse", id="predict-200"),
        pytest.param("/predict", "post", "422", "ErrorResponse", id="predict-422"),
        pytest.param("/predict", "post", "503", "ErrorResponse", id="predict-503"),
        pytest.param("/readyz", "get", "503", "ErrorResponse", id="readyz-503"),
    ],
)
def test_response_has_json_schema(schema, path, method, status, model):
    responses = schema["paths"][path][method]["responses"]
    assert status in responses, f"{method.upper()} {path}: ответ {status} не документирован"
    json_schema = responses[status]["content"]["application/json"]["schema"]
    assert json_schema["$ref"] == COMPONENTS + model


@pytest.mark.parametrize("field", ["error_code", "message", "request_id"])
def test_error_response_field_is_required(schema, field):
    assert field in component(schema, "ErrorResponse")["required"]


def test_saved_schema_matches_code(export):
    if not SAVED_SCHEMA.is_file():
        # В Docker-сборку reports/ не копируется (.dockerignore); в CI схему проверяет --check.
        pytest.skip(f"нет {SAVED_SCHEMA.relative_to(ROOT)}")
    assert export.main(["--check", str(SAVED_SCHEMA)]) == 0


def test_export_writes_utf8_lf_sorted_json(export, schema, tmp_path):
    path = tmp_path / "openapi" / "schema.json"

    assert export.main(["--output", str(path)]) == 0

    raw = path.read_bytes()
    assert b"\r\n" not in raw
    assert raw.endswith(b"}\n")
    assert json.loads(raw.decode("utf-8")) == schema
    assert b"\\u04" not in raw  # ensure_ascii=False: кириллица не экранируется


def test_check_passes_on_fresh_export(export, tmp_path):
    path = tmp_path / "schema.json"
    export.main(["--output", str(path)])

    assert export.main(["--check", str(path)]) == 0


def other_version(saved: dict) -> None:
    saved["info"]["version"] = "0.2.0"


def no_predict_503(saved: dict) -> None:
    del saved["paths"]["/predict"]["post"]["responses"]["503"]


def no_error_response_request_id(saved: dict) -> None:
    saved["components"]["schemas"]["ErrorResponse"]["required"].remove("request_id")


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(other_version, id="other-version"),
        pytest.param(no_predict_503, id="no-predict-503"),
        pytest.param(no_error_response_request_id, id="no-request-id"),
    ],
)
def test_check_fails_on_changed_schema(
    export, schema, tmp_path, capsys, change: Callable[[dict], None]
):
    saved = json.loads(json.dumps(schema))
    change(saved)
    path = tmp_path / "schema.json"
    path.write_text(
        json.dumps(saved, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    assert export.main(["--check", str(path)]) == 1
    assert "не совпадает с кодом" in capsys.readouterr().err


def test_check_fails_without_file(export, tmp_path, capsys):
    path = tmp_path / "absent.json"

    assert export.main(["--check", str(path)]) == 1
    assert "файла схемы нет" in capsys.readouterr().err
