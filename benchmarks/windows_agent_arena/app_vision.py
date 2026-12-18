"""Application-only benchmark via the original isolated workbench test fixture.

No foreground window acquisition, screen capture, global input, system clipboard
or user application attachment. Only new test profiles started by bench.run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench
import workbench as w
import visual_policy as policy
from freefall.brain.codex_vision import CodexVision

ROOT = Path(__file__).resolve().parent

MODELS = {"terra": "gpt-6.1-terra", "qwen": w.MODEL}
DEADLINE = 180


def versions():
    paths = [ROOT / name for name in ("bench.py", "workbench.py", "visual_policy.py", "app_vision.py")]
    paths.extend(
        ROOT.parents[1] / "src/freefall/brain" / name
        for name in ("desktop_agent.py", "codex_vision.py", "vllm_controls.py", "visual_review.py")
    )
    return {p.name: bench.digest(p) for p in paths}


def run(backend, label, ids):
    assert ids and ids == [i for i in bench.TASKS if i in ids]
    assert label.isalnum()
    assert w.perform is bench.perform
    manifest = versions()
    bench.MODEL = w.MODEL = MODELS[backend]
    w.KeyTransport = (
        (lambda url, model: CodexVision(model=model, effort="low")) if backend == "terra" else policy.VisualTransport
    )

    def act(page, folder, instruction, transport):
        assert folder.parent.parent == ROOT
        assert (folder / "profile" / "DevToolsActivePort").is_file()

        def validate():
            if not page.url.startswith("vscode-file://vscode-app/") or not page.url.split("?")[0].endswith(
                "/workbench.html"
            ):
                raise RuntimeError("Expected the newly launched workbench")

        validate()
        bench.write(
            folder.parent / "transport.json",
            dict(
                label=label,
                backend=backend,
                hashes=manifest,
                deadline=DEADLINE,
                fixture=bench.digest(ROOT / "app_vision.py"),
                mode="test process only, isolated app",
            ),
        )
        log = policy.act(page, folder, instruction, transport, validate, timeout=DEADLINE)
        if backend == "terra":
            log["provider_calls"] = transport.records
        return log

    w.act = act
    result = bench.run(ids)
    assert manifest == versions()
    return int(any(s["score"] is None or s["outcome"] == "error" for s in result["results"]))


if __name__ == "__main__":
    sys.exit(run(sys.argv[1], sys.argv[2], list(map(int, sys.argv[3:])) or bench.TASKS))
