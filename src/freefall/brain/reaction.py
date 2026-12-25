"""Latest-frame scheduling for the Windows reaction lab. No system input authority."""

from __future__ import annotations

import asyncio
import base64
import io
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
from dotenv import dotenv_values
from PIL import Image

from ..capture.gate import encode_jpeg
from ..capture.ring import FrameRing
from ..providers.openai_compatible import build_payload
from ..types import Frame, Message
from .prompt import build_context, system_prompt

MODEL = os.environ.get("FREEFALL_VLLM_MODEL", "qwen4-35b-a3b-fp8")
_local = Path(__file__).resolve().parents[3] / ".env.freefall-windows"
URL = (
    os.environ.get("FREEFALL_VLLM_URL")
    or (dotenv_values(_local, interpolate=False).get("FREEFALL_VLLM_URL") if _local.is_file() else None)
    or "http://127.0.0.1:8000/v1"
)
COLORS = {"蓝色": (18, 98, 249), "橙色": (242, 113, 32)}
PALETTE = {(255, 255, 255), (226, 228, 232), *COLORS.values()}


def signature(img: Image.Image) -> bytes:
    # Only the latest image is retained. An exact comparison costs less than
    # hashing every byte of a 768 px square on this single-window capture path.
    return img.tobytes()


def parse_xy(text: str, size: int, fallback: bool) -> tuple[int, int] | None:
    form = r"click (\d{1,3}) (\d{1,3})(?: left)?" if fallback else r"\((\d{1,3}),(\d{1,3})\)"
    m = re.fullmatch(form, text.strip())
    if not m:
        return None
    x, y = (round(int(v) * size / 1000) for v in m.groups())
    return (x, y) if x < size and y < size else None


@dataclass(frozen=True)
class Ticket:
    epoch: int
    seq: int
    target: str
    retry: bool


class Latest:
    """Main event loop only. Invalidate before cancellation, check again before dispatch."""

    def __init__(self):
        self.frames = FrameRing(size=2)
        self.epoch = 0
        self.digest = None
        self.active = False
        self.target = "蓝色"
        self.retry = False
        self.wait_change = False

    def reset(self, target=None):
        if target is not None and target not in COLORS:
            raise ValueError("unsupported target")
        self.epoch += 1
        self.active = target is not None
        if self.active:
            self.target = target
        self.digest = None
        self.wait_change = self.retry = False

    def observe(self, img: Image.Image) -> bool:
        if not self.active:
            return False
        key = signature(img)
        if key == self.digest:
            return False
        colors = img.getcolors(len(PALETTE))
        if not colors or any(rgb not in PALETTE for _, rgb in colors):
            raise ValueError("抓取范围校验失败，画面未发送")
        self.digest = key
        self.retry = False
        self.wait_change = not any(rgb == COLORS[self.target] for _, rgb in colors)
        if not self.wait_change:
            buf = io.BytesIO()
            # The lab has a known four-colour palette with distinct red channels.
            # Encode losslessly without computing a mask or a target position.
            palette = sorted(PALETTE)
            lut = [0] * 256
            for index, (red, _, _) in enumerate(palette):
                lut[red] = index
            indexed = img.getchannel("R").point(lut)
            indexed.putpalette([channel for rgb in palette for channel in rgb])
            indexed.save(buf, "PNG", bits=2)
            self.frames.push(Frame(encode_jpeg(img, 88), *img.size, time.monotonic(), meta={"png": buf.getvalue()}))
        return True

    def current(self) -> Ticket | None:
        if self.active and self.digest and not self.wait_change:
            return Ticket(self.epoch, self.frames.seq, self.target, self.retry)
        return None

    def approve(self, ticket: Ticket, point: tuple[int, int] | None, fresh: Image.Image) -> str:
        if self.current() != ticket or self.digest != signature(fresh):
            return "stale"
        if point is not None:
            x, y = point
            if 0 <= x < fresh.width and 0 <= y < fresh.height and fresh.getpixel(point) == COLORS[ticket.target]:
                self.wait_change = True  # even a duplicated reply cannot dispatch twice
                return "click"
        if not ticket.retry:
            self.retry = True
            return "retry"
        self.wait_change = True
        return "skip"


async def locate(api: httpx.AsyncClient, frame: Frame, ticket: Ticket):
    uri = "data:image/png;base64," + base64.b64encode(frame.meta["png"]).decode("ascii")
    if ticket.retry:
        task = f"请单击画面里唯一的{ticket.target}方块正中心，只输出一次点击指令。"
        q = build_context(
            task=task, frame=frame, turn=1, max_turns=1, held="", confirmed=[], feedback=[], space="norm1000"
        )
        system = system_prompt("norm1000", platform="windows", language="zh")
        body = build_payload(MODEL, [Message("system", system), Message("user", q)], [frame], 384)
        body["messages"][-1]["content"][0]["image_url"]["url"] = uri
        body["reasoning_effort"] = "none"
    else:
        q = f"只输出{ticket.target}方块中心的归一化坐标 (x,y)，左上角 (0,0)，右下角 (1000,1000)。不加文字。"
        parts = [{"type": "image_url", "image_url": {"url": uri}}, {"type": "text", "text": q}]
        body = dict(
            model=MODEL,
            messages=[{"role": "user", "content": parts}],
            temperature=0,
            reasoning_effort="none",
            max_tokens=20,
            structured_outputs={"regex": r"\([1-9][0-9]{1,2},[1-9][0-9]{1,2}\)"},
        )
    body.pop("stream_options", None)
    body["stream"] = False
    async with asyncio.timeout(10):
        response = await api.post(URL + "/chat/completions", json=body)
        response.raise_for_status()
        choice = response.json()["choices"][0]
        if choice["finish_reason"] != "stop":
            return None
        return parse_xy(choice["message"]["content"] or "", frame.width, ticket.retry)
