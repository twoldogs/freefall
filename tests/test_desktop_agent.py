import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import comtypes  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("install windows-uia") from None

    def test_search_terms_only_from_caller(self):
        from freefall.brain.desktop_agent import literals

        self.assertEqual(literals("查找“云图”并核对 XZ-79"), ["云图", "XZ-79"])
        self.assertEqual(literals("inspect new records"), [])

    def test_conditional_edit_requires_unique_search_and_exact_literal(self):
        from freefall.act.windows_uia import Control, EDIT
        from freefall.brain.desktop_agent import binding

        a = Control(EDIT, "Filter by name", (0, 0, 100, 20))
        b = Control(EDIT, "搜索客户", (1, 20, 120, 45))
        goal = 'Search for "Orion"'
        self.assertEqual(binding([a], goal, "Orion"), a)
        self.assertIsNone(binding([a, b], goal, "Orion"))
        self.assertIsNone(binding([a], goal, "not in task"))
        self.assertIsNone(binding([Control(EDIT, "Password", a.rect)], goal, "Orion"))

    def test_never_click_side_effects_or_type_into_a_non_search_field(self):
        from freefall.act.windows_uia import Control, ACTIONS, EDIT

        for name in ("删除", "关闭窗口", "保存搜索", "Download", "Send", "Create"):
            self.assertFalse(Control(ACTIONS[0], name, (1, 2, 3, 4)).allowed(name))
        self.assertFalse(Control(EDIT, "Note", (1, 2, 3, 4)).allowed("Note"))

    def test_grants_do_not_expose_paths_or_accept_unrequested_files(self):
        from freefall.act.windows_scope import Documents, Refused
        from freefall.brain.desktop_agent import DesktopAgent

        with tempfile.TemporaryDirectory() as td:
            a = Path(td) / "first.txt"
            b = Path(td) / "other.txt"
            exe = Path(td) / "other.exe"
            for item in [a, b, exe]:
                item.write_text("file", encoding="utf8")
            with self.assertRaises(Refused):
                Documents([exe])
            docs = Documents([a, b])
            agent = DesktopAgent(Mock(), "Read first.txt")
            with patch.object(agent, "choose", return_value="1"), patch.object(docs, "launch") as launch:
                with self.assertRaises(Refused):
                    agent.open_document(docs)
                launch.assert_not_called()
            b.write_text("different", encoding="utf8")
            with patch("freefall.act.windows_scope.require_unlocked"), self.assertRaises(Refused):
                docs.launch(b.name)

    def test_invalidated_model_result_does_not_dispatch(self):
        from freefall.act.windows_scope import Refused
        from freefall.brain.desktop_agent import DesktopAgent

        client = Mock()
        client.infer.return_value = {"frame": 8}
        agent = DesktopAgent(client, "observe")
        with self.assertRaises(Refused):
            agent.choose({"1": "Read"}, Mock(), Image.new("RGB", (32, 32)))
        client.invalidate.assert_called_once_with(agent.session, 1)

    def test_change_of_pixels_drops_answer(self):
        from freefall.brain.desktop_agent import answer_view

        agent = Mock()
        agent.history = []
        agent.log = {"answer": "old", "submitted_ms": 12}
        agent.read.return_value = "old"
        surface = Mock()
        surface.capture.return_value = Image.new("RGB", (24, 24), "blue")
        self.assertIsNone(answer_view(agent, surface, [(0, 0, 24, 24)], Image.new("RGB", (24, 24), "white")))
        self.assertNotIn("answer", agent.log)

    def test_only_one_fully_visible_panel_can_be_used(self):
        from types import SimpleNamespace
        from freefall.act.windows_uia import UIASurface

        surface = Mock()
        surface.current.return_value = (10, 20, 1010, 820)
        grid = surface.root.FindFirst.return_value
        grid.CurrentIsOffscreen = False
        expected = (10, 20, 980, 195)
        for panels in ([expected], [expected, (20, 240, 900, 310)]):
            surface.scan.return_value = ([], panels)
            grid.CurrentBoundingRectangle = SimpleNamespace(left=20, top=40, right=990, bottom=215)
            with patch("freefall.act.windows_uia.time") as clock:
                clock.monotonic.side_effect = [0, 0.01, 0.4, 0.42]
                result = UIASurface.wait_panel(surface)
            self.assertEqual(result, [expected] if len(panels) == 1 else [])

    def test_another_window_can_answer_without_clicking(self):
        from freefall.brain.desktop_agent import DesktopAgent, navigate

        client = Mock()
        client.infer.side_effect = [
            dict(frame=1, answers={"control": {"choice": "answer"}}, usage={}, id="a"),
            dict(frame=2, choices=[{"message": {"content": "Blue"}}], usage={}, id="b"),
        ]
        surface = Mock()
        surface.scan.return_value = ([], [])
        surface.capture.return_value = Image.new("RGB", (100, 80), "blue")
        result = navigate(DesktopAgent(client, "What color?"), surface)
        self.assertEqual(result["answer"], "Blue")
        surface.execute.assert_not_called()
