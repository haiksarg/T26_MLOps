"""Ограниченная последовательная нагрузка на локальный API."""

import argparse
import ipaddress
import json
import math
import re
import statistics
import time
from collections import Counter
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from housing_price.api import PredictionRequest
from housing_price.orchestration_stages import write_json


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def load(base_url: str, count: int, invalid_every: int, student_id: str) -> dict:
    host = urlsplit(base_url)
    try:
        loopback = (
            host.hostname == "localhost" or ipaddress.ip_address(host.hostname or "").is_loopback
        )
    except ValueError:
        loopback = False
    if not loopback or host.scheme != "http" or host.username or host.path.rstrip("/"):
        raise ValueError("Укажите loopback HTTP-адрес API без пути или credentials")
    if not 1 <= count <= 300 or not 1 <= invalid_every <= 300:
        raise ValueError("requests и invalid-every должны быть в диапазоне 1..300")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", student_id):
        raise ValueError("student-id: 1..40 букв, цифр, дефисов или подчёркиваний")
    opener = build_opener(NoRedirect())
    sample = PredictionRequest.model_config["json_schema_extra"]["examples"][0]
    statuses: Counter[str] = Counter()
    timings = []
    example_request = None
    for index in range(1, count + 1):
        request_id = f"lr11-{student_id}-{index:04d}"
        payload = sample if index % invalid_every else {**sample, "unexpected": True}
        request = Request(
            base_url.rstrip("/") + "/predict",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "X-Request-ID": request_id},
            method="POST",
        )
        started = time.perf_counter()
        try:
            with opener.open(request, timeout=3) as response:
                body = json.load(response)
                statuses[str(response.status)] += 1
                if example_request is None:
                    example_request = {
                        "request_id": response.headers.get("X-Request-ID"),
                        "model_version": body["model_version"],
                    }
        except HTTPError as exc:
            with exc:
                statuses[str(exc.code)] += 1
        except (URLError, TimeoutError, ConnectionError):
            statuses["transport_error"] += 1
        timings.append((time.perf_counter() - started) * 1000)
    ordered = sorted(timings)
    return {
        "student_id": student_id,
        "requests": count,
        "invalid_every": invalid_every,
        "expected_statuses": {"200": count - count // invalid_every, "422": count // invalid_every},
        "statuses": dict(statuses),
        "example_request": example_request,
        "latency_ms": {
            "mean": statistics.mean(timings),
            "p50": statistics.median(timings),
            "p95": ordered[math.ceil(0.95 * count) - 1],
            "max": ordered[-1],
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--requests", type=int, required=True)
    parser.add_argument("--invalid-every", type=int, required=True)
    parser.add_argument("--student-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = load(args.base_url, args.requests, args.invalid_every, args.student_id)
    except ValueError as exc:
        parser.error(str(exc))
    write_json(args.output, report)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
