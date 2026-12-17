import json
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app import checks, claude, config, db, simulator

TODAY = date(2026, 12, 17)


@pytest.fixture(autouse=True)
def no_claude(monkeypatch):
    """Tests never call the real API, whatever credentials this machine has."""
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(claude, "is_connected", lambda: False)


@pytest.fixture
def store(tmp_path, monkeypatch):
    """The demo store on its first morning, before any check."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "inventory.db")
    db.create(lambda conn: simulator.open_store(conn, TODAY))
    checks.progress.__dict__.update(vars(checks.Progress()))
    return tmp_path


def query(sql, *args):
    with db.reading() as conn:
        return [dict(row) for row in conn.execute(sql, args)]


def change(sql, *args):
    with db.writing() as conn:
        conn.execute(sql, args)


class FakeClaude:
    """A stand-in for the Claude API that streams answers in the same format, so the real SDK code runs."""

    def __init__(self):
        self.requests = []
        self.answer = lambda products: {"decisions": [], "summary": ""}
        self.status = 200
        self.stop_reason = "end_turn"
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append({"path": self.path, "headers": dict(self.headers), "body": body})
                if fake.status != 200:
                    error = {"type": "error", "error": {"type": "api_error", "message": "stand-in error"}}
                    return self._send(fake.status, "application/json", json.dumps(error).encode())
                products = json.loads(body["messages"][0]["content"])["products"]
                events = fake._events(json.dumps(fake.answer(products)))
                stream = "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events)
                return self._send(200, "text/event-stream", stream.encode())

            def _send(self, status, kind, data):
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def _events(self, text):
        usage = {"input_tokens": 900, "output_tokens": 1}
        message = {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5", "content": []}
        yield {
            "type": "message_start",
            "message": message | {"stop_reason": None, "stop_sequence": None, "usage": usage},
        }
        thinking = {"type": "thinking", "thinking": "", "signature": ""}
        yield {"type": "content_block_start", "index": 0, "content_block": thinking}
        yield {"type": "content_block_stop", "index": 0}
        if self.stop_reason != "refusal":
            yield {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}}
            for i in range(0, len(text), 40):
                delta = {"type": "text_delta", "text": text[i : i + 40]}
                yield {"type": "content_block_delta", "index": 1, "delta": delta}
            yield {"type": "content_block_stop", "index": 1}
        delta = {"stop_reason": self.stop_reason, "stop_sequence": None}
        yield {"type": "message_delta", "delta": delta, "usage": {"output_tokens": 400}}
        yield {"type": "message_stop"}


@pytest.fixture
def fake_claude(monkeypatch):
    fake = FakeClaude()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", fake.url)
    monkeypatch.setattr(claude, "is_connected", lambda: True)
    yield fake
    fake.server.shutdown()
