"""Windows reaction demo. Only this process's synthetic Tk board is ever sent or clicked."""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import json
import random
import statistics
import sys
import time
import tkinter as tk
from pathlib import Path

import httpx
import win32gui
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from freefall.brain.reaction import COLORS, MODEL, Latest, locate

now = time.perf_counter
DARK, INK, MUTED = "#122138", "#172a45", "#526783"
BLUE, PALE = "#225cda", "#eef3f9"


def capture(canvas: tk.Canvas, size: int) -> Image.Image:
    """Render only our child window to a private GDI bitmap. Never fall back to the desktop."""
    hwnd = canvas.winfo_id()
    if win32gui.GetClientRect(hwnd) != (0, 0, size, size):
        raise RuntimeError("画板大小与截图范围不匹配")
    with_dc = win32gui.GetDC(hwnd)
    dc = bmp = old = None
    try:
        dc = win32gui.CreateCompatibleDC(with_dc)
        bmp = win32gui.CreateCompatibleBitmap(with_dc, size, size)
        old = win32gui.SelectObject(dc, bmp)
        if not ctypes.windll.user32.PrintWindow(ctypes.c_void_p(hwnd), ctypes.c_void_p(dc), 3):
            raise RuntimeError("无法抓取训练窗口")
        count = size * size * 4
        buf = ctypes.create_string_buffer(count)
        if ctypes.windll.gdi32.GetBitmapBits(ctypes.c_void_p(int(bmp)), count, buf) != count:
            raise RuntimeError("无法读取训练画板")
        return Image.frombytes("RGB", (size, size), buf.raw, "raw", "BGRX", 0, 1)
    finally:
        if old:
            win32gui.SelectObject(dc, old)
        if bmp:
            win32gui.DeleteObject(bmp)
        if dc:
            win32gui.DeleteDC(dc)
        win32gui.ReleaseDC(hwnd, with_dc)


