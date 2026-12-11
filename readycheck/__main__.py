"""CLI: python -m readycheck <project-path> [--save] [--followup "question"]"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import agent as rc
from . import tracing


def console_approval(tool_name: str, args: dict, approval_id: str) -> bool:
    preview = {k: (v[:80] + "...") if isinstance(v, str) and len(v) > 80 else v for k, v in args.items()}
    print(f"\n[approval needed] {tool_name} {json.dumps(preview)}")
    if os.environ.get("READYCHECK_AUTO_APPROVE") == "1":
        print("auto-approved (READYCHECK_AUTO_APPROVE=1)")
        return True
    return input("Allow? [y/N] ").strip().lower() in {"y", "yes"}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="readycheck")
    p.add_argument("path")
    p.add_argument("--config", default=os.environ.get("OPENMINION_CONFIG"))
    p.add_argument("--model", default=os.environ.get("READYCHECK_MODEL"))
    p.add_argument("--save", action="store_true", help="ask the agent to save a Markdown report (needs approval)")
    p.add_argument("--followup", help="a follow-up question asked in the same session")
    p.add_argument("--json-log", help="write tool events and run stats to this file")
    p.add_argument("--upstream", default=os.environ.get("READYCHECK_UPSTREAM", "http://127.0.0.1:8080/v1"),
                   help="real OpenAI-compatible endpoint; ReadyCheck's tap on :8081 forwards to it")
    p.add_argument("--no-tap", action="store_true", help="do not start the local LLM tap")
    a = p.parse_args(argv)

    tap = None
    if not a.no_tap:
        tap = tracing.LLMTap(a.upstream, port=int(os.environ.get("READYCHECK_TAP_PORT", "8081")),
                             log_path=os.environ.get("READYCHECK_LLM_LOG", "runs/llm-calls.jsonl")).start()
    sentry_on = tracing.init_sentry()
    print(f"[readycheck] tap={'on -> ' + a.upstream if tap else 'off'} sentry={'on' if sentry_on else 'off'}")

    agent = rc.build_agent(a.config, a.model)
    try:
        verdict, info = rc.review(agent, a.path, approve=console_approval)
        print("\n=== ReadyCheck verdict ===")
        print(verdict.model_dump_json(indent=2))
        print(f"(took {info['seconds']}s, fallback_used={info['fallback_used']}, stats={info.get('stats')})")

        if a.save:
            md = "# Readiness report\n\n" + f"Verdict: **{verdict.verdict}** ({verdict.score_percent}%)\n\n" + \
                 "\n".join(f"- {f}" for f in verdict.top_fixes) + f"\n\n{verdict.summary}\n"
            # The save turn is plain text, so use a str-typed agent that shares the session.
            from openminion import Agent
            saver = Agent(name="readycheck-save", instructions="You save reports when asked. Use the save_report tool.",
                          tools=[rc.save_report], config_path=a.config, model=a.model,
                          session_id=None if rc.LEAN else agent.session_id)
            with tracing.agent_span("readycheck-save", a.model or "local-model", "save report", agent.session_id):
                r = saver.run(
                    "Call save_report with project_name=" + json.dumps(os.path.basename(os.path.abspath(a.path)))
                    + " and markdown=" + json.dumps(md) + ". Then reply in one short sentence.",
                    approval_callback=console_approval, resume=not rc.LEAN, timeout_seconds=float(os.environ.get("READYCHECK_TURN_TIMEOUT", "600")),
                )
            print("\n[save turn]", r.text.strip()[:300])
            saver.close()

        if a.followup:
            from openminion import Agent
            chat_instructions = "Answer follow-up questions about the review you just did, briefly."
            if rc.LEAN:
                # A resumed session has an active task, and OpenMinion then requires a `task_update` sidecar on
                # the next tool call; small models omit it and the turn fails. Pass the review result instead.
                chat_instructions += (" The project path is " + json.dumps(a.path) + ". The review result was: "
                                      + verdict.model_dump_json())
            chat = Agent(name="readycheck-chat", instructions=chat_instructions,
                         tools=[rc.readiness_score, rc.read_file], config_path=a.config, model=a.model,
                         session_id=None if rc.LEAN else agent.session_id)
            with tracing.agent_span("readycheck-chat", a.model or "local-model", a.followup, agent.session_id):
                r = chat.run(a.followup, resume=not rc.LEAN, timeout_seconds=float(os.environ.get("READYCHECK_TURN_TIMEOUT", "600")))
            print("\n[follow-up]", r.text.strip()[:1200])
            chat.close()

        if tracing.LLM_CALLS:
            by_stage: dict = {}
            for c in tracing.LLM_CALLS:
                st = by_stage.setdefault(c["stage"], {"calls": 0, "seconds": 0.0, "input_tokens": 0})
                st["calls"] += 1
                st["seconds"] = round(st["seconds"] + c["seconds"], 1)
                st["input_tokens"] += c.get("input_tokens") or 0
            print("\n[llm calls by runtime stage]", json.dumps(by_stage))
        if a.json_log:
            os.makedirs(os.path.dirname(a.json_log) or ".", exist_ok=True)
            with open(a.json_log, "w", encoding="utf-8") as fh:
                json.dump({"verdict": verdict.model_dump(), "info": info, "events": rc.EVENT_LOG,
                           "llm_calls": tracing.LLM_CALLS}, fh, indent=2, default=str)
    finally:
        agent.close()
        if tracing.sentry_sdk is not None and tracing._ENABLED:
            tracing.sentry_sdk.flush(10)
        if tap:
            tap.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
