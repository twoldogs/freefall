# Windows desktop queries

Run `freefall-desktop` in an interactive Windows 10/11 session. Install the `windows-uia` optional dependencies with the package. For a checkout with the dependencies already available, use `python -X utf8 scripts/windows_desktop.py`. This entry point is independent of the voice loop. Choose a trusted multimodal vLLM endpoint with structured outputs and stream usage, or explicitly opt in to Codex.

## Use GPT-6.1 Terra via Codex

With a signed-in Codex CLI on PATH, use `--codex-terra` in place of `--api` and `--model`. This sends the request, visible control names, action history, granted document names and captured views to OpenAI through the signed-in account. Only use material that can be shared with that service. It can consume account quota. The local CLI must support the app-server protocol and GPT-6.1 Terra. Model fallback is disabled. The desktop tool uses low reasoning effort and a 180-second task budget. The existing vLLM path keeps its 45-second budget.

```powershell
python -X utf8 scripts/windows_desktop.py --codex-terra --window $title --document '只读取当前页面显示的标题。'
```

The normal read-only navigation rules apply to both transports. The isolated editing tests have a [separate runner](../benchmarks/windows_agent_arena/README.md).

The Windows reaction lab and the benchmark runner read `FREEFALL_VLLM_URL` from the process environment or a local, ignored `.env.freefall-windows` in the checkout root. They default to http://127.0.0.1:8000/v1. Set `FREEFALL_VLLM_MODEL` in the process environment to change the model.

## Grant one window

Pass the exact Windows title. Switch to that window during the countdown. The browser option captures the foreground document and excludes the tab bar. Quote arbitrary search terms in the goal. The model sees a small screenshot and available actions. It can select a tab, invoke a navigation control, enter a user-supplied search term, wait, abstain or read an answer. A predicted edit is usable only when there is a unique new matching field. Results come from pixels.

```powershell
freefall-desktop --api $env:VLLM_URL --model $env:VLLM_MODEL --window $title --document '在图书馆按书名查找“海风”，只返回书架号。'
```

For native applications exposing standard UI Automation controls omit `--document`. Use only a trusted window intended for this task. Custom widgets without usable accessibility patterns can prevent navigation. A changed title, loss of focus, a moved pointer or a locked session can stop a run.

## Grant local documents

Pass one or more trusted local files. Specify exactly one attached filename in the goal. Windows uses the registered default handler. File selection sends the supplied filenames to the model, followed by the visible document image. Use a unique child class and client-relative pixel rectangle to limit what is captured. For example, with a spreadsheet handler exposing an XLDESK child, this command uses the upper-left portion of the grid.

```powershell
freefall-desktop --api $env:VLLM_URL --model $env:VLLM_MODEL --file $file --child-class XLDESK --region 0 0 800 490 '打开 inventory.xlsx，返回 B2 的值。'
```

The document must have a foreground title starting with the filename and render the requested content in the granted region. The file entry currently handles visible answers only. It does not scroll to offscreen cells, change data, save files or send messages. The window entry filters risky labels and verifies the selected UIA element. It cannot prove the server-side effect of a button. Use read-only accounts and trusted applications. Do not grant confidential content to an untrusted model endpoint. Leave `--trace` unset unless you want local screenshots and action logs in a new directory.