class Lab:
    def __init__(self, root, options):
        self.root = root
        self.options = options
        self.state = Latest()
        self.rng = random.Random(options.seed)
        self.size = min(768, (root.winfo_screenheight() - 140) // 16 * 16)
        self.closed = False
        self.pending = None
        self.deadline = self.next_obs = self.born = 0.0
        self.locations = {}
        self.events = []
        self.finished = False
        self.dispatch = None
        self.last_target = "蓝色"
        self.visible = not options.auto
        self.stats = {k: tk.StringVar(value="—") for k in ("state", "mean", "hits", "elapsed", "line", "latest")}
        self.build()
        self.draw()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda _e: self.stop("已停止"))
        root.bind("b", lambda _e: self.steer("蓝色"))
        root.bind("o", lambda _e: self.steer("橙色"))
        self.stats["state"].set("待开始  ·  点蓝色")
        self.stats["latest"].set("等待第一次点击")
        self.stats["hits"].set("命中 0    误点 0    跳过 0")
        self.stats["elapsed"].set(f"{options.seconds} 秒")
        self.stats["line"].set("只传方格，不抓取其他窗口。")

    def build(self):
        root = self.root
        root.title("Freefall  ·  Windows 反应测试")
        root.configure(bg=PALE)
        root.resizable(False, False)
        if not self.visible:
            root.attributes("-alpha", 0.0)
        self.canvas = tk.Canvas(root, width=self.size, height=self.size, highlightthickness=0, bd=0, bg="white")
        self.canvas.pack(side="left", padx=(18, 0), pady=18)
        self.canvas.bind("<ButtonRelease-1>", self.receipt)
        self.squares = []
        side = self.size // 16
        for j in range(256):
            x, y = j % 16 * side, j // 16 * side
            self.squares.append(
                self.canvas.create_rectangle(x + 1, y + 1, x + side - 1, y + side - 1, fill="#e2e4e8", outline="")
            )
        panel = tk.Frame(root, width=310, height=self.size, bg=PALE)
        panel.pack(side="right", fill="y", padx=20, pady=16)
        panel.pack_propagate(False)

        def label(text, sz=10, color=MUTED, *, var=None, bold=False, pad=2):
            tk.Label(
                panel,
                text=text,
                textvariable=self.stats.get(var),
                bg=PALE,
                fg=color,
                font=("Microsoft YaHei UI", sz, "bold" if bold else "normal"),
                justify="left",
                wraplength=296,
                anchor="w",
            ).pack(fill="x", pady=pad)

        def btn(parent, title, command, color, **pack):
            b = tk.Button(
                parent,
                text=title,
                command=command,
                font=("Microsoft YaHei UI", 11, "bold"),
                fg="white",
                activeforeground="white",
                bg=color,
                activebackground=color,
                bd=0,
                cursor="hand2",
                pady=8,
            )
            b.pack(**pack)
            return b

        label("FREEFALL     /     WINDOWS", 10, BLUE, bold=True)
        label("视觉反应测试", 18, DARK, bold=True)
        label("Qwen4 35B   ·   98   ·   vLLM", 10)
        label("", 11, INK, var="state", bold=True, pad=8)
        label("平均命中时间")
        label("", 23, BLUE, var="mean", bold=True)
        label("", 10, INK, var="latest")
        label("", 11, INK, var="hits", bold=True)
        label("", 10, MUTED, var="elapsed", pad=7)
        self.start_btn = btn(panel, "开始连续测试", self.start, BLUE, fill="x", pady=4)
        row = tk.Frame(panel, bg=PALE)
        row.pack(fill="x", pady=4)
        self.buttons = {}
        for t, key, color in [("蓝色", "B", "#2454b4"), ("橙色", "O", "#b7490e")]:
            self.buttons[t] = btn(
                row, f"点{t}  {key}", lambda x=t: self.steer(x), color, side="left", fill="x", expand=True, padx=1
            )
        self.stop_btn = btn(panel, "立即停止  Esc", lambda: self.stop("已停止"), DARK, fill="x", pady=4)
        label("换颜色后，旧指令自动作废。", 10, MUTED, pad=6)
        label("", 10, INK, var="line")
        root.update_idletasks()

    def draw(self):
        for j in self.locations.values():
            self.canvas.itemconfig(self.squares[j], fill="#e2e4e8")
        pool = [i for i in range(256) if i not in self.locations.values()]
        self.locations = dict(zip(COLORS, self.rng.sample(pool, 2)))
        for name, j in self.locations.items():
            self.canvas.itemconfig(self.squares[j], fill="#%02x%02x%02x" % COLORS[name])
        self.born = now()
        self.root.update_idletasks()

    def log(self, event, **data):
        self.events.append(dict(event=event, ms=round((now() - self.started) * 1000, 2), **data))

    def start(self):
        if self.state.active:
            return
        self.finished = False
        self.events = []
        self.latencies = []
        self.errors = self.skipped = self.retries = self.captures = self.sent = 0
        self.started = now()
        self.deadline = self.started + self.options.seconds
        self.state.reset(self.last_target)
        self.start_btn.config(state="disabled")
        self.stats["latest"].set("等待第一次点击")
        self.stats["line"].set("仅在训练窗口内操作。")
        self.draw()
        self.next_obs = 0
        self.log("start", target=self.last_target)
        self.refresh()

    def invalidate(self):
        if self.pending:
            ticket, task = self.pending
            self.log("invalidate", epoch=ticket.epoch, frame=ticket.seq)
            if task.done() and not task.cancelled():
                task.exception()  # stale request failures do not stop a new task
            else:
                task.cancel()
            self.pending = None

    def steer(self, name):
        if self.last_target == name:
            return
        self.last_target = name
        if self.state.active:
            self.state.reset(name)
            self.invalidate()
            self.born = now()
            self.next_obs = 0
            self.log("switch", target=name, epoch=self.state.epoch)
            self.stats["line"].set("已撤销旧指令，正在重新观察。")
            self.refresh()
        else:
            self.stats["state"].set("待开始  ·  点" + name)

    def refresh(self):
        if self.state.active:
            self.stats["state"].set("运行中   /   点击" + self.last_target)
        self.stats["elapsed"].set(f"剩余 {max(0, self.deadline - now()):.1f} 秒   ·   已发 {self.sent} 次请求")
        self.stats["hits"].set(f"命中 {len(self.latencies)}    误点 {self.errors}    跳过 {self.skipped}")
        avg = statistics.mean(self.latencies) if self.latencies else None
        self.stats["mean"].set(f"{avg:.0f} ms" if avg is not None else "—")

    def stop(self, why):
        if not self.state.active:
            return
        self.state.reset()
        self.invalidate()
        self.log("stop", reason=why)
        self.finished = True
        self.start_btn.config(state="normal", text="重新开始")
        self.refresh()
        self.stats["state"].set(why)
        self.stats["line"].set(f"已撤销待执行指令。采集 {self.captures} 帧，重试 {self.retries} 次。")

    def close(self):
        self.stop("已关闭")
        self.closed = True

    def receipt(self, event):
        if self.dispatch is None or not self.state.active:
            return
        ticket = self.dispatch
        self.dispatch = None
        j = event.x * 16 // self.size + 16 * (event.y * 16 // self.size)
        valid = j == self.locations[self.state.target] and ticket.epoch == self.state.epoch
        elapsed = round((now() - self.born) * 1000, 2)
        self.log(
            "click",
            ok=valid,
            xy=[event.x, event.y],
            epoch=ticket.epoch,
            frame=ticket.seq,
            goal=self.state.target,
            cell=j,
            elapsed=elapsed,
        )
        if valid:
            self.latencies.append(elapsed)
        else:
            self.errors += 1
        self.stats["latest"].set(f"最近 {elapsed:.0f} ms   ·   {j // 16 + 1} 行 {j % 16 + 1} 列")
        self.draw()

    def poll(self, api, jobs):
        if now() >= self.deadline:
            self.stop("本轮结束")
            return
        if self.root.state() != "normal":
            self.stop("窗口已最小化")
            return
        if now() >= self.next_obs:
            self.next_obs = now() + 1 / 15
            self.captures += 1
            if self.state.observe(capture(self.canvas, self.size)):
                self.invalidate()
        if self.pending and self.pending[1].done():
            ticket, task = self.pending
            self.pending = None
            point = task.result()
            self.captures += 1
            verdict = self.state.approve(ticket, point, capture(self.canvas, self.size))
            self.log("result", result=verdict, epoch=ticket.epoch, frame=ticket.seq, point=point)
            if verdict == "click" and now() < self.deadline:
                # Local Tk events, never mouse_event, SendInput or a global cursor warp.
                self.dispatch = ticket
                x, y = point
                self.canvas.event_generate("<Button-1>", x=x, y=y)
                self.canvas.event_generate("<ButtonRelease-1>", x=x, y=y)
                if self.dispatch:
                    self.dispatch = None
                    raise RuntimeError("未收到窗口点击回执")
            elif verdict == "retry":
                self.retries += 1
                self.stats["line"].set("位置复核未通过，正在重新判断。")
            elif verdict == "skip":
                self.log("skip")
                self.skipped += 1
                self.draw()
            self.next_obs = 0
        ticket = self.state.current()
        if ticket and not self.pending and now() < self.deadline:
            frame = self.state.frames.newest()
            self.sent += 1
            self.sent_at = now()
            self.log(
                "send",
                epoch=ticket.epoch,
                frame=ticket.seq,
                retry=ticket.retry,
                target=ticket.target,
                size=len(frame.meta["png"]),
            )
            task = asyncio.create_task(locate(api, frame, ticket))
            jobs.add(task)
            task.add_done_callback(jobs.discard)
            self.pending = ticket, task

    def report(self):
        ls = self.latencies
        return dict(
            model=MODEL,
            size=self.size,
            seconds=self.options.seconds,
            seed=self.options.seed,
            hits=len(ls),
            wrong=self.errors,
            skipped=self.skipped,
            retries=self.retries,
            sent=self.sent,
            frames=self.captures,
            mean_ms=round(statistics.mean(ls), 2) if ls else None,
            median_ms=round(statistics.median(ls), 2) if ls else None,
            max_ms=max(ls, default=None),
            events=self.events,
        )


