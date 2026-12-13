"""Контракт HTTP API (ЛР7): request, response, ErrorResponse, коды ответов и request ID.

Тесты проверяют стабильные поля (status, error_code, location, error_type), а не полный текст
сообщений Pydantic: он может меняться между версиями.
"""

import math

import pytest
from fastapi.testclient import TestClient

from housing_price.api import API_VERSION, PredictionRequest, create_app

EXAMPLE = PredictionRequest.model_config["json_schema_extra"]["examples"][0]
RESPONSE_FIELDS = {"predicted_value", "model_version", "request_id"}
ERROR_FIELDS = {"error_code", "message", "request_id", "details"}


@pytest.fixture
def client(bundle_path):
    with TestClient(create_app(bundle_path), raise_server_exceptions=False) as test_client:
        yield test_client


def assert_error(response, status: int, code: str) -> dict:
    """Общий формат ошибки: status, error_code и одинаковый request ID в header и body."""
    assert response.status_code == status
    body = response.json()
    assert set(body) == ERROR_FIELDS
    assert body["error_code"] == code
    assert body["message"]
    assert body["request_id"] == response.headers["X-Request-ID"]
    return body


def test_valid_request_returns_full_response(client):
    response = client.post("/predict", json=EXAMPLE, headers={"X-Request-ID": "lr7-valid"})

    assert response.status_code == 200
    body = response.json()
    assert set(body) == RESPONSE_FIELDS
    assert math.isfinite(body["predicted_value"]) and body["predicted_value"] > 0
    assert body["model_version"] == "random_forest-seed42-data00000000"
    assert body["request_id"] == response.headers["X-Request-ID"] == "lr7-valid"


@pytest.mark.parametrize(
    ("change", "location", "error_type"),
    [
        pytest.param(
            {"housing_median_age": 53},
            ["body", "housing_median_age"],
            "less_than_equal",
            id="age_out_of_range",
        ),
        pytest.param({"latitude": None}, ["body", "latitude"], "float_type", id="null_not_allowed"),
        pytest.param(
            {"housing_median_age": "41"},
            ["body", "housing_median_age"],
            "int_type",
            id="string_instead_of_int",
        ),
        pytest.param(
            {"housing_median_age": True},
            ["body", "housing_median_age"],
            "int_type",
            id="bool_instead_of_int",
        ),
        pytest.param(
            {"housing_median_age": 41.0},
            ["body", "housing_median_age"],
            "int_type",
            id="float_instead_of_int",
        ),
        pytest.param(
            {"median_income": "8.3"},
            ["body", "median_income"],
            "float_type",
            id="string_instead_of_float",
        ),
        pytest.param(
            {"ocean_proximity": "DESERT"},
            ["body", "ocean_proximity"],
            "literal_error",
            id="unknown_category",
        ),
        pytest.param(
            {"median_house_value": 452600},
            ["body", "median_house_value"],
            "extra_forbidden",
            id="target_in_request",
        ),
        pytest.param({"comment": "x"}, ["body", "comment"], "extra_forbidden", id="unknown_field"),
    ],
)
def test_invalid_request_returns_422(client, change, location, error_type):
    response = client.post("/predict", json={**EXAMPLE, **change})

    body = assert_error(response, 422, "validation_error")
    assert {"location": location, "error_type": error_type} in [
        {"location": d["location"], "error_type": d["error_type"]} for d in body["details"]
    ]
    assert all(d["message"] for d in body["details"])


@pytest.mark.parametrize("field", sorted(EXAMPLE))
def test_missing_field_returns_422(client, field):
    request = {key: value for key, value in EXAMPLE.items() if key != field}

    body = assert_error(client.post("/predict", json=request), 422, "validation_error")
    assert {"location": ["body", field], "error_type": "missing"} in [
        {"location": d["location"], "error_type": d["error_type"]} for d in body["details"]
    ]


def test_nullable_bedrooms_is_part_of_contract(client):
    assert client.post("/predict", json={**EXAMPLE, "total_bedrooms": None}).status_code == 200


