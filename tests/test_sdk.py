import json
import threading
from http.client import BadStatusLine, IncompleteRead, RemoteDisconnected
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import pytest
from crusader import CrusaderError, Game


@pytest.fixture
def disconnect_on():
    """One-based request numbers to drop after reading the body, before replying."""
    return set()


@pytest.fixture
def replies():
    """Per-path (HTTP status, raw body) overrides for this test."""
    return {}


@pytest.fixture
def truncate_on():
    """One-based request number to body bytes sent before closing the connection."""
    return {}


@pytest.fixture
def server(disconnect_on, replies, truncate_on):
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
            elif self.path in replies:
                status, body = replies[self.path]
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            if len(requests) in truncate_on:
                self.send_header("Connection", "close")
                body = body[:truncate_on[len(requests)]]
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


@pytest.mark.parametrize("partial", [b'', b'{"result":', b'{"result":{"ok":true}}'])
def test_short_response_does_not_replay_turn(server, replies, truncate_on, partial):
    httpd, requests = server
    # Even a parseable JSON prefix is not a complete HTTP response.
    body = b'{"result":{"ok":true}}\n'
    replies["/api/end_turn"] = (200, body)
    truncate_on[1] = len(partial)
    game = Game(f"http://127.0.0.1:{httpd.server_port}")
    try:
        with pytest.raises(IncompleteRead) as exc:
            game.end_turn(max_ticks=17)
        assert exc.value.partial == partial
        assert exc.value.expected == len(body) - len(partial)
        assert game.health() == {"ok": True}
    finally:
        game.close()

    assert [(path, payload) for path, payload, *_ in requests] == [
        ("/api/end_turn", {"max_ticks": 17}),
        ("/health", None),
    ]


@pytest.mark.parametrize("server_closes", [False, True])
def test_interrupted_turn_closes_response_without_replay(server, replies, truncate_on, server_closes):
    httpd, requests = server
    body = b'{"ok":true}'
    replies["/api/end_turn"] = (200, body)
    if server_closes:
        truncate_on[1] = len(body)  # Send Connection: close but keep the full body.
    game = Game(f"http://127.0.0.1:{httpd.server_port}")

    def interrupt(response):
        assert response.readline(1) == b"{"
        raise KeyboardInterrupt

    try:
        with (
            patch("http.client.HTTPResponse.read", autospec=True, side_effect=interrupt) as read,
            pytest.raises(KeyboardInterrupt),
        ):
            game.end_turn(max_ticks=17)
        assert read.call_args.args[0].isclosed()
        assert game.health() == {"ok": True}
    finally:
        game.close()

    turn, health = requests
    assert (turn[0], health[0]) == ("/api/end_turn", "/health")
    assert turn[3] != health[3]


def test_failed_explicit_close_discards_connection(server):
    httpd, requests = server
    game = Game(f"http://127.0.0.1:{httpd.server_port}")
    with patch("http.client.HTTPConnection") as connect:
        conn = connect.return_value
        conn.getresponse.return_value.read.return_value = b'{"ok":true}'
        conn.getresponse.return_value.status = 200
        conn.close.side_effect = OSError("close failed")
        assert game.health() == {"ok": True}
        with pytest.raises(OSError, match="close failed"):
            game.close()
        game.close()
        conn.close.assert_called_once_with()

    try:
        assert game.health() == {"ok": True}
    finally:
        game.close()
    assert [path for path, *_ in requests] == ["/health"]


@pytest.mark.parametrize("failure", [BadStatusLine("invalid"), KeyboardInterrupt(), RemoteDisconnected("offline")])
def test_failed_close_preserves_request_failure_without_replay(server, failure):
    httpd, requests = server
    game = Game(f"http://127.0.0.1:{httpd.server_port}")
    with patch("http.client.HTTPConnection") as connect:
        conn = connect.return_value
        conn.getresponse.side_effect = failure
        conn.close.side_effect = OSError("close failed")
        with pytest.raises(type(failure)) as exc:
            game.end_turn()
        assert exc.value is failure
        assert exc.value.__cause__ is conn.close.side_effect
        conn.request.assert_called_once()
        conn.close.assert_called_once_with()

    try:
        assert game.health() == {"ok": True}
    finally:
        game.close()
    assert [path for path, *_ in requests] == ["/health"]


def test_bad_status_does_not_replay_turn_or_block_next_call(server, replies):
    httpd, requests = server
    # A two-digit status is invalid HTTP, not a disconnect before headers.
    replies["/api/end_turn"] = (99, b"")
    game = Game(f"http://127.0.0.1:{httpd.server_port}")
    try:
        with pytest.raises(BadStatusLine, match="99"):
            game.end_turn(max_ticks=17)
        assert game.health() == {"ok": True}
    finally:
        game.close()

    assert [path for path, *_ in requests] == ["/api/end_turn", "/health"]


def test_connect_failure_does_not_block_next_call(server):
    httpd, requests = server
    game = Game(f"http://127.0.0.1:{httpd.server_port}")
    try:
        with patch("http.client.HTTPConnection.connect", side_effect=ConnectionRefusedError) as connect:
            with pytest.raises(ConnectionRefusedError):
                game.health()
            connect.assert_called_once()
        assert game.health() == {"ok": True}
    finally:
        game.close()

    assert [path for path, *_ in requests] == ["/health"]


