import json
import threading
from http.client import RemoteDisconnected
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import pytest
from crusader import CrusaderError, Game


@pytest.fixture
def disconnect_on():
    """One-based request numbers to drop after reading the body, before replying."""
    return set()


@pytest.fixture
def server(disconnect_on):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            pass

        def handle_request(self):
            length = int(self.headers.get("Content-Length", 0))
            payload = json.loads(self.rfile.read(length)) if length else None
            requests.append((self.path, payload, self.headers.get("Authorization"), self.client_address))
            if len(requests) in disconnect_on:
                self.close_connection = True
                return
            status, body = 200, b'  {"result": {"ok": true}}'
            if self.path == "/api/commands":
                assert payload is not None
                body = b'{"commands":{"state":[]},"enums":{}}' if payload.get("format") == "compact" else b'[{"type":"function","function":{"name":"state"}}]'
            elif self.path == "/api/bad":
                status, body = 400, b'{"error":"bad", "stage":"submit"}'
            elif self.path == "/api/auth":
                status, body = 401, b'{"error":"denied"}'
            elif self.path == "/api/html":
                status, body = 502, b'<html>gateway</html>'
            elif self.path == "/api/empty":
                status, body = 500, b''
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = handle_request
        do_POST = handle_request

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    # shutdown() waits for the next poll; the default can add 0.5s per case.
    thread = threading.Thread(
        target=httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    yield httpd, requests
    httpd.shutdown()
    httpd.server_close()
    thread.join()


@pytest.mark.parametrize("url", ["ftp://game", "http:///bridge", "https://:8443"])
def test_rejects_invalid_scheme_or_missing_hostname(url):
    with pytest.raises(ValueError, match="http or https URL"):
        Game(url)


def test_port_validation_is_deferred_until_first_request():
    game = Game("http://game:65536")
    with pytest.raises(ValueError, match="[Pp]ort"):
        game.health()


@pytest.mark.parametrize(
    "authority, hostname, port",
    [("Game.Example", "game.example", None), ("[::1]:8443", "::1", 8443)],
)
def test_https_endpoint_preserves_host_port_and_prefix(authority, hostname, port):
    with patch("http.client.HTTPConnection") as http, patch("http.client.HTTPSConnection") as https:
        response = https.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"ok": true}'
        game = Game(f"https://{authority}/bridge/")
        assert game.health() == {"ok": True}
        game.close()

    http.assert_not_called()
    https.assert_called_once_with(hostname, port, timeout=600)
    assert https.return_value.request.call_args.args[:2] == ("GET", "/bridge/health")


def test_disconnect_replays_read_once_and_reuses_new_connection(server, disconnect_on):
    httpd, requests = server
    disconnect_on.add(2)
    game = Game(f"http://127.0.0.1:{httpd.server_port}/bridge/", "seat")
    try:
        game.health()
        assert game.events(since=7, limit=3) == {"ok": True}
        game.health()
    finally:
        game.close()

    first, dropped, retry, last = requests
    assert dropped[:3] == retry[:3] == (
        "/bridge/api/events",
        {"since": 7, "limit": 3},
        "Bearer seat",
    )
    assert first[3] == dropped[3]
    assert dropped[3] != retry[3]
    assert retry[3] == last[3]


def test_second_disconnect_propagates_and_next_call_recovers(server, disconnect_on):
    httpd, requests = server
    disconnect_on.update({1, 2})
    game = Game(f"http://127.0.0.1:{httpd.server_port}")
    try:
        with pytest.raises(RemoteDisconnected):
            game.events()
        assert game.health() == {"ok": True}
    finally:
        game.close()

    assert [r[0] for r in requests] == ["/api/events", "/api/events", "/health"]


def test_keepalive_and_commands(server):
    httpd, requests = server
    game = Game(f"http://127.0.0.1:{httpd.server_port}", "seat")
    assert game.health() == {"ok": True}
    assert game.commands() == {"commands": {"state": []}, "enums": {}}
    game.ascii_map()
    game.find_sites("farm", near=(3, 4))
    game.events(limit=10)
    game.reset("scenario", 7, "admin")
    assert len({r[3] for r in requests}) == 1
    assert requests[2][1] == {}
    assert requests[3][1]["near_x"] == 3
    assert requests[4][1] == {"since": 0, "limit": 10}
    assert requests[5][1:3] == ({"scenario": "scenario", "seed": 7}, "Bearer admin")
    game.close()


@pytest.mark.parametrize("ids", [None, [], [9, 3, 9]])
def test_optional_selection_ids_on_wire(server, ids):
    httpd, requests = server
    game = Game(f"http://127.0.0.1:{httpd.server_port}")

    def id_iter():
        return None if ids is None else (unit_id for unit_id in ids)

    try:
        game.move(id_iter(), 4, 5)
        game.stop(id_iter())
        game.man(id_iter(), 7)
        assert [(path, payload) for path, payload, _, _ in requests] == [
            ("/api/move", {"unit_ids": ids, "x": 4, "y": 5}),
            ("/api/stop", {"unit_ids": ids}),
            ("/api/man", {"engineer_ids": ids, "engine_id": 7}),
        ]
    finally:
        game.close()


@pytest.mark.parametrize("endpoint,status,stage,body", [
    ("bad", 400, "submit", '{"error":"bad", "stage":"submit"}'),
    ("auth", 401, None, '{"error":"denied"}'),
    ("html", 502, None, '<html>gateway</html>'),
    ("empty", 500, None, ''),
])
def test_errors(server, endpoint, status, stage, body):
    httpd, requests = server
    game = Game(f"http://127.0.0.1:{httpd.server_port}")
    with pytest.raises(CrusaderError) as exc:
        game._call(endpoint)
    assert len(requests) == 1  # An HTTP error is not a disconnect.
    assert (exc.value.status, exc.value.stage, exc.value.raw_body) == (status, stage, body)
    game.close()
