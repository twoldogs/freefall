"""The actor's confidence and key delivery are not proof of success."""

import unittest
from freefall.brain.visual_review import review_loop


class ReviewTests(unittest.TestCase):
    def run_case(self, plans, reviews, budget=5):
        self.events = []
        self.inputs = []
        plans = iter(plans)
        reviews = iter(reviews)

        def plan(history):
            self.inputs.append(str(history))
            self.events.append("plan")
            return next(plans)

        def apply(cmd):
            self.events.append(cmd)
            return [[cmd, "blocked: focus" if cmd == "invalid" else "key"]]

        def inspect():
            self.events.append("inspect")
            return next(reviews)

        log = {}
        review_loop(log, plan, apply, inspect, budget=budget)
        return log

    def test_camera_reopens_after_fix_and_pass(self):
        log = self.run_case(["edit", "correct"], ["Wrong units visible\nFIX", "Correct units visible\nPASS"])
        self.assertEqual(self.events, ["plan", "edit", "inspect", "plan", "correct", "inspect"])
        self.assertIn("Wrong units visible", self.inputs[-1])
        self.assertEqual(log["outcome"], "done")
        self.assertEqual(log["actions"][0]["review"], "FIX")

    def test_premature_done_needs_a_fresh_view(self):
        log = self.run_case(["DONE", "edit", "STOP"], ["Visible old value\nFIX", "Still old\nMORE"])
        self.assertEqual(log["outcome"], "stop")
        self.assertEqual(self.events.count("inspect"), 2)

    def test_vetoed_action_and_unsubstantiated_pass_never_finish(self):
        log = self.run_case(["invalid", "edit"], ["Apparently changed\nPASS", "PASS"], budget=2)
        self.assertNotEqual(log["outcome"], "done")
        self.assertIn("blocked: focus", self.inputs[-1])

    def test_unchanged_action_rejected_after_repeat(self):
        log = self.run_case(["bad"] * 4, ["Same screen\nFIX"] * 4, budget=4)
        self.assertEqual(log["outcome"], "cycle")
        self.assertLess(self.events.count("bad"), 4)

    def test_cannot_talk_a_failed_edit_into_passing(self):
        log = self.run_case(["edit", "DONE", "WAIT", "DONE"], ["Wrong unit\nFIX"] + ["Looks good\nPASS"] * 3, budget=4)
        self.assertNotEqual(log["outcome"], "done")

    def test_navigation_progress_is_not_a_cycle(self):
        log = {}
        frames = iter(["view-a", "view-b", "view-c"])
        reviews = iter(["Not there yet\nFIX"] * 2 + ["Correct selection\nPASS"])
        review_loop(
            log,
            lambda history: "down",
            lambda cmd: [[cmd, "key"]],
            lambda: next(reviews),
            screen_id=lambda: next(frames),
        )
        self.assertEqual(log["outcome"], "done")
        self.assertEqual(len(log["actions"]), 3)
