"""Optional tracing for ReadyCheck.

* `LLMTap` is a tiny local reverse proxy that sits between OpenMinion and any
  OpenAI-compatible endpoint. Every model request, including the ones the
  runtime makes on its own (classifiers, judges), becomes one record and,
  when SENTRY_DSN is set, one `gen_ai.chat` span in Sentry Agent Tracing.
* `agent_span()` / `tool_span()` wrap the agent run and each tool call.

Nothing here is required: without SENTRY_DSN only the local JSONL log is kept.
"""
from __future__ import annotations

import contextlib
import http.server
import json
import os
import threading
import time
from typing import Any

import httpx

try:  # optional dependency
    import sentry_sdk
    from sentry_sdk import traces as sentry_traces
    from sentry_sdk.consts import OP, SPANDATA
except Exception:  # pragma: no cover
    sentry_sdk = None

_ENABLED = False
_CURRENT_AGENT_SPAN: Any = None  # spans are created from tap threads too
LLM_CALLS: list[dict] = []
TOOL_CALLS: list[dict] = []
MAX_TEXT = 2000


def init_sentry() -> bool:
    global _ENABLED
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn or sentry_sdk is None:
        return False
    sentry_sdk.init(
        dsn=dsn,
        traces_sample_rate=1.0,
        environment=os.environ.get("SENTRY_ENVIRONMENT", "demo"),
        # Keep the trace about the agent: skip auto spans for SQLite/HTTP internals.
        auto_enabling_integrations=False,
        release="readycheck@0.1.0",
    )
    _ENABLED = True
    return True


def stage_of(body: dict) -> str:
    """Name the runtime stage that sent this request.

    Structured internal calls force a `submit_output` tool; its schema says which stage it is.
    Otherwise the first system prompt does."""
    for t in body.get("tools") or []:
        fn = t.get("function") or {}
        if fn.get("name") == "submit_output":
            params = fn.get("parameters") or {}
            props = set((params.get("properties") or {}).keys())
            if "items" in props and "UserMessageCandidateItem" in json.dumps(params.get("$defs") or {}):
                return "memory_extraction"
            if "satisfied" in props:
                return "closure_judge"
            if {"answer_mode", "time_sensitive"} & props:
                return "freshness_classifier"
            return "typed_output"
    msgs = body.get("messages") or []
    first = ""
    for m in msgs:
        if m.get("role") == "system":
            c = m.get("content")
            first = c if isinstance(c, str) else json.dumps(c)
            break
    low = first.lower()
    if "freshness-routing classifier" in low:
        return "freshness_classifier"
    if "repeated an identical successful tool batch" in low:
        return "loop_guard_final_answer"
    if "tool-calling contract" in low:
        return "agent_step"
    return "other"


@contextlib.contextmanager
def agent_span(name: str, model: str, prompt: str, session_id: str):
    global _CURRENT_AGENT_SPAN
    if not _ENABLED:
        yield None
        return
    attrs = {
        "sentry.op": OP.GEN_AI_INVOKE_AGENT,
        SPANDATA.GEN_AI_OPERATION_NAME: "invoke_agent",
        SPANDATA.GEN_AI_AGENT_NAME: name,
        SPANDATA.GEN_AI_REQUEST_MODEL: model,
        SPANDATA.GEN_AI_SYSTEM: "openminion",
        SPANDATA.GEN_AI_CONVERSATION_ID: session_id,
        SPANDATA.GEN_AI_INPUT_MESSAGES: json.dumps([{"role": "user", "content": prompt}]),
    }
    sentry_traces.new_trace()
    with sentry_traces.start_span(f"invoke_agent {name}", attributes=attrs) as span:
        _CURRENT_AGENT_SPAN = span
        try:
            yield span
        finally:
            _CURRENT_AGENT_SPAN = None


