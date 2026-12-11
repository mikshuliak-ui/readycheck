# Building Blocks Tested

OpenMinion `0.1.26`, Python 3.13, Linux. Model: free open-weights GGUF served by `llama-cpp-python` (OpenAI-compatible) on CPU, connected as `custom-openai-compatible`.

| Block | Used for | Result |
|---|---|---|
| `Agent(instructions=...)` | ReadyCheck reviewer persona and rules | Worked with Qwen2.5-3B: the model called all 5 inspection tools, but repeated some (`readiness_score` x3, `read_file` x4 in one review) |
| `@tool(min_scope="READ_ONLY", idempotent=True)` | 5 inspection tools run without prompts | Worked: read-only tools ran with no confirmation |
| `@tool` with default scope (write) | `save_report` | Worked: action policy classified it as a write with unknown reversibility and required confirmation |
| `approval_callback` | console y/N approval for `save_report` | Did not fire in the real run: the model called `save_report`, then the turn ended with "could not safely update the task conditions" before approval |
| `output_type=Verdict` (pydantic) | typed verdict | 3B model's reply did not validate; ReadyCheck's deterministic fallback answered (`fallback_used=true`) |
| Sessions (`session_id`, `resume=True`) | save turn and follow-up reuse the first turn's context | Save turn resumed the session; follow-up run was cut short (container memory), not verified |
| Model connections / `openminion setup --provider custom-openai-compatible` | local model, no key | Worked: config written non-interactively, no network call |
| Diagnostics (`AgentRunResult.stats`) | run log in `runs/` | Worked: `llm_calls`, `tool_calls`, `duration_ms` available |

## What did not work or was surprising

1. **A tool without `approval_callback` does not raise.** In an early test the tool lacked `min_scope`, and `Agent.run()` returned normally with the policy prompt as `result.text` ("Policy confirmation required... Reply exactly yes or allow_once..."). A script that only reads `result.text` can mistake this for the model's answer. Expected: an exception or a clear `run_state` such as `awaiting_approval`.
2. **Internal "closure judge" failures come back as the reply body.** When the closure judgment is unavailable, the body is `"[act] closure judgment unavailable; turn marked unverified and stopped..."`. With `output_type` set, this surfaces only as an `AgentOutputValidationError`, which hides the real cause.
3. **Weak tool-schema adherence silently doubles model calls.** OpenMinion injects a required `freshness` object into every tool schema of the entry call (`modules/brain/loop/entry.py`). When the model's tool call omits it, `_apply_entry_freshness` falls back to a separate classifier call made with `call_structured_with_retry`, which can retry. In a stub-model run of one review + save + follow-up, the LLM tap counted 15 model requests: 6 freshness-classifier calls, 5 agent steps, 2 safety preambles, 2 closure judges. Nothing in `AgentRunResult` shows that the fallback happened. Real model (Qwen2.5-3B, CPU): 23 requests for review + save + start of follow-up, 7 of the 18 review-turn requests were runtime overhead (3 safety preambles, 2 closure judges, 1 freshness classifier, 1 other). Details: `runs/real-model/RESULTS.md`.
4. **Hidden LLM calls add cost and latency.** One turn with 2 tool calls made about 8 LLM requests: safety preamble, tool-calling turns, a freshness-routing classifier (retried once), and a closure judge. Several prompts were 12–23 KB. On hosted models this is extra cost; on local CPU models it dominates run time. A documented switch to skip the freshness classifier for agents with only local tools would help.
5. **Reply body is prefixed with the agent display name** (`"openminion: ..."`). The JSON recovery in `_coerce_output` hides this for typed outputs, but plain-text consumers have to strip it.
6. **Default 60 s provider timeout + retry piles up duplicate requests on slow models.** The retried request queues behind the still-running one on a single-slot server.
7. **Internal structured-output schemas (`maxLength`, `maxItems`, `pattern`) crash llama-cpp-python's grammar builder**, so a common local server cannot run OpenMinion without a request filter.
