"""HTTP API модели (ЛР6, контракт — ЛР7): /healthz, /readyz, /predict, /metrics.

    MODEL_PATH=models/model.joblib uvicorn housing_price.api:app --port 8080

/healthz — процесс отвечает. /readyz — bundle модели загружен и прошел проверку формата;
по нему работает healthcheck контейнера. /predict — прогноз median_house_value для одного района.
Контракт (схемы, коды ответов, request ID, совместимость) описан в docs/api.md.
"""

import logging
import math
import os
import re
import time
import uuid
from collections import Counter
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import pandas as pd
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from housing_price.train import BundleError, load_bundle

LOGGER = logging.getLogger("uvicorn.error")
API_VERSION = "0.3.0"
DEFAULT_MODEL_PATH = "models/model.joblib"
NOT_READY = "модель не загружена"
REQUEST_ID_HEADER = "X-Request-ID"
# Принимается только короткий идентификатор без пробелов и служебных символов:
# в нем не должно быть payload, токенов и персональных данных.
REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._:-]{1,64}")

ErrorCode = Literal[
    "validation_error", "not_ready", "not_found", "method_not_allowed", "internal_error"
]
ERROR_CODES: dict[int, ErrorCode] = {
    404: "not_found",
    405: "method_not_allowed",
    422: "validation_error",
    503: "not_ready",
}
ERROR_MESSAGES: dict[ErrorCode, str] = {
    "validation_error": "Запрос не соответствует контракту",
    "not_ready": NOT_READY,
    "not_found": "Endpoint не существует",
    "method_not_allowed": "Метод не поддерживается этим endpoint",
    "internal_error": "Внутренняя ошибка сервиса",
}


class PredictionRequest(BaseModel):
    """Признаки одного района (block group). Границы — из data/contract.json.

    strict: строка "41", true или 41.0 не превращаются в целое молча — ответ 422.
    extra="forbid": неизвестные поля, в том числе цель median_house_value, — ответ 422.
    """

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        allow_inf_nan=False,
        json_schema_extra={
            "examples": [
                {
                    "longitude": -122.23,
                    "latitude": 37.88,
                    "housing_median_age": 41,
                    "total_rooms": 880,
                    "total_bedrooms": 129,
                    "population": 322,
                    "households": 126,
                    "median_income": 8.3252,
                    "ocean_proximity": "NEAR BAY",
                }
            ]
        },
    )

    longitude: float = Field(ge=-124.5, le=-114.0, description="Долгота, градусы")
    latitude: float = Field(ge=32.5, le=42.0, description="Широта, градусы")
    housing_median_age: int = Field(ge=0, le=52, description="Медианный возраст домов, годы")
    total_rooms: int = Field(ge=1, description="Число комнат в районе")
    total_bedrooms: int | None = Field(ge=0, description="Число спален; null — неизвестно")
    population: int = Field(ge=1, description="Население района")
    households: int = Field(ge=1, description="Число домохозяйств")
    median_income: float = Field(ge=0, le=15.0001, description="Медианный доход, десятки тысяч USD")
    ocean_proximity: Literal["<1H OCEAN", "INLAND", "ISLAND", "NEAR BAY", "NEAR OCEAN"]


