"""Serve the local live map and follow the newest bot recording."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from urllib.error import HTTPError
from pathlib import Path
import re
import threading
import time
from urllib.request import Request, urlopen

TRAINING = "games-test.datsteam.dev"
FINAL = "games.datsteam.dev"
HOST = TRAINING
ROOT = Path(__file__).resolve().parent
LOCK = threading.Lock()
RECORDING = None
OFFSET = 0
FRAME = None
CELLS = {}
WALLS = set()
ROUND = None
LAST_POLL = 0
OBSERVER = None
ERROR = None


def collect(arena):
    global ROUND
    if ROUND != arena["roundId"]:
        ROUND = arena["roundId"]
        CELLS.clear()
        WALLS.clear()
    CELLS.update((tuple(p), arena["turnNo"]) for p in arena.get("cells", []))
    WALLS.update(map(tuple, arena.get("walls", [])))
    for mouse in arena.get("mice", []):
        CELLS[tuple(mouse["position"])] = arena["turnNo"]


def snapshot():
    global RECORDING, OFFSET, FRAME, LAST_POLL, OBSERVER, ERROR
    with LOCK:
        files = [p for p in (ROOT / "runs").glob("*.jsonl") if re.fullmatch(r"\d+\.jsonl", p.name)]
        recording = max(files, key=lambda p: p.stat().st_mtime, default=None)
        if recording:
            if recording != RECORDING:
                RECORDING, OFFSET, FRAME = recording, 0, None
            with recording.open("rb") as stream:
                stream.seek(OFFSET)
                for line in stream:
                    if not line.endswith(b"\n"):
                        break
                    OFFSET += len(line)
                    frame = json.loads(line)
                    if frame.get("server", TRAINING) != HOST:
                        continue
                    FRAME = frame
                    collect(FRAME["arena"])
        age = time.time() - recording.stat().st_mtime if recording and FRAME else None
        if age is not None and age < 6:
            return dict(frame=FRAME, cells=list(CELLS), walls=list(WALLS), source="bot", age=age)
        if time.monotonic() - LAST_POLL >= 2:
            LAST_POLL = time.monotonic()
            try:
                token = os.getenv("DATS_TOKEN") or (ROOT / ".env.dats-token").read_text().strip()
                req = Request(f"https://{HOST}/api/arena", headers={"X-Auth-Token": token})
                with urlopen(req, timeout=3) as response:
                    arena = json.load(response)
                collect(arena)
                OBSERVER = dict(arena=arena)
                ERROR = None
            except HTTPError as error:
                ERROR = f"HTTP {error.code}"
                if error.code == 400:
                    try:
                        if json.load(error).get("errCode") == 23:
                            ERROR = "waiting"
                    except (ValueError, AttributeError):
                        pass
            except (OSError, ValueError, KeyError) as error:
                ERROR = type(error).__name__
        return dict(frame=OBSERVER or FRAME, cells=list(CELLS), walls=list(WALLS),
                    source="observer" if OBSERVER else "recording", age=age, error=ERROR)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/":
            body = (ROOT / "live.html").read_bytes()
            content_type = "text/html; charset=utf-8"
        elif self.path == "/state":
            body = json.dumps(dict(snapshot(), final=HOST == FINAL), ensure_ascii=False).encode()
            content_type = "application/json; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Live map for DatsEscape")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--final", action="store_true")
    args = parser.parse_args()
    HOST = FINAL if args.final else TRAINING
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        print(f"http://127.0.0.1:{args.port}/", flush=True)
        server.serve_forever()
