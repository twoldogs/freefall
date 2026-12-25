"""No network, tests for one-frame vLLM control decisions."""

import asyncio
import concurrent.futures
import json
import threading
import unittest

import httpx
from freefall.brain.vllm_controls import VllmControls, StaleFrame, control_payload


def selection(frame=1, session="test"):
    return dict(
        session=session,
        frame=frame,
        state="choose",
        images=["data:image/png;base64,AA=="],
        controls={"a": "left", "b": "right"},
    )


class Decisions(unittest.TestCase):
    def setUp(self):
        self.started = threading.Event()
        self.closed = threading.Event()
        self.streams = []
        self.response = "A"
        self.broken = False
        self.tokens = 1

        async def model(req):
            if req.method == "GET":
                return httpx.Response(200, json={"data": [{"id": "local"}]})
            body = json.loads(req.content)
            self.streams.append(body)
            if body.get("max_tokens") == 99:
                self.started.set()
                try:
                    await asyncio.sleep(60)
                finally:
                    self.closed.set()
            return httpx.Response(
                200,
                text="data: "
                + json.dumps(
                    {
                        "choices": [{"delta": {"content": self.response}, "finish_reason": "stop"}],
                        "usage": {"completion_tokens": self.tokens},
                    }
                )
                + "\n\n"
                + ("" if self.broken else "data: [DONE]\n\n"),
            )

        self.api = self.enterContext(VllmControls("http://model/v1", "local", transport=httpx.MockTransport(model)))

    def test_validate(self):
        for controls in ({}, {"WAIT": "x"}, {"NONE": "x"}, {"a": ""}, {str(n): "x" for n in range(25)}):
            with self.assertRaises(ValueError):
                control_payload(dict(selection(), controls=controls))
        data, names = control_payload(dict(selection(), controls={str(n): "x" for n in range(24)}))
        self.assertEqual(data["max_tokens"], 1)
        self.assertEqual(names["Z"], "NONE")

    def test_same_frame_read_allowed_once(self):
        self.assertEqual(self.api.infer("controls", selection())["answers"]["control"]["choice"], "a")
        with self.assertRaises(StaleFrame):
            self.api.infer("controls", selection())
        self.api.infer("chat/completions", dict(session="test", frame=1, messages=[], max_tokens=10))
        with self.assertRaises(StaleFrame):
            self.api.infer("controls", selection())
        self.assertEqual(len(self.streams), 2)
        self.assertFalse(any(k in self.streams[0] for k in ("session", "frame", "controls")))
        self.assertTrue(self.streams[0]["stream"])
        self.assertEqual(self.streams[0]["structured_outputs"], {"regex": "[ABCD]"})

    def test_cancel_before_submission_and_isolation(self):
        self.assertTrue(self.api.invalidate("test", 2))
        self.assertFalse(self.api.invalidate("test", 1))
        with self.assertRaises(StaleFrame):
            self.api.infer("controls", selection(2))
        with self.assertRaises(ValueError):
            self.api.invalidate("unrelated", 400)
        self.assertEqual(self.api.infer("controls", selection(3))["frame"], 3)

    def test_interrupt_before_headers(self):
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            job = pool.submit(
                self.api.infer, "chat/completions", dict(session="test", frame=1, messages=[], max_tokens=99)
            )
            self.assertTrue(self.started.wait(2))
            self.api.infer("controls", selection(2))
            with self.assertRaises(StaleFrame):
                job.result(2)
            self.assertTrue(self.closed.wait(2))

    def test_unsafe_replies(self):
        self.response = "Z"
        with self.assertRaises(RuntimeError):
            self.api.infer("controls", selection())
        self.response, self.tokens = "A", 2
        with self.assertRaises(RuntimeError):
            self.api.infer("controls", selection(2))
        self.tokens, self.broken = 1, True
        with self.assertRaises(RuntimeError):
            self.api.infer("controls", selection(3))


if __name__ == "__main__":
    unittest.main()
