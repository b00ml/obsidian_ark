"""Test fixtures for ark-agent tests."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class FakeModel:
    """OpenAI-compatible fake model endpoint for testing."""

    def __init__(self):
        self.requests = []
        self.content = "fake response"
        self.status = 200
        self.hang = False
        self.tokens = 100
        self.release = threading.Event()
        self.script = []
        self._script_index = 0

        model = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                if self.path == "/v1/chat/completions":
                    content_length = int(self.headers["Content-Length"])
                    body = json.loads(self.rfile.read(content_length).decode())
                    model.requests.append(body)

                    if model.hang:
                        model.release.wait()

                    if model.status != 200:
                        if body.get("stream"):
                            self.send_response(200)
                            self.send_header("Content-Type", "text/event-stream")
                            self.end_headers()
                            error_chunk = {
                                "error": {
                                    "message": f"HTTP {model.status}",
                                    "type": "server_error",
                                    "code": model.status,
                                }
                            }
                            self.wfile.write(f"data: {json.dumps(error_chunk)}\n\n".encode())
                            self.wfile.write(b"data: [DONE]\n\n")
                        else:
                            self.send_response(model.status)
                            self.send_header("Content-Type", "application/json")
                            self.end_headers()
                            error = {
                                "error": {
                                    "message": f"HTTP {model.status}",
                                    "type": "server_error",
                                    "code": model.status,
                                }
                            }
                            self.wfile.write(json.dumps(error).encode())
                        return

                    # Get response from script or fallback to content
                    if model.script and model._script_index < len(model.script):
                        response = model.script[model._script_index]
                        model._script_index += 1
                    else:
                        response = {"content": model.content}

                    if body.get("stream"):
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.end_headers()

                        chunk_id = "chatcmpl-fake"
                        model_name = body.get("model", "fake")

                        # First chunk with tool_calls if present
                        if "tool_calls" in response:
                            chunk = {
                                "id": chunk_id,
                                "object": "chat.completion.chunk",
                                "created": 0,
                                "model": model_name,
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {
                                            "role": "assistant",
                                            "tool_calls": response["tool_calls"],
                                        },
                                        "finish_reason": None,
                                    }
                                ],
                            }
                            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())

                        # Stream content word by word if present
                        if "content" in response:
                            words = response["content"].split()
                            for i, word in enumerate(words):
                                chunk = {
                                    "id": chunk_id,
                                    "object": "chat.completion.chunk",
                                    "created": 0,
                                    "model": model_name,
                                    "choices": [
                                        {
                                            "index": 0,
                                            "delta": {"content": word + (" " if i < len(words) - 1 else "")},
                                            "finish_reason": None,
                                        }
                                    ],
                                }
                                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())

                        # Final chunk
                        chunk = {
                            "id": chunk_id,
                            "object": "chat.completion.chunk",
                            "created": 0,
                            "model": model_name,
                            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                        }
                        # Include usage if provided in response
                        if "usage" in response:
                            chunk["usage"] = response["usage"]
                        self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                        self.wfile.write(b"data: [DONE]\n\n")
                    else:
                        # Non-streaming response
                        message = {"role": "assistant"}
                        if "content" in response:
                            message["content"] = response["content"]
                        if "tool_calls" in response:
                            message["tool_calls"] = response["tool_calls"]

                        payload = {
                            "id": "chatcmpl-fake",
                            "object": "chat.completion",
                            "created": 0,
                            "model": body.get("model", "fake"),
                            "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
                            "usage": {
                                "prompt_tokens": model.tokens // 2,
                                "completion_tokens": model.tokens - model.tokens // 2,
                                "total_tokens": model.tokens,
                            },
                        }
                        data = json.dumps(payload).encode()
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.api_base = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def reply_with(self, candidates: list[dict]) -> None:
        self.content = json.dumps(candidates, ensure_ascii=False)

    def close(self) -> None:
        self.release.set()
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def fake_model():
    """Fake OpenAI-compatible model endpoint for testing."""
    model = FakeModel()
    yield model
    model.close()