class PredictionResponse(BaseModel):
    """Прогноз медианной стоимости дома в районе, USD."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "predicted_value": 446816.71,
                    "model_version": "random_forest-seed42-data8a3727f4",
                    "request_id": "lr7-demo",
                }
            ]
        }
    )

    predicted_value: float = Field(gt=0, allow_inf_nan=False, description="Прогноз, USD")
    model_version: str = Field(min_length=1, description="Версия модели из bundle")
    request_id: str = Field(min_length=1, description="Совпадает с заголовком X-Request-ID")


class StatusResponse(BaseModel):
    status: Literal["ok", "ready"]
    model_version: str | None = None


class ErrorDetail(BaseModel):
    location: list[str | int] = Field(description="Путь к полю: [body, housing_median_age]")
    message: str
    error_type: str = Field(description="Код ошибки Pydantic, например less_than_equal")


class ErrorResponse(BaseModel):
    """Единый ответ об ошибке для 404, 405, 422, 500 и 503."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "error_code": "validation_error",
                    "message": "Запрос не соответствует контракту",
                    "request_id": "lr7-demo",
                    "details": [
                        {
                            "location": ["body", "housing_median_age"],
                            "message": "Input should be less than or equal to 52",
                            "error_type": "less_than_equal",
                        }
                    ],
                }
            ]
        }
    )

    error_code: ErrorCode
    message: str
    request_id: str = Field(min_length=1)
    details: list[ErrorDetail] = Field(default_factory=list)


class ModelNotReady(Exception):
    """Модель не загружена: /readyz и /predict отвечают 503."""


ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    422: {"model": ErrorResponse, "description": "Запрос не соответствует контракту"},
    503: {"model": ErrorResponse, "description": "Процесс жив, но модель не загружена"},
}


class Metrics:
    """Технические счетчики в текстовом формате Prometheus (без внешних зависимостей)."""

    def __init__(self) -> None:
        self.requests: Counter[tuple[str, str, int]] = Counter()
        self.duration_sum: Counter[str] = Counter()
        self.duration_count: Counter[str] = Counter()
        self.predictions = 0

    def observe(self, method: str, path: str, status: int, seconds: float) -> None:
        self.requests[(method, path, status)] += 1
        self.duration_sum[path] += seconds
        self.duration_count[path] += 1

    def render(self, model_ready: bool) -> str:
        lines = [
            "# HELP housing_api_requests_total HTTP-запросы по методу, пути и коду ответа.",
            "# TYPE housing_api_requests_total counter",
        ]
        for (method, path, status), value in sorted(self.requests.items()):
            labels = f'method="{method}",path="{path}",status="{status}"'
            lines.append(f"housing_api_requests_total{{{labels}}} {value}")
        lines += [
            "# HELP housing_api_request_duration_seconds Время обработки запроса.",
            "# TYPE housing_api_request_duration_seconds summary",
        ]
        for path in sorted(self.duration_count):
            label = f'path="{path}"'
            name = "housing_api_request_duration_seconds"
            lines.append(f"{name}_sum{{{label}}} {self.duration_sum[path]:.6f}")
            lines.append(f"{name}_count{{{label}}} {self.duration_count[path]}")
        lines += [
            "# HELP housing_api_predictions_total Успешные прогнозы.",
            "# TYPE housing_api_predictions_total counter",
            f"housing_api_predictions_total {self.predictions}",
            "# HELP housing_api_model_ready 1, если модель загружена.",
            "# TYPE housing_api_model_ready gauge",
            f"housing_api_model_ready {int(model_ready)}",
        ]
        return "\n".join(lines) + "\n"


def model_version(bundle: dict[str, Any]) -> str:
    """Версия модели из bundle: вариант, seed и начало SHA-256 данных обучения."""
    train = bundle["train"]
    return f"{train['model']}-seed{train['seed']}-data{bundle['data']['data_sha256'][:8]}"


def request_id_of(request: Request) -> str:
    return getattr(request.state, "request_id", None) or str(uuid.uuid4())


def error_response(
    request: Request, status: int, code: ErrorCode, details: list[ErrorDetail] | None = None
) -> JSONResponse:
    request_id = request_id_of(request)
    body = ErrorResponse(
        error_code=code,
        message=ERROR_MESSAGES[code],
        request_id=request_id,
        details=details or [],
    )
    return JSONResponse(
        status_code=status,
        content=body.model_dump(mode="json"),
        headers={REQUEST_ID_HEADER: request_id},
    )


def route_path(request: Request) -> str:
    """Шаблон пути для метрик: неизвестные пути сводятся к одной метке."""
    route = request.scope.get("route")
    return getattr(route, "path", "other")


