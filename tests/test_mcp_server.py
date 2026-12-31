"""Tests for the zero-dependency read-only MCP server over stdio."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from ca_tariff_parse.cli import EXIT_OK, main
from ca_tariff_parse.mcp_server import (
    JSONRPC_INVALID_PARAMS,
    JSONRPC_INVALID_REQUEST,
    JSONRPC_METHOD_NOT_FOUND,
    JSONRPC_PARSE_ERROR,
    MCP_PROTOCOL_VERSION,
    TariffMcpServer,
    handle_request,
    serve_stdio,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PARSED_DIR = REPO_ROOT / "data" / "parsed"


def test_mcp_lifecycle_initialize_notification_and_ping() -> None:
    server = TariffMcpServer(baseline_dir=PARSED_DIR)

    init_resp = server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert init_resp is not None
    assert init_resp["id"] == 1
    result: Any = init_resp["result"]
    assert result["protocolVersion"] == MCP_PROTOCOL_VERSION
    assert "tools" in result["capabilities"]
    assert result["serverInfo"]["name"] == "ca-tariff-parse"

    # Notifications MUST NOT produce a response.
    assert server.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None

    ping_resp = server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert ping_resp == {"jsonrpc": "2.0", "id": 2, "result": {}}


def test_mcp_tools_list_exposes_four_read_only_tools() -> None:
    resp = handle_request(
        {"jsonrpc": "2.0", "id": 10, "method": "tools/list"},
        baseline_dir=PARSED_DIR,
    )
    assert resp is not None
    result: Any = resp["result"]
    tools = result["tools"]
    names = [t["name"] for t in tools]
    assert names == ["list_schedules", "get_schedule", "lookup_rate", "plan_der_dispatch"]
    for tool in tools:
        assert tool["annotations"]["readOnlyHint"] is True
        assert tool["inputSchema"]["type"] == "object"


def test_mcp_tool_get_schedule_and_fail_closed() -> None:
    server = TariffMcpServer(baseline_dir=PARSED_DIR)
    resp = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 31,
            "method": "tools/call",
            "params": {"name": "get_schedule", "arguments": {"schedule": "smud-r-tod"}},
        }
    )
    assert resp is not None
    res: Any = resp["result"]
    assert res["isError"] is False
    payload = res["structuredContent"]
    assert payload["document_id"] == "smud-r-tod"
    assert payload["schedule_code"] == "R-TOD"
    assert payload["rate_categories"] == ["RT02", "RTL1"]
    assert payload["citation_count"] == 366

    missing_arg = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 32,
            "method": "tools/call",
            "params": {"name": "get_schedule", "arguments": {}},
        }
    )
    assert missing_arg is not None
    assert missing_arg["result"]["isError"] is True  # type: ignore[index]

    unknown_sched = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 33,
            "method": "tools/call",
            "params": {"name": "get_schedule", "arguments": {"schedule": "unknown-id"}},
        }
    )
    assert unknown_sched is not None
    assert unknown_sched["result"]["isError"] is True  # type: ignore[index]


def test_mcp_tool_list_schedules() -> None:
    server = TariffMcpServer(baseline_dir=PARSED_DIR)
    resp = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "list_schedules", "arguments": {}},
        }
    )
    assert resp is not None
    result: Any = resp["result"]
    assert result["isError"] is False
    schedules = result["structuredContent"]["schedules"]
    ids = {s["document_id"] for s in schedules}
    assert "smud-r-tod" in ids
    assert "pge-e-tou-c" in ids
    rtod = next(s for s in schedules if s["document_id"] == "smud-r-tod")
    assert rtod["utility"] == "Sacramento Municipal Utility District"
    assert rtod["schedule_code"] == "R-TOD"
    assert rtod["citation_count"] > 0


def test_mcp_tool_lookup_rate_success_and_fail_closed() -> None:
    server = TariffMcpServer(baseline_dir=PARSED_DIR)

    # Exact Peak rate on SMUD R-TOD Summer weekday
    ok_resp = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "lookup_rate",
                "arguments": {
                    "schedule": "smud-r-tod",
                    "date": "2026-07-15",
                    "hour": 17,
                    "rate_category": "RT02",
                },
            },
        }
    )
    assert ok_resp is not None
    ok_res: Any = ok_resp["result"]
    assert ok_res["isError"] is False
    rate = ok_res["structuredContent"]["rate"]
    assert rate["period"] == "Peak"
    assert rate["rate_per_kwh"] == "0.3765"
    assert rate["rate_provenance"]["document_id"] == "smud-r-tod"
    assert rate["window_provenance"]["document_id"] == "smud-r-tod"

    # Unknown schedule fails closed with isError=True
    err_resp = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "lookup_rate",
                "arguments": {"schedule": "does-not-exist", "hour": 12},
            },
        }
    )
    assert err_resp is not None
    err_res: Any = err_resp["result"]
    assert err_res["isError"] is True
    assert "unknown schedule" in err_res["content"][0]["text"]

    # Out-of-range hour fails closed
    bad_hour = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {
                "name": "lookup_rate",
                "arguments": {"schedule": "smud-r-tod", "hour": 25},
            },
        }
    )
    assert bad_hour is not None
    assert bad_hour["result"]["isError"] is True  # type: ignore[index]


def test_mcp_tool_plan_der_dispatch_and_fail_closed() -> None:
    server = TariffMcpServer(baseline_dir=PARSED_DIR)
    resp = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {
                "name": "plan_der_dispatch",
                "arguments": {
                    "schedule": "smud-r-tod",
                    "date": "2026-07-15",
                    "rate_category": "RT02",
                    "charge_needed_kwh": 30,
                    "battery_kwh": 10,
                    "max_charge_kw": 10,
                    "max_discharge_kw": 5,
                    "round_trip_efficiency": 0.9,
                },
            },
        }
    )
    assert resp is not None
    res: Any = resp["result"]
    assert res["isError"] is False
    plan = res["structuredContent"]
    assert plan["charging"]["optimal_cost"] == "4.6500"
    assert plan["charging"]["naive_peak_cost"] == "11.2950"
    assert plan["charging"]["savings"] == "6.6450"
    assert plan["arbitrage"]["pairs"]
    assert "Optimal charging cost:" in res["content"][0]["text"]

    # PG&E E-TOU-C without group fails closed cleanly
    pge_err = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 8,
            "method": "tools/call",
            "params": {
                "name": "plan_der_dispatch",
                "arguments": {
                    "schedule": "pge-e-tou-c",
                    "date": "2026-07-15",
                    "charge_needed_kwh": 20,
                    "max_charge_kw": 10,
                },
            },
        }
    )
    assert pge_err is not None
    assert pge_err["result"]["isError"] is True  # type: ignore[index]


def test_mcp_protocol_error_paths() -> None:
    server = TariffMcpServer(baseline_dir=PARSED_DIR)

    # Unknown tool -> JSON-RPC -32602
    unknown_tool = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 20,
            "method": "tools/call",
            "params": {"name": "write_file", "arguments": {}},
        }
    )
    assert unknown_tool is not None
    assert unknown_tool["error"]["code"] == JSONRPC_INVALID_PARAMS  # type: ignore[index]

    # Unknown method -> JSON-RPC -32601
    unknown_method = server.handle_request({"jsonrpc": "2.0", "id": 21, "method": "resources/list"})
    assert unknown_method is not None
    assert unknown_method["error"]["code"] == JSONRPC_METHOD_NOT_FOUND  # type: ignore[index]

    # Invalid JSON-RPC envelope -> -32600
    bad_env = server.handle_request(["not", "an", "object"])
    assert bad_env is not None
    assert bad_env["error"]["code"] == JSONRPC_INVALID_REQUEST  # type: ignore[index]

    bad_ver = server.handle_request({"jsonrpc": "1.0", "id": 22, "method": "ping"})
    assert bad_ver is not None
    assert bad_ver["error"]["code"] == JSONRPC_INVALID_REQUEST  # type: ignore[index]

    # Invalid tools/call params -> -32602
    bad_params = server.handle_request(
        {"jsonrpc": "2.0", "id": 23, "method": "tools/call", "params": "nope"}
    )
    assert bad_params is not None
    assert bad_params["error"]["code"] == JSONRPC_INVALID_PARAMS  # type: ignore[index]

    bad_args = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 24,
            "method": "tools/call",
            "params": {"name": "lookup_rate", "arguments": "not-an-object"},
        }
    )
    assert bad_args is not None
    assert bad_args["error"]["code"] == JSONRPC_INVALID_PARAMS  # type: ignore[index]

    # Invalid JSON line -> -32700
    raw_err = server.handle_raw_line("{not valid json")
    assert raw_err is not None
    decoded_err = json.loads(raw_err)
    assert decoded_err["error"]["code"] == JSONRPC_PARSE_ERROR
    assert decoded_err["id"] is None

    # Blank line -> None
    assert server.handle_raw_line("   \n") is None


def test_mcp_serve_stdio_and_cli_integration(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = (
        "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                "",
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
                "{broken-json",
            ]
        )
        + "\n"
    )

    in_buf = io.StringIO(lines)
    out_buf = io.StringIO()
    serve_stdio(in_buf, out_buf, baseline_dir=PARSED_DIR)

    replies = [json.loads(line) for line in out_buf.getvalue().splitlines()]
    assert len(replies) == 3
    assert replies[0]["id"] == 1
    assert replies[1] == {"jsonrpc": "2.0", "id": 2, "result": {}}
    assert replies[2]["error"]["code"] == JSONRPC_PARSE_ERROR

    # CLI `ca-tariff-parse mcp --baseline-dir ...`
    ping_line = json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}) + "\n"
    monkeypatch.setattr("sys.stdin", io.StringIO(ping_line))
    cli_out = io.StringIO()
    monkeypatch.setattr("sys.stdout", cli_out)
    assert main(["mcp", "--baseline-dir", str(PARSED_DIR)]) == EXIT_OK
    assert json.loads(cli_out.getvalue().strip()) == {"jsonrpc": "2.0", "id": 9, "result": {}}
