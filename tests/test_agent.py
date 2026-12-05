"""通过真实 Harness 运行时和本地 Chat Completions 模拟网关验证工具回合。"""

import json
import os
import tempfile
import threading
import unittest
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from agent.api import app


class ModelGateway(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = [
            m for m in body["messages"] if "<system-reminder>" not in str(m["content"])
        ]
        last = messages[-1]
        tools = {entry["function"]["name"] for entry in body["tools"]}
        if (
            self.path != "/v1/chat/completions"
            or body["model"] != "fixture-agent"
            or self.headers["Authorization"] != "Bearer fixture-key"
            or not body["stream"]
            or tools != {"mcp__general__calculate", "mcp__general__current_time"}
        ):
            self.send_error(400, "Incorrect gateway request")
            return
        if last["role"] == "tool":
            text = (
                "391"
                if "391" in str(last["content"]) and last["tool_call_id"] == "call_demo"
                else "bad tool result"
            )
        elif "故障" in str(last["content"]):
            self.send_error(401)
            return
        elif "计算" in str(last["content"]):
            function = {
                "name": "mcp__general__calculate",
                "arguments": json.dumps(
                    {"operation": "multiply", "left": "17", "right": "23"}
                ),
            }
            self.stream(
                {
                    "tool_calls": [
                        {
                            "id": "call_demo",
                            "index": 0,
                            "type": "function",
                            "function": function,
                        }
                    ]
                },
                "tool_calls",
            )
            return
        else:
            text = (
                "历史中有 391"
                if any(
                    m["role"] == "assistant" and m["content"] == "391" for m in messages
                )
                else "独立会话"
            )
        self.stream({"content": text}, "stop")

    def stream(self, delta, reason):
        frames = []
        for change, finish in [({"role": "assistant", **delta}, None), ({}, reason)]:
            chunk = {
                "id": "chatcmpl-test",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "fixture-agent",
                "choices": [{"index": 0, "delta": change, "finish_reason": finish}],
            }
            frames.append("data: " + json.dumps(chunk))
        payload = ("\n\n".join([*frames, "data: [DONE]", ""]) + "\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class AgentIntegrationTest(unittest.TestCase):
    def test_gateway_tools_and_restoration(self):
        with ExitStack() as stack:
            gateway = ThreadingHTTPServer(("127.0.0.1", 0), ModelGateway)
            stack.callback(gateway.server_close)
            threading.Thread(target=gateway.serve_forever, daemon=True).start()
            stack.callback(gateway.shutdown)
            stack.enter_context(
                patch.dict(
                    os.environ,
                    {
                        "MODEL_BASE_URL": f"http://127.0.0.1:{gateway.server_port}/v1",
                        "MODEL_API_KEY": "fixture-key",
                        "MODEL_NAME": "fixture-agent",
                        "AGENT_API_TOKEN": "fixture-access-token",
                        "AGENT_DATA_DIR": stack.enter_context(
                            tempfile.TemporaryDirectory()
                        ),
                        "NO_PROXY": "127.0.0.1,localhost",
                        "no_proxy": "127.0.0.1,localhost",
                    },
                )
            )
            headers = {"Authorization": "Bearer fixture-access-token"}
            with TestClient(app) as client:
                self.assertEqual(client.get("/health").status_code, 200)
                self.assertEqual(
                    client.post("/v1/chat", json={"message": "hi"}).status_code, 401
                )
                first = client.post(
                    "/v1/chat", json={"message": "计算 17 乘以 23"}, headers=headers
                )
                self.assertEqual(first.status_code, 200, first.text)
                self.assertEqual(first.json()["reply"], "391")
                session_id = first.json()["session_id"]
            with TestClient(app) as client:
                follow = client.post(
                    "/v1/chat",
                    json={"message": "刚才的结果？", "session_id": session_id},
                    headers=headers,
                )
                self.assertEqual(follow.json()["reply"], "历史中有 391")
                separate = client.post(
                    "/v1/chat", json={"message": "刚才的结果？"}, headers=headers
                )
                self.assertEqual(separate.json()["reply"], "独立会话")
                missing = client.post(
                    "/v1/chat",
                    json={"message": "hi", "session_id": str(uuid4())},
                    headers=headers,
                )
                self.assertEqual(missing.status_code, 404)
                failed = client.post(
                    "/v1/chat", json={"message": "模拟故障"}, headers=headers
                )
                self.assertEqual(failed.status_code, 502)
