import json
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app import agent, checks, config, db, simulator

TODAY = date(2026, 12, 17)


@pytest.fixture(autouse=True)
def no_real_ai(monkeypatch):
    """Tests never call a real AI service, whatever keys this machine has."""
    monkeypatch.setattr(config, "AGENT_API_KEY", "")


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


class FakeModel:
    """A stand-in for the AI service. It speaks the same format over HTTP, so the real client code runs.

    `plan(messages)` plays the model: it returns text, or a list of (tool, arguments) to use next.
    """

    def __init__(self):
        self.requests = []
        self.plan = lambda messages: "Nothing to add."
        self.broken = {}  # {model: (status, body)}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append(body)
                if body["model"] in fake.broken:
                    return self._send(*fake.broken[body["model"]])
                move = fake.plan(body["messages"])
                message = {"role": "assistant", "content": move if isinstance(move, str) else None}
                if not isinstance(move, str):
                    message["tool_calls"] = [
                        {
                            "id": f"call_{len(fake.requests)}_{i}",
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": args if isinstance(args, str) else json.dumps(args),
                            },
                            "extra_content": {"google": {"thought_signature": f"signed by {body['model']}"}},
                        }
                        for i, (name, args) in enumerate(move)
                    ]
                choice = {"index": 0, "message": message, "finish_reason": "stop"}
                reply = {
                    "id": "1",
                    "object": "chat.completion",
                    "created": 0,
                    "model": body["model"],
                    "choices": [choice],
                }
                return self._send(200, reply)

            def _send(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def model(monkeypatch):
    fake = FakeModel()
    monkeypatch.setattr(config, "AGENT_API_KEY", "test-key")
    monkeypatch.setattr(config, "AGENT_BASE_URL", f"http://127.0.0.1:{fake.server.server_port}/")
    monkeypatch.setattr(config, "AGENT_MODELS", ["best", "backup"])
    monkeypatch.setattr(agent.time, "sleep", lambda seconds: None)
    agent._rests_until.clear()
    yield fake
    fake.server.shutdown()
