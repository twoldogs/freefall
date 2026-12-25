"""Opt-in Windows read-only desktop runner for a trusted app and model host."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="Read from a granted Windows window or local document.")
    parser.add_argument("goal", help="Quote arbitrary search terms in your request.")
    transport = parser.add_mutually_exclusive_group(required=True)
    transport.add_argument("--api", help="Trusted OpenAI-compatible vLLM URL ending in /v1")
    transport.add_argument(
        "--codex-terra",
        action="store_true",
        help="Send the goal, granted screenshots and control names to GPT-6.1 Terra via Codex",
    )
    parser.add_argument("--model", help="Required with --api")
    targets = parser.add_mutually_exclusive_group(required=True)
    targets.add_argument("--window", help="Exact foreground title. Switch to it during the countdown.")
    targets.add_argument("--file", action="append", type=Path, help="Attach a trusted local document. Repeatable.")
    parser.add_argument(
        "--document", action="store_true", help="Restrict the window to the foreground browser document."
    )
    parser.add_argument("--child-class", help="Only capture this unique visible child window of the opened document.")
    parser.add_argument("--region", type=int, nargs=4, metavar=("L", "T", "R", "B"), help="Local capture bounds.")
    parser.add_argument("--delay", type=float, default=4, help="Seconds to switch to the target window.")
    parser.add_argument("--trace", type=Path, help="New private directory for local screenshots and inference logs.")
    args = parser.parse_args()
    if bool(args.api) != bool(args.model):
        parser.error("Use --api and --model together, or --codex-terra alone.")
    if args.document and not args.window or args.window and (args.child_class or args.region):
        parser.error("Use --document with --window. Use child and region restrictions with --file.")
    from ._win32 import ensure_dpi_aware

    ensure_dpi_aware()
    import win32gui as gui

    from .act.windows_scope import Documents, Refused, Scope, require_unlocked
    from .act.windows_uia import UIASurface
    from .brain.desktop_agent import DesktopAgent, navigate
    from .brain.vllm_controls import VllmControls

    require_unlocked()
    if args.trace:
        args.trace.mkdir(parents=True, exist_ok=False)
    if args.codex_terra:
        from .brain.codex_desktop import CodexDesktop

        transport_client = CodexDesktop()
    else:
        transport_client = VllmControls(args.api, args.model)
    with transport_client as client:
        if args.window:
            print("Switch to the granted window now.", flush=True)
            time.sleep(args.delay)
            hwnd = gui.GetForegroundWindow()
            if gui.GetClassName(hwnd).startswith("Chrome_WidgetWin") and not args.document:
                parser.error("Use --document to exclude browser chrome.")
            scope = Scope(hwnd, args.window)
            surface = UIASurface(scope, document=args.document)
        else:
            grants = Documents([path.absolute() for path in args.file])
        agent = DesktopAgent(client, args.goal, args.trace, timeout=180 if args.codex_terra else 45)
        try:
            if args.window:
                navigate(agent, surface)
            else:
                window = agent.open_document(grants, child_class=args.child_class, region=args.region)
                for _ in range(4):
                    time.sleep(0.12)
                    frame = window.capture()
                    if agent.read(frame, window.current, context=agent.history[-1]):
                        if frame.tobytes() == window.capture().tobytes():
                            agent.log["submitted_ms"] = agent.elapsed()
                            break
                        agent.log.pop("answer")
                        agent.log.pop("submitted_ms")
                else:
                    raise Refused("could not verify a stable answer")
            print(agent.log["answer"])
            print(agent.log["submitted_ms"], "ms")
        except Exception as exc:
            agent.log["error"] = repr(exc)
            raise
        finally:
            if args.trace:
                (args.trace / "run.json").write_text(
                    json.dumps(agent.log, ensure_ascii=False, indent=2), encoding="utf8"
                )


if __name__ == "__main__":
    main()
