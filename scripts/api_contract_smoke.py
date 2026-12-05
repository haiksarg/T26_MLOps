"""HTTP contract smoke: проверочные запросы к живому API и JSON-отчет.

    python scripts/api_contract_smoke.py --output reports/api/lr7-contract-smoke.json

Нужна только стандартная библиотека Python. Скрипт не импортирует пакет housing_price:
пример запроса вписан сюда, поэтому проверка не зависит от кода сервиса.
Код выхода: 0 - все cases прошли, 1 - хотя бы один не прошел (отчет записан), 2 - сервис недоступен.
"""

import argparse
import http.client
import json
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# Совпадает с PredictionRequest.model_config["json_schema_extra"]["examples"][0].
SAMPLE_REQUEST = {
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

# name, изменение примера, ожидаемый status, ожидаемый error_code (None - успешный прогноз).
CASES = [
    ("valid", {}, 200, None),
    ("age_out_of_range", {"housing_median_age": 53}, 422, "validation_error"),
    ("unknown_field", {"median_house_value": 452600}, 422, "validation_error"),
    ("wrong_type", {"housing_median_age": "41"}, 422, "validation_error"),
    (
        "missing_field",
        {"median_income": None},  # None убирает поле из запроса, см. build_request
        422,
        "validation_error",
    ),
]


class ServiceUnavailable(RuntimeError):
    """Сервис не отвечает: это не дефект контракта, а отдельный код выхода 2."""


def positive_seconds(value: str) -> float:
    seconds = float(value)
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("timeout должен быть конечным числом больше 0")
    return seconds


def build_request(change: dict) -> dict:
    """Пример запроса с изменением; значение None в change удаляет поле целиком."""
    request = {**SAMPLE_REQUEST, **change}
    return {key: value for key, value in request.items() if not (key in change and value is None)}


def decode_body(raw: bytes):
    """Тело ответа как JSON; если это не JSON, сохраняется текст (так видно, что вернул сервер)."""
    text = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(text)
    except ValueError:
        return text


def http_call(url: str, timeout: float, payload: dict | None = None, request_id: str | None = None):
    """Вернуть (status, X-Request-ID, тело). Статусы 4xx и 5xx - обычный результат, не ошибка."""
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload, allow_nan=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if request_id is not None:
        headers["X-Request-ID"] = request_id
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = decode_body(response.read())
            return response.status, response.headers.get("X-Request-ID"), body
    except urllib.error.HTTPError as exc:  # urllib бросает исключение на любой 4xx и 5xx
        try:
            return exc.code, exc.headers.get("X-Request-ID"), decode_body(exc.read())
        finally:
            exc.close()
    except (OSError, http.client.HTTPException) as exc:
        raise ServiceUnavailable(f"{request.get_method()} {url}: {exc}") from exc


def wait_ready(base_url: str, timeout: float) -> None:
    """Опрос /readyz с общим сроком ожидания."""
    deadline = time.monotonic() + timeout
    last_problem = "нет ответа /readyz"
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            status, _, body = http_call(f"{base_url}/readyz", timeout=min(2, remaining))
            if status == 200 and isinstance(body, dict) and body.get("status") == "ready":
                return
            last_problem = f"/readyz: HTTP {status}"
        except ServiceUnavailable as exc:
            last_problem = str(exc)
        time.sleep(min(0.1, max(0, deadline - time.monotonic())))
    raise ServiceUnavailable(f"/readyz не готов за {timeout:g} с; {last_problem}")


def check_body(body: object, expected_code: str | None) -> list[str]:
    """Дополнительные условия case: прогноз положительный или стабильный error_code."""
    if not isinstance(body, dict):
        return ["тело ответа должно быть JSON-объектом"]
    if expected_code is None:
        value = body.get("predicted_value")
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        if not ok or not math.isfinite(value) or value <= 0:
            return ["predicted_value должен быть конечным числом больше 0"]
        return []
    if body.get("error_code") != expected_code:
        return [f"error_code {body.get('error_code')!r}, ожидается {expected_code!r}"]
    return []


def run_case(base_url: str, timeout: float, name: str, change: dict, expected: int, code) -> dict:
    request = build_request(change)
    request_id = f"lr7-{name}"
    status, header_id, body = http_call(f"{base_url}/predict", timeout, request, request_id)
    problems = []
    if status != expected:
        problems.append(f"status {status}, ожидается {expected}")
    body_id = body.get("request_id") if isinstance(body, dict) else None
    if body_id is None or body_id != header_id:
        problems.append(f"request_id в теле {body_id!r} не равен заголовку {header_id!r}")
    problems += check_body(body, code)
    return {
        "name": name,
        "request": request,
        "expected_status": expected,
        "actual_status": status,
        "response": body,
        "request_id_header": header_id,
        "passed": not problems,
        "problems": problems,
    }


def api_version(base_url: str, timeout: float) -> str | None:
    status, _, body = http_call(f"{base_url}/openapi.json", timeout)
    info = body.get("info") if status == 200 and isinstance(body, dict) else None
    return info.get("version") if isinstance(info, dict) else None


def run_smoke(base_url: str, timeout: float = 30) -> dict:
    parts = urllib.parse.urlsplit(base_url)
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
    ):
        raise ValueError("base-url: нужен HTTP(S)-адрес без учетных данных, query и fragment")
    base_url = base_url.rstrip("/")
    wait_ready(base_url, timeout)
    per_request = min(5, timeout)
    results = [run_case(base_url, per_request, *case) for case in CASES]
    return {
        "base_url": base_url,
        "api_version": api_version(base_url, per_request),
        "passed": all(result["passed"] for result in results),
        "cases": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--timeout", type=positive_seconds, default=30.0)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        args.output.unlink(missing_ok=True)  # старый отчет не должен сойти за новый
        report = run_smoke(args.base_url, args.timeout)
    except ServiceUnavailable as exc:
        print(f"Contract smoke: сервис недоступен: {exc}", file=sys.stderr)
        return 2
    except (ValueError, OSError) as exc:
        print(f"Contract smoke: {exc}", file=sys.stderr)
        return 2
    try:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8", newline="\n") as file:
            json.dump(report, file, ensure_ascii=False, allow_nan=False, indent=2)
            file.write("\n")
    except OSError as exc:
        print(f"Contract smoke: не удалось записать отчет: {exc}", file=sys.stderr)
        return 2
    for case in report["cases"]:
        mark = "OK  " if case["passed"] else "FAIL"
        print(
            f"{mark} {case['name']}: {case['actual_status']} "
            f"(ожидалось {case['expected_status']})"
        )
        for problem in case["problems"]:
            print(f"     {problem}", file=sys.stderr)
    if not report["passed"]:
        print(f"Contract smoke: есть расхождения, отчет {args.output}", file=sys.stderr)
        return 1
    print(f"Contract smoke OK: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
