"""Loopback-only, in-memory chat transport. No file browser or command API."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import sqlite3
import threading
import time
import webbrowser

import answers
import localmodel
from safety import InputError, OperationError, read_registry, state_path

WEB = Path(__file__).resolve().parent / "web"
ASSETS = {"/": ("index.html", "text/html"), "/chat.css": ("chat.css", "text/css"),
          "/chat.js": ("chat.js", "text/javascript")}
MAX_REQUEST = 32768


def validate(data, repos):
    if not isinstance(data, dict):
        raise InputError("Invalid request")
    question, repo = data.get("question"), data.get("repo")
    history, style = data.get("history", []), data.get("style", "auto")
    quality = data.get("quality", "detailed")
    diagrams = data.get("diagrams", "auto")
    if diagrams not in ("auto", "off", "on"):
        raise InputError("Invalid diagram preference")
    if quality not in ("detailed", "quick"):
        raise InputError("Invalid answer quality")
    if not isinstance(question, str) or not question.strip() or len(question.encode()) > 1600:
        raise InputError("Use a question between 1 and 1600 UTF-8 bytes")
    if repo is not None and (not isinstance(repo, str) or repo not in repos):
        raise InputError("Unknown repository")
    if not isinstance(style, str) or style not in answers.STYLES:
        raise InputError("Invalid explanation style")
    if not isinstance(history, list) or len(history) > 3:
        raise InputError("Invalid history")
    for turn in history:
        if not isinstance(turn, dict) or any(not isinstance(turn.get(k), str)
                                            for k in ("question", "summary")):
            raise InputError("Invalid prior turn")
    return {"question": question.strip(), "repo": repo, "style": style, "history": history,
            "quality": quality, "diagrams": diagrams}


class LocalChat(ThreadingHTTPServer):
    def __init__(self, state, repos, lexical, port, query):
        if port and not 1024 <= port <= 65535:
            raise InputError("Choose a port between 1024 and 65535")
        self.state, self.repos, self.lexical = state, repos, lexical
        self.model = None if lexical else localmodel.select_chat()
        self.query = query
        self.token = secrets.token_urlsafe(32)
        self.gate = threading.Lock()
        super().__init__(("127.0.0.1", port), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = "http://" + self.host

    def handle_error(self, request, client_address):
        # Avoid dumping private request data or socket tracebacks to the terminal.
        pass


class Handler(BaseHTTPRequestHandler):
    timeout = 15
    streaming = False

    def log_message(self, *args):
        pass

    def event(self, payload):
        with self.write_lock:
            self.wfile.write(json.dumps(payload).encode() + b"\n")
            self.wfile.flush()

    def heartbeat(self):
        start = time.monotonic()
        while not self.finished.wait(4):
            try:
                self.event({"elapsed": round(time.monotonic() - start)})
            except OSError:
                return

    def preview(self, data):
        if self.streaming:
            return self.event({"partial": data})
        # HTTP/1.0 closes the connection to delimit the newline-separated objects.
        self.respond(200, None, "application/x-ndjson")
        self.write_lock = threading.Lock()
        self.finished = threading.Event()
        self.streaming = True
        self.event({"preview": data})
        threading.Thread(target=self.heartbeat, daemon=True).start()

    def respond(self, status, data, mime="application/json"):
        if self.streaming:
            return self.event(data)
        if isinstance(data, dict):
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        if data is not None:
            self.send_header("Content-Length", str(len(data)))
        else:
            self.close_connection = True
            self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; "
                         "style-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
                         "base-uri 'none'; form-action 'none'")
        self.end_headers()
        if data is not None:
            self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host or self.path not in ASSETS:
            return self.respond(404, {})
        name, mime = ASSETS[self.path]
        self.respond(200, (WEB / name).read_bytes(), mime)

    def do_POST(self):
        s = self.server
        if (self.headers.get("Host") != s.host or self.headers.get("Origin") != s.origin
                or not secrets.compare_digest(self.headers.get("X-RepoMind", "").encode(), s.token.encode())):
            return self.respond(403, {"error": "Open the private URL from the RepoMind terminal."})
        if self.path not in ("/session", "/ask"):
            return self.respond(404, {})
        if self.headers.get_content_type() != "application/json" or "Transfer-Encoding" in self.headers:
            return self.respond(400, {"error": "Expected a JSON request"})
        try:
            size = int(self.headers.get("Content-Length", "-1"))
            if not 0 < size <= MAX_REQUEST:
                raise InputError("Invalid request size")
            data = json.loads(self.rfile.read(size).decode())
            if state_path() != s.state or read_registry(s.state) != s.repos:
                raise InputError("Registry changed. Sync and restart chat.")
            if self.path == "/session":
                return self.respond(200, {"repos": sorted(s.repos), "lexical": s.lexical, "model": s.model,
                                          "requested": None if s.lexical else localmodel.chat_model()})
            request = validate(data, s.repos)
            request["model"] = s.model
            if not s.gate.acquire(blocking=False):
                return self.respond(409, {"error": "A local request is still running. Try again shortly."})
            try:
                if self.headers.get("Accept") == "application/x-ndjson" and not s.lexical:
                    result = s.query(s.state, s.repos, s.lexical, request, preview=self.preview)
                else:
                    result = s.query(s.state, s.repos, s.lexical, request)
            finally:
                if self.streaming:
                    self.finished.set()
                s.gate.release()
        except (InputError, OperationError) as exc:
            return self.respond(400, {"error": str(exc)})
        except (ValueError, RecursionError):
            return self.respond(400, {"error": "Invalid request or index data"})
        except (OSError, sqlite3.Error):
            return self.respond(500, {"error": "Check state permissions and run verify and sync."})
        if self.streaming:
            return self.event({"answer": {k: v for k, v in result.items() if k not in ("hits", "diagram")}})
        self.respond(200, result)


def serve(state, repos, lexical, port, launch, query):
    with LocalChat(state, repos, lexical, port, query) as server:
        if not lexical:
            if server.model != localmodel.chat_model():
                print(f"{localmodel.chat_model()} is unavailable locally. Using {server.model} for chat.")
            else:
                print("Local chat model", server.model)
        url = f"{server.origin}/#{server.token}"
        print("Private RepoMind URL (keep this link local)", url, flush=True)
        print("Press Ctrl+C to stop chat. Conversations live only in the open tab.", flush=True)
        if launch:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("Chat stopped.")
