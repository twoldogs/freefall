import asyncio
import base64
import io
import json

import httpx
from PIL import Image

from freefall.brain.reaction import COLORS, Latest, locate, parse_xy


def board():
    im = Image.new("RGB", (64, 64), (226, 228, 232))
    im.putpixel((32, 32), COLORS["蓝色"])
    im.putpixel((8, 8), COLORS["橙色"])
    return im


def test_unchanged_and_single_dispatch():
    box = Latest()
    img = board()
    box.reset("蓝色")
    assert box.observe(img)
    assert not box.observe(img)
    token = box.current()
    assert box.approve(token, (32, 32), img) == "click"
    assert box.approve(token, (32, 32), img) == "stale"
    assert box.current() is None


def test_old_reply_survives_neither_switch_nor_stop_restart():
    box = Latest()
    img = board()
    box.reset("蓝色")
    box.observe(img)
    ticket = box.current()
    box.reset("橙色")
    box.observe(img)
    assert box.approve(ticket, (32, 32), img) == "stale"
    orange = box.current()
    box.reset()
    assert box.approve(orange, (8, 8), img) == "stale"
    box.reset("蓝色")
    box.observe(img)
    assert box.approve(ticket, (32, 32), img) == "stale"


def test_changed_pixels_and_reversion_reject_stale_tickets():
    state = Latest()
    state.reset("蓝色")
    original = board()
    state.observe(original)
    t1 = state.current()
    moved = original.copy()
    moved.putpixel((0, 0), (255, 255, 255))
    assert state.approve(t1, (32, 32), moved) == "stale"
    state.observe(moved)
    state.observe(original)
    assert state.approve(t1, (32, 32), original) == "stale"


def test_wrong_color_bad_format_and_bounded_retry():
    assert parse_xy("(500,500)", 64, False) == (32, 32)
    assert parse_xy("click 500 500 left", 64, True) == (32, 32)
    for raw in ("(500,500)\nclick 1 1", "(1.0,1.0)", "(999,999)", "(-1,30)", "done"):
        assert parse_xy(raw, 64, False) is None
    box = Latest()
    img = board()
    box.reset("蓝色")
    box.observe(img)
    first = box.current()
    assert box.approve(first, (8, 8), img) == "retry"
    assert box.approve(first, (32, 32), img) == "stale"
    assert box.approve(box.current(), None, img) == "skip"
    assert box.current() is None


def test_no_target_and_foreign_content_fail_closed():
    box = Latest()
    box.reset("蓝色")
    img = Image.new("RGB", (64, 64), (255, 255, 255))
    box.observe(img)
    assert box.current() is None
    img.putpixel((3, 4), (22, 71, 45))
    try:
        box.observe(img)
    except ValueError:
        assert box.current() is None
    else:
        raise AssertionError("foreign pixel allowed")


def test_model_receives_identical_pixels_on_primary_and_retry():
    img = board()
    box = Latest()
    box.reset("蓝色")
    box.observe(img)

    def reply(req):
        body = json.loads(req.content)
        part = body["messages"][-1]["content"][0]
        buf = base64.b64decode(part["image_url"]["url"].split(",")[1])
        assert Image.open(io.BytesIO(buf)).convert("RGB").tobytes() == img.tobytes()
        text = "(500,500)" if "structured_outputs" in body else "click 500 500"
        return httpx.Response(200, json={"choices": [{"message": {"content": text}, "finish_reason": "stop"}]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as api:
            for _ in range(2):
                assert await locate(api, box.frames.newest(), box.current()) == (32, 32)
                box.retry = True

    asyncio.run(run())
