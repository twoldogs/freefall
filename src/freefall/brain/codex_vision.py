"""Opt-in visual model transport using a local signed-in Codex app-server.

Each call uses an empty, ephemeral context. Only the given PNG, visual policy and
user text go into the turn. No CLI tools are needed to drive the application.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import tomllib


class CodexVision:
    def __init__(self, model="gpt-6.1-terra", effort="low", timeout=45, executable=None):
        self.model, self.effort, self.timeout = model, effort, timeout
        self.executable = executable or os.getenv("CODEX_APP_RUNTIME_CLI_PATH") or shutil.which("codex")
        self.process = None
        self.events = queue.Queue()
        self.sequence = 0
        self.cancel = threading.Event()
        self.session = None
        self.last = 0
        self.records = []
        self.reconnects = 0

    def __enter__(self):
        if not self.executable:
            raise RuntimeError("Codex CLI unavailable")
        cfg = Path(os.getenv("CODEX_HOME", Path.home() / ".codex")) / "config.toml"
        settings = tomllib.loads(cfg.read_text(encoding="utf8")) if cfg.exists() else {}
        args = [
            self.executable,
            "app-server",
            "--stdio",
            "-c",
            "features.apps=false",
            "-c",
            "features.multi_agent=false",
            "-c",
            'web_search="disabled"',
        ]
        for name in settings.get("mcp_servers", {}):
            if not re.fullmatch("[a-zA-Z0-9_-]+", name):
                raise RuntimeError("Cannot isolate configured MCP server")
            args.extend(["-c", f"mcp_servers.{name}.enabled=false"])
        self.work = tempfile.TemporaryDirectory(prefix="freefall-vision-")
        try:
            self.process = subprocess.Popen(
                args,
                cwd=self.work.name,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.reader = threading.Thread(target=self._read, daemon=True)
            self.reader.start()
            self.deadline = time.monotonic() + 25
            self._rpc(
                "initialize",
                {
                    "clientInfo": {"name": "freefall_visual", "version": "1.0"},
                    "capabilities": {"experimentalApi": True},
                },
            )
            self._write({"method": "initialized", "params": {}})
            return self
        except BaseException:
            self.close()
            raise

    def _read(self):
        try:
            for line in self.process.stdout:
                self.events.put(json.loads(line))
        finally:
            self.events.put(None)

    def _write(self, data):
        self.process.stdin.write((json.dumps(data, ensure_ascii=False) + "\n").encode("utf8"))
        self.process.stdin.flush()

    def _event(self):
        while True:
            if self.cancel.is_set():
                raise RuntimeError("visual request invalidated")
            if time.monotonic() >= self.deadline:
                raise TimeoutError("Codex visual deadline")
            try:
                msg = self.events.get(timeout=0.08)
                break
            except queue.Empty:
                pass
        if msg is None:
            raise RuntimeError("Codex CLI ended")
        method = msg.get("method")
        if method and "id" in msg:
            raise RuntimeError("Unexpected tool or permission request: " + method)
        if method == "error" and msg.get("params", {}).get("willRetry") is True:
            # The same pending turn is reconnecting. Never resend a UI action.
            self.reconnects += 1
            return msg
        if method in {"error", "model/rerouted", "model/changed"}:
            raise RuntimeError("Codex visual request failed: " + str(msg.get("params"))[:320])
        if method in {"item/started", "item/completed"}:
            item = msg["params"]["item"]
            if item["type"] not in {"userMessage", "agentMessage", "reasoning"}:
                raise RuntimeError("Unexpected tool or context item: " + item["type"])
        return msg

    def _rpc(self, method, params):
        self.sequence += 1
        self._write({"method": method, "params": params, "id": self.sequence})
        while True:
            event = self._event()
            if event.get("id") == self.sequence:
                if "error" in event:
                    raise RuntimeError(str(event["error"])[:350])
                return event["result"]

    @staticmethod
    def _input(messages):
        system, user = messages
        if (system["role"], user["role"]) != ("system", "user"):
            raise ValueError("expected visual policy and user request")
        image, text = user["content"]
        url = image["image_url"]["url"]
        if not url.startswith("data:image/png;base64,") or text["type"] != "text":
            raise ValueError("only an inline PNG and text are supported")
        return system["content"], [dict(type="image", url=url), dict(type="text", text=text["text"])]

    def infer(self, path, body):
        if path != "chat/completions":
            raise ValueError("visual transport only")
        if self.cancel.is_set() or self.session not in (None, body["session"]) or body["frame"] <= self.last:
            raise RuntimeError("invalid or stale visual frame")
        self.session, self.last = body["session"], body["frame"]
        instruction, parts = self._input(body["messages"])
        begin = time.monotonic()
        initial_reconnects = self.reconnects
        self.deadline = begin + self.timeout
        response = self._rpc(
            "thread/start",
            {
                "model": self.model,
                "allowProviderModelFallback": False,
                "config": {"model_reasoning_effort": self.effort},
                "cwd": self.work.name,
                "ephemeral": True,
                "environments": [],
                "dynamicTools": [],
                "approvalPolicy": "never",
                "useSearchMcp": False,
                "developerInstructions": "",
                "baseInstructions": "Only produce the exact requested plain text protocol. No tools, files or markdown fences.\n"
                + instruction,
            },
        )
        if (response["model"], response["reasoningEffort"]) != (self.model, self.effort):
            raise RuntimeError("Unexpected model or reasoning level")
        thread = response["thread"]["id"]
        turn = self._rpc(
            "turn/start", dict(threadId=thread, model=self.model, effort=self.effort, environments=[], input=parts)
        )["turn"]["id"]
        usage, answer = {}, None
        while True:
            event = self._event()
            params = event.get("params", {})
            if params.get("threadId") != thread:
                continue
            method = event.get("method")
            if method == "thread/tokenUsage/updated":
                usage = params.get("tokenUsage", {}).get("last", {})
            if method == "item/completed" and params["item"]["type"] == "agentMessage":
                answer = params["item"]["text"].strip()
            if method == "turn/completed":
                result = params["turn"]
                if result["id"] != turn or result["status"] != "completed" or not answer:
                    raise RuntimeError("Incomplete Codex response: " + str(result.get("error"))[:180])
                break
        self._rpc("thread/unsubscribe", {"threadId": thread})
        if self.cancel.is_set():
            raise RuntimeError("Stale Codex answer")
        self.records.append(
            dict(
                frame=self.last,
                model=response["model"],
                provider=response["modelProvider"],
                effort=self.effort,
                request=turn,
                reconnects=self.reconnects - initial_reconnects,
                ms=round((time.monotonic() - begin) * 1000),
            )
        )
        return dict(frame=self.last, id=turn, usage=usage, choices=[{"message": {"content": answer}}])

    def invalidate(self, session, through):
        if session != self.session or through < self.last:
            return False
        self.cancel.set()
        return True

    def close(self):
        self.cancel.set()
        if self.process is not None:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                self.process.wait(timeout=4)
            self.reader.join(timeout=1)
            self.process.stdout.close()
        self.work.cleanup()

    def __exit__(self, *exc):
        self.close()
