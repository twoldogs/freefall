"""Replay a pair of app screenshots for a stateless reviewer. No file grading, no UI actions."""

from pathlib import Path
import sys
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench
import workbench as w
import visual_policy as policy
from freefall.brain.codex_vision import CodexVision

ROOT = Path(__file__).resolve().parent


def compare_views(start, end):
    before, after = start.convert("RGB"), end.convert("RGB")
    if before.size != after.size:
        raise ValueError("Unaligned views")
    width, height = before.size
    canvas = Image.new("RGB", (width, 2 * (height + 32)), "#303030")
    draw = ImageDraw.Draw(canvas)
    for offset, label, pic in [(0, "BEFORE", before), (height + 32, "AFTER", after)]:
        draw.text((14, offset + 6), label, fill="white", font_size=17)
        canvas.paste(pic, (0, offset + 32))
    return canvas


def replay(folder, frames):
    assert folder.is_relative_to(ROOT) and folder.parent.name.startswith("run-")
    log = bench.read(folder / "run.json")
    assert all(f in [s["frame"] for s in log["steps"] if s["role"] == "review"] for f in frames)
    target = ROOT / "_review" / ("transition-" + folder.parent.name + "-" + folder.name)
    target.mkdir(parents=True, exist_ok=True)
    rows = []
    for frame in frames:
        with Image.open(folder / "01.png") as first, Image.open(folder / f"{frame:02}.png") as last:
            pair = compare_views(first, last)
        pair.save(target / f"{frame:02}.png")
        for backend in ("terra", "qwen"):
            transport = CodexVision() if backend == "terra" else policy.VisualTransport(w.URL, w.MODEL)
            with transport:
                agent = w.DesktopAgent(transport, log["goal"], timeout=55)
                reply = policy.query(
                    agent,
                    lambda: None,
                    pair,
                    policy.REVIEW,
                    "The image is a pair of screenshots. Compare BEFORE (top) with AFTER (bottom). "
                    "Judge the actual visible difference and unchanged context, not selection alone.\nUser request: "
                    + log["goal"],
                )
                print(backend, frame, reply, flush=True)
                rows.append(
                    dict(
                        model=transport.model,
                        frame=frame,
                        reply=reply,
                        ms=agent.elapsed(),
                        request=agent.log["steps"][-1]["request"],
                    )
                )
                bench.write(target / "paired.json", rows)


if __name__ == "__main__":
    replay((ROOT / sys.argv[1]).resolve(), list(map(int, sys.argv[2:])))
