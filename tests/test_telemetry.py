"""Exercise the real telemetry pipeline with only the HTTP boundary substituted."""

import http.client
import json
import os
import sys
import threading
from types import SimpleNamespace

import pytest

from wayland_vnc import cli, telemetry

ENV = {
    "WAYLAND_VNC_TELEMETRY_ERRORS": "1",
    "WAYLAND_VNC_TELEMETRY_ANALYTICS": "1",
    "WAYLAND_VNC_BETTER_STACK_DSN": "https://publickey@s123.eu-central-1a.betterstackdata.com/123",
    "WAYLAND_VNC_BETTER_STACK_HOST": "s456.eu-central-1a.betterstackdata.com",
    "WAYLAND_VNC_BETTER_STACK_TOKEN": "testtoken",
    "WAYLAND_VNC_TELEMETRY_ENVIRONMENT": "test",
}


@pytest.fixture
def http_boundary(monkeypatch):
    """HTTP is an external boundary; all serialization and scheduling remain real."""
    calls = []

    class Connection:
        def __init__(self, host, timeout):
            assert timeout == 2
            self.host = host

        def request(self, method, path, body, headers):
            calls.append((self.host, method, path, body, headers))

        def getresponse(self):
            return SimpleNamespace(status=202)

        def close(self):
            pass

    monkeypatch.setattr(http.client, "HTTPSConnection", Connection)
    return calls


@pytest.fixture
def configured(monkeypatch, http_boundary):
    previous = sys.excepthook, threading.excepthook
    telemetry.reporter().close()
    telemetry.reporter.cache_clear()
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)
    yield http_boundary
    telemetry.reporter().close()
    telemetry.reporter.cache_clear()
    sys.excepthook, threading.excepthook = previous


def test_off_is_network_free_even_with_credentials(http_boundary):
    env = dict(ENV, WAYLAND_VNC_TELEMETRY_ERRORS="0", WAYLAND_VNC_TELEMETRY_ANALYTICS="0")
    monitor = telemetry.Reporter(env)
    monitor.event("operation.started", "settings")
    monitor.error(ValueError("password secret"))
    monitor.close()
    assert monitor.worker is None
    assert http_boundary == []


@pytest.mark.parametrize(
    "dsn",
    [
        "http://key@s123.eu-central-1a.betterstackdata.com/123",
        "https://key@attacker.example/123",
        "https://[broken",
        "https://key@s123.eu-central-1a.betterstackdata.com.attacker.example/123",
        "https://key:password@s123.eu-central-1a.betterstackdata.com/123",
        "https://key@s123.eu-central-1a.betterstackdata.com:443/123",
        "https://key@s123.eu-central-1a.betterstackdata.com/123?secret=x",
        "https://key@s123.eu-central-1a.betterstackdata.com/../123",
        "https://key@s123.eu-central-1a.betterstackdata.com/123#fragment",
        "",
    ],
)
def test_invalid_error_endpoints_are_disabled(dsn):
    monitor = telemetry.Reporter(dict(ENV, WAYLAND_VNC_BETTER_STACK_DSN=dsn))
    assert "errors" not in monitor.destinations
    assert "analytics" in monitor.destinations
    monitor.close()


def test_independent_opt_out_and_validation():
    assert set(telemetry.destinations(dict(ENV, WAYLAND_VNC_TELEMETRY_ERRORS="0"))) == {"analytics"}
    assert set(telemetry.destinations(dict(ENV, WAYLAND_VNC_TELEMETRY_ANALYTICS="0"))) == {"errors"}
    assert "analytics" not in telemetry.destinations(
        dict(ENV, WAYLAND_VNC_BETTER_STACK_TOKEN="a\nb")
    )
    assert "analytics" not in telemetry.destinations(
        dict(ENV, WAYLAND_VNC_BETTER_STACK_HOST="127.0.0.1")
    )


