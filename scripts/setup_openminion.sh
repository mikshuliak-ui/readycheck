#!/usr/bin/env bash
# Point OpenMinion at ReadyCheck's LLM tap (:8081), which forwards to the model server (:8080).
set -euo pipefail
export OPENAI_COMPATIBLE_API_KEY="${OPENAI_COMPATIBLE_API_KEY:-not-needed-for-local}"
openminion setup --no-chat \
  --provider custom-openai-compatible \
  --base-url "${READYCHECK_BASE_URL:-http://127.0.0.1:8081/v1}" \
  --model "${READYCHECK_MODEL:-local-model}"
# CPU-friendly settings: long provider timeout (no retries of still-running calls), no memory extraction call.
python - <<'PY'
import json, pathlib
for p in [pathlib.Path(".openminion/agents.json"), pathlib.Path.home() / ".openminion/agents.json"]:
    if p.exists():
        c = json.loads(p.read_text())
        c["providers"]["openai"]["timeout_seconds"] = 1200
        c["runtime"]["brain_turn_timeout_seconds"] = 5400
        c["runtime"]["chat_turn_timeout_seconds"] = 5400.0
        c["runtime"]["memory_enabled"] = False
        p.write_text(json.dumps(c, indent=2))
        print("tuned", p)
PY
echo "OpenMinion config: ${HOME}/.openminion/agents.json"
