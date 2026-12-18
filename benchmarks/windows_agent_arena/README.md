# Isolated Windows Agent Arena visual tests

This is a local subset of 12 VS Code tasks. The test starts a fresh application process and profile for each task. It sends screenshots to the selected model, uses application-scoped keyboard events, and scores the resulting files after the app closes. The runner never receives the reference answer as an action hint. Scores are specific to this fixture and do not represent the full Windows VM benchmark.

## Setup

Run from this directory on Windows with the Freefall package and its windows-uia dependencies installed. Install the Python Playwright package (tested with 1.66.0). The runner connects only to the new VS Code instance. Set `FREEFALL_CODE_EXE` to its absolute executable path. Use a trusted installation with English command names.

Use the [Windows Agent Arena source](https://github.com/microsoft/WindowsAgentArena/tree/eb220c4dcf64babefc1bfc287edda91ab04132ed) at that revision under `upstream/`, or point `WAA_ROOT` to that checkout. The runner executes the selected scoring functions in that source, so verify the checkout before use. For text tasks 3 and 18, download the input and expected text referenced by their task JSONs. Save each pair as `fixtures/<task id>/input` and `fixtures/<task id>/gold` without modifying their bytes. The folder uses the JSON's internal id. Set `WAA_FIXTURES` to use another fixtures directory.

## Running the tests

Set `FREEFALL_VLLM_URL` to the trusted vLLM endpoint ending in /v1. The default model is qwen4-35b-a3b-fp8. Override it with `FREEFALL_VLLM_MODEL`. Terra uses the existing signed-in Codex CLI with GPT-6.1 Terra and low reasoning effort. Only send material authorized for the selected provider. Each run can consume account quota.

```powershell
python -X utf8 test_visual_policy.py
python -X utf8 app_vision.py qwen local01 1 4
python -X utf8 app_vision.py terra cloud01 1 4
```

Omit the indices to run all 12. Use an alphanumeric run label. Inspect the generated `run-*/batch.json` for the actual per-task score. A completed batch can contain failed tasks. Each task folder contains screenshots, model decisions and local app files. Keep generated folders private. To compare a recorded initial frame against later review frames offline, run `transition_replay.py` with a run-relative task folder followed by the frame numbers. This sends the recorded pairs to both providers.

The separate [desktop entry point](../../docs/windows-desktop.md) retains its read-only action restrictions.
