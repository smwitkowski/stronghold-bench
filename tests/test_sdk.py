import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from crusader import CrusaderError, Game


@pytest.fixture
def server():
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        requests = []

        def log_message(self, *args):
            pass

        def handle_request(self):
            length = int(self.headers.get("Content-Length", 0))
            payload = json.loads(self.rfile.read(length)) if length else None
            self.requests.append((self.path, payload, self.headers.get("Authorization"), self.client_address))
            status, body = 200, b'  {"result": {"ok": true}}'
            if self.path == "/api/commands":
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
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd, Handler.requests
    httpd.shutdown()
    httpd.server_close()
    thread.join()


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
    game = Game(f"http://127.0.0.1:{server[0].server_port}")
    with pytest.raises(CrusaderError) as exc:
        game._call(endpoint)
    assert (exc.value.status, exc.value.stage, exc.value.raw_body) == (status, stage, body)
    game.close()