@pytest.mark.parametrize(
    "content", [b"{not json", b"[]", b"NaN"], ids=["broken_json", "array", "nan"]
)
def test_body_that_is_not_an_object_returns_422(client, content):
    headers = {"Content-Type": "application/json"}
    response = client.post("/predict", content=content, headers=headers)

    assert_error(response, 422, "validation_error")


def test_unknown_endpoint_returns_404_error_response(client):
    assert_error(client.get("/predict/v2"), 404, "not_found")


def test_wrong_method_returns_405_error_response(client):
    assert_error(client.get("/predict"), 405, "method_not_allowed")


def test_missing_model_returns_503_error_response(tmp_path):
    with TestClient(create_app(tmp_path / "absent.joblib")) as client:
        for response in (client.get("/readyz"), client.post("/predict", json=EXAMPLE)):
            body = assert_error(response, 503, "not_ready")
            assert body["details"] == []


def test_internal_error_returns_500_without_internals(client):
    class BrokenModel:
        def predict(self, frame):
            raise RuntimeError("secret path /app/models/model.joblib")

    client.app.state.bundle = {**client.app.state.bundle, "model": BrokenModel()}
    response = client.post("/predict", json=EXAMPLE, headers={"X-Request-ID": "lr7-500"})

    body = assert_error(response, 500, "internal_error")
    assert body["request_id"] == "lr7-500"
    assert "secret" not in response.text and "Traceback" not in response.text


@pytest.mark.parametrize("value", [float("nan"), 0.0, -1.0])
def test_invalid_prediction_is_not_returned_as_success(client, value):
    class OddModel:
        def predict(self, frame):
            return [value]

    client.app.state.bundle = {**client.app.state.bundle, "model": OddModel()}

    assert_error(client.post("/predict", json=EXAMPLE), 500, "internal_error")


@pytest.mark.parametrize("request_id", ["student-case-1", "a" * 64, "run:42.b_c"])
def test_valid_request_id_is_echoed(client, request_id):
    response = client.post("/predict", json=EXAMPLE, headers={"X-Request-ID": request_id})

    assert response.headers["X-Request-ID"] == response.json()["request_id"] == request_id


@pytest.mark.parametrize(
    "request_id",
    ["", " ", "a" * 65, "has space", "token=abc;x", "кириллица".encode()],
    ids=["empty", "blank", "too_long", "space", "separator", "non_ascii"],
)
def test_invalid_request_id_is_replaced_by_uuid(client, request_id):
    response = client.post("/predict", json=EXAMPLE, headers={"X-Request-ID": request_id})

    generated = response.headers["X-Request-ID"]
    assert generated != request_id and len(generated) == 36
    assert response.json()["request_id"] == generated


def test_request_id_is_generated_when_absent(client):
    for response in (client.get("/healthz"), client.post("/predict", json=EXAMPLE)):
        assert len(response.headers["X-Request-ID"]) == 36


def test_metrics_count_requests_and_predictions(client):
    for request_id in ("lr11-case-a", "lr11-case-b"):
        client.post("/predict", json=EXAMPLE, headers={"X-Request-ID": request_id})
    client.post("/predict", json={**EXAMPLE, "comment": "x"})
    client.get("/missing/first")
    client.get("/missing/second")

    response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    text = response.text
    assert 'http_requests_total{method="POST",route="/predict",status="200"} 2' in text
    assert 'http_requests_total{method="POST",route="/predict",status="422"} 1' in text
    assert 'http_requests_total{method="GET",route="unmatched",status="404"} 2' in text
    assert 'le="0.5",method="POST",route="/predict"' in text
    assert 'outcome="success"} 2' in text
    assert 'outcome="invalid"} 1' in text
    assert 'model_info{model_name="team-04-housing-price-regressor"' in text
    assert "housing_api_model_ready 1" in text
    assert all(value not in text for value in ("lr11-case-a", "lr11-case-b", "/missing/"))


def test_metrics_show_model_not_ready(tmp_path):
    with TestClient(create_app(tmp_path / "absent.joblib")) as client:
        assert "housing_api_model_ready 0" in client.get("/metrics").text


def test_documentation_endpoints_are_available(client):
    assert client.get("/docs").status_code == 200
    schema = client.get("/openapi.json")
    assert schema.status_code == 200
    assert schema.json()["info"]["version"] == API_VERSION == "0.3.0"