def test_cli_smoke_reaches_default_enabled_destinations(configured, capsys, monkeypatch):
    monkeypatch.delenv("WAYLAND_VNC_TELEMETRY_ERRORS")
    monkeypatch.delenv("WAYLAND_VNC_TELEMETRY_ANALYTICS")
    assert cli.main(["telemetry", "--test", "--json"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["delivery"] == {"sent": 2, "failed": 0, "dropped": 0}
    assert output["errors"] and output["analytics"]
    assert output["enabled"] == {"errors": True, "analytics": True}
    logs = next(call for call in configured if call[2] == "/")
    event = json.loads(logs[3])
    assert event["operation"] == "smoke"
    assert isinstance(event["duration_ms"], int)
    assert event["environment"] == "test"
    errors = next(call for call in configured if call[2] != "/")
    envelope = [json.loads(line) for line in errors[3].splitlines()]
    assert envelope[1] == {"type": "event"}
    details = envelope[2]["exception"]["values"][0]
    assert details["type"] == "RuntimeError"
    assert details["stacktrace"]["frames"][-1]["filename"] == "wayland_vnc/cli.py"
    assert b"Synthetic telemetry verification" not in errors[3]
    assert "testtoken" not in capsys.readouterr().out


def test_cli_reports_handled_error_and_numeric_timing(configured, tmp_path, capsys):
    assert cli.main(["uninstall", "--staging-root", str(tmp_path / "absent"), "--json"]) in (0, 2)
    # A missing staging manifest can be a no-op; invalid port is always an error.
    assert cli.main(["provision", "--port", "-1", "--json"]) == 2
    telemetry.reporter().close()
    assert any(b'"operation.failed"' in call[3] for call in configured)
    assert any(b'"exception"' in call[3] for call in configured)
    assert str(tmp_path).encode() not in b"".join(call[3] for call in configured)
    capsys.readouterr()


def test_allowlist_rate_limit_and_closed_reporter(http_boundary):
    now = [0]
    monitor = telemetry.Reporter(
        dict(ENV, WAYLAND_VNC_TELEMETRY_ENVIRONMENT="private-host"), clock=lambda: now[0]
    )
    monitor.event("private", "settings")
    monitor.event("operation.started", "/home/private")
    monitor.error(ValueError("secret"), "/home/private")
    monitor.event("operation.started", "settings", duration_ms=-10, exit_code=999)
    monitor.event("operation.started", "settings")
    now[0] = 61
    monitor.event("operation.started", "settings")
    monitor.close()
    monitor.event("operation.completed", "settings")
    assert monitor.counts == {"sent": 2, "failed": 0, "dropped": 1}
    assert json.loads(http_boundary[0][3])["environment"] == "production"
    assert json.loads(http_boundary[0][3])["exit_code"] == 255
    assert json.loads(http_boundary[0][3])["duration_ms"] == 0


def test_error_content_is_allowlisted(http_boundary):
    class PrivateError(Exception):
        pass

    monitor = telemetry.Reporter(ENV)
    try:
        raise PrivateError("/home/alice token=secret clipboard=text")
    except PrivateError as error:
        monitor.error(error, "settings")
        monitor.error(error, "settings")
    monitor.close()
    payload = http_boundary[0][3]
    assert all(
        value not in payload for value in (b"alice", b"secret", b"clipboard", b"PrivateError")
    )
    assert b"ApplicationError" in payload
    assert monitor.counts["dropped"] == 1


@pytest.mark.parametrize(
    "response", [301, 401, 429, 500, OSError, UnicodeError, http.client.HTTPException]
)
def test_transport_does_not_follow_redirects_or_retry(monkeypatch, response):
    closed = []

    class Connection:
        def __init__(self, *_args, **_kwargs):
            pass

        def request(self, *_args):
            if isinstance(response, type):
                raise response("private connection detail")

        def getresponse(self):
            return SimpleNamespace(status=response)

        def close(self):
            closed.append(True)

    monkeypatch.setattr(http.client, "HTTPSConnection", Connection)
    monitor = telemetry.Reporter(ENV)
    monitor.event("operation.started", "settings")
    monitor.close()
    assert monitor.counts == {"sent": 0, "failed": 1, "dropped": 0}
    assert closed == [True]


def test_queue_and_shutdown_are_bounded():
    release = threading.Event()
    entered = threading.Event()

    def send(_destination, _payload):
        entered.set()
        release.wait(5)
        return True

    now = [0]
    monitor = telemetry.Reporter(ENV, send=send, clock=lambda: now[0])
    monitor.event("operation.started", "settings")
    assert entered.wait(1)
    for _ in range(70):
        now[0] += 61
        monitor.event("operation.started", "settings")
    assert monitor.pending.qsize() == 64
    assert monitor.counts["dropped"] == 6
    monitor.flush(timeout=0.01)
    assert monitor.pending.unfinished_tasks > 0
    monitor.close(timeout=0.01)
    assert monitor.worker.is_alive()
    release.set()
    monitor.close()
    assert not monitor.worker.is_alive()


def test_uncaught_handlers_preserve_previous_handlers(configured, monkeypatch):
    telemetry.reporter.cache_clear()
    original = []
    monkeypatch.setattr(sys, "excepthook", lambda *_args: original.append("main"))
    monkeypatch.setattr(threading, "excepthook", lambda _args: original.append("thread"))
    monitor = telemetry.reporter()
    threading.excepthook(SimpleNamespace(exc_type=ValueError, exc_value=ValueError("secret")))
    threading.excepthook(SimpleNamespace(exc_type=SystemExit, exc_value=SystemExit()))
    sys.excepthook(KeyboardInterrupt, KeyboardInterrupt(), None)
    sys.excepthook(RuntimeError, RuntimeError("secret"), None)
    assert original == ["thread", "thread", "main", "main"]
    assert not monitor.closed.is_set()
    monitor.event("operation.completed", "settings")
    monitor.close()
    assert monitor.counts["sent"] == 3


def test_status_is_safe_and_disabled_smoke_fails(monkeypatch, capsys):
    telemetry.reporter().close()
    telemetry.reporter.cache_clear()
    for key in ENV:
        monkeypatch.delenv(key, raising=False)
    assert cli.main(["telemetry", "--json"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["errors"] is False
    assert status["enabled"] == {"errors": True, "analytics": True}
    assert cli.main(["telemetry", "--test", "--json"]) == 2
    telemetry.reporter.cache_clear()


def test_failed_exec_still_reports_the_failure(configured, monkeypatch):
    def fail(_path, _argv):
        raise OSError("private executable path")

    monkeypatch.setattr(os, "execv", fail)
    monitor = telemetry.reporter()
    monitor.event("operation.started", "serve")
    try:
        cli._exec_server("/private/path", ["private argument"])
    except OSError as error:
        monitor.error(error, "serve")
    monitor.close()
    assert monitor.counts["sent"] == 2
    assert b"private" not in b"".join(call[3] for call in configured)


@pytest.mark.parametrize(
    "host",
    ["s" + "1" * 63 + ".eu.betterstackdata.com", "s123." + "a" * 64 + ".betterstackdata.com"],
)
def test_oversized_dns_labels_disable_only_the_invalid_destination(host):
    env = dict(ENV, WAYLAND_VNC_BETTER_STACK_HOST=host)
    assert set(telemetry.destinations(env)) == {"errors"}
    env = dict(ENV, WAYLAND_VNC_BETTER_STACK_DSN=f"https://key@{host}/123")
    assert set(telemetry.destinations(env)) == {"analytics"}


def test_worker_start_failure_disables_optional_telemetry(monkeypatch, http_boundary):
    def fail(_thread):
        raise RuntimeError("cannot start new thread")

    monkeypatch.setattr(threading.Thread, "start", fail)
    monitor = telemetry.Reporter(ENV)
    monitor.event("operation.started", "settings")
    monitor.close()
    assert monitor.worker is None
    assert monitor.destinations == {}
    assert http_boundary == []


@pytest.mark.parametrize("disabled", ["errors", "analytics"])
def test_opt_out_is_independent_of_the_other_channels_default(disabled):
    env = {key: value for key, value in ENV.items() if not key.startswith("WAYLAND_VNC_TELEMETRY_")}
    env[f"WAYLAND_VNC_TELEMETRY_{disabled.upper()}"] = "0"
    assert set(telemetry.destinations(env)) == {"errors", "analytics"} - {disabled}