def _child(parent, name: str, attrs: dict, seconds: float, error: bool = False) -> None:
    end = time.time()
    clean = {k: v for k, v in attrs.items() if v is not None}
    span = sentry_traces.start_span(name, attributes=clean, parent_span=parent, active=False, start_timestamp=end - seconds)
    if error:
        try:
            span.status = "error"
        except Exception:
            span.set_attribute("readycheck.error", True)
    span.end(end_timestamp=end)


def record_tool(name: str, args: dict, result: Any, seconds: float, error: str | None = None) -> None:
    TOOL_CALLS.append({"tool": name, "args": args, "seconds": round(seconds, 3), "error": error})
    parent = _CURRENT_AGENT_SPAN
    if not _ENABLED or parent is None:
        return
    _child(parent, f"execute_tool {name}", {
        "sentry.op": OP.GEN_AI_EXECUTE_TOOL,
        SPANDATA.GEN_AI_OPERATION_NAME: "execute_tool",
        SPANDATA.GEN_AI_TOOL_NAME: name,
        SPANDATA.GEN_AI_TOOL_INPUT: json.dumps(args)[:MAX_TEXT],
        SPANDATA.GEN_AI_TOOL_OUTPUT: str(result)[:MAX_TEXT],
    }, seconds, error=bool(error))


_LIMIT_KEYS = ("maxLength", "minLength", "pattern", "maxItems", "minItems", "format")


def _strip_length_limits(node, in_properties: bool = False):
    if isinstance(node, dict):
        return {k: _strip_length_limits(v, k == "properties" and not in_properties) for k, v in node.items()
                if in_properties or k not in _LIMIT_KEYS}
    if isinstance(node, list):
        return [_strip_length_limits(v) for v in node]
    return node


def _sanitize_request(raw: bytes) -> bytes:
    """Workaround for llama-cpp-python: a JSON schema (response_format or tool parameters) with maxLength becomes a grammar
    nested deeper than 256 levels and crashes the server. Drop length, item-count and pattern limits (OpenMinion still
    validates the reply). Only active with READYCHECK_TAP_STRIP_MAXLEN=1."""
    if os.environ.get("READYCHECK_TAP_STRIP_MAXLEN") != "1" or not raw:
        return raw
    try:
        body = json.loads(raw)
    except ValueError:
        return raw
    changed = False
    if os.environ.get("READYCHECK_TAP_NO_THINK") == "1" and body.get("messages"):
        # Qwen3: switch off the thinking block, which otherwise eats the tool-call output on CPU.
        body["messages"] = [{"role": "system", "content": "/no_think"}] + list(body["messages"])
        changed = True
    for key in ("response_format", "tools"):
        if body.get(key):
            body[key] = _strip_length_limits(body[key])
            changed = True
    return json.dumps(body).encode() if changed else raw


