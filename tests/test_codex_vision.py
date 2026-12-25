import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from freefall.brain.codex_vision import CodexVision
from freefall.brain.codex_desktop import CodexDesktop


class CodexVisionTests(unittest.TestCase):
    def setUp(self):
        self.model = CodexVision()
        self.model.work = SimpleNamespace(name="isolated")
        self.body = {
            "session": "job",
            "frame": 1,
            "messages": [
                {"role": "system", "content": "look"},
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": "data:image/png;base64,YQ=="}},
                        {"type": "text", "text": "request"},
                    ],
                },
            ],
        }
        self.start = dict(thread={"id": "t"}, model=self.model.model, modelProvider="openai", reasoningEffort="low")

    def test_request_pins_model_with_no_environment_and_only_current_image(self):
        self.model._rpc = Mock(side_effect=[self.start, {"turn": {"id": "v"}}, {}])
        self.model.events.put(
            {"method": "item/completed", "params": {"threadId": "t", "item": {"type": "agentMessage", "text": "WAIT"}}}
        )
        self.model.events.put(
            {"method": "turn/completed", "params": {"threadId": "t", "turn": {"id": "v", "status": "completed"}}}
        )
        result = self.model.infer("chat/completions", self.body)
        self.assertEqual(result["id"], "v")
        self.assertEqual(result["choices"][0]["message"]["content"], "WAIT")
        start, turn, close = self.model._rpc.call_args_list
        self.assertFalse(start.args[1]["allowProviderModelFallback"])
        self.assertTrue(start.args[1]["ephemeral"])
        self.assertEqual(turn.args[1]["environments"], [])
        self.assertEqual(len(turn.args[1]["input"]), 2)
        self.assertEqual(close.args, ("thread/unsubscribe", {"threadId": "t"}))
        with self.assertRaises(RuntimeError):
            self.model.infer("chat/completions", self.body)

    def test_mismatch_stops_before_turn(self):
        self.model._rpc = Mock(return_value=dict(self.start, model="unrequested"))
        with self.assertRaises(RuntimeError):
            self.model.infer("chat/completions", self.body)
        self.assertEqual(self.model._rpc.call_count, 1)

    def test_block_external_images(self):
        self.body["messages"][1]["content"][0]["image_url"]["url"] = "https://example.com/untrusted"
        with self.assertRaises(ValueError):
            self.model.infer("chat/completions", self.body)

    def test_tool_call_or_model_reroute_is_rejected(self):
        self.model.deadline = time.monotonic() + 2
        for event in [
            {"method": "item/started", "params": {"item": {"type": "commandExecution"}}},
            {"method": "model/rerouted"},
            {"id": 8, "method": "approval"},
        ]:
            self.model.events.put(event)
            with self.assertRaises(RuntimeError):
                self.model._event()

    def test_cancellation_only_applies_to_matching_session_and_current_frame(self):
        self.model.last, self.model.session = 4, "job"
        self.assertFalse(self.model.invalidate("other", 4))
        self.assertFalse(self.model.invalidate("job", 3))
        self.assertTrue(self.model.invalidate("job", 4))
        with self.assertRaises(RuntimeError):
            self.model._event()

    def test_builtin_retry_waits_for_same_turn_without_sending_a_second_request(self):
        self.model.deadline = time.monotonic() + 2
        for retry in (True, False):
            self.model.events.put({"method": "error", "params": {"willRetry": retry}})
        self.assertEqual(self.model._event()["method"], "error")
        self.assertEqual(self.model.reconnects, 1)
        self.assertEqual(self.model.sequence, 0)
        with self.assertRaises(RuntimeError):
            self.model._event()

    def test_desktop_file_selection_exposes_only_supplied_text(self):
        _, parts = CodexDesktop._input([{"role": "user", "content": "visible choices"}])
        self.assertEqual(parts, [{"type": "text", "text": "visible choices"}])

    def test_desktop_rejects_uncertain_control_choice(self):
        data = dict(state="inspect", controls={"item": "read"}, source="documents")
        for symbol in ("AA", "A because", "Z"):
            with patch.object(CodexVision, "infer", return_value={"choices": [{"message": {"content": symbol}}]}):
                with self.assertRaises(RuntimeError):
                    CodexDesktop().infer("controls", data)

    def test_desktop_returns_the_selected_id(self):
        data = dict(state="inspect", controls={"item": "read"}, source="documents")
        with patch.object(CodexVision, "infer", return_value={"choices": [{"message": {"content": "A"}}]}):
            answer = CodexDesktop().infer("controls", data)
        self.assertEqual(answer["answers"]["control"]["choice"], "item")
