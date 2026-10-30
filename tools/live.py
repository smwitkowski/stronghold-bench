"""Live viewer for a running Harbor trial on the droplet: game screen, metric charts and the agent's steps.
Run on the Mac:  python3 tools/live.py [--port 8765]   then open http://localhost:8765 (live) or /replay (finished
trials in logs/replays, made with tools/replay_data.py)
Everything is read-only (host-side memory reads, log tails, a screen grab), so it cannot change the game.
"""
import argparse
import json
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPLAYS = HERE.parent / "logs/replays"  # one folder per trial: data.json + film.mp4 (tools/replay_data.py)
history, clients, lock = [], [], threading.Lock()

SCREEN = ("c=$(docker ps --format '{{.Names}}' | grep '__env-game-1' | head -1); "
          "pid=$(docker top $c -eo pid,rss,args | grep -i 'crusader.exe' | sort -k2 -n | tail -1 | cut -d' ' -f1); "
          "exec nsenter -t $pid -n -i ffmpeg -loglevel error -f x11grab -framerate 2 -video_size 1024x768 -i :99 "
          "-vf scale=768:-1 -q:v 6 -f mpjpeg -")


def feed():
    while True:
        p = subprocess.Popen(["ssh", "crusader-bench", "cd crusader-bench && python3 -u tools/live_feed.py"],
                             stdout=subprocess.PIPE, text=True)
        for line in p.stdout:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            with lock:
                if e["k"] == "trial":
                    history.clear()
                history.append(line)
                for q in clients:
                    q.append(line)
        time.sleep(5)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_file(self, f, ctype):
        """Whole file, or the byte range a video player asks for (it needs ranges to seek)."""
        size = f.stat().st_size
        lo, hi = 0, size - 1
        rng = self.headers.get("Range", "")
        if rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            lo, hi = int(a or 0), min(int(b) if b else size - 1, size - 1)
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(hi - lo + 1))
        if rng:
            self.send_header("Content-Range", f"bytes {lo}-{hi}/{size}")
        self.end_headers()
        with open(f, "rb") as fh:
            fh.seek(lo)
            left = hi - lo + 1
            try:
                while left > 0 and (chunk := fh.read(min(65536, left))):
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def do_GET(self):
        if self.path == "/":
            self.send_file(HERE / "live.html", "text/html; charset=utf-8")
        elif self.path.split("?")[0] == "/replay":
            self.send_file(HERE / "replay.html", "text/html; charset=utf-8")
        elif self.path == "/replays/index.json":
            idx = [{"name": d.name, "title": json.loads((d / "data.json").read_text())["title"]}
                   for d in sorted(REPLAYS.glob("*")) if (d / "data.json").exists()]
            body = json.dumps(idx).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
        elif self.path.startswith("/replays/"):
            f = (REPLAYS / self.path[len("/replays/"):]).resolve()
            if REPLAYS.resolve() not in f.parents or not f.is_file():
                return self.send_error(404)
            self.send_file(f, "video/mp4" if f.suffix == ".mp4" else "application/json")
        elif self.path == "/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            q = []
            with lock:
                q.extend(history)
                clients.append(q)
            try:
                while True:
                    with lock:
                        batch, q[:] = q[:], []
                    for line in batch:
                        self.wfile.write(b"data: " + line.strip().encode() + b"\n\n")
                    self.wfile.write(b": ping\n\n") if not batch else None
                    self.wfile.flush()
                    time.sleep(0.5)
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                with lock:
                    clients.remove(q)
        elif self.path.startswith("/screen"):
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace;boundary=ffmpeg")
            self.end_headers()
            p = subprocess.Popen(["ssh", "crusader-bench", SCREEN], stdout=subprocess.PIPE)
            try:
                while chunk := p.stdout.read1(65536):
                    self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                p.kill()
        else:
            self.send_error(404)


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--port", type=int, default=8765)
    port = a.parse_args().port
    threading.Thread(target=feed, daemon=True).start()
    print(f"live viewer on http://localhost:{port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
