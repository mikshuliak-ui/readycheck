# What We Learned

Real run (Qwen2.5-3B Q4_K_M, 4 CPU, no GPU): one review = 18 model calls, ~17 min, 72 K input tokens for 754 output tokens; 39% of calls were runtime overhead.

1. **Keep facts in tools, judgment in the model.** ReadyCheck computes the score deterministically, and the model only picks the verdict and phrases the fixes. With a small local model this was the difference between a useful answer and a confident wrong one.
2. **Make policy outcomes machine-readable.** A pending approval and an unverified closure should be distinct `run_state` values (or exceptions), not text in `result.text`.
3. **Expose a "lean turn" profile.** For agents whose tools are all local and read-only, skip the freshness classifier and shrink the tool-calling contract prompt. This would make OpenMinion practical on free CPU models and cheaper on Cortensor-hosted models.
4. **Document the internal call budget.** `stats.llm_calls` is great. A per-stage breakdown (planner, classifier, closure) would show builders where time goes.
5. **Set timeouts for the model you actually run.** The 60 s default made OpenMinion retry CPU calls that were still running, which doubled the queue.
6. **Keep internal schemas portable.** Length and pattern limits in runtime schemas broke a popular local OpenAI-compatible server.
