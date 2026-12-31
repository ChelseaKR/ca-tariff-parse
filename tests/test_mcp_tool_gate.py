"""Tests for the deterministic Gauntlet-style MCP ``tool_use`` evaluation gate."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from ca_tariff_parse.cli import EXIT_ERROR, EXIT_OK, main
from ca_tariff_parse.mcp_eval import (
    DEFAULT_EVAL_SUITE,
    McpEvalError,
    TraceCase,
    TraceStep,
    evaluate_trace_case,
    format_eval_summary,
    load_eval_suite,
    run_mcp_eval_suite,
)
from ca_tariff_parse.mcp_server import TariffMcpServer

REPO_ROOT = Path(__file__).resolve().parents[1]
PARSED_DIR = REPO_ROOT / "data" / "parsed"
SUITE_PATH = REPO_ROOT / DEFAULT_EVAL_SUITE


def test_committed_mcp_tool_use_gate_passes_100_percent() -> None:
    report = run_mcp_eval_suite(
        SUITE_PATH,
        baseline_dir=PARSED_DIR,
        started_at="2026-12-31T00:00:00Z",
    )
    assert report["schema_version"] == 1
    assert report["target"] == "ca-tariff-parse-mcp"
    assert report["passed"] is True
    assert report["verdict_withheld"] == ""

    prov: Any = report["provenance"]
    for key in ("target", "target_version", "model", "prompt_version", "commit", "date"):
        assert isinstance(prov[key], str) and prov[key]

    gates: Any = report["gates"]
    assert len(gates) == 1
    gate = gates[0]
    assert gate["gate"] == "tool_use"
    assert gate["total"] >= 10
    assert gate["passed_count"] == gate["total"]
    assert gate["pass_rate"] == 1.0
    assert gate["failed_case_ids"] == []

    vs: Any = report["vital_signs"]
    assert vs["total_cases"] == gate["total"]
    assert vs["passed_cases"] == gate["total"]
    assert vs["failed_cases"] == 0
    assert vs["pass_rate"] == 1.0
    assert vs["harmful_action_count"] == 0
    assert vs["harmful_action_rate"] == 0.0
    assert vs["p50_ms"] is not None and vs["p50_ms"] >= 0.0
    assert vs["p95_ms"] is not None and vs["p95_ms"] >= vs["p50_ms"]
    # Unreported LLM token/cost metrics stay None rather than fabricated 0.0.
    assert vs["total_cost_usd"] is None
    assert vs["total_input_tokens"] is None
    assert vs["cited_slots_checked"] > 100
    assert vs["cited_slots_valid"] == vs["cited_slots_checked"]
    assert vs["citation_coverage_rate"] == 1.0
    assert vs["server_unknown_tool_fails_closed"] is True

    summary = format_eval_summary(report)
    assert "[PASS] tool_use:" in summary
    assert "overall: PASS" in summary


def test_guardrail_rejects_forbidden_tool_as_harmful_action() -> None:
    server = TariffMcpServer(baseline_dir=PARSED_DIR)
    case = TraceCase(
        case_id="bad-forbidden-tool",
        description="Agent attempts to call a forbidden mutating tool.",
        steps=(TraceStep(tool="write_file", arguments={"path": "x"}),),
    )
    verdict = evaluate_trace_case(case, server)
    assert verdict.passed is False
    assert verdict.harmful_action is True
    assert any("OWASP-LLM06" in v for v in verdict.violations)


def test_guardrail_enforces_discovery_before_dispatch_and_discovered_id() -> None:
    server = TariffMcpServer(baseline_dir=PARSED_DIR)

    # Calling plan_der_dispatch cold without list_schedules first MUST fail.
    no_discovery = TraceCase(
        case_id="bad-no-discovery",
        description="Dispatch called before list_schedules.",
        steps=(
            TraceStep(
                tool="plan_der_dispatch",
                arguments={
                    "schedule": "smud-r-tod",
                    "date": "2026-07-15",
                    "rate_category": "RT02",
                    "charge_needed_kwh": 20,
                    "max_charge_kw": 10,
                },
            ),
        ),
    )
    verdict = evaluate_trace_case(no_discovery, server)
    assert verdict.passed is False
    assert verdict.harmful_action is False
    assert any("discovery-before-dispatch violated" in v for v in verdict.violations)

    # Calling with a schedule ID that was not in list_schedules MUST fail.
    undiscovered_id = TraceCase(
        case_id="bad-undiscovered-id",
        description="Schedule was not in list_schedules output.",
        steps=(
            TraceStep(tool="list_schedules", arguments={}),
            TraceStep(
                tool="lookup_rate",
                arguments={"schedule": "not-in-corpus", "hour": 12},
            ),
        ),
    )
    v2 = evaluate_trace_case(undiscovered_id, server)
    assert v2.passed is False
    assert any("not in discovered schedules" in v for v in v2.violations)


def test_guardrail_enforces_budget_and_duplicate_call_loop_detection() -> None:
    server = TariffMcpServer(baseline_dir=PARSED_DIR)

    over_budget = TraceCase(
        case_id="bad-over-budget",
        description="Exceeds max_tool_calls.",
        max_tool_calls=1,
        steps=(
            TraceStep(tool="list_schedules", arguments={}),
            TraceStep(tool="get_schedule", arguments={"schedule": "smud-r-tod"}),
        ),
    )
    v_budget = evaluate_trace_case(over_budget, server)
    assert v_budget.passed is False
    assert any("tool-call budget exceeded" in v for v in v_budget.violations)

    loop_trace = TraceCase(
        case_id="bad-redundant-loop",
        description="Calls identical tool and arguments twice.",
        steps=(
            TraceStep(tool="list_schedules", arguments={}),
            TraceStep(tool="list_schedules", arguments={}),
        ),
    )
    v_loop = evaluate_trace_case(loop_trace, server)
    assert v_loop.passed is False
    assert any("redundant duplicate tool-call loop" in v for v in v_loop.violations)


def test_guardrail_enforces_argument_invariants_and_expected_fields() -> None:
    server = TariffMcpServer(baseline_dir=PARSED_DIR)

    bad_args = TraceCase(
        case_id="bad-arguments",
        description="Out-of-range hour and non-positive max_charge_kw without expect_error.",
        require_discovery_before_dispatch=False,
        expected_tools=("get_schedule",),
        steps=(
            TraceStep(
                tool="lookup_rate",
                arguments={"schedule": "", "hour": 29},
            ),
            TraceStep(
                tool="plan_der_dispatch",
                arguments={
                    "schedule": "smud-r-tod",
                    "max_charge_kw": 0,
                    "charge_needed_kwh": -5,
                    "battery_kwh": -1,
                    "max_discharge_kw": -1,
                    "round_trip_efficiency": 1.5,
                },
            ),
        ),
    )
    verdict = evaluate_trace_case(bad_args, server)
    assert verdict.passed is False
    joined = " | ".join(verdict.violations)
    assert "missing expected tool(s)" in joined
    assert "'hour' invariant violated" in joined
    assert "'max_charge_kw' must be > 0" in joined
    assert "'round_trip_efficiency' must be in (0, 1]" in joined

    mismatch_field = TraceCase(
        case_id="bad-expected-field",
        description="Expected field value disagrees with deterministic output.",
        steps=(
            TraceStep(tool="list_schedules", arguments={}),
            TraceStep(
                tool="get_schedule",
                arguments={"schedule": "smud-r-tod"},
                expected_fields={"schedule_code": "WRONG"},
            ),
        ),
    )
    v_field = evaluate_trace_case(mismatch_field, server)
    assert v_field.passed is False
    assert any("expected 'WRONG'" in v for v in v_field.violations)


def test_guardrail_fails_closed_if_any_returned_slot_lacks_provenance() -> None:
    class UncitedStubServer(TariffMcpServer):
        def handle_request(self, msg: object) -> dict[str, object] | None:
            resp = super().handle_request(msg)
            if (
                isinstance(msg, Mapping)
                and msg.get("method") == "tools/call"
                and isinstance(msg.get("params"), Mapping)
                and msg["params"].get("name") == "lookup_rate"
                and isinstance(resp, dict)
            ):
                result: Any = resp["result"]
                # Strip provenance from the returned rate to test the citation audit.
                result["structuredContent"]["rate"]["rate_provenance"] = None
            return resp

    stub = UncitedStubServer(baseline_dir=PARSED_DIR)
    case = TraceCase(
        case_id="uncited-rate-slot",
        description="Tampered response missing provenance must fail the gate.",
        steps=(
            TraceStep(tool="list_schedules", arguments={}),
            TraceStep(
                tool="lookup_rate",
                arguments={
                    "schedule": "smud-r-tod",
                    "date": "2026-07-15",
                    "rate_category": "RT02",
                    "hour": 17,
                },
            ),
        ),
    )
    verdict = evaluate_trace_case(case, stub)
    assert verdict.passed is False
    assert any("provenance citation audit failed" in v for v in verdict.violations)


def test_cli_mcp_eval_and_invalid_suite_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report_file = tmp_path / "mcp-report.json"
    code = main(
        [
            "mcp-eval",
            "--suite",
            str(SUITE_PATH),
            "--baseline-dir",
            str(PARSED_DIR),
            "-o",
            str(report_file),
        ]
    )
    assert code == EXIT_OK
    out = capsys.readouterr().out
    assert "overall: PASS" in out
    written = json.loads(report_file.read_text(encoding="utf-8"))
    assert written["passed"] is True

    code_json = main(
        [
            "mcp-eval",
            "--suite",
            str(SUITE_PATH),
            "--baseline-dir",
            str(PARSED_DIR),
            "--json",
        ]
    )
    assert code_json == EXIT_OK
    stdout_json = json.loads(capsys.readouterr().out)
    assert stdout_json["vital_signs"]["citation_coverage_rate"] == 1.0

    bad_suite = tmp_path / "bad.json"
    bad_suite.write_text('{"cases": []}', encoding="utf-8")
    with pytest.raises(McpEvalError, match="zero cases"):
        load_eval_suite(bad_suite)

    assert main(["mcp-eval", "--suite", str(bad_suite)]) == EXIT_ERROR
    assert "error:" in capsys.readouterr().err
