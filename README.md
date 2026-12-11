# ReadyCheck

**An OpenMinion agent that tells you, before the deadline, whether your hackathon project is ready to submit.**

Judges clone your repo and try to run it. Many submissions lose points for the same boring reasons: no run instructions, no demo link, no license, a committed `.env`, or an API key left in the code. ReadyCheck reviews a project folder in one repeatable run and gives a typed verdict with the top fixes.

Built for Cortensor Hackathon #5 with the **OpenMinion 0.1 Python SDK** (`openminion==0.1.26`), running on a **free open-weights model on CPU** (no paid API, no key).

## What it does

1. The agent calls read-only tools to inspect the folder: file tree, README sections, a secret scan, and a 10-point readiness score.
2. It returns a typed `Verdict` (`ready` / `almost` / `not_ready`, score, up to 5 fixes, one-line summary) through OpenMinion's `output_type`.
3. With `--save` it asks to write a Markdown report. `save_report` is a **write** tool, so OpenMinion's action policy pauses it and asks a human (`approval_callback`).
4. With `--followup` it answers a question about the review. (Resuming the review's session made OpenMinion require a `task_update` field that small models never send, so save and follow-up run in fresh sessions with the review result passed in; `READYCHECK_LEAN=0` restores `resume=True`.)

The secret scanner reports file, line and kind only. It never prints the secret value.

## How to run

Requires Python 3.11+.

```bash
pip install -e ".[dev,local-model,sentry]"
# 1) start a free local model (downloads ~2 GB once from Hugging Face)
./scripts/serve_local_model.sh            # keep this terminal open
# 2) in a second terminal, point OpenMinion at it
./scripts/setup_openminion.sh
# 3) run the demo on the deliberately broken sample project
./scripts/run_demo.sh
```

On CPU, one model call can take 1-3 minutes. `setup_openminion.sh` raises the provider timeout and turns OpenMinion memory off for this agent; also set `READYCHECK_TURN_TIMEOUT=5400`, and with llama-cpp-python `READYCHECK_TAP_STRIP_MAXLEN=1`. `READYCHECK_LIVE=1` prints every model call and tool call as it happens (used in the demo video). Measured runs: `runs/real-model/RESULTS.md`.

Review any folder:

```bash
python -m readycheck /path/to/your/project --save --followup "What should I fix first?"
```

Use a hosted model instead (Cortensor Portal, Groq, OpenAI...): run `openminion setup` with that provider, then the same command. Set `READYCHECK_MODEL` to pick a model.

### Tracing with Sentry (optional)

ReadyCheck starts a tiny local "LLM tap" on `127.0.0.1:8081` that forwards to your model (`--upstream`, default `http://127.0.0.1:8080/v1`). Every model request becomes one record in `runs/llm-calls.jsonl`, tagged with the OpenMinion runtime stage that sent it (agent step, freshness classifier, closure judge). With `SENTRY_DSN` set, the same calls show up in Sentry Agent Tracing as `gen_ai.chat` spans under one `invoke_agent` span, next to `execute_tool` spans for each tool.

```bash
export SENTRY_DSN=...   # from your Sentry project settings; never commit it
./scripts/run_demo.sh
```

Tests (no model needed):

```bash
pytest -q
```

## Demo

Video: _link added on submission_ (file: `video/readycheck-demo.mp4`)

Recorded run log: [`runs/demo-run.json`](runs/demo-run.json)

## OpenMinion building blocks used

See [BUILDING_BLOCKS.md](BUILDING_BLOCKS.md) for what worked and what did not, and [WHAT_WE_LEARNED.md](WHAT_WE_LEARNED.md) for product feedback.

| Block | Where |
|---|---|
| `Agent` + `instructions` | `readycheck/agent.py` `build_agent()` |
| Custom tools via `@tool` (read-only scope) | `project_tree`, `readme_report`, `secret_scan`, `readiness_score`, `read_file` |
| Action policy + human approval | `save_report` (write tool) + `approval_callback` in `readycheck/__main__.py` |
| Typed output (`output_type`) | `Verdict` pydantic model |
| Sessions / memory across turns | follow-up and save turns share `session_id` with `resume=True` |
| Model connections (custom OpenAI-compatible) | `scripts/setup_openminion.sh` |
| Diagnostics (`stats`, per-stage LLM call log) | `readycheck/tracing.py` |

## Limitations (honest list)

- The checks are heuristics (regexes and file names). They catch common mistakes, not every one.
- Small local models are slow on CPU, and sometimes reply with prose instead of JSON. When the reply does not validate, ReadyCheck says so (`fallback_used=true`) and computes the same rubric without the model, so the user still gets an answer. The run log records which path was used.
- `examples/sample-submission` contains a **fake** key and a `.env` file on purpose, so the scanner has something to find.

## License

Apache-2.0
