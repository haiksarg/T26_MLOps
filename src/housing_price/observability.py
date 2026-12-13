"""Метрики с ограниченными labels и идентификаторами выпуска."""

from dataclasses import dataclass

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest

ROUTES = {"/healthz", "/readyz", "/predict", "/metrics"}
METHODS = {"GET", "HEAD", "POST", "PUT", "DELETE", "OPTIONS", "PATCH", "TRACE", "CONNECT"}


@dataclass(frozen=True)
class ModelIdentity:
    name: str
    version: str
    source_commit: str


class Metrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.requests = Counter(
            "http_requests_total",
            "HTTP responses",
            ("method", "route", "status"),
            registry=self.registry,
        )
        self.duration = Histogram(
            "http_request_duration_seconds",
            "HTTP request duration",
            ("method", "route"),
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
            registry=self.registry,
        )
        self.predictions = Counter(
            "prediction_outcomes_total",
            "Prediction attempts",
            ("outcome", "model_version"),
            registry=self.registry,
        )
        self.model = Gauge(
            "model_info",
            "Loaded model identity",
            ("model_name", "model_version", "source_commit"),
            registry=self.registry,
        )
        self.ready = Gauge("housing_api_model_ready", "Model is ready", registry=self.registry)

    def set_model(self, identity: ModelIdentity | None) -> None:
        self.model.clear()
        if identity:
            self.model.labels(identity.name, identity.version, identity.source_commit).set(1)
        self.ready.set(int(identity is not None))

    def observe(
        self,
        method: str,
        route: str,
        status: int,
        elapsed: float,
        identity: ModelIdentity | None,
    ) -> None:
        self.requests.labels(method, route, str(status)).inc()
        self.duration.labels(method, route).observe(elapsed)
        if method == "POST" and route == "/predict":
            outcome = {
                200: "success",
                422: "invalid",
                503: "not_ready",
            }.get(status, "error")
            self.predictions.labels(outcome, identity.version if identity else "unavailable").inc()

    def render(self) -> bytes:
        return generate_latest(self.registry)
