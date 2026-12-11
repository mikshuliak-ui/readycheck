"""ReadyCheck agent built on the OpenMinion 0.1 Python SDK.

Workflow (one repeatable run):
  1. The agent calls read-only tools to inspect a project folder
     (tree, README, secret scan, readiness score, optional file reads).
  2. It returns a typed verdict (pydantic output_type) with the top fixes.
  3. If asked to save, it calls `save_report`, a WRITE tool that OpenMinion's
     action policy pauses for human approval (approval_callback).
  4. A second turn in the same session (resume=True) answers follow-ups
     using the session's memory of the first run.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from openminion import Agent, AgentOutputValidationError, tool

from . import checks, tracing

REPORT_DIR = Path(os.environ.get("READYCHECK_REPORT_DIR", "reports"))
EVENT_LOG: list[dict] = []  # what the tools saw, for the demo + the fallback path


def _log(name: str, args: dict, result, started: float | None = None) -> None:
    seconds = time.time() - started if started else 0.0
    if os.environ.get("READYCHECK_LIVE") == "1":
        print(f"  tool  {name}({', '.join(f'{k}={v}' for k, v in args.items())}) -> {str(result)[:70]}", flush=True)
    EVENT_LOG.append({"t": round(time.time(), 2), "tool": name, "args": args, "seconds": round(seconds, 3), "result_preview": str(result)[:300]})
    tracing.record_tool(name, args, result, seconds)


# ---------- tools (OpenMinion @tool) ----------

@tool(min_scope="READ_ONLY", idempotent=True)
def project_tree(path: str) -> str:
    """List the files of the project folder and basic facts (README, LICENSE, tests, .env, manifests)."""
    t0 = time.time()
    r = checks.project_tree(path)
    _log("project_tree", {"path": path}, r, t0)
    return json.dumps(r)


@tool(min_scope="READ_ONLY", idempotent=True)
def readme_report(path: str) -> str:
    """Check which judge-facing sections the README has (what it does, how to run, demo, limitations, license)."""
    t0 = time.time()
    r = checks.readme_report(path)
    _log("readme_report", {"path": path}, r, t0)
    return json.dumps(r)


@tool(min_scope="READ_ONLY", idempotent=True)
def secret_scan(path: str) -> str:
    """Scan the project for committed secrets. Returns file, line and kind only, never the secret value."""
    t0 = time.time()
    r = checks.secret_scan(path)
    _log("secret_scan", {"path": path}, r, t0)
    return json.dumps(r)


@tool(min_scope="READ_ONLY", idempotent=True)
def readiness_score(path: str) -> str:
    """Run the full 10-point submission checklist and return which checks pass."""
    t0 = time.time()
    r = checks.score(checks.project_tree(path), checks.readme_report(path), checks.secret_scan(path))
    _log("readiness_score", {"path": path}, r, t0)
    return json.dumps(r)


@tool(min_scope="READ_ONLY", idempotent=True)
def read_file(path: str, relative_path: str) -> str:
    """Read up to 6 KB of one text file inside the project folder."""
    t0 = time.time()
    r = checks.read_text_file(path, relative_path)
    _log("read_file", {"path": path, "relative_path": relative_path}, r, t0)
    return r


@tool
def save_report(project_name: str, markdown: str) -> str:
    """Save the readiness report as a Markdown file. This writes to disk, so it needs human approval."""
    t0 = time.time()
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in project_name)[:60] or "project"
    out = REPORT_DIR / f"{safe}-readiness.md"
    out.write_text(markdown, encoding="utf-8")
    _log("save_report", {"project_name": project_name}, str(out), t0)
    return f"saved {out}"


TOOLS = [project_tree, readme_report, secret_scan, readiness_score, read_file, save_report]
# The review turn only needs the read-only tools: a smaller tool list is a smaller prompt on every step.
REVIEW_TOOLS = [readiness_score, secret_scan, readme_report, read_file]
LEAN = os.environ.get("READYCHECK_LEAN", "1") == "1"


# ---------- typed output ----------

class Verdict(BaseModel):
    verdict: Literal["ready", "almost", "not_ready"]
    score_percent: int = Field(ge=0, le=100)
    top_fixes: list[str] = Field(default_factory=list, max_length=5)
    summary: str


INSTRUCTIONS = """You are ReadyCheck, a hackathon submission reviewer.
Always call the tool `readiness_score` first with the project path you are given.
Call `secret_scan` and `readme_report` if the score shows they failed.
Never print secret values. Base every claim on tool results only.
Rules for the verdict: ready if score_percent >= 90 and no secrets; not_ready if any secret is found or score_percent < 60; otherwise almost.
Call each tool at most once per project: tool results do not change during a review.
As soon as you have the readiness_score result (plus secret_scan/readme_report if needed), give the verdict.
Reply with ONLY one JSON object, no prose, with keys:
verdict ("ready"|"almost"|"not_ready"), score_percent (int), top_fixes (list of up to 5 short imperative strings), summary (one sentence)."""


def build_agent(config_path: str | None = None, model: str | None = None, session_id: str | None = None) -> Agent:
    return Agent(
        name="readycheck",
        instructions=INSTRUCTIONS,
        output_type=Verdict,
        tools=REVIEW_TOOLS if LEAN else TOOLS,
        config_path=config_path,
        model=model,
        session_id=session_id,
    )


def fallback_verdict(path: str) -> Verdict:
    """Used only when the model's reply does not validate: same rubric, no model."""
    s = checks.score(checks.project_tree(path), checks.readme_report(path), checks.secret_scan(path))
    secrets = not s["checks"]["No secret-looking strings"]
    v = "ready" if s["percent"] >= 90 and not secrets else ("not_ready" if secrets or s["percent"] < 60 else "almost")
    fixes = [f"Fix: {name}" for name, ok in s["checks"].items() if not ok][:5]
    return Verdict(verdict=v, score_percent=s["percent"], top_fixes=fixes, summary="Deterministic fallback (model reply did not validate).")


def review(agent: Agent, path: str, approve=None, timeout: float = float(os.environ.get("READYCHECK_TURN_TIMEOUT", "600"))) -> tuple[Verdict, dict]:
    prompt = f"Review the hackathon project at path: {path}"
    t0 = time.time()
    info: dict = {"fallback_used": False}
    try:
        with tracing.agent_span(agent.name, agent.model or os.environ.get("READYCHECK_MODEL", "local-model"), prompt, agent.session_id):
            res = agent.run(prompt, timeout_seconds=timeout, approval_callback=approve)
        verdict = res.output
        info.update(stats=res.stats, run_state=res.run_state, raw_text=res.text[:2000])
    except AgentOutputValidationError as exc:
        info.update(fallback_used=True, raw_text=exc.raw_text[:2000], error=str(exc)[:500])
        verdict = fallback_verdict(path)
    info["seconds"] = round(time.time() - t0, 1)
    return verdict, info