def create_app(model_path: Path | None = None) -> FastAPI:
    path = model_path or Path(os.getenv("MODEL_PATH", DEFAULT_MODEL_PATH))

    @asynccontextmanager
    async def lifespan(api: FastAPI):
        api.state.bundle = None
        api.state.model_version = None
        if not path.is_file():
            LOGGER.warning("модель не готова: файл модели отсутствует: %s", path)
        else:
            try:
                bundle = load_bundle(path)
            except BundleError as exc:
                LOGGER.error("ошибка загрузки модели: %s", exc)
                raise
            api.state.bundle = bundle
            api.state.model_version = os.getenv("MODEL_VERSION") or model_version(bundle)
            LOGGER.info("модель загружена: %s (%s)", path, api.state.model_version)
        yield

    api = FastAPI(
        title="Housing Price API",
        version=API_VERSION,
        description=(
            "Учебный API прогноза медианной стоимости жилья в районе (California Housing). "
            "Ошибки 404, 422, 500 и 503 возвращаются в едином формате ErrorResponse."
        ),
        lifespan=lifespan,
    )
    metrics = Metrics()
    api.state.metrics = metrics

    @api.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        request_id = request.headers.get(REQUEST_ID_HEADER, "")
        if not REQUEST_ID_PATTERN.fullmatch(request_id):
            request_id = str(uuid.uuid4())
        request.state.request_id = request_id
        started = time.perf_counter()
        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = request_id
        if route_path(request) != "/metrics":
            metrics.observe(
                request.method, route_path(request), response.status_code,
                time.perf_counter() - started,
            )
        return response

    @api.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            ErrorDetail(
                location=list(error.get("loc", ())),
                message=str(error.get("msg", "")),
                error_type=str(error.get("type", "")),
            )
            for error in exc.errors()
        ]
        return error_response(request, 422, "validation_error", details)

    @api.exception_handler(ModelNotReady)
    async def not_ready_handler(request: Request, exc: ModelNotReady) -> JSONResponse:
        return error_response(request, 503, "not_ready")

    @api.exception_handler(StarletteHTTPException)
    async def http_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = ERROR_CODES.get(exc.status_code, "internal_error")
        return error_response(request, exc.status_code, code)

    @api.exception_handler(Exception)
    async def internal_handler(request: Request, exc: Exception) -> JSONResponse:
        # Stack trace остается в логе сервиса, клиент получает только код и request ID.
        LOGGER.exception("необработанная ошибка, request_id=%s", request_id_of(request))
        return error_response(request, 500, "internal_error")

    @api.get("/healthz", response_model=StatusResponse, tags=["service"])
    def health() -> StatusResponse:
        return StatusResponse(status="ok")

    @api.get("/readyz", response_model=StatusResponse, responses={503: ERROR_RESPONSES[503]},
             tags=["service"])
    def ready() -> StatusResponse:
        if api.state.bundle is None:
            raise ModelNotReady
        return StatusResponse(status="ready", model_version=api.state.model_version)

    @api.post("/predict", response_model=PredictionResponse, responses=ERROR_RESPONSES,
              tags=["prediction"])
    def predict(features: PredictionRequest, request: Request) -> PredictionResponse:
        bundle = api.state.bundle
        if bundle is None:
            raise ModelNotReady
        frame = pd.DataFrame([features.model_dump()])[bundle["features"]]
        value = float(bundle["model"].predict(frame)[0])
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"модель вернула недопустимый прогноз: {value}")
        metrics.predictions += 1
        return PredictionResponse(
            predicted_value=value,
            model_version=api.state.model_version,
            request_id=request.state.request_id,
        )

    @api.get("/metrics", response_class=PlainTextResponse, tags=["service"])
    def metrics_endpoint() -> PlainTextResponse:
        return PlainTextResponse(
            metrics.render(api.state.bundle is not None),
            media_type="text/plain; version=0.0.4",
        )

    return api


app = create_app()
