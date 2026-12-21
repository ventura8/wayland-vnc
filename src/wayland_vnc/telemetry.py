"""Default-on, opt-out Better Stack signals with bounded background delivery.

No raw messages, locals, command arguments, addresses or user identifiers cross
this boundary. Native servers replace the Python process; their crashes require
separate native instrumentation and are not represented as Python successes.
"""

import atexit
import http.client
import json
import os
import queue
import re
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cache
from urllib.parse import urlsplit

from wayland_vnc.settings import product_version

OPERATIONS = frozenset(
    {
        "doctor",
        "status",
        "setup",
        "uninstall",
        "start",
        "stop",
        "set-password",
        "provision",
        "serve",
        "settings",
        "settings-action",
        "tui",
        "unhandled",
        "smoke",
    }
)
EVENTS = frozenset({"operation.started", "operation.completed", "operation.failed"})
HOST = re.compile(r"s[0-9]{1,62}\.[a-z0-9-]{1,63}\.betterstackdata\.com")


@dataclass(frozen=True)
class Destination:
    """Validated ingestion endpoint. Credentials are never part of repr."""

    host: str
    path: str
    headers: dict = field(repr=False)


def channel_enabled(environ: dict, channel: str) -> bool:
    """Both channels default on; an explicit value other than 1 disables a channel."""
    return environ.get(f"WAYLAND_VNC_TELEMETRY_{channel.upper()}", "1") == "1"


def destinations(environ: dict) -> dict[str, Destination]:
    """A default-enabled channel still needs valid ingestion configuration."""
    result = {}
    if channel_enabled(environ, "errors"):
        try:
            dsn = urlsplit(environ.get("WAYLAND_VNC_BETTER_STACK_DSN", ""))
        except ValueError:
            dsn = urlsplit("")
        if all(
            (
                dsn.scheme == "https",
                HOST.fullmatch(dsn.hostname or ""),
                re.fullmatch(r"[A-Za-z0-9]+", dsn.username or ""),
                re.fullmatch(r"/[0-9]+", dsn.path),
                not dsn.password,
                not dsn.query,
                not dsn.fragment,
                dsn.netloc == f"{dsn.username}@{dsn.hostname}",
            )
        ):
            result["errors"] = Destination(
                dsn.hostname,
                f"/api{dsn.path}/envelope/",
                {
                    "Content-Type": "application/x-sentry-envelope",
                    "X-Sentry-Auth": f"Sentry sentry_version=7, sentry_key={dsn.username}",
                },
            )
    if channel_enabled(environ, "analytics"):
        host = environ.get("WAYLAND_VNC_BETTER_STACK_HOST", "")
        token = environ.get("WAYLAND_VNC_BETTER_STACK_TOKEN", "")
        if HOST.fullmatch(host) and re.fullmatch(r"[A-Za-z0-9]+", token):
            result["analytics"] = Destination(
                host, "/", {"Content-Type": "application/json", "Authorization": f"Bearer {token}"}
            )
    return result


