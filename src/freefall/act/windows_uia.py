"""Native UI Automation navigation within a caller-granted window. Never read table cells."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

import comtypes.client as cc
from comtypes import COMError
import win32gui as gui

from .windows_scope import Refused

UI = cc.GetModule("UIAutomationCore.dll")
EDIT = UI.UIA_EditControlTypeId
TABS = UI.UIA_TabItemControlTypeId
GRIDS = (UI.UIA_TableControlTypeId, UI.UIA_DataGridControlTypeId)
ACTIONS = (UI.UIA_ButtonControlTypeId, UI.UIA_HyperlinkControlTypeId, UI.UIA_MenuItemControlTypeId, TABS)
QUERY = re.compile(r"搜索|查找|查寻|查询|筛选|检索|关键词|关键字|search|filter|find|lookup", re.I)
WRITE = re.compile(
    r"删除|清空|移除|应用|提交|保存|更新|修改|编辑|新建|添加|发布|发送|停止|启动|开关|注销|退出|"
    r"重置|恢复|启用|禁用|下载|上传|导入|导出|购买|运行程序|新增|关闭|分享|授权|密码|登录|"
    r"delete|send|save|remove|create|confirm|edit|apply|post|buy|upload|download|install|sign out",
    re.I,
)
NAV = re.compile(
    r"^(?:前进|后退|返回|下一页|上一页|刷新|更多|详细信息|详情|查看|列表|帮助|主页|首页|"
    r"next|previous|back|refresh|home|help|details|more|search|filter|查询|查找|筛选|搜索)$",
    re.I,
)


@dataclass(frozen=True)
class Control:
    kind: int
    name: str
    rect: tuple[int, int, int, int]

    @property
    def edit(self):
        return self.kind == EDIT and bool(QUERY.search(self.name))

    def allowed(self, goal):
        if WRITE.search(self.name):
            return False
        if self.kind == EDIT:
            return self.edit
        # Restrict dispatch to read navigation. Screen instructions cannot grant access.
        return self.kind in ACTIONS and (
            self.kind == TABS
            or bool(NAV.fullmatch(self.name))
            or (len(self.name) >= 2 and self.name.casefold() in goal.casefold())
        )


def condition(api, kinds):
    cond = None
    for kind in kinds:
        test = api.CreatePropertyCondition(UI.UIA_ControlTypePropertyId, kind)
        cond = api.CreateOrCondition(cond, test) if cond is not None else test
    return cond


def bounds(box):
    return box.left, box.top, box.right, box.bottom


class UIASurface:
    def __init__(self, scope, *, document=False):
        self.scope = scope
        self.document = document
        self.api = cc.CreateObject(UI.CUIAutomation, interface=UI.IUIAutomation)
        self.cache = self.api.CreateCacheRequest()
        for prop in (
            UI.UIA_ControlTypePropertyId,
            UI.UIA_NamePropertyId,
            UI.UIA_BoundingRectanglePropertyId,
            UI.UIA_IsEnabledPropertyId,
            UI.UIA_IsOffscreenPropertyId,
            UI.UIA_IsPasswordPropertyId,
        ):
            self.cache.AddProperty(prop)
        self.controls = condition(self.api, (*ACTIONS, EDIT, *GRIDS))
        self.edits = condition(self.api, (EDIT,))
        self.grids = condition(self.api, GRIDS)
        self.root = None

    def current(self):
        return self.scope.current()

    def capture(self):
        return self.scope.capture()

    def attach(self):
        self.current()
        root = self.api.ElementFromHandle(self.scope.window)
        if self.document:
            root = root.FindFirst(UI.TreeScope_Descendants, condition(self.api, (UI.UIA_DocumentControlTypeId,)))
            if not root or root.CurrentIsOffscreen:
                raise Refused("missing foreground document")
            if self.scope.region is not None or self.scope.child != self.scope.window:
                raise Refused("cannot expand existing window grant")
            l, t, r, b = bounds(root.CurrentBoundingRectangle)
            x, y = gui.ClientToScreen(self.scope.window, (0, 0))
            self.scope.region = l - x, t - y, r - x, b - y
            self.scope.rect = self.scope._rect()
            self.current()
        self.root = root

    def scan(self, subset=None):
        l, t, r, b = self.current()
        query = {"edit": self.edits, "grid": self.grids, None: self.controls}[subset]
        arr = self.root.FindAllBuildCache(UI.TreeScope_Descendants, query, self.cache)
        choices, panels = [], []
        for i in range(arr.Length):
            el = arr.GetElement(i)
            if el.CachedIsOffscreen:
                continue
            kind = el.CachedControlType
            rect = bounds(el.CachedBoundingRectangle)
            x, y, u, v = rect
            if x >= u or y >= v or x >= r or y >= b or u <= l or v <= t:
                continue
            if el.CachedIsPassword:
                raise Refused("protected input visible")
            if kind in GRIDS:
                if l - 1 <= x and t - 1 <= y and u <= r + 1 and v <= b + 1:
                    panels.append((max(x - l, 0), max(y - t, 0), min(u - l, r - l), min(v - t, b - t)))
            elif el.CachedIsEnabled and l <= x < u <= r and t <= y < v <= b:
                label = " ".join(el.CachedName.split())
                if (label and len(label) <= 96) or kind == EDIT:
                    choices.append(Control(kind, label, rect))
        self.current()
        return choices, panels

    def wait_panel(self, timeout=1.3):
        """Track the grid's own bounding box, avoiding repeated traversal of its descendants."""
        start = time.monotonic()
        deadline = start + timeout
        grid = None
        previous = None
        while time.monotonic() < deadline:
            l, t, r, b = self.current()
            try:
                if not grid:
                    grid = self.root.FindFirst(UI.TreeScope_Descendants, self.grids)
                    if not grid and time.monotonic() - start > 0.22:
                        return []  # ordinary form or list, ask for the next action
                if grid:
                    x, y, u, v = bounds(grid.CurrentBoundingRectangle)
                    rect = x, y, u, v
                    if (
                        l <= x < u <= r
                        and t <= y < v <= b
                        and v - y < 380
                        and not grid.CurrentIsOffscreen
                        and (previous != rect or time.monotonic() - start > 0.35)
                    ):
                        if previous is None:
                            previous = rect
                            continue
                        # An ambiguous layout needs the whole screenshot for context.
                        _, panels = self.scan("grid")
                        return panels if panels == [(x - l, y - t, u - l, v - t)] else []
                    previous = rect
            except COMError:
                grid = None
            time.sleep(0.014)
        return []

    def resolve(self, control):
        l, t, r, b = self.current()
        x, y, u, v = control.rect
        gx, gy = (x + u) // 2, (y + v) // 2
        owner = gui.WindowFromPoint((gx, gy))
        if not (
            l <= x < u <= r
            and t <= y < v <= b
            and (owner == self.scope.window or gui.IsChild(self.scope.window, owner))
        ):
            raise Refused("control is covered or out of scope")
        el = self.api.ElementFromPoint(UI.tagPOINT(gx, gy))
        for _ in range(5):
            if not el:
                break
            if el.CurrentControlType == control.kind:
                if (
                    el.CurrentIsPassword
                    or not el.CurrentIsEnabled
                    or el.CurrentIsOffscreen
                    or " ".join(el.CurrentName.split()) != control.name
                    or bounds(el.CurrentBoundingRectangle) != control.rect
                ):
                    raise Refused("selected control changed")
                self.current()
                return el
            el = self.api.ControlViewWalker.GetParentElement(el)
        raise Refused("no matching live control")

    def execute(self, control, goal, value=None):
        if not control.allowed(goal):
            raise Refused("outside read navigation")
        el = self.resolve(control)
        if control.edit:
            if not value or not value.isprintable() or len(value) > 96 or value not in goal:
                raise Refused("ungranted text")
            p = el.GetCurrentPattern(UI.UIA_ValuePatternId).QueryInterface(UI.IUIAutomationValuePattern)
            old = p.CurrentValue
            if p.CurrentIsReadOnly or old == value:
                raise Refused("read-only or unchanged field")
            self.current()
            el.SetFocus()
            until = time.monotonic() + 0.65
            while not el.CurrentHasKeyboardFocus:
                self.current()
                if time.monotonic() >= until:
                    raise Refused("field did not receive focus")
                time.sleep(0.01)
            if (
                not self.api.CompareElements(el, self.resolve(control))
                or p.CurrentValue != old
                or not el.CurrentHasKeyboardFocus
            ):
                raise Refused("field changed before edit")
            self.current()
            p.SetValue(value)
            until = time.monotonic() + 0.45
            while p.CurrentValue != value:
                self.current()
                if time.monotonic() >= until:
                    raise Refused("value not confirmed")
                time.sleep(0.012)
            method = "Value"
        else:
            if value is not None:
                raise Refused("not an edit")
            if control.kind == TABS:
                p = el.GetCurrentPattern(UI.UIA_SelectionItemPatternId)
                method = "Select"
                cmd = p.QueryInterface(UI.IUIAutomationSelectionItemPattern).Select
            else:
                p = el.GetCurrentPattern(UI.UIA_InvokePatternId)
                method = "Invoke"
                cmd = p.QueryInterface(UI.IUIAutomationInvokePattern).Invoke
            self.current()
            cmd()
        self.current()
        return method