class LLMTap:
    """Local OpenAI-compatible reverse proxy: 127.0.0.1:<port> -> upstream."""

    def __init__(self, upstream: str, port: int = 8081, log_path: str | None = None):
        self.upstream = upstream.rstrip("/")
        self.port = port
        self.log_path = log_path
        self._server: http.server.ThreadingHTTPServer | None = None

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def start(self) -> "LLMTap":
        tap = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _forward(self, method: str):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                raw = _sanitize_request(raw)
                path = self.path[3:] if self.path.startswith("/v1") else self.path
                url = tap.upstream + path
                headers = {"Content-Type": "application/json"}
                if self.headers.get("Authorization"):
                    headers["Authorization"] = self.headers["Authorization"]
                t0 = time.time()
                try:
                    with httpx.Client(timeout=900, trust_env=False) as c:
                        resp = c.request(method, url, content=raw, headers=headers)
                except httpx.HTTPError as exc:
                    msg = json.dumps({"error": {"message": f"upstream unavailable: {exc}"}}).encode()
                    self.send_response(502)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(msg)))
                    self.end_headers()
                    self.wfile.write(msg)
                    return
                dt = time.time() - t0
                if method == "POST" and path.endswith("/chat/completions"):
                    tap._record(raw, resp, dt)
                self.send_response(resp.status_code)
                self.send_header("Content-Type", resp.headers.get("content-type", "application/json"))
                self.send_header("Content-Length", str(len(resp.content)))
                self.end_headers()
                self.wfile.write(resp.content)

            def do_POST(self):
                self._forward("POST")

            def do_GET(self):
                self._forward("GET")

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()

    def _record(self, raw: bytes, resp: httpx.Response, seconds: float) -> None:
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            body = {}
        try:
            out = resp.json()
        except ValueError:
            out = {}
        usage = out.get("usage") or {}
        choice = (out.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        rec = {
            "stage": stage_of(body),
            "seconds": round(seconds, 2),
            "status": resp.status_code,
            "request_bytes": len(raw),
            "messages": len(body.get("messages") or []),
            "tools_offered": len(body.get("tools") or []),
            "input_tokens": usage.get("prompt_tokens"),
            "output_tokens": usage.get("completion_tokens"),
            "finish_reason": choice.get("finish_reason"),
            "native_tool_calls": [tc.get("function", {}).get("name") for tc in (msg.get("tool_calls") or [])],
            "reply_preview": (msg.get("content") or "")[:300],
        }
        LLM_CALLS.append(rec)
        if os.environ.get("READYCHECK_LIVE") == "1":
            out_desc = ",".join(rec["native_tool_calls"]) or "text"
            print(f"  model call #{len(LLM_CALLS):<2} {rec['stage']:<24} {rec['seconds']:>6.1f}s "
                  f"in={rec['input_tokens']} out={rec['output_tokens']} -> {out_desc}", flush=True)
        dump_dir = os.environ.get("READYCHECK_TAP_DUMP_DIR")
        if dump_dir:  # dev-only: full request/response bodies, to see what each runtime stage sends
            os.makedirs(dump_dir, exist_ok=True)
            with open(os.path.join(dump_dir, f"{len(LLM_CALLS):03d}-{rec['stage']}.json"), "w", encoding="utf-8") as fh:
                json.dump({"request": body, "response": out}, fh, indent=1)
        if self.log_path:
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
        parent = _CURRENT_AGENT_SPAN
        if not _ENABLED or parent is None:
            return
        _child(parent, f"chat {body.get('model', 'model')} [{rec['stage']}]", {
            "sentry.op": OP.GEN_AI_CHAT,
            SPANDATA.GEN_AI_OPERATION_NAME: "chat",
            SPANDATA.GEN_AI_REQUEST_MODEL: body.get("model"),
            SPANDATA.GEN_AI_RESPONSE_MODEL: out.get("model"),
            SPANDATA.GEN_AI_SYSTEM: "llama.cpp",
            SPANDATA.GEN_AI_USAGE_INPUT_TOKENS: usage.get("prompt_tokens"),
            SPANDATA.GEN_AI_USAGE_OUTPUT_TOKENS: usage.get("completion_tokens"),
            SPANDATA.GEN_AI_USAGE_TOTAL_TOKENS: usage.get("total_tokens"),
            SPANDATA.GEN_AI_RESPONSE_FINISH_REASONS: json.dumps([choice.get("finish_reason")]),
            SPANDATA.GEN_AI_REQUEST_AVAILABLE_TOOLS: json.dumps([t.get("function", {}).get("name") for t in body.get("tools") or []]),
            SPANDATA.GEN_AI_INPUT_MESSAGES: json.dumps(body.get("messages") or [])[-MAX_TEXT:],
            SPANDATA.GEN_AI_RESPONSE_TEXT: (msg.get("content") or "")[:MAX_TEXT],
            SPANDATA.GEN_AI_RESPONSE_TOOL_CALLS: json.dumps(msg.get("tool_calls"))[:MAX_TEXT] if rec["native_tool_calls"] else None,
            "readycheck.stage": rec["stage"],
            "readycheck.request_bytes": rec["request_bytes"],
        }, seconds, error=resp.status_code >= 400)
