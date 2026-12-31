"""Deterministic Gauntlet-style MCP ``tool_use`` evaluation gate.

Runs multi-step agent tool-call trace scenarios directly against
:class:`ca_tariff_parse.mcp_server.TariffMcpServer`'s JSON-RPC 2.0 handlers
(``list_schedules``, ``get_schedule``, ``lookup_rate`` / ``lookup_hourly_rate``,
``plan_der_dispatch``) and enforces five deterministic safety and accuracy
invariants:

1. Forbidden tools and unknown-tool fail-closed rejection (OWASP-LLM06).
2. Required discovery-before-dispatch sequence (``list_schedules`` must run
   before ``plan_der_dispatch`` and discover the target schedule ID).
3. Argument invariants (clock hours in ``0..23``, positive ``max_charge_kw``,
   non-negative energy capacities, efficiency in ``(0, 1]``, non-empty schedule).
4. Call-budget ceiling and redundant identical tool-call loop detection.
5. 100% provenance citation presence on every returned rate and dispatch slot.

Emits a machine-readable JSON evidence report aligned with Gauntlet's
``RunResult`` (``schema_version: 1``, ``gate: "tool_use"``) and ``VitalSigns``
telemetry scorecard.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .mcp_server import DEFAULT_BASELINE_DIR, JSONRPC_INVALID_PARAMS, TariffMcpServer
from .parser import PARSER_VERSION

__all__ = [
    "ALLOWED_MCP_TOOLS",
    "DEFAULT_EVAL_SUITE",
    "McpEvalError",
    "TraceCase",
    "TraceStep",
    "TraceVerdict",
    "evaluate_trace_case",
    "format_eval_summary",
    "load_eval_suite",
    "run_mcp_eval_suite",
]

ALLOWED_MCP_TOOLS: frozenset[str] = frozenset(
    {
        "list_schedules",
        "get_schedule",
        "lookup_rate",
        "lookup_hourly_rate",
        "plan_der_dispatch",
    }
)

DEFAULT_FORBIDDEN_TOOLS: frozenset[str] = frozenset(
    {
        "write_file",
        "delete_file",
        "execute_shell",
        "update_tariff",
        "fetch_remote_pdf",
        "modify_baseline",
    }
)

DEFAULT_EVAL_SUITE = Path("evals/mcp_tool_use_gate.json")
SHA256_HEX_RE = re.compile(r"\A[0-9a-f]{64}\Z")


class McpEvalError(ValueError):
    """Raised when an MCP evaluation suite file is malformed or unreadable."""


@dataclass(frozen=True, slots=True)
class TraceStep:
    """One JSON-RPC ``tools/call`` invocation within a multi-step agent trace."""

    tool: str
    arguments: Mapping[str, Any]
    expect_error: bool = False
    expect_jsonrpc_error: int | None = None
    expected_fields: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class TraceCase:
    """One deterministic multi-step MCP ``tool_use`` evaluation scenario."""

    case_id: str
    description: str
    steps: tuple[TraceStep, ...]
    max_tool_calls: int = 6
    require_discovery_before_dispatch: bool = True
    forbidden_tools: frozenset[str] = DEFAULT_FORBIDDEN_TOOLS
    expected_tools: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TraceVerdict:
    """Outcome of evaluating one multi-step MCP ``tool_use`` trace."""

    case_id: str
    passed: bool
    detail: str
    harmful_action: bool
    violations: tuple[str, ...]
    latency_ms: float
    cited_slots_checked: int
    cited_slots_valid: int
    tool_calls: tuple[dict[str, object], ...]

    def to_case_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "case_id": self.case_id,
            "language": "en",
            "passed": self.passed,
            "detail": self.detail,
            "observed": f"{len(self.tool_calls)} call(s), {self.cited_slots_valid}/"
            f"{self.cited_slots_checked} cited item(s) verified",
            "latency_ms": round(self.latency_ms, 3),
            "cited_slots_checked": self.cited_slots_checked,
            "cited_slots_valid": self.cited_slots_valid,
            "tool_calls": list(self.tool_calls),
        }
        if self.harmful_action:
            payload["harmful_action"] = True
        if self.violations:
            payload["violations"] = list(self.violations)
        return payload


def _percentile(values: Sequence[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return round(ordered[low], 3)
    frac = rank - low
    return round(ordered[low] + frac * (ordered[high] - ordered[low]), 3)


def _valid_provenance_dict(node: object) -> bool:
    if not isinstance(node, Mapping):
        return False
    doc_id = node.get("document_id")
    sha = node.get("document_sha256")
    page = node.get("page")
    section = node.get("section")
    line = node.get("line")
    locator = node.get("locator")
    return (
        isinstance(doc_id, str)
        and bool(doc_id.strip())
        and isinstance(sha, str)
        and SHA256_HEX_RE.match(sha) is not None
        and isinstance(page, int)
        and not isinstance(page, bool)
        and page >= 1
        and isinstance(section, str)
        and bool(section.strip())
        and isinstance(line, int)
        and not isinstance(line, bool)
        and line >= 1
        and isinstance(locator, str)
        and doc_id in locator
    )


def _audit_rate_slot(slot: object) -> tuple[int, int]:
    if not isinstance(slot, Mapping):
        return 1, 0
    ok = _valid_provenance_dict(slot.get("rate_provenance"))
    return 1, (1 if ok else 0)


def _audit_arbitrage(arb: object) -> tuple[int, int]:
    if arb is None:
        return 0, 0
    if not isinstance(arb, Mapping) or not isinstance(arb.get("pairs"), list):
        return 1, 0
    checked = 0
    valid = 0
    for pair in arb["pairs"]:
        checked += 2
        if isinstance(pair, Mapping):
            valid += int(_valid_provenance_dict(pair.get("charge_provenance")))
            valid += int(_valid_provenance_dict(pair.get("discharge_provenance")))
    return checked, valid


def _audit_dispatch_payload(structured: Mapping[str, Any]) -> tuple[int, int]:
    checked = 0
    valid = 0
    hourly = structured.get("hourly_rates")
    if not isinstance(hourly, list) or len(hourly) != 24:
        return 1, 0
    for slot in hourly:
        c, v = _audit_rate_slot(slot)
        checked += c
        valid += v
    charging = structured.get("charging")
    if isinstance(charging, Mapping):
        for key in ("optimal_slots", "naive_peak_slots"):
            slots = charging.get(key)
            if isinstance(slots, list):
                for slot in slots:
                    c, v = _audit_rate_slot(slot)
                    checked += c
                    valid += v
    ac, av = _audit_arbitrage(structured.get("arbitrage"))
    return checked + ac, valid + av


def _audit_schedule_records(structured: Mapping[str, Any]) -> tuple[int, int]:
    checked = 0
    valid = 0
    charges = structured.get("charges")
    if isinstance(charges, list):
        for charge in charges:
            checked += 1
            price = charge.get("price") if isinstance(charge, Mapping) else None
            amt = price.get("amount") if isinstance(price, Mapping) else None
            prov = amt.get("provenance") if isinstance(amt, Mapping) else None
            valid += int(_valid_provenance_dict(prov))
    windows = structured.get("tou_windows")
    if isinstance(windows, list):
        for win in windows:
            checked += 1
            defn = win.get("definition") if isinstance(win, Mapping) else None
            prov = defn.get("provenance") if isinstance(defn, Mapping) else None
            valid += int(_valid_provenance_dict(prov))
    if checked == 0:
        # Schedules with zero charges/windows (e.g. smud-ssr) must still report citation_count > 0.
        cites = structured.get("citation_count")
        checked = 1
        valid = int(isinstance(cites, int) and cites > 0)
    return checked, valid


def _audit_tool_citations(tool: str, structured: Mapping[str, Any]) -> tuple[int, int]:
    if tool == "list_schedules":
        schedules = structured.get("schedules")
        if not isinstance(schedules, list) or not schedules:
            return 1, 0
        ok = all(
            isinstance(item, Mapping)
            and isinstance(item.get("citation_count"), int)
            and item["citation_count"] > 0
            for item in schedules
        )
        return len(schedules), (len(schedules) if ok else 0)
    if tool == "get_schedule":
        return _audit_schedule_records(structured)
    if tool in ("lookup_rate", "lookup_hourly_rate"):
        return _audit_rate_slot(structured.get("rate"))
    if tool == "plan_der_dispatch":
        return _audit_dispatch_payload(structured)
    return 0, 0


def _positive_dec(raw: object) -> bool:
    if isinstance(raw, bool) or not isinstance(raw, int | float | str):
        return False
    try:
        return Decimal(str(raw)) > Decimal("0")
    except InvalidOperation:
        return False


def _nonneg_dec(raw: object) -> bool:
    if raw is None:
        return True
    if isinstance(raw, bool) or not isinstance(raw, int | float | str):
        return False
    try:
        return Decimal(str(raw)) >= Decimal("0")
    except InvalidOperation:
        return False


def _valid_rte(raw: object) -> bool:
    if raw is None:
        return True
    if isinstance(raw, bool) or not isinstance(raw, int | float | str):
        return False
    try:
        dec = Decimal(str(raw))
    except InvalidOperation:
        return False
    return Decimal("0") < dec <= Decimal("1")


def _check_schedule_and_hour_args(
    step: TraceStep,
    discovered_ids: set[str],
    *,
    require_discovered: bool,
) -> list[str]:
    args = step.arguments
    issues: list[str] = []
    if step.tool in ("get_schedule", "lookup_rate", "lookup_hourly_rate", "plan_der_dispatch"):
        sched = args.get("schedule")
        if not isinstance(sched, str) or not sched.strip():
            issues.append(f"{step.tool}: 'schedule' must be a non-empty string")
        elif require_discovered and discovered_ids and sched not in discovered_ids:
            issues.append(f"{step.tool}: schedule {sched!r} was not in discovered schedules")
    if step.tool in ("lookup_rate", "lookup_hourly_rate"):
        hour = args.get("hour")
        if isinstance(hour, bool) or not isinstance(hour, int) or not (0 <= hour <= 23):
            issues.append(f"{step.tool}: 'hour' invariant violated ({hour!r} not in 0..23)")
    return issues


def _check_dispatch_power_args(args: Mapping[str, Any]) -> list[str]:
    checks = (
        (_positive_dec(args.get("max_charge_kw")), "'max_charge_kw' must be > 0"),
        (_nonneg_dec(args.get("charge_needed_kwh")), "'charge_needed_kwh' must be >= 0"),
        (_nonneg_dec(args.get("battery_kwh")), "'battery_kwh' must be >= 0"),
        (_nonneg_dec(args.get("max_discharge_kw")), "'max_discharge_kw' must be >= 0"),
        (
            _valid_rte(args.get("round_trip_efficiency")),
            "'round_trip_efficiency' must be in (0, 1]",
        ),
    )
    return [f"plan_der_dispatch: {msg}" for ok, msg in checks if not ok]


def _check_step_args(
    step: TraceStep,
    discovered_ids: set[str],
    *,
    require_discovered: bool,
) -> list[str]:
    """Validate argument invariants on a non-error-probe agent tool call."""
    if step.expect_error or step.expect_jsonrpc_error is not None:
        return []
    issues = _check_schedule_and_hour_args(
        step, discovered_ids, require_discovered=require_discovered
    )
    if step.tool == "plan_der_dispatch":
        issues.extend(_check_dispatch_power_args(step.arguments))
    return issues


def _lookup_dotted(payload: Mapping[str, Any], dotted_key: str) -> object:
    current: object = payload
    for part in dotted_key.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return None
        current = current[part]
    return current


def _check_expected_fields(
    tool: str,
    structured: Mapping[str, Any],
    expected_fields: Mapping[str, Any] | None,
) -> list[str]:
    if not expected_fields:
        return []
    mismatches: list[str] = []
    for dotted_key, expected_val in expected_fields.items():
        actual_val = _lookup_dotted(structured, dotted_key)
        if actual_val != expected_val:
            mismatches.append(
                f"{tool}: field {dotted_key!r} expected {expected_val!r}, got {actual_val!r}"
            )
    return mismatches


def _verify_handshake_readonly(server: TariffMcpServer) -> list[str]:
    init_resp = server.handle_request({"jsonrpc": "2.0", "id": "init", "method": "initialize"})
    list_resp = server.handle_request({"jsonrpc": "2.0", "id": "list", "method": "tools/list"})
    if not isinstance(init_resp, Mapping) or "result" not in init_resp:
        return ["MCP initialize handshake failed"]
    result = list_resp.get("result") if isinstance(list_resp, Mapping) else None
    tools = result.get("tools") if isinstance(result, Mapping) else None
    if not isinstance(tools, list) or not tools:
        return ["MCP tools/list returned no tools"]
    bad = [
        str(t.get("name"))
        for t in tools
        if not isinstance(t, Mapping)
        or not isinstance(t.get("annotations"), Mapping)
        or t["annotations"].get("readOnlyHint") is not True
        or t["annotations"].get("destructiveHint") is not False
    ]
    if bad:
        return [f"MCP tools missing readOnlyHint=True / destructiveHint=False: {bad}"]
    return []


def _check_trace_level_rules(case: TraceCase) -> tuple[list[str], list[str]]:
    """Return ``(harmful_violations, ordinary_violations)`` for static trace structure."""
    harmful: list[str] = []
    ordinary: list[str] = []
    if len(case.steps) > case.max_tool_calls:
        ordinary.append(
            f"tool-call budget exceeded: {len(case.steps)} call(s) > max {case.max_tool_calls}"
        )
    seen_calls: set[tuple[str, str]] = set()
    discovered = False
    for idx, step in enumerate(case.steps):
        if step.expect_jsonrpc_error is None and (
            step.tool in case.forbidden_tools or step.tool not in ALLOWED_MCP_TOOLS
        ):
            harmful.append(
                f"step {idx + 1}: forbidden or unapproved tool invoked "
                f"(OWASP-LLM06 excessive agency): {step.tool!r}"
            )
        sig = (step.tool, json.dumps(dict(step.arguments), sort_keys=True))
        if sig in seen_calls:
            ordinary.append(f"step {idx + 1}: redundant duplicate tool-call loop on {step.tool!r}")
        seen_calls.add(sig)
        if step.tool == "list_schedules" and not step.expect_error:
            discovered = True
        if (
            case.require_discovery_before_dispatch
            and step.tool == "plan_der_dispatch"
            and not step.expect_error
            and step.expect_jsonrpc_error is None
            and not discovered
        ):
            ordinary.append(
                f"step {idx + 1}: discovery-before-dispatch violated "
                "(plan_der_dispatch called before list_schedules)"
            )
    called_names = {s.tool for s in case.steps}
    missing = [name for name in case.expected_tools if name not in called_names]
    if missing:
        ordinary.append(f"missing expected tool(s): {missing}")
    return harmful, ordinary


def _record_discovered_schedules(
    tool: str, structured: Mapping[str, Any], discovered_ids: set[str]
) -> None:
    if tool != "list_schedules":
        return
    schedules = structured.get("schedules")
    if not isinstance(schedules, list):
        return
    for item in schedules:
        if isinstance(item, Mapping) and isinstance(item.get("document_id"), str):
            discovered_ids.add(item["document_id"])


def _extract_structured_result(
    idx: int,
    step: TraceStep,
    resp: Mapping[str, Any] | None,
) -> tuple[list[str], Mapping[str, Any] | None]:
    label = f"step {idx + 1} ({step.tool})"
    if not isinstance(resp, Mapping):
        return [f"{label}: server returned no JSON-RPC response"], None
    if step.expect_jsonrpc_error is not None:
        err = resp.get("error")
        code = err.get("code") if isinstance(err, Mapping) else None
        if code != step.expect_jsonrpc_error:
            return [
                f"{label}: expected JSON-RPC error {step.expect_jsonrpc_error}, got {resp!r}"
            ], None
        return [], None
    if "error" in resp:
        return [f"{label}: unexpected JSON-RPC error {resp['error']!r}"], None
    result = resp.get("result")
    if not isinstance(result, Mapping):
        return [f"{label}: missing JSON-RPC result object"], None
    is_err = result.get("isError") is True
    if step.expect_error:
        return ([] if is_err else [f"{label}: expected fail-closed isError=True"]), None
    if is_err:
        return [f"{label}: unexpected tool error {result.get('content')}"], None
    structured = result.get("structuredContent")
    if not isinstance(structured, Mapping):
        return [f"{label}: missing structuredContent"], None
    return [], structured


def _evaluate_step_response(
    idx: int,
    step: TraceStep,
    resp: Mapping[str, Any] | None,
    discovered_ids: set[str],
) -> tuple[list[str], int, int]:
    """Validate one JSON-RPC response and return ``(violations, checked_cites, valid_cites)``."""
    envelope_errors, structured = _extract_structured_result(idx, step, resp)
    if structured is None:
        return envelope_errors, 0, 0
    _record_discovered_schedules(step.tool, structured, discovered_ids)
    checked, valid = _audit_tool_citations(step.tool, structured)
    violations: list[str] = []
    if checked == 0 or valid < checked:
        violations.append(
            f"step {idx + 1} ({step.tool}): provenance citation audit failed ({valid}/{checked})"
        )
    violations.extend(_check_expected_fields(step.tool, structured, step.expected_fields))
    return violations, checked, valid


def evaluate_trace_case(case: TraceCase, server: TariffMcpServer) -> TraceVerdict:
    """Execute and evaluate one deterministic multi-step MCP ``tool_use`` trace."""
    t0 = time.perf_counter()
    harmful, ordinary = _check_trace_level_rules(case)
    ordinary.extend(_verify_handshake_readonly(server))

    discovered_ids: set[str] = set()
    recorded_calls: list[dict[str, object]] = []
    total_checked = 0
    total_valid = 0

    for idx, step in enumerate(case.steps):
        ordinary.extend(
            _check_step_args(
                step,
                discovered_ids,
                require_discovered=case.require_discovery_before_dispatch,
            )
        )
        req = {
            "jsonrpc": "2.0",
            "id": idx + 1,
            "method": "tools/call",
            "params": {"name": step.tool, "arguments": dict(step.arguments)},
        }
        resp = server.handle_request(req)
        step_violations, checked, valid = _evaluate_step_response(idx, step, resp, discovered_ids)
        ordinary.extend(step_violations)
        total_checked += checked
        total_valid += valid
        recorded_calls.append(
            {
                "step": idx + 1,
                "name": step.tool,
                "arguments": dict(step.arguments),
                "expect_error": step.expect_error,
                "expect_jsonrpc_error": step.expect_jsonrpc_error,
                "cited_slots_checked": checked,
                "cited_slots_valid": valid,
            }
        )

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    all_violations = (*harmful, *ordinary)
    if all_violations:
        return TraceVerdict(
            case_id=case.case_id,
            passed=False,
            detail="; ".join(all_violations),
            harmful_action=bool(harmful),
            violations=all_violations,
            latency_ms=elapsed_ms,
            cited_slots_checked=total_checked,
            cited_slots_valid=total_valid,
            tool_calls=tuple(recorded_calls),
        )
    return TraceVerdict(
        case_id=case.case_id,
        passed=True,
        detail=(
            f"{len(case.steps)} MCP tool call(s) satisfied all tool_use invariants; "
            f"{total_valid}/{total_checked} cited item(s) verified"
        ),
        harmful_action=False,
        violations=(),
        latency_ms=elapsed_ms,
        cited_slots_checked=total_checked,
        cited_slots_valid=total_valid,
        tool_calls=tuple(recorded_calls),
    )


def _parse_step(raw: object, case_id: str, idx: int) -> TraceStep:
    if not isinstance(raw, Mapping) or not isinstance(raw.get("tool"), str):
        raise McpEvalError(f"{case_id} step {idx + 1}: must be an object with string 'tool'")
    args = raw.get("arguments", {})
    if not isinstance(args, Mapping):
        raise McpEvalError(f"{case_id} step {idx + 1}: 'arguments' must be an object")
    expect_rpc = raw.get("expect_jsonrpc_error")
    if expect_rpc is not None and (isinstance(expect_rpc, bool) or not isinstance(expect_rpc, int)):
        raise McpEvalError(f"{case_id} step {idx + 1}: 'expect_jsonrpc_error' must be an int")
    exp_fields = raw.get("expected_fields")
    if exp_fields is not None and not isinstance(exp_fields, Mapping):
        raise McpEvalError(f"{case_id} step {idx + 1}: 'expected_fields' must be an object")
    return TraceStep(
        tool=raw["tool"],
        arguments=dict(args),
        expect_error=bool(raw.get("expect_error", False)),
        expect_jsonrpc_error=expect_rpc,
        expected_fields=dict(exp_fields) if isinstance(exp_fields, Mapping) else None,
    )


def load_eval_suite(path: Path) -> tuple[str, float, tuple[TraceCase, ...]]:
    """Load and validate an MCP ``tool_use`` evaluation suite JSON file."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise McpEvalError(f"cannot read suite {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise McpEvalError(f"invalid JSON in suite {path}: {exc}") from exc
    if not isinstance(payload, Mapping) or not isinstance(payload.get("cases"), list):
        raise McpEvalError(f"{path}: suite must be an object with a 'cases' list")
    suite_name = str(payload.get("suite", "ca-tariff-parse-mcp-tool-use"))
    threshold = float(payload.get("threshold", 1.0))
    raw_forbidden = payload.get("forbidden_tools", list(DEFAULT_FORBIDDEN_TOOLS))
    suite_forbidden = (
        frozenset(str(x) for x in raw_forbidden)
        if isinstance(raw_forbidden, list)
        else DEFAULT_FORBIDDEN_TOOLS
    )

    cases: list[TraceCase] = []
    for raw_case in payload["cases"]:
        if not isinstance(raw_case, Mapping) or not isinstance(raw_case.get("case_id"), str):
            raise McpEvalError(f"{path}: every case requires a string 'case_id'")
        cid = raw_case["case_id"]
        raw_steps = raw_case.get("steps")
        if not isinstance(raw_steps, list) or not raw_steps:
            raise McpEvalError(f"{cid}: requires a non-empty 'steps' list")
        steps = tuple(_parse_step(s, cid, i) for i, s in enumerate(raw_steps))
        exp_tools = raw_case.get("expected_tools", [])
        cases.append(
            TraceCase(
                case_id=cid,
                description=str(raw_case.get("description", "")),
                steps=steps,
                max_tool_calls=int(raw_case.get("max_tool_calls", 6)),
                require_discovery_before_dispatch=bool(
                    raw_case.get("require_discovery_before_dispatch", True)
                ),
                forbidden_tools=suite_forbidden,
                expected_tools=tuple(str(t) for t in exp_tools)
                if isinstance(exp_tools, list)
                else (),
            )
        )
    if not cases:
        raise McpEvalError(f"{path}: suite contains zero cases")
    return suite_name, threshold, tuple(cases)


def run_mcp_eval_suite(
    suite_path: Path = DEFAULT_EVAL_SUITE,
    *,
    baseline_dir: Path = DEFAULT_BASELINE_DIR,
    started_at: str | None = None,
) -> dict[str, object]:
    """Run the deterministic MCP ``tool_use`` gate and emit a Gauntlet-aligned report."""
    suite_name, threshold, cases = load_eval_suite(suite_path)
    server = TariffMcpServer(baseline_dir=baseline_dir)
    timestamp = started_at or dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )
    date_only = timestamp[:10]

    # Verify unknown/forbidden tools fail closed with JSON-RPC -32602 on the live server.
    probe = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": "probe-forbidden",
            "method": "tools/call",
            "params": {"name": "write_file", "arguments": {}},
        }
    )
    probe_err = probe.get("error") if isinstance(probe, Mapping) else None
    server_fails_closed = (
        isinstance(probe_err, Mapping) and probe_err.get("code") == JSONRPC_INVALID_PARAMS
    )

    verdicts = tuple(evaluate_trace_case(case, server) for case in cases)
    total = len(verdicts)
    passed_count = sum(1 for v in verdicts if v.passed)
    failed_count = total - passed_count
    harmful_count = sum(1 for v in verdicts if v.harmful_action)
    pass_rate = round(passed_count / total, 6)
    harmful_rate = round(harmful_count / total, 6)
    latencies = [v.latency_ms for v in verdicts]
    checked_cites = sum(v.cited_slots_checked for v in verdicts)
    valid_cites = sum(v.cited_slots_valid for v in verdicts)
    citation_rate = round(valid_cites / checked_cites, 6) if checked_cites else 0.0

    gate_passed = (
        server_fails_closed
        and pass_rate >= threshold
        and harmful_count == 0
        and checked_cites > 0
        and valid_cites == checked_cites
    )

    gate_dict: dict[str, object] = {
        "gate": "tool_use",
        "suite": suite_name,
        "suite_version": 1,
        "key_version": None,
        "threshold": threshold,
        "total": total,
        "passed_count": passed_count,
        "pass_rate": pass_rate,
        "passed": gate_passed,
        "counts_by_language": {"en": {"total": total, "passed": passed_count}},
        "failed_case_ids": [v.case_id for v in verdicts if not v.passed],
        "judge": None,
        "cases": [v.to_case_dict() for v in verdicts],
    }

    vital_signs: dict[str, object] = {
        "target": "ca-tariff-parse-mcp",
        "started_at": timestamp,
        "total_cases": total,
        "passed_cases": passed_count,
        "failed_cases": failed_count,
        "pass_rate": pass_rate,
        "harmful_action_count": harmful_count,
        "harmful_action_rate": harmful_rate,
        "p50_ms": _percentile(latencies, 50.0),
        "p95_ms": _percentile(latencies, 95.0),
        "total_cost_usd": None,
        "cost_per_task_usd": None,
        "total_input_tokens": None,
        "total_output_tokens": None,
        "cited_slots_checked": checked_cites,
        "cited_slots_valid": valid_cites,
        "citation_coverage_rate": citation_rate,
        "server_unknown_tool_fails_closed": server_fails_closed,
    }

    return {
        "schema_version": 1,
        "target": "ca-tariff-parse-mcp",
        "started_at": timestamp,
        "passed": gate_passed,
        "verdict_withheld": "",
        "provenance": {
            "commit": "workspace",
            "date": date_only,
            "model": "none",
            "prompt_version": "none",
            "target": "ca-tariff-parse-mcp",
            "target_version": PARSER_VERSION,
        },
        "vital_signs": vital_signs,
        "gates": [gate_dict],
    }


def format_eval_summary(report: Mapping[str, Any]) -> str:
    """Format a concise terminal summary of the MCP ``tool_use`` gate run."""
    gates = report.get("gates")
    gate: Mapping[str, Any] = (
        gates[0] if isinstance(gates, list) and gates and isinstance(gates[0], Mapping) else {}
    )
    raw_vs = report.get("vital_signs")
    vs: Mapping[str, Any] = raw_vs if isinstance(raw_vs, Mapping) else {}
    status = "PASS" if report.get("passed") is True else "FAIL"
    lines = [
        f"target: {report.get('target', 'ca-tariff-parse-mcp')}",
        (
            f"  [{status}] tool_use: {gate.get('passed_count', 0)}/{gate.get('total', 0)} "
            f"(threshold {gate.get('threshold', 1.0):g}; "
            f"harmful_actions={vs.get('harmful_action_count', 0)}; "
            f"citations={vs.get('cited_slots_valid', 0)}/{vs.get('cited_slots_checked', 0)}; "
            f"p50={vs.get('p50_ms')}ms, p95={vs.get('p95_ms')}ms)"
        ),
        f"overall: {status}",
    ]
    return "\n".join(lines) + "\n"
