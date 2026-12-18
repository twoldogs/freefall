"""Run selected WAA VS Code tasks on disposable local instances. Not the full WAA VM."""

from pathlib import Path
import os
import ast
import copy
import datetime
import hashlib
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from playwright.sync_api import sync_playwright
from workbench import perform, MODEL

ROOT = Path(__file__).resolve().parent

CLIENT = Path(os.environ.get("WAA_ROOT", ROOT / "upstream")) / "src/win-arena-container/client"
FIXTURES = Path(os.environ.get("WAA_FIXTURES", ROOT / "fixtures"))
SUITE = CLIENT / "evaluation_examples_windows"
METRIC = CLIENT / "desktop_env/evaluators/metrics/vscode.py"
TASKS = [1, 3, 4, 8, 10, 12, 16, 18, 19, 20, 21, 22]


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf8")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def spec(index):
    if index not in TASKS:
        raise ValueError("unknown case")
    identifier = read(SUITE / "test_all.json")["vs_code"][index - 1]
    source = SUITE / "examples/vs_code" / (identifier + ".json")
    data = read(source)
    data["manifest_id"] = identifier
    return data


def grade(index, folder):
    task = spec(index)
    ev = task["evaluator"]
    key = ev["func"]
    assert key in {"check_json_settings", "check_json_keybindings", "compare_text_file"}
    # Only the three reviewed functions. Avoid importing unrelated upstream PDF/zip handlers.
    env = {"copy": copy, "json": json, "re": re}
    body = next(
        node
        for node in ast.parse(METRIC.read_text(encoding="utf8")).body
        if isinstance(node, ast.FunctionDef) and node.name == key
    )
    exec(compile(ast.Module(body=[body], type_ignores=[]), str(METRIC), "exec"), env)
    file = ev["result"]["dest"]
    assert Path(file).name == file
    if key == "compare_text_file":
        output = folder / "input" / file
        expected = FIXTURES / task["id"] / "gold"
        assert expected.is_file()
    else:
        output = folder / "profile" / "User" / file
        expected = ev["expected"]["rules"]
    verdict = dict(metric=key, file=str(output.relative_to(folder)), sha256=digest(output), score=0.0)
    if not output.is_file():
        verdict["reason"] = "no output file"
    else:
        try:
            verdict["score"] = env[key](output, expected)
        except (ValueError, TypeError, KeyError) as exc:
            verdict["reason"] = "invalid output " + type(exc).__name__
    return verdict


def run(indices):
    out = ROOT / datetime.datetime.now().strftime("run-%Y%m%d-%H%M%S-%f")
    out.mkdir()
    batch = dict(
        ids=indices,
        model=MODEL,
        metric_sha=digest(METRIC),
        actor_sha=digest(ROOT / "workbench.py"),
        mode="local isolated app, keyboard-only, non-VM",
        results=[],
    )
    write(out / "batch.json", batch)
    print(out.name, flush=True)
    with sync_playwright() as pw:
        for index in indices:
            task = spec(index)
            folder = out / str(index)
            folder.mkdir()
            sources = []
            text_task = task["evaluator"]["func"] == "compare_text_file"
            if text_task:
                origin = FIXTURES / task["id"] / "input"
                file = folder / "input" / Path(task["config"][0]["parameters"]["files"][0]["path"]).name
                file.parent.mkdir()
                file.write_bytes(origin.read_bytes())
                sources.append(file)
            try:
                log = perform(pw, folder, task["instruction"], sources, postsave=text_task)
                write(folder / "run.json", log)
                result = dict(
                    index=index,
                    task=task["manifest_id"],
                    internal_id=task["id"],
                    ms=log["elapsed_ms"],
                    outcome=log["outcome"],
                    requests=len(log["steps"]),
                    **grade(index, folder),
                )
            except Exception as exc:
                result = dict(index=index, outcome="environment error", error=repr(exc)[:300], score=None)
            batch["results"].append(result)
            write(out / "batch.json", batch)
            print(index, result.get("score"), result.get("ms"), result["outcome"], result.get("error", ""), flush=True)
    print("passed", sum(r.get("score") == 1 for r in batch["results"]), "/", len(indices), flush=True)
    return batch


if __name__ == "__main__":
    indices = list(map(int, sys.argv[1:])) or TASKS
    assert len(indices) == len(set(indices)) and all(i in TASKS for i in indices)
    sys.exit(0 if all(r["score"] == 1 for r in run(indices)["results"]) else 1)
