import copy
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import threading
import time

import pytest
from codex_desktop.catalog import EFFORTS, catalog, refresh
from codex_desktop.configuration import ConfigManager
from codex_desktop.gateway import Gateway, replace_model, backoff
from codex_desktop.storage import Store, Lease, OwnershipError


class MemoryCredentials:
    def get(self, channel):
        return "MOCK-KEY"


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        data = json.dumps({"data": [{"id": "gpt-6.3-astra"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.received.append((self.path, dict(self.headers), raw))
        action = self.server.actions.pop(0) if self.server.actions else 200
        if action == "reset":
            self.connection.shutdown(socket.SHUT_RDWR)
            self.connection.close()
            return
        if action == "timeout":
            time.sleep(1.3)
            return
        self.send_response(action if isinstance(action, int) else 200)
        if action == 429:
            self.send_header("Retry-After", "2")
        self.send_header("Content-Type", "text/event-stream")
        if action in ("empty", "partial"):
            self.send_header("Content-Length", "10000")
        self.end_headers()
        if action == "empty":
            return
        self.wfile.write(b"data: {\"type\":\"response.completed\"}\n\n")
        self.wfile.flush()


@pytest.fixture(autouse=True)
def forbid_external_network(monkeypatch):
    original = socket.create_connection
    def local(address, *args, **kwargs):
        assert address[0] in ("127.0.0.1", "localhost", "::1"), "Tests must never connect to an upstream"
        return original(address, *args, **kwargs)
    monkeypatch.setattr(socket, "create_connection", local)


@pytest.fixture
def rig(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
    server.daemon_threads = True
    server.actions, server.received = [], []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    store = Store(tmp_path)
    channels = [dict(id=cid, name=cid, base_url=f"http://127.0.0.1:{server.server_port}/v1", enabled=True,
                     models=[dict(id="gpt-6.3-astra", efforts=EFFORTS)]) for cid in ("alpha", "beta")]
    store.set("channels", channels)
    store.set("retry", dict(max_retries=2, base_delay_ms=10, max_delay_ms=5000, timeout_seconds=1))
    sleeps = []
    gateway = Gateway(store, MemoryCredentials(), "LOCAL-TOKEN", allow_mock=True, sleep=sleeps.append)
    port = gateway.start(0)
    def request(model="gpt-6.3-astra__via__alpha", raw=None):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        payload = raw or json.dumps(dict(model=model, reasoning=dict(effort="persistent"), input="mock-only"))
        headers = {"Authorization": "Bearer LOCAL-TOKEN", "User-Agent": "codex-original/1.0", "originator": "original-client",
                   "session-id": "same-session", "x-codex-special": "retained", "Accept-Encoding": "identity"}
        connection.request("POST", "/v1/responses", payload.encode(), headers)
        response = connection.getresponse()
        result = response.status, response.read()
        connection.close()
        return result
    yield server, store, gateway, channels, sleeps, request
    gateway.stop()
    server.shutdown()
    server.server_close()
    thread.join(timeout=3)
    store.close()


@pytest.mark.parametrize("error", [408, 429, 500, 502, 503, 504, "reset", "timeout", "empty"])
def test_retry_same_request(rig, error):
    server, store, gateway, channels, sleeps, request = rig
    server.actions[:] = [error, 200]
    status, data = request()
    assert status == 200
    assert len(server.received) == 2
    assert server.received[0] == server.received[1]
    body = json.loads(server.received[0][2])
    assert body["model"] == "gpt-6.3-astra"
    assert body["reasoning"]["effort"] == "persistent"
    assert sleeps == [2 if error == 429 else .01]
    assert any(row[4] == "retry" for row in store.events())


@pytest.mark.parametrize("status", [400, 401, 403, 404, 410])
def test_permanent_errors(rig, status):
    server, store, gateway, channels, sleeps, request = rig
    server.actions[:] = [status, 200]
    assert request()[0] == status
    assert len(server.received) == 1
    assert not sleeps


def test_exhausted(rig):
    server, store, gateway, channels, sleeps, request = rig
    server.actions[:] = [503] * 4
    status, data = request()
    assert status == 502 and "耗尽" in data.decode()
    assert len(server.received) == 3 and sleeps == [.01, .02]


def test_zero_retries(rig):
    server, store, gateway, channels, sleeps, request = rig
    store.set("retry", {"max_retries": 0})
    server.actions[:] = [502, 200]
    assert request()[0] == 502
    assert len(server.received) == 1


def test_partial_stream_never_replayed(rig):
    server, store, gateway, channels, sleeps, request = rig
    server.actions[:] = ["partial", 200]
    status, data = request()
    assert status == 200 and data.startswith(b"data:")
    assert len(server.received) == 1 and not sleeps


def test_identity_and_body_preserved(rig):
    server, store, gateway, channels, sleeps, request = rig
    raw = '{ "input" : [{"model":"keep-nested","text":"你好"}], "model" : "gpt-6.3-astra__via__beta", "reasoning":{"effort":"persistent"} }'
    assert request(raw=raw)[0] == 200
    path, headers, body = server.received[0]
    assert body == raw.replace("gpt-6.3-astra__via__beta", "gpt-6.3-astra").encode()
    assert headers["User-Agent"] == "codex-original/1.0"
    assert headers["originator"] == "original-client"
    assert headers["session-id"] == "same-session"
    assert headers["x-codex-special"] == "retained"
    assert headers["Authorization"] == "Bearer MOCK-KEY"
    assert "codex-mobile" not in str(headers)


def test_alias_catalog_and_removal(rig):
    server, store, gateway, channels, sleeps, request = rig
    models = refresh(channels[0], "MOCK-KEY", True)
    assert models[0]["efforts"] == EFFORTS
    assert len(catalog(channels)["models"]) == 2
    assert catalog(channels)["models"][0]["slug"] != catalog(channels)["models"][1]["slug"]
    channels[0]["enabled"] = False
    store.set("channels", channels)
    assert request()[0] == 400
    assert not server.received


def test_duplicate_model_rejected():
    with pytest.raises(Exception):
        replace_model(b'{"model":"one","model":"two"}', "three")


def test_retry_after_date():
    from email.utils import formatdate
    assert 1 < backoff(dict(base_delay_ms=10, max_delay_ms=10000), 0, formatdate(time.time()+3, usegmt=True)) <= 3
    assert backoff(dict(base_delay_ms=10, max_delay_ms=1000), 0, "100") == 1


def test_configuration_roundtrip(tmp_path):
    store = Store(tmp_path / "state")
    home = tmp_path / "codex"
    home.mkdir()
    path = home / "config.toml"
    original = '# user comment\nmodel_provider = "xingchi"\nmodel = "gpt-6.1-sol"\nmodel_reasoning_effort = "high"\n[model_providers.xingchi]\nname = "星驰"\nbase_url = "https://example.invalid/v1"\n'
    path.write_text(original, encoding="utf8")
    manager = ConfigManager(store, home)
    backup = manager.apply(17861, "LOCAL-ONLY", "gpt-6.3-astra__via__alpha", "persistent")
    assert backup.read_text(encoding="utf8") == original
    text = path.read_text(encoding="utf8")
    assert "[model_providers.xingchi]" in text and "# user comment" in text
    path.write_text(text + '\n[unrelated]\nkeep = true\n', encoding="utf8")
    assert manager.rollback()
    text = path.read_text(encoding="utf8")
    assert 'model_provider = "xingchi"' in text and 'keep = true' in text
    assert "codex_suite" not in text
    store.close()


def test_competing_programs(tmp_path):
    lease = Lease(tmp_path, "gateway")
    try:
        with pytest.raises(OwnershipError):
            Lease(tmp_path, "gateway")
    finally:
        lease.close()
    Lease(tmp_path, "gateway").close()
