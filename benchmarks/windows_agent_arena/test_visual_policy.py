"""Adapter tests on a fake editor. No UI access, fixtures or scoring data."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import visual_policy as policy


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.state = dict(owned=True, quick=False, search=False, file="file:///scratch.json")
        self.keys = []
        self.page = Mock()

    def apply(self, plan):
        def send(p, folder, action):
            self.keys.append(action)
            return "typed" if isinstance(action, dict) else "key"

        with (
            patch.object(policy.w, "focus_ok", return_value=self.state),
            patch.object(policy.w, "dispatch", side_effect=send),
        ):
            return policy.dispatch_plan(self.page, Path("."), plan, lambda: None)

    def test_clear_generated_suffix_only_when_replacing_document(self):
        self.apply('WRITE {"name":"Cedar"}')
        self.assertEqual(self.keys, ["Control+a", {"type": '{"name":"Cedar"}'}, "Control+Shift+End", "Delete"])
        self.keys.clear()
        self.state.update(search=True)
        self.apply("FIELD Cedar")
        self.assertEqual(self.keys, ["Control+a", {"type": "Cedar"}])

    def test_invalid_json_and_unowned_files_refused_before_selection(self):
        self.assertTrue(self.apply('WRITE {"name": }')[0][1].startswith("blocked"))
        self.state.update(owned=False)
        self.assertTrue(self.apply("WRITE {}")[0][1].startswith("blocked"))
        self.assertEqual(self.keys, [])

    def test_stop_after_first_mutation_or_focus_change(self):
        self.apply("KEY ArrowDown\nKEY Enter\nKEY Delete")
        self.assertEqual(self.keys, ["ArrowDown", "Enter"])

    def test_consecutive_field_edits_require_explicit_intent(self):
        history = [{"plan": "FIELD alpha", "keys": [[{"type": "alpha"}, "typed"]]}]
        guard = policy.field_guard
        self.assertTrue(guard("FIELD beta", history))
        self.assertFalse(guard("REVISE beta", history))
        history.append({"plan": "KEY Tab", "keys": [["Tab", "key"]]})
        self.assertFalse(guard("FIELD beta", history))

    def test_command_name_must_match_selection_before_enter(self):
        self.state.update(quick=True, selected="Unrelated")
        self.assertTrue(self.apply("OPEN " + policy.OPEN[0])[-1][1].startswith("blocked"))
        self.assertNotIn("Enter", self.keys)

    def test_reviews_see_no_guesses_history_or_plans(self):
        agent = Mock()
        agent._ask.return_value = "On screen\nMORE"
        agent.log = {"steps": [{}]}
        with patch.object(policy.w, "encode", return_value="data:image/png;base64,..."):
            policy.query(agent, lambda: None, None, policy.REVIEW, "Sample goal")
        messages = agent._ask.call_args.args[0]["messages"]
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        self.assertEqual(messages[-1]["content"][-1]["text"], "Sample goal")
        self.assertEqual(agent.log["steps"][-1]["role"], "review")

    def test_selection_and_unsaved_edits_are_not_proof(self):
        reply = "Looks correct\nNEXT NONE\nPASS"
        for plan in ("KEY Control+a", "KEY Shift+ArrowUp\nKEY Shift+ArrowUp"):
            self.assertTrue(policy.check_review(reply, plan, False).endswith("\nMORE"))
        self.assertTrue(policy.check_review(reply, "DONE", True).endswith("\nMORE"))
        self.assertEqual(policy.check_review(reply, "KEY Control+s", False), reply)

    def test_field_veto_is_enforced_even_after_block_or_wait(self):
        history = [{"plan": "FIELD amber", "keys": [[{"type": "amber"}, "typed"]]}, {"plan": "WAIT", "keys": []}]
        attempt = policy.dispatch_plan(self.page, Path("."), "FIELD mint", lambda: None, history)
        self.assertEqual(attempt, [["FIELD mint", policy.FIELD_REFUSAL]])
        self.assertTrue(policy.field_guard("FIELD mint", history + [dict(plan="FIELD mint", keys=attempt)]))


if __name__ == "__main__":
    unittest.main()
