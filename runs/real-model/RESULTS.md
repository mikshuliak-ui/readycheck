# Real-model run: ReadyCheck on Qwen2.5-3B-Instruct (Q4_K_M), CPU only

Date: 2026-12-11. Machine: 4 vCPU, no GPU. Server: llama-cpp-python 0.3.38 (`--chat_format chatml-function-calling`, n_ctx 16384).
OpenMinion 0.1.26. Demo: `scripts/run_demo.sh` on `examples/sample-submission` (review + save + follow-up).
Raw per-call log: `qwen2.5-3b-llm-calls.jsonl`. Terminal recording: `qwen2.5-3b-demo.cast` (asciinema v2).

## Numbers (from the LLM tap, every model request)

| Turn | Model calls | Wall time | Input tokens | Output tokens | Outcome |
|---|---|---|---|---|---|
| Review | 18 | 1008 s (~17 min) | 72,462 | 754 | Typed output did not validate -> deterministic fallback (verdict `not_ready`, 10%) |
| Save report | 4 | 300 s | 13,512 | 329 | Model called `save_report`, but OpenMinion replied "I could not safely update the task conditions". `approval_callback` was never invoked, no file written |
| Follow-up | 1 (interrupted) | 109 s | 6,162 | 11 | Run stopped when the container ran out of memory |
| **Total** | **23** | **1417 s** | **92,136** | **1,094** | |

Review turn by runtime stage: 11 agent steps, 3 safety preambles, 2 closure judges, 1 freshness classifier, 1 other (memory/summary).
So **7 of 18 calls (39%) are runtime overhead** that never pick a tool, and they carry ~30% of input tokens.
Inside the 11 agent steps the model repeated tools: `readiness_score` x3, `read_file` x4, `readme_report` x2 for one review.
Input:output token ratio is ~84:1 — prompts of 3-9 K tokens to get back ~11-token tool calls.

Freshness classifier: only 2 calls in the whole real run (vs 6 in the stub run), so with this model the
`freshness` fallback is a smaller cost than the safety preamble + closure judge pair.

## Findings (new, from the real run)

1. **Provider timeout default 60 s + retry = duplicate queued calls on slow models.** With the default
   `providers.openai.timeout_seconds: 60`, OpenMinion gave up on a 200-s CPU call and retried; the server kept
   computing the old request, so requests queued and the same tool call appeared 4-5 times (broken pipes in the tap).
   Fix used: `timeout_seconds: 1200` in the provider config (`.openminion/agents.json`) + `READYCHECK_TURN_TIMEOUT=5400`.
2. **OpenMinion's internal JSON schemas crash llama-cpp-python.** Internal structured calls (memory candidates,
   `task_update` with `TaskCondition`) send schemas with `maxLength`, `maxItems` and `pattern: [\w.-]+`.
   llama-cpp-python turns them into grammars that are nested deeper than 256 levels or use unsupported escapes,
   and the server process died. Workaround: the tap strips length/item/pattern limits (`READYCHECK_TAP_STRIP_MAXLEN=1`).
3. **Task-condition update failure blocks the approval flow.** In the save turn the model correctly called the
   write tool, but the turn ended with "could not safely update the task conditions" before the human-approval
   callback ran. Same class of problem as before: a policy/runtime outcome returned as plain text.
4. **Memory**: llama-cpp-python used ~9 GB RSS for a 2 GB model at 16 K context; Qwen3-4B at 12 K context was
   killed by the OOM killer on the first 9 K-token tool prompt, so the planned Qwen3-4B comparison did not complete.

## Not done yet
- Sentry traces: waiting for the person to sign in to Sentry (DSN) — the code path is ready.
- Before/after comparison on a second model: blocked by memory on this container (see 4).

## Correction and fixes (added after request dumps, same day)

Request dumps showed the stage labels above were partly wrong: requests starting with "[SYSTEM SAFETY]" that force
`submit_output` are **memory-extraction** (and closure-judge) calls, not safety preambles, and "other" is a **loop guard**
that forces a final answer after a repeated tool call. `stage_of()` now reads the stage from the forced tool's schema.

Root cause of "could not safely update the task conditions": a resumed session has an active task, and OpenMinion then
requires a `task_update` field on the next tool call; the 3B model never sends it.

| Run | Calls | Review turn | Input tokens | Save | Follow-up | Log |
|---|---|---|---|---|---|---|
| Before (Sentry run) | 26 | 905 s | 99,216 | failed | failed | qwen2.5-3b-sentry-run-llm-calls.jsonl |
| Fix 1: fresh sessions, review-only tools | 22 | 407 s | 78,050 | saved after approval | answered | qwen2.5-3b-after-fix1-llm-calls.jsonl |
| Fix 1 + memory_enabled=false | 25 | 615 s | 85,845 | saved after approval | closure judgment unavailable | qwen2.5-3b-after-fix2-llm-calls.jsonl |

Fix-1 run by stage: agent_step 10, memory_extraction 3, freshness 3, loop_guard 3, closure_judge 3: 12 of 22 calls
(31K of 78K input tokens) are runtime-internal. Memory off removed memory extraction (3 -> 0); the last run's extra
calls come from the closure judge rejecting the review once (7 more read_file steps).
Demo video: ../../video/readycheck-demo.mp4 (90 s, rendered from qwen2.5-3b-after-fix2.cast).