def post(destination: Destination, payload: bytes) -> bool:
    """TLS with certificate validation, no redirects or response-body collection."""
    connection = http.client.HTTPSConnection(destination.host, timeout=2)
    try:
        connection.request("POST", destination.path, payload, destination.headers)
        return 200 <= connection.getresponse().status < 300
    except (OSError, UnicodeError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def exception_data(error: BaseException) -> dict:
    """Keep owned source locations, never exception values or local variables."""
    frames = []
    trace = error.__traceback__
    while trace is not None:
        code = trace.tb_frame.f_code
        module = trace.tb_frame.f_globals.get("__name__", "")
        if module.startswith("wayland_vnc.") and re.fullmatch(r"[a-zA-Z0-9_.]+", module):
            frames.append(
                {
                    "filename": module.replace(".", "/") + ".py",
                    "function": code.co_name,
                    "lineno": trace.tb_lineno,
                    "in_app": True,
                }
            )
        trace = trace.tb_next
    # Only built-in exception names are allowed; third-party types may be generated.
    kind = type(error).__name__ if type(error).__module__ == "builtins" else "ApplicationError"
    return {
        "type": kind,
        "value": "Details omitted for privacy",
        "stacktrace": {"frames": frames[-32:]},
    }


class Reporter:
    """One bounded queue and daemon worker; failed sends never report themselves."""

    def __init__(self, environ=None, *, send=post, clock=time.monotonic):
        env = os.environ if environ is None else environ
        self.enabled = {
            channel: channel_enabled(env, channel) for channel in ("errors", "analytics")
        }
        self.destinations = destinations(env)
        self.environment = env.get("WAYLAND_VNC_TELEMETRY_ENVIRONMENT", "production")
        if self.environment not in {"production", "staging", "test"}:
            self.environment = "production"
        self.release = product_version()
        self.send = send
        self.clock = clock
        self.pending = queue.Queue(maxsize=64)
        self.closed = threading.Event()
        self.counts = {"sent": 0, "failed": 0, "dropped": 0}
        self.recent = {}
        self.lock = threading.Lock()
        self.worker = None
        if self.destinations:
            self.worker = threading.Thread(target=self._deliver, name="telemetry", daemon=True)
            try:
                self.worker.start()
            except RuntimeError:
                self.worker = None
                self.destinations = {}

    def _deliver(self):
        while not self.closed.is_set() or not self.pending.empty():
            try:
                destination, payload = self.pending.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                success = self.send(destination, payload)
                self.counts["sent" if success else "failed"] += 1
            finally:
                self.pending.task_done()

    def _enqueue(self, channel, payload, key):
        if channel not in self.destinations or self.closed.is_set():
            return
        with self.lock:
            now = self.clock()
            if now - self.recent.get(key, -float("inf")) < 60:
                self.counts["dropped"] += 1
                return
            try:
                self.pending.put_nowait((self.destinations[channel], payload))
            except queue.Full:
                self.counts["dropped"] += 1
                return
            self.recent[key] = now

    def event(self, event, operation, *, duration_ms=0, exit_code=0):
        """Fixed vocabulary, bounded numeric dimensions; no arbitrary properties."""
        if event not in EVENTS or operation not in OPERATIONS:
            return
        payload = {
            "dt": datetime.now(UTC).isoformat(),
            "message": event,
            "event": event,
            "service": "wayland-vnc",
            "release": self.release,
            "environment": self.environment,
            "operation": operation,
            "duration_ms": max(0, min(int(duration_ms), 86_400_000)),
            "exit_code": max(0, min(int(exit_code), 255)),
            "schema_version": 1,
            "rate_limit_seconds": 60,
        }
        self._enqueue("analytics", json.dumps(payload).encode(), ("analytics", event, operation))

    def error(self, error, operation="unhandled", *, handled=True):
        """Send a sanitized Sentry-compatible envelope to Better Stack Errors."""
        if operation not in OPERATIONS:
            return
        details = exception_data(error)
        details["mechanism"] = {"type": "generic", "handled": handled}
        event_id = uuid.uuid4().hex
        event = {
            "event_id": event_id,
            "timestamp": datetime.now(UTC).isoformat(),
            "platform": "python",
            "level": "error",
            "release": self.release,
            "environment": self.environment,
            "tags": {"service": "wayland-vnc", "operation": operation},
            "exception": {"values": [details]},
            "fingerprint": [operation, details["type"], json.dumps(details["stacktrace"])],
        }
        payload = (
            "\n".join(
                json.dumps(item)
                for item in (
                    {"event_id": event_id},
                    {"type": "event"},
                    event,
                )
            )
            + "\n"
        ).encode()
        self._enqueue("errors", payload, ("errors", operation, details["type"]))

    def close(self, timeout=2):
        """Bounded drain; process termination may lose remaining in-memory events."""
        self.closed.set()
        if self.worker is not None:
            self.worker.join(timeout=timeout)

    def flush(self, timeout=2):
        """Drain before exec without disabling reports if that exec fails."""
        deadline = time.monotonic() + timeout
        while self.pending.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.01)


@cache
def reporter() -> Reporter:
    """Initialize once, and preserve the original exception handlers."""
    monitor = Reporter()
    atexit.register(monitor.close)
    if "errors" in monitor.destinations:
        previous = sys.excepthook
        previous_thread = threading.excepthook

        def unhandled(kind, value, trace):
            if not issubclass(kind, (KeyboardInterrupt, SystemExit)):
                monitor.error(value, handled=False)
            previous(kind, value, trace)

        def thread_unhandled(args):
            if not issubclass(args.exc_type, (KeyboardInterrupt, SystemExit)):
                monitor.error(args.exc_value, handled=False)
            previous_thread(args)

        sys.excepthook = unhandled
        threading.excepthook = thread_unhandled
    return monitor
