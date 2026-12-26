---
name: sanmou-advisor-golden-replay
description: Check Sanmou Advisor fixture recommendations against the golden manifest, investigate drift or smoke-test the local Desktop Advisor renderer in mock mode. Excludes live game observation and demonstration replay.
---

# Sanmou Advisor golden replay

Run the relevant checks from the repository root with the project Python dependencies.

## Compare recommendations

Call QA MCP `advisor_golden_replay_status` with `include_fixture_results=true` against the intended workspace. When unavailable or pointed at a different checkout, use its implementation locally.

```bash
PYTHONPATH=packages/qa-agent/src:packages/sanmou-common/src python3 - <<'PY'
from pathlib import Path
from qa_agent.mcp_server.advisor_tools import AdvisorReplayTools

report = AdvisorReplayTools(workspace_root=Path.cwd()).golden_replay_status()
gate = report["architecture_iteration_closure_gate"]
print(report["status"], "compared", len(report["results"]), "of", report["fixture_count"])
for item in report["failures"]:
    print(item["fixture"], item["expected_action_type"], item["actual_action_type"])
print("attention", [item["code"] for item in report["attention_reasons"]])
print("ready", gate["ready"], "blockers", gate["blocking_codes"])
PY
```

Report mismatches, missing comparisons and readiness separately. A passing test of the status handler can still assert `attention` and `ready=false`. Do not change expectations to hide drift.

Use `advisor_fixture_eval` to inspect one mismatch. For the raw selector output, substitute the fixture path below and compare against `packages/pioneer-agent/tests/golden/advisor_fixture_expectations.json`.

```bash
PYTHONPATH=packages/pioneer-agent/src:packages/sanmou-common/src \
  python3 -m pioneer_agent.app.replay_fixture --fixture tests/fixtures/chapter_claimable_state.json
```

## Local UI smoke

For UI checks only, start these in separate terminals. Keep the renderer’s Mock option enabled because it overrides the API default.

```bash
TASK_TMPDIR="$(mktemp -d)" && \
  PYTHONPATH=packages/pioneer-agent/src:packages/sanmou-common/src \
  python3 -m pioneer_agent.app.advisor_api --host 127.0.0.1 --port 8765 --mock --data-dir "$TASK_TMPDIR"
```

```bash
npm --prefix apps/sanmou-advisor-desktop run dev:vite
```

Follow the [browser checklist](../../../docs/runbooks/advisor-browser-smoke.md) on the actual local Vite URL. Upload the approved fixture `packages/pioneer-agent/tests/fixtures/screenshots/android/team_snapshot/20260514-team-panel.png`. Check API status, preview, recommendation, confidence, evidence, risk or degraded state, history and chat. Report skipped or failed steps independently. Mock reports verify the UI path only.