async def run(args):
    ctypes.windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    lab = Lab(root, args)
    root.update()
    jobs = set()
    controls = []
    exitcode = 0
    async with httpx.AsyncClient(trust_env=False, timeout=8) as api:
        try:
            if args.auto:
                lab.start_btn.invoke()
            step = 0
            next_ui = 0
            while not lab.closed:
                root.update()
                if lab.closed:
                    break
                if lab.state.active:
                    try:
                        lab.poll(api, jobs)
                    except Exception as exc:
                        if args.auto:
                            raise
                        lab.stop("已暂停")
                        lab.stats["line"].set(f"请检查 98 模型连接或窗口。{type(exc).__name__} · {str(exc)[:50]}")
                    if now() >= next_ui:
                        lab.refresh()
                        next_ui = now() + 0.1
                if args.check and step < 4:
                    t = now() - lab.started
                    if step == 0 and t > 0.09 and lab.pending:
                        lab.buttons["橙色"].invoke()
                        step = 1
                    elif step == 1 and lab.latencies and lab.pending and now() - lab.sent_at > 0.06:
                        lab.draw()  # change while a request is in flight
                        step = 2
                    elif step == 2 and len(lab.latencies) >= 2 and lab.pending and now() - lab.sent_at > 0.06:
                        lab.stop_btn.invoke()
                        controls = lab.events
                        cutoff = now()
                        step = 3
                    elif step == 3 and now() - cutoff >= 0.5:
                        assert not lab.state.active and not lab.pending and controls[-1]["event"] == "stop"
                        assert not lab.errors and all(e["goal"] == "橙色" for e in controls if e["event"] == "click")
                        assert sum(e["event"] == "invalidate" for e in controls) >= 3
                        lab.buttons["蓝色"].invoke()
                        lab.start_btn.invoke()
                        step = 4
                if args.auto and lab.finished and not (args.check and step == 3):
                    if args.check and step != 4:
                        raise RuntimeError("control checks did not complete")
                    data = lab.report()
                    data["control_events"] = controls
                    print({k: v for k, v in data.items() if k not in ("events", "control_events")}, flush=True)
                    if args.output:
                        with args.output.open("x", encoding="utf8") as f:
                            json.dump(data, f, indent=2, ensure_ascii=False)
                    exitcode = int(not data["hits"] or data["wrong"] or data["events"][-1]["reason"] != "本轮结束")
                    break
                await asyncio.sleep(0 if lab.state.active and lab.next_obs == 0 else 0.004)
        finally:
            lab.close()
            for task in jobs:
                task.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
            root.destroy()
    return exitcode


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--auto", action="store_true", help="invisible timed run, no real desktop input")
    parser.add_argument("--check", action="store_true", help="also exercise switching and stopping")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.check and not args.auto or not 1 <= args.seconds <= 300:
        parser.error("check requires --auto, seconds must be in 1..300")
    if args.output and args.output.exists():
        parser.error("output already exists")
    raise SystemExit(asyncio.run(run(args)))
