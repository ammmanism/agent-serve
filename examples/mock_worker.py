"""Deterministic OpenAI-compatible mock inference worker (stdlib only).

Stand-in for a real engine (e.g. miniserve) in local demos and CI compose
smoke tests: no API keys, no model weights, identical responses for
identical requests shapes. Endpoints: ``GET /healthz``, ``GET /v1/models``,
``POST /v1/chat/completions``. Configure via ``WORKER_ID``/``MOCK_PORT``.
"""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

WORKER_ID = os.environ.get("WORKER_ID", "mock-worker-0")
PORT = int(os.environ.get("MOCK_PORT", "8000"))


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        del format, args

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/healthz":
            self._send_json({"status": "ok", "worker_id": WORKER_ID})
        elif self.path == "/v1/models":
            self._send_json(
                {
                    "object": "list",
                    "data": [{"id": "mock-llm", "object": "model", "owned_by": WORKER_ID}],
                }
            )
        else:
            self._send_json({"error": {"message": f"unknown path {self.path}"}}, status=404)

    def do_POST(self) -> None:
        if self.path != "/v1/chat/completions":
            self._send_json({"error": {"message": f"unknown path {self.path}"}}, status=404)
            return
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            request = json.loads(raw.decode() or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            request = {}
        messages = request.get("messages", []) if isinstance(request, dict) else []
        prompt_chars = sum(len(str(message.get("content", ""))) for message in messages)
        self._send_json(
            {
                "id": f"chatcmpl-{WORKER_ID}",
                "object": "chat.completion",
                "model": "mock-llm",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": f"mock response from {WORKER_ID}",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": max(1, prompt_chars // 4),
                    "completion_tokens": 8,
                    "total_tokens": max(1, prompt_chars // 4) + 8,
                },
            }
        )


def main() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", PORT), _Handler)
    print(f"mock_worker {WORKER_ID} listening on 0.0.0.0:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
