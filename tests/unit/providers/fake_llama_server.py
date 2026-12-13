"""A stand-in for llama-server: the few endpoints the launcher and adapter use, on a UNIX socket.

It takes the real server's flags, records what it was started with in ``seen.json`` and
reads how to behave from ``settings.json``, both beside it.
"""

import argparse
import json
import os
import socketserver
import sys
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
parser = argparse.ArgumentParser()
for flag in ("--model", "--host", "--alias", "--n-gpu-layers", "--fit"):
    parser.add_argument(flag)
for flag in ("--ctx-size", "--parallel"):
    parser.add_argument(flag, type=int)
for flag in ("--offline", "--no-webui", "--no-slots"):
    parser.add_argument(flag, action="store_true")
args = parser.parse_args()
settings = json.loads((HERE / "settings.json").read_text())
(HERE / "seen.json").write_text(json.dumps({"argv": sys.argv[1:], "env": sorted(os.environ)}))

if settings.get("mode") == "exit":
    sys.exit(3)
if settings.get("mode") == "hang":
    while True:
        time.sleep(1)


def count(text: str) -> int:
    return len(text) // 4 + 1


class Handler(BaseHTTPRequestHandler):
    health_polls = 0

    def log_message(self, format: str, *values: Any) -> None:
        pass

    def send(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def reply(self, data: Any, status: int = 200) -> None:
        self.send(status, json.dumps(data).encode())

    def do_GET(self) -> None:
        if self.path == "/health":
            Handler.health_polls += 1
            if Handler.health_polls <= settings.get("loading_polls", 0):
                return self.reply({"error": "Loading model"}, 503)
            return self.reply({"status": "ok"})
        if self.path == "/props":
            return self.reply(
                {
                    "build_info": settings["build_info"],
                    "chat_template": settings["chat_template"],
                    "model_path": args.model,
                    "model_alias": args.alias,
                    "total_slots": args.parallel,
                    "default_generation_settings": {"n_ctx": args.ctx_size},
                }
            )
        return self.reply({}, 404)

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/apply-template":
            return self.reply({"prompt": "".join(m["content"] for m in body["messages"])})
        if self.path == "/tokenize":
            return self.reply({"tokens": list(range(count(body["content"])))})
        if self.path == "/v1/chat/completions":
            if settings.get("mode") == "huge":
                return self.send(200, b" " * (5 << 20))
            text = settings["reply"]
            prompt = "".join(m["content"] for m in body["messages"])
            return self.reply(
                {
                    "id": "chatcmpl-fake",
                    "model": args.alias,
                    "choices": [
                        {"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}
                    ],
                    "usage": {"prompt_tokens": count(prompt), "completion_tokens": count(text)},
                }
            )
        return self.reply({}, 404)


with socketserver.UnixStreamServer(args.host, Handler) as server:
    server.serve_forever()
