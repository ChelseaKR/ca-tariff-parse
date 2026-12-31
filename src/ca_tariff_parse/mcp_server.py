"""Zero-dependency read-only MCP server over stdio (JSON-RPC 2.0).

Exposes parsed California electricity tariff schedules and the deterministic
DER/EV dispatch calculator to LLM clients over newline-delimited JSON-RPC 2.0,
using only the Python standard library.

All tools are strictly read-only and fail closed on unknown schedules, missing
rates, or ambiguous parameters.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, TextIO

from .dispatch import (
    DerProfile,
    DispatchError,
    format_dispatch_summary,
    lookup_hourly_rate,
    plan_dispatch,
)
from .loader import load as load_parse
from .model import DISCLAIMER, ParsedSchedule, ProvenanceError, SchemaError
from .parser import PARSER_VERSION

__all__ = [
    "DEFAULT_BASELINE_DIR",
    "MCP_PROTOCOL_VERSION",
    "TOOLS",
    "TariffMcpServer",
    "handle_request",
    "serve_stdio",
]

MCP_PROTOCOL_VERSION = "2024-11-05"
DEFAULT_BASELINE_DIR = Path("data/parsed")

JSONRPC_PARSE_ERROR = -32700
JSONRPC_INVALID_REQUEST = -32600
JSONRPC_METHOD_NOT_FOUND = -32601
JSONRPC_INVALID_PARAMS = -32602

TOOLS: tuple[dict[str, object], ...] = (
    {
        "name": "list_schedules",
        "description": (
            "List available parsed California electricity tariff schedules and baselines "
            "with utility, schedule code, effective date, and citation count."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "get_schedule",
        "description": (
            "Return structured metadata, coverage, disambiguation keys (rate categories, "
            "charge groups, effective dates, seasons), and cited charges, TOU windows, and "
            "holidays for one parsed tariff schedule. Fails closed if the schedule is unknown."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["schedule"],
            "properties": {
                "schedule": {
                    "type": "string",
                    "description": "Schedule document_id (e.g. 'smud-r-tod') or JSON file path.",
                },
            },
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "lookup_rate",
        "description": (
            "Return the exact cited $/kWh electricity rate and TOU period metadata for a "
            "given parsed schedule, season or ISO date, day type, and clock hour (0-23). "
            "Fails closed if the schedule, season, period, or rate is missing or ambiguous."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["schedule", "hour"],
            "properties": {
                "schedule": {
                    "type": "string",
                    "description": "Schedule document_id (e.g. 'smud-r-tod') or JSON file path.",
                },
                "hour": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 23,
                    "description": "Clock hour 0..23 (0 = 00:00-01:00, 17 = 17:00-18:00).",
                },
                "season": {
                    "type": "string",
                    "description": "Season name (e.g. 'Summer', 'Non-Summer', 'Winter').",
                },
                "date": {
                    "type": "string",
                    "description": (
                        "ISO date YYYY-MM-DD used to resolve season, holiday, and effective rate."
                    ),
                },
                "day_type": {
                    "type": "string",
                    "enum": ["weekday", "weekend"],
                    "description": "Day type ('weekday' or 'weekend').",
                },
                "rate_category": {
                    "type": "string",
                    "description": "Optional rate category code (e.g. 'RT02', 'RF01').",
                },
                "effective_from": {
                    "type": "string",
                    "description": "Optional effective date label (e.g. 'January 1, 2026').",
                },
                "group": {
                    "type": "string",
                    "description": "Optional charge group heading for unbundled schedules.",
                },
            },
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
    {
        "name": "plan_der_dispatch",
        "description": (
            "Run the deterministic EV/battery dispatch calculator on a parsed tariff schedule. "
            "Returns optimal lowest-cost charging hours, naive peak charging cost comparison, "
            "exact dollar savings, optional battery arbitrage pairs, and verbatim tariff citations."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["schedule", "max_charge_kw"],
            "properties": {
                "schedule": {
                    "type": "string",
                    "description": "Schedule document_id (e.g. 'smud-r-tod') or JSON file path.",
                },
                "max_charge_kw": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "description": "Maximum charging power in kW.",
                },
                "charge_needed_kwh": {
                    "type": "number",
                    "minimum": 0,
                    "description": "Energy needed for EV/load charging in kWh.",
                },
                "battery_kwh": {
                    "type": "number",
                    "minimum": 0,
                    "description": "Usable battery storage capacity in kWh.",
                },
                "max_discharge_kw": {
                    "type": "number",
                    "minimum": 0,
                    "default": 0,
                    "description": "Maximum battery discharge power in kW (0 disables arbitrage).",
                },
                "round_trip_efficiency": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "maximum": 1,
                    "default": 0.9,
                    "description": "Battery round-trip efficiency in (0, 1].",
                },
                "season": {"type": "string"},
                "date": {"type": "string"},
                "day_type": {"type": "string", "enum": ["weekday", "weekend"]},
                "rate_category": {"type": "string"},
                "effective_from": {"type": "string"},
                "group": {"type": "string"},
            },
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
        },
    },
)


def _count_citations(node: object) -> int:
    """Count provenance objects inside a serialized schedule payload."""
    if isinstance(node, dict):
        if "provenance" in node and isinstance(node["provenance"], dict):
            return 1
        return sum(_count_citations(v) for v in node.values())
    if isinstance(node, list):
        return sum(_count_citations(item) for item in node)
    return 0


def _jsonrpc_result(req_id: object, result: object) -> dict[str, object]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: object, code: int, message: str) -> dict[str, object]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": code, "message": message},
    }


def _tool_ok(payload: dict[str, object], summary_text: str | None = None) -> dict[str, object]:
    content: list[dict[str, object]] = [
        {"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}
    ]
    if summary_text is not None:
        content.insert(0, {"type": "text", "text": summary_text})
    return {"content": content, "structuredContent": payload, "isError": False}


def _tool_error(message: str) -> dict[str, object]:
    return {
        "content": [{"type": "text", "text": f"error: {message}"}],
        "isError": True,
    }


def _opt_str_arg(args: Mapping[str, Any], key: str) -> str | None:
    value = args.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise DispatchError(f"{key} must be a string")
    return value


def _decimal_arg(args: Mapping[str, Any], key: str, default: str | None = None) -> Decimal:
    raw = args.get(key)
    if raw is None:
        if default is not None:
            return Decimal(default)
        raise DispatchError(f"missing required parameter {key!r}")
    if isinstance(raw, bool) or not isinstance(raw, int | float | str):
        raise DispatchError(f"{key} must be a number")
    try:
        return Decimal(str(raw))
    except InvalidOperation as exc:
        raise DispatchError(f"invalid numeric value for {key}: {raw!r}") from exc


class TariffMcpServer:
    """In-process JSON-RPC 2.0 MCP server for parsed tariff baselines."""

    def __init__(self, baseline_dir: Path = DEFAULT_BASELINE_DIR) -> None:
        self._baseline_dir = baseline_dir

    def _discover_files(self) -> list[Path]:
        if not self._baseline_dir.is_dir():
            return []
        return sorted(p for p in self._baseline_dir.glob("*.json") if p.is_file())

    def _load_schedule(self, schedule_ref: str) -> ParsedSchedule:
        candidate = Path(schedule_ref)
        if candidate.is_file():
            return load_parse(candidate)
        by_id = self._baseline_dir / f"{schedule_ref}.json"
        if by_id.is_file():
            return load_parse(by_id)
        for path in self._discover_files():
            parsed = load_parse(path)
            if parsed.source.document_id == schedule_ref:
                return parsed
        available = [p.stem for p in self._discover_files()]
        raise DispatchError(
            f"unknown schedule {schedule_ref!r}; available in {self._baseline_dir}: "
            + (", ".join(available) if available else "(none)")
        )

    def _tool_list_schedules(self) -> dict[str, object]:
        entries: list[dict[str, object]] = []
        for path in self._discover_files():
            parsed = load_parse(path)
            effective_dates = sorted({c.effective_from.value for c in parsed.charges})
            entries.append(
                {
                    "document_id": parsed.source.document_id,
                    "utility": parsed.source.publisher,
                    "schedule_code": (
                        parsed.identity.schedule_code.value
                        if parsed.identity.schedule_code is not None
                        else None
                    ),
                    "effective": (
                        parsed.identity.effective.value
                        if parsed.identity.effective is not None
                        else None
                    ),
                    "charge_effective_dates": effective_dates,
                    "charge_count": len(parsed.charges),
                    "tou_window_count": len(parsed.tou_windows),
                    "citation_count": _count_citations(parsed.to_json()),
                    "path": str(path),
                }
            )
        return _tool_ok({"baseline_dir": str(self._baseline_dir), "schedules": entries})

    def _tool_get_schedule(self, args: Mapping[str, Any]) -> dict[str, object]:
        schedule_ref = _opt_str_arg(args, "schedule")
        if not schedule_ref:
            raise DispatchError("missing required parameter 'schedule'")
        parsed = self._load_schedule(schedule_ref)
        raw = parsed.to_json()
        categories = sorted(
            {c.rate_category.value for c in parsed.charges if c.rate_category is not None}
        )
        groups = sorted({c.group.value for c in parsed.charges if c.group is not None})
        applies_to = sorted(
            {c.applies_to.value for c in parsed.charges if c.applies_to is not None}
        )
        effective_dates = sorted({c.effective_from.value for c in parsed.charges})
        seasons = sorted(
            {w.season.value for w in parsed.tou_windows}
            | {c.season.value for c in parsed.charges if c.season is not None}
        )
        payload: dict[str, object] = {
            "document_id": parsed.source.document_id,
            "utility": parsed.source.publisher,
            "schedule_code": (
                parsed.identity.schedule_code.value
                if parsed.identity.schedule_code is not None
                else None
            ),
            "effective": (
                parsed.identity.effective.value if parsed.identity.effective is not None else None
            ),
            "source": raw["source"],
            "coverage": raw["coverage"],
            "rate_categories": categories,
            "charge_groups": groups,
            "applies_to_options": applies_to,
            "charge_effective_dates": effective_dates,
            "seasons": seasons,
            "charges": raw["charges"],
            "tou_windows": raw["tou_windows"],
            "holidays": raw["holidays"],
            "citation_count": _count_citations(raw),
            "disclaimer": DISCLAIMER,
        }
        return _tool_ok(payload)

    def _tool_lookup_rate(self, args: Mapping[str, Any]) -> dict[str, object]:
        schedule_ref = _opt_str_arg(args, "schedule")
        if not schedule_ref:
            raise DispatchError("missing required parameter 'schedule'")
        hour = args.get("hour")
        if isinstance(hour, bool) or not isinstance(hour, int):
            raise DispatchError("hour must be an integer between 0 and 23")
        parsed = self._load_schedule(schedule_ref)
        rate, meta = lookup_hourly_rate(
            parsed,
            hour,
            season=_opt_str_arg(args, "season"),
            on_date=_opt_str_arg(args, "date"),
            day_type=_opt_str_arg(args, "day_type"),
            rate_category=_opt_str_arg(args, "rate_category"),
            effective_from=_opt_str_arg(args, "effective_from"),
            group=_opt_str_arg(args, "group"),
        )
        payload: dict[str, object] = {
            "document_id": parsed.source.document_id,
            "utility": parsed.source.publisher,
            "schedule_code": (
                parsed.identity.schedule_code.value
                if parsed.identity.schedule_code is not None
                else None
            ),
            **meta,
            "rate": rate.to_dict(),
        }
        return _tool_ok(payload)

    def _tool_plan_der_dispatch(self, args: Mapping[str, Any]) -> dict[str, object]:
        schedule_ref = _opt_str_arg(args, "schedule")
        if not schedule_ref:
            raise DispatchError("missing required parameter 'schedule'")
        profile = DerProfile(
            max_charge_kw=_decimal_arg(args, "max_charge_kw"),
            charge_needed_kwh=_decimal_arg(args, "charge_needed_kwh", default="0"),
            battery_kwh=_decimal_arg(args, "battery_kwh", default="0"),
            max_discharge_kw=_decimal_arg(args, "max_discharge_kw", default="0"),
            round_trip_efficiency=_decimal_arg(args, "round_trip_efficiency", default="0.90"),
        )
        parsed = self._load_schedule(schedule_ref)
        plan = plan_dispatch(
            parsed,
            profile,
            season=_opt_str_arg(args, "season"),
            on_date=_opt_str_arg(args, "date"),
            day_type=_opt_str_arg(args, "day_type"),
            rate_category=_opt_str_arg(args, "rate_category"),
            effective_from=_opt_str_arg(args, "effective_from"),
            group=_opt_str_arg(args, "group"),
        )
        return _tool_ok(plan.to_dict(), summary_text=format_dispatch_summary(plan))

    def _dispatch_tool(self, req_id: object, params: Mapping[str, Any]) -> dict[str, object]:
        name = params.get("name")
        raw_args = params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(raw_args, Mapping):
            return _jsonrpc_error(
                req_id,
                JSONRPC_INVALID_PARAMS,
                "tools/call requires string 'name' and object 'arguments'",
            )
        try:
            if name == "list_schedules":
                return _jsonrpc_result(req_id, self._tool_list_schedules())
            if name == "get_schedule":
                return _jsonrpc_result(req_id, self._tool_get_schedule(raw_args))
            if name in ("lookup_rate", "lookup_hourly_rate"):
                return _jsonrpc_result(req_id, self._tool_lookup_rate(raw_args))
            if name == "plan_der_dispatch":
                return _jsonrpc_result(req_id, self._tool_plan_der_dispatch(raw_args))
        except (DispatchError, SchemaError, ProvenanceError) as exc:
            return _jsonrpc_result(req_id, _tool_error(str(exc)))
        return _jsonrpc_error(req_id, JSONRPC_INVALID_PARAMS, f"unknown tool: {name}")

    def handle_request(self, msg: object) -> dict[str, object] | None:
        """Process one decoded JSON-RPC 2.0 message.

        Returns a JSON-RPC 2.0 response dict, or ``None`` for notifications.
        """
        if not isinstance(msg, Mapping):
            return _jsonrpc_error(None, JSONRPC_INVALID_REQUEST, "request must be a JSON object")
        req_id = msg.get("id")
        if msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            return _jsonrpc_error(
                req_id, JSONRPC_INVALID_REQUEST, "invalid JSON-RPC 2.0 request envelope"
            )
        method = msg["method"]
        if method.startswith("notifications/") or "id" not in msg:
            return None
        if method == "initialize":
            return _jsonrpc_result(
                req_id,
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {
                        "name": "ca-tariff-parse",
                        "version": PARSER_VERSION,
                    },
                },
            )
        if method == "ping":
            return _jsonrpc_result(req_id, {})
        if method == "tools/list":
            return _jsonrpc_result(req_id, {"tools": list(TOOLS)})
        if method == "tools/call":
            params = msg.get("params")
            if not isinstance(params, Mapping):
                return _jsonrpc_error(
                    req_id, JSONRPC_INVALID_PARAMS, "tools/call requires an object 'params'"
                )
            return self._dispatch_tool(req_id, params)
        return _jsonrpc_error(req_id, JSONRPC_METHOD_NOT_FOUND, f"method not found: {method}")

    def handle_raw_line(self, line: str) -> str | None:
        """Process one newline-delimited JSON-RPC message string."""
        stripped = line.strip()
        if not stripped:
            return None
        try:
            decoded = json.loads(stripped)
        except json.JSONDecodeError as exc:
            err = _jsonrpc_error(None, JSONRPC_PARSE_ERROR, f"invalid JSON: {exc}")
            return json.dumps(err, ensure_ascii=False)
        response = self.handle_request(decoded)
        if response is None:
            return None
        return json.dumps(response, ensure_ascii=False)


def handle_request(
    msg: object,
    *,
    baseline_dir: Path = DEFAULT_BASELINE_DIR,
) -> dict[str, object] | None:
    """Stateless convenience wrapper around :meth:`TariffMcpServer.handle_request`."""
    return TariffMcpServer(baseline_dir=baseline_dir).handle_request(msg)


def serve_stdio(
    in_stream: TextIO | None = None,
    out_stream: TextIO | None = None,
    *,
    baseline_dir: Path = DEFAULT_BASELINE_DIR,
) -> None:
    """Run the newline-delimited JSON-RPC 2.0 MCP server loop over stdio."""
    reader = in_stream if in_stream is not None else sys.stdin
    writer = out_stream if out_stream is not None else sys.stdout
    server = TariffMcpServer(baseline_dir=baseline_dir)
    for line in reader:
        reply = server.handle_raw_line(line)
        if reply is not None:
            writer.write(reply + "\n")
            writer.flush()
