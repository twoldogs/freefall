"""Stateless, screen-grounded second opinion for a desktop policy.

The observer receives neither the proposed action nor the actor's assertions.
The caller provides the capture and inference functions, and retains all input
permissions. Never use task evaluators as observers.
"""

from __future__ import annotations


def review_loop(log, plan, apply, inspect, *, budget=10, screen_id=None):
    history = log["actions"] = []
    outstanding_fix = False
    for turn in range(1, budget + 1):
        command = plan(history)
        row = {"turn": turn, "plan": command, "keys": []}
        if command == "STOP":
            history.append(row)
            log["outcome"] = "stop"
            return
        # Stop before firing the same failed correction a third time.
        if (
            len(history) >= 2
            and history[-1]["plan"] == history[-2]["plan"] == command
            and history[-1].get("view") == history[-2].get("view")
            and all(a["review"] == "FIX" for a in history[-2:])
        ):
            log["outcome"] = "cycle"
            return
        history.append(row)
        if command != "DONE":
            row["keys"] = apply(command)
        raw = inspect()
        if screen_id is not None:
            row["view"] = screen_id()
        evidence, _, decision = raw.strip().rpartition("\n")
        row["evidence"] = evidence.strip()
        if any(status.startswith("blocked") for _, status in row["keys"]):
            row.update(review="FIX", reason="Blocked input. Inspect focus and change strategy.")
        elif not row["evidence"] or decision not in ("FIX", "MORE", "PASS"):
            row.update(review="MORE", reason="Missing visual evidence or verdict")
        elif outstanding_fix and (command in ("WAIT", "DONE") or not row["keys"]):
            row.update(review="FIX", reason="Unresolved discrepancy. Make a correction before requesting completion.")
        else:
            row["review"] = decision
        if row["review"] == "FIX":
            outstanding_fix = True
        elif row["keys"]:
            outstanding_fix = False
        if row["review"] == "PASS":
            log["outcome"] = "done"
            return
    log["outcome"] = "limit"