@pytest.mark.parametrize("override, error", [
    ("admin\n", ValueError),
    ("admin\u2014", UnicodeEncodeError),
])
def test_invalid_reset_header_does_not_block_next_call(server, override, error):
    httpd, requests = server
    game = Game(f"http://127.0.0.1:{httpd.server_port}", token="seat")
    try:
        game.state()
        with pytest.raises(error):
            game.reset(admin_token=override)
        assert game.health() == {"ok": True}
    finally:
        game.close()

    assert [(path, auth) for path, _, auth, _ in requests] == [
        ("/api/state", "Bearer seat"),
        ("/health", "Bearer seat"),
    ]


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


@pytest.mark.parametrize("env_token, explicit_token, expected_auth", [
    ("seat", None, "Bearer seat"),
    ("seat", "other", "Bearer other"),
    (None, None, None),
])
def test_reset_override_is_request_scoped(
    server, replies, monkeypatch, env_token, explicit_token, expected_auth
):
    httpd, requests = server
    monkeypatch.setenv("CRUSADER_URL", f"http://127.0.0.1:{httpd.server_port}")
    if env_token is None:
        monkeypatch.delenv("CRUSADER_TOKEN", raising=False)
    else:
        monkeypatch.setenv("CRUSADER_TOKEN", env_token)

    game = Game.connect(token=explicit_token)
    try:
        game.state()
        game.reset(admin_token="admin")
        game.state()
        replies["/reset"] = 403, b'{"error":"denied"}'
        with pytest.raises(CrusaderError, match="denied"):
            game.reset(admin_token="rejected")
        game.state()
    finally:
        game.close()

    assert [(path, auth) for path, _, auth, _ in requests] == [
        ("/api/state", expected_auth),
        ("/reset", "Bearer admin"),
        ("/api/state", expected_auth),
        ("/reset", "Bearer rejected"),
        ("/api/state", expected_auth),
    ]
    assert len({r[3] for r in requests}) == 1


@pytest.mark.parametrize("override", ["url", "token"])
def test_connect_isolates_players_across_close_and_reuse(server, monkeypatch, override):
    httpd, requests = server
    base = f"http://127.0.0.1:{httpd.server_port}"
    monkeypatch.setenv("CRUSADER_URL", f"{base}/first")
    monkeypatch.setenv("CRUSADER_TOKEN", "first")
    first = Game.connect()

    # Override one setting and inherit the other from the updated environment.
    if override == "url":
        monkeypatch.setenv("CRUSADER_TOKEN", "second")
        second = Game.connect(url=f"{base}/second")
    else:
        monkeypatch.setenv("CRUSADER_URL", f"{base}/second")
        second = Game.connect(token="second")

    try:
        first.state()
        second.state()
        first.close()
        first.close()
        first.state()
        second.state()
    finally:
        first.close()
        second.close()

    assert [(path, auth) for path, _, auth, _ in requests] == [
        ("/first/api/state", "Bearer first"),
        ("/second/api/state", "Bearer second"),
    ] * 2
    original, peer, reopened, peer_again = [r[3] for r in requests]
    assert len({original, peer, reopened}) == 3
    assert peer_again == peer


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


@pytest.mark.parametrize("status, body, stage, message", [
    (400, b'{"error":"bad", "stage":"submit"}', "submit", "bad"),
    (401, b'{"error":"denied"}', None, "denied"),
    (502, b'<html>gateway</html>', None, "<html>gateway</html>"),
    (500, b'', None, "Internal Server Error"),
    (200, b'{"error":{"message":"busy","stage":"submit"},"stage":"outer"}', "submit", "busy"),
    (200, b'{"error":{"message":"late"},"stage":"execute"}', "execute", "late"),
    (200, b'{"result":', None, "Invalid bridge response"),
])
def test_errors(server, replies, status, body, stage, message):
    httpd, requests = server
    replies["/api/events"] = status, body
    game = Game(f"http://127.0.0.1:{httpd.server_port}")
    try:
        with pytest.raises(CrusaderError) as exc:
            game.events()
        assert str(exc.value) == message
        assert (exc.value.status, exc.value.stage, exc.value.raw_body) == (status, stage, body.decode())
        assert game.health() == {"ok": True}
    finally:
        game.close()

    # A complete error response requires neither a retry nor a new connection.
    failed, recovered = requests
    assert (failed[0], recovered[0]) == ("/api/events", "/health")
    assert failed[3] == recovered[3]


@pytest.mark.parametrize("body, expected", [
    (b'null', None),
    (b'{"result":null}', None),
    (b'[{"tick":7}]', [{"tick": 7}]),
    (b'{"result":{"error":"event detail"}}', {"error": "event detail"}),
])
def test_success_response_shapes(server, replies, body, expected):
    httpd, _ = server
    replies["/api/events"] = 200, body
    game = Game(f"http://127.0.0.1:{httpd.server_port}")
    try:
        assert game.events() == expected
    finally:
        game.close()
