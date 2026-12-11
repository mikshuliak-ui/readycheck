#!/usr/bin/env bash
# The demo shown in the video: review the deliberately broken sample, save a report (approval), ask a follow-up.
set -euo pipefail
export OPENAI_COMPATIBLE_API_KEY="${OPENAI_COMPATIBLE_API_KEY:-not-needed-for-local}"
python -m readycheck examples/sample-submission \
  --save \
  --followup "Which single fix matters most before submitting, and why?" \
  --json-log runs/demo-run.json
