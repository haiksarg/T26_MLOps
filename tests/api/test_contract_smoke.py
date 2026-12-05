"""scripts/api_contract_smoke.py без Docker: настоящий API в потоке и поддельный HTTP-сервер."""

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import uvicorn

from housing_price.api import API_VERSION, PredictionRequest, create_app

CASE_NAMES = ["valid", "age_out_of_range", "unknown_field", "wrong_type", "missing_field"]


@pytest.fixture
def smoke(load_script):
    return load_script("api_contract_smoke")


@pytest.fixture
def serve_api(bundle_path):
    """Запустить настоящий API на свободном порту; вернуть функцию, дающую base_url."""
    servers = []

    def start() -> str:
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(create_app(bundle_path), log_level="warning"))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
        worker.start()
        servers.append((server, worker, sock))
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert server.started, "API не запустился за 10 с"
        return f"http://127.0.0.1:{sock.getsockname()[1]}"

    yield start
    for server, worker, sock in servers:
        server.should_exit = True
        worker.join(timeout=10)
        sock.close()


@pytest.fixture
def fake_api():
    """Поддельный сервис: predict(request_id, payload) возвращает (status, header_id, body)."""
    state = {"predict": lambda request_id, payload: (200, request_id, {"request_id": request_id})}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body, request_id=None):
            data = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            if request_id is not None:
                self.send_header("X-Request-ID", request_id)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/readyz":
                self.reply(200, {"status": "ready"})
            else:
                self.reply(200, {"info": {"version": "9.9.9"}})

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            status, header_id, body = state["predict"](self.headers["X-Request-ID"], payload)
            self.reply(status, body, header_id)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    worker.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", state
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


def test_sample_request_matches_the_contract_example(smoke):
    example = PredictionRequest.model_config["json_schema_extra"]["examples"][0]

    assert smoke.SAMPLE_REQUEST == example


def test_build_request_changes_or_removes_fields(smoke):
    assert smoke.build_request({"housing_median_age": 53})["housing_median_age"] == 53
    assert smoke.build_request({"extra": 1})["extra"] == 1
    assert "median_income" not in smoke.build_request({"median_income": None})
    assert smoke.SAMPLE_REQUEST["median_income"] == 8.3252  # образец не изменяется


def test_all_cases_pass_on_working_api(smoke, serve_api):
    report = smoke.run_smoke(serve_api(), timeout=10)

    assert report["passed"] is True
    assert report["api_version"] == API_VERSION
    assert [case["name"] for case in report["cases"]] == CASE_NAMES
    assert [case["actual_status"] for case in report["cases"]] == [200, 422, 422, 422, 422]
    for case in report["cases"]:
        assert case["passed"] is True, case["problems"]
        assert case["request_id_header"] == f"lr7-{case['name']}"
        assert case["response"]["request_id"] == case["request_id_header"]
        assert case["actual_status"] == case["expected_status"]


def test_cli_writes_report_utf8_with_lf_and_returns_0(smoke, serve_api, tmp_path):
    output = tmp_path / "reports" / "api" / "report.json"

    code = smoke.main(["--base-url", serve_api(), "--timeout", "10", "--output", str(output)])

    assert code == 0
    raw = output.read_bytes()
    assert b"\r" not in raw and raw.endswith(b"\n")
    report = json.loads(raw.decode("utf-8"))
    assert {"base_url", "api_version", "passed", "cases"} <= set(report)
    assert set(report["cases"][0]) >= {
        "name", "request", "expected_status", "actual_status",
        "response", "request_id_header", "passed",
    }


def test_wrong_status_returns_1_and_failed_report_is_written(smoke, fake_api, tmp_path):
    base_url, state = fake_api  # поддельный сервис отвечает 200 даже на неверные запросы
    output = tmp_path / "report.json"

    code = smoke.main(["--base-url", base_url, "--timeout", "5", "--output", str(output)])

    assert code == 1
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["passed"] is False
    by_name = {case["name"]: case for case in report["cases"]}
    assert by_name["valid"]["passed"] is False  # нет predicted_value
    assert by_name["unknown_field"]["actual_status"] == 200
    assert by_name["unknown_field"]["expected_status"] == 422
    assert by_name["unknown_field"]["passed"] is False


def test_request_id_mismatch_fails_the_case(smoke, fake_api):
    base_url, state = fake_api
    state["predict"] = lambda request_id, payload: (
        422, request_id, {"error_code": "validation_error", "request_id": "other"}
    )

    report = smoke.run_smoke(base_url, timeout=5)

    case = next(case for case in report["cases"] if case["name"] == "age_out_of_range")
    assert case["actual_status"] == 422 and case["passed"] is False
    assert any("request_id" in problem for problem in case["problems"])


def test_unavailable_service_returns_2_and_removes_stale_report(smoke, tmp_path, capsys):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()  # порт свободен: соединение будет отклонено
    output = tmp_path / "report.json"
    output.write_text("старый отчет", encoding="utf-8")

    code = smoke.main(["--base-url", f"http://127.0.0.1:{port}", "--timeout", "0.5",
                       "--output", str(output)])

    assert code == 2
    assert not output.exists()
    assert "недоступен" in capsys.readouterr().err


def test_defect_ignoring_unknown_fields_is_caught(smoke, serve_api):
    """Дефект ЛР7: extra="ignore" - median_house_value молча принимается, сервис отвечает 200."""
    original = PredictionRequest.model_config["extra"]
    PredictionRequest.model_config["extra"] = "ignore"
    PredictionRequest.model_rebuild(force=True)
    try:
        report = smoke.run_smoke(serve_api(), timeout=10)
    finally:
        PredictionRequest.model_config["extra"] = original
        PredictionRequest.model_rebuild(force=True)

    assert report["passed"] is False
    failed = [case for case in report["cases"] if not case["passed"]]
    assert [case["name"] for case in failed] == ["unknown_field"]
    assert failed[0]["actual_status"] == 200
