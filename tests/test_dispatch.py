"""Tests for the deterministic, cited DER/EV dispatch calculator."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path

import pytest

from ca_tariff_parse.cli import EXIT_ERROR, EXIT_OK, main
from ca_tariff_parse.dispatch import (
    DerProfile,
    DispatchError,
    build_hourly_rates,
    format_dispatch_summary,
    lookup_hourly_rate,
    plan_dispatch,
)
from ca_tariff_parse.loader import load
from ca_tariff_parse.model import (
    Charge,
    Cited,
    Coverage,
    Money,
    ParsedSchedule,
    Provenance,
    ScheduleIdentity,
    SourceDocument,
    TouWindow,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PARSED_DIR = REPO_ROOT / "data" / "parsed"


def _prov(line: int = 10, snippet: str = "Peak $/kWh $0.3000") -> Provenance:
    return Provenance(
        document_id="synth-tou",
        document_sha256="a" * 64,
        page=1,
        sheet="S-1",
        section="II.A",
        line=line,
        snippet=snippet,
    )


def _synthetic_schedule(
    *,
    charges: tuple[Charge, ...],
    tou_windows: tuple[TouWindow, ...],
) -> ParsedSchedule:
    p = _prov(1, "Schedule SYN-TOU")
    return ParsedSchedule(
        source=SourceDocument(
            document_id="synth-tou",
            sha256="a" * 64,
            page_count=1,
            byte_size=100,
            filename="synth.txt",
            publisher="Synthetic Utility",
            synthetic=True,
        ),
        identity=ScheduleIdentity(schedule_code=Cited("SYN-TOU", p)),
        applicability=(),
        charges=charges,
        tou_windows=tou_windows,
        holidays=(),
        cross_references=(),
        proration=(),
        conditions=(),
        notes=(),
        unparsed=(),
        coverage=Coverage(10, 10, 0, 0, 1, 1, 0),
        parser_version="0.3.0",
    )


def _make_charge(
    period: str | None,
    amount: str,
    *,
    season: str = "Summer (June 1 - September 30)",
    effective_from: str = "January 1, 2026",
    rate_category: str | None = None,
    group: str | None = None,
    line: int = 10,
) -> Charge:
    snippet = f"{period or 'All kWh'} ${amount}/kWh {effective_from}"
    p = _prov(line, snippet)
    return Charge(
        label=Cited(f"{period or 'All kWh'} $/kWh", p),
        kind="energy_usage",
        price=Money(amount=Cited(amount, p), currency="USD", unit=Cited("$/kWh", p)),
        effective_from=Cited(effective_from, p),
        rate_category=Cited(rate_category, p) if rate_category else None,
        season=Cited(season, p),
        tou_period=Cited(period, p) if period else None,
        group=Cited(group, p) if group else None,
    )


# ---------------------------------------------------------------------------
# Real committed baselines: SMUD R-TOD, SMUD CI-TOD1, SMUD R, PG&E E-TOU-C
# ---------------------------------------------------------------------------


def test_smud_r_tod_summer_weekday_dispatch_and_arbitrage() -> None:
    schedule = load(PARSED_DIR / "smud-r-tod.json")
    profile = DerProfile(
        charge_needed_kwh=Decimal("40"),
        battery_kwh=Decimal("13.5"),
        max_charge_kw=Decimal("10"),
        max_discharge_kw=Decimal("5"),
        round_trip_efficiency=Decimal("0.90"),
    )
    plan = plan_dispatch(
        schedule,
        profile,
        on_date="2026-07-15",  # Wednesday in Summer, effective Jan 1, 2026
        rate_category="RT02",
    )
    assert plan.document_id == "smud-r-tod"
    assert plan.schedule_code == "R-TOD"
    assert plan.day_type == "weekday"
    assert plan.effective_from == "January 1, 2026"
    assert len(plan.hourly_rates) == 24

    # Verify SMUD R-TOD Summer Weekday hourly periods & rates (RT02, Jan 1, 2026):
    # 0..11 Off-Peak ($0.1550), 12..16 Mid-Peak ($0.2139),
    # 17..19 Peak ($0.3765), 20..23 Mid-Peak ($0.2139)
    assert plan.hourly_rates[2].period == "Off-Peak"
    assert plan.hourly_rates[2].rate_per_kwh == Decimal("0.1550")
    assert plan.hourly_rates[14].period == "Mid-Peak"
    assert plan.hourly_rates[14].rate_per_kwh == Decimal("0.2139")
    assert plan.hourly_rates[17].period == "Peak"
    assert plan.hourly_rates[17].rate_per_kwh == Decimal("0.3765")
    assert plan.hourly_rates[21].period == "Mid-Peak"
    assert plan.hourly_rates[21].rate_per_kwh == Decimal("0.2139")

    # Every hour carries verbatim provenance for both the rate and the TOU window.
    for hr in plan.hourly_rates:
        assert hr.rate_provenance.document_id == "smud-r-tod"
        assert hr.rate_provenance.page >= 1
        assert hr.rate_provenance.snippet
        assert hr.window_provenance is not None
        assert hr.window_provenance.document_id == "smud-r-tod"

    # Optimal 40 kWh @ 10 kW -> 4 Off-Peak hours (0..3) at $0.1550 = $6.2000
    assert [s.hour for s in plan.optimal_charging_slots] == [0, 1, 2, 3]
    assert plan.optimal_charging_cost == Decimal("6.2000")

    # Naive peak charging -> 3 Peak hours (17, 18, 19) @ $0.3765 + 1 Mid-Peak @ $0.2139 = $13.4340
    assert plan.naive_peak_charging_cost == Decimal("13.4340")
    assert plan.charging_savings == Decimal("7.2340")

    # Arbitrage: Peak $0.3765 * 0.90 = $0.33885 > $0.1550 -> profitable!
    assert plan.arbitrage is not None
    assert plan.arbitrage.pairs
    assert plan.arbitrage.total_charge_kwh == Decimal("13.5")
    assert plan.arbitrage.total_discharge_kwh == Decimal("12.15")
    expected_net = Decimal("12.15") * Decimal("0.3765") - Decimal("13.5") * Decimal("0.1550")
    assert plan.arbitrage.net_daily_savings == expected_net
    assert plan.arbitrage.net_daily_savings > Decimal("0")

    # JSON serialization & human-readable summary
    as_dict = plan.to_dict()
    encoded = json.dumps(as_dict)
    assert "smud-r-tod" in encoded
    summary = format_dispatch_summary(plan)
    assert "Optimal charging cost:" in summary
    assert "$6.2000" in summary
    assert "Battery arbitrage" in summary


def test_smud_r_tod_summer_weekend_and_holiday_all_off_peak() -> None:
    schedule = load(PARSED_DIR / "smud-r-tod.json")
    # Saturday 2026-07-18 -> weekend -> all 24h Off-Peak
    hourly_wknd, meta_wknd = build_hourly_rates(
        schedule, on_date=dt.date(2026, 7, 18), rate_category="RT02"
    )
    assert meta_wknd["day_type"] == "weekend"
    assert all(h.period == "Off-Peak" and h.rate_per_kwh == Decimal("0.1550") for h in hourly_wknd)

    # Labor Day 2026-09-07 (First Monday of September) -> holiday -> all Off-Peak
    hourly_hol, meta_hol = build_hourly_rates(schedule, on_date="2026-09-07", rate_category="RT02")
    assert meta_hol["day_type"] == "weekend"
    assert all(h.period == "Off-Peak" for h in hourly_hol)

    # Memorial Day 2026-05-25 (Last Monday of May) -> Non-Summer holiday
    rate_mem, meta_mem = lookup_hourly_rate(
        schedule, 18, on_date="2026-05-25", rate_category="RT02"
    )
    assert meta_mem["day_type"] == "weekend"
    assert rate_mem.period == "Off-Peak"
    assert rate_mem.rate_per_kwh == Decimal("0.1285")


def test_zero_arbitrage_when_spread_below_efficiency_loss() -> None:
    schedule = load(PARSED_DIR / "smud-r-tod.json")
    # Non-Summer RT02 Jan 1, 2026: Peak = $0.1776, Off-Peak = $0.1285.
    # At efficiency 0.70: 0.1776 * 0.70 = 0.12432 <= 0.1285 -> zero arbitrage!
    profile = DerProfile(
        battery_kwh=Decimal("10"),
        max_charge_kw=Decimal("5"),
        max_discharge_kw=Decimal("5"),
        round_trip_efficiency=Decimal("0.70"),
    )
    plan = plan_dispatch(
        schedule,
        profile,
        on_date="2026-01-15",
        rate_category="RT02",
    )
    assert plan.arbitrage is not None
    assert plan.arbitrage.pairs == ()
    assert plan.arbitrage.total_charge_kwh == Decimal("0")
    assert plan.arbitrage.net_daily_savings == Decimal("0")
    summary = format_dispatch_summary(plan)
    assert "No profitable arbitrage spread exceeds round-trip efficiency loss." in summary


def test_smud_ci_tod1_prose_windows_and_holiday_rules() -> None:
    schedule = load(PARSED_DIR / "smud-ci-tod1.json")
    # Non-Summer weekday has 3 periods: Off-Peak, Off-Peak Saver (9-16), Peak (16-21)
    hourly, _ = build_hourly_rates(schedule, on_date="2026-01-15", rate_category="CITS-0")
    assert hourly[3].period == "Off-Peak"
    assert hourly[10].period == "Off-Peak Saver"
    assert hourly[18].period == "Peak"

    # Fixed holiday (Jan 1, 2026 = New Year's Day): Peak excludes holidays,
    # Off-Peak Saver includes holidays (9-16)!
    hourly_nyd, _ = build_hourly_rates(
        schedule, on_date="2026-01-01", day_type="weekday", rate_category="CITS-0"
    )
    assert hourly_nyd[10].period == "Off-Peak Saver"
    assert hourly_nyd[18].period == "Off-Peak"


def test_smud_r_flat_schedule() -> None:
    schedule = load(PARSED_DIR / "smud-r.json")
    hourly, meta = build_hourly_rates(schedule, on_date="2026-07-15", rate_category="RF01")
    assert meta["effective_from"] == "January 1, 2026"
    assert len(hourly) == 24
    assert all(h.period == "Flat" and h.rate_per_kwh == Decimal("0.2189") for h in hourly)
    assert all(h.window_provenance is None for h in hourly)


def test_pge_e_tou_c_unbundled_fails_closed_unless_group_specified() -> None:
    schedule = load(PARSED_DIR / "pge-e-tou-c.json")
    # Without group, PG&E E-TOU-C has multiple unbundled components -> must fail closed!
    with pytest.raises(DispatchError, match="ambiguous energy rate"):
        build_hourly_rates(schedule, on_date="2026-07-15")

    # With explicit component group="Generation:", resolves cleanly with verbatim citations.
    hourly, meta = build_hourly_rates(schedule, on_date="2026-07-15", group="Generation:")
    assert meta["group"] == "Generation:"
    assert hourly[17].period == "Peak"
    assert hourly[17].rate_per_kwh == Decimal("0.20782")
    assert hourly[3].period == "Off-Peak"
    assert hourly[3].rate_per_kwh == Decimal("0.10482")


# ---------------------------------------------------------------------------
# Fail-closed edge cases & validation
# ---------------------------------------------------------------------------


def test_fail_closed_missing_rate_never_fabricates_zero() -> None:
    p_win = _prov(2, "Weekdays between 5:00 p.m. and 8:00 p.m.")
    p_res = _prov(3, "All other hours")
    windows = (
        TouWindow(
            season=Cited("Summer (June 1 - September 30)", p_win),
            period=Cited("Peak", p_win),
            definition=Cited("Weekdays between 5:00 p.m. and 8:00 p.m.", p_win),
            residual=False,
            day_type=Cited("Weekdays", p_win),
            start=Cited("5:00 p.m.", p_win),
            end=Cited("8:00 p.m.", p_win),
        ),
        TouWindow(
            season=Cited("Summer (June 1 - September 30)", p_res),
            period=Cited("Off-Peak", p_res),
            definition=Cited("All other hours", p_res),
            residual=True,
        ),
    )
    # Only Off-Peak charge exists; Peak charge is missing!
    schedule = _synthetic_schedule(
        charges=(_make_charge("Off-Peak", "0.1500"),),
        tou_windows=windows,
    )
    with pytest.raises(DispatchError, match="no parsed energy rate found for period 'Peak'"):
        build_hourly_rates(schedule, season="Summer", day_type="weekday")


def test_fail_closed_incomplete_24h_coverage() -> None:
    p_win = _prov(2, "Weekdays between 5:00 p.m. and 8:00 p.m.")
    windows = (
        TouWindow(
            season=Cited("Summer (June 1 - September 30)", p_win),
            period=Cited("Peak", p_win),
            definition=Cited("Weekdays between 5:00 p.m. and 8:00 p.m.", p_win),
            residual=False,
            day_type=Cited("Weekdays", p_win),
            start=Cited("5:00 p.m.", p_win),
            end=Cited("8:00 p.m.", p_win),
        ),
    )
    schedule = _synthetic_schedule(
        charges=(_make_charge("Peak", "0.4000"),),
        tou_windows=windows,
    )
    with pytest.raises(DispatchError, match="do not cover all 24 hours"):
        build_hourly_rates(schedule, season="Summer", day_type="weekday")


def test_fail_closed_overlapping_windows_and_multiple_residuals() -> None:
    p1 = _prov(2, "Weekdays between 4:00 p.m. and 8:00 p.m.")
    p2 = _prov(3, "Weekdays between 6:00 p.m. and 9:00 p.m.")
    overlap_schedule = _synthetic_schedule(
        charges=(_make_charge("Peak", "0.4000"), _make_charge("Super-Peak", "0.5000")),
        tou_windows=(
            TouWindow(
                season=Cited("Summer (June 1 - September 30)", p1),
                period=Cited("Peak", p1),
                definition=Cited("Weekdays between 4:00 p.m. and 8:00 p.m.", p1),
                residual=False,
                day_type=Cited("Weekdays", p1),
                start=Cited("4:00 p.m.", p1),
                end=Cited("8:00 p.m.", p1),
            ),
            TouWindow(
                season=Cited("Summer (June 1 - September 30)", p2),
                period=Cited("Super-Peak", p2),
                definition=Cited("Weekdays between 6:00 p.m. and 9:00 p.m.", p2),
                residual=False,
                day_type=Cited("Weekdays", p2),
                start=Cited("6:00 p.m.", p2),
                end=Cited("9:00 p.m.", p2),
            ),
        ),
    )
    with pytest.raises(DispatchError, match="ambiguous TOU hour"):
        build_hourly_rates(overlap_schedule, season="Summer", day_type="weekday")

    res_schedule = _synthetic_schedule(
        charges=(_make_charge("Off-Peak", "0.1500"),),
        tou_windows=(
            TouWindow(
                season=Cited("Summer (June 1 - September 30)", p1),
                period=Cited("Off-Peak", p1),
                definition=Cited("All other hours", p1),
                residual=True,
            ),
            TouWindow(
                season=Cited("Summer (June 1 - September 30)", p2),
                period=Cited("Super Off-Peak", p2),
                definition=Cited("All remaining hours", p2),
                residual=True,
            ),
        ),
    )
    with pytest.raises(DispatchError, match="multiple residual TOU windows"):
        build_hourly_rates(res_schedule, season="Summer", day_type="weekday")


def test_fail_closed_unparseable_prose_window() -> None:
    p = _prov(2, "Whenever the utility calls an event")
    bad_schedule = _synthetic_schedule(
        charges=(_make_charge("Peak", "0.4000"),),
        tou_windows=(
            TouWindow(
                season=Cited("Summer (June 1 - September 30)", p),
                period=Cited("Peak", p),
                definition=Cited("Whenever the utility calls an event", p),
                residual=False,
            ),
        ),
    )
    with pytest.raises(DispatchError, match="cannot parse TOU window"):
        build_hourly_rates(bad_schedule, season="Summer", day_type="weekday")


def test_fail_closed_empty_schedule_and_disambiguation_errors() -> None:
    ssr = load(PARSED_DIR / "smud-ssr.json")
    with pytest.raises(DispatchError, match="no parsed energy_usage charges"):
        build_hourly_rates(ssr, season="Summer")

    rtod = load(PARSED_DIR / "smud-r-tod.json")
    # Missing rate_category when RT02 and RTL1 both exist
    with pytest.raises(DispatchError, match="multiple rate categories"):
        build_hourly_rates(rtod, on_date="2026-07-15")

    # Unknown rate_category
    with pytest.raises(DispatchError, match="not found"):
        build_hourly_rates(rtod, on_date="2026-07-15", rate_category="NOPE")

    # Multiple effective dates with season only (no date, no effective_from)
    with pytest.raises(DispatchError, match="multiple effective dates"):
        build_hourly_rates(rtod, season="Summer", rate_category="RT02")

    # Date earlier than earliest effective_from
    with pytest.raises(DispatchError, match="no effective date is on or before"):
        build_hourly_rates(rtod, on_date="2020-07-15", rate_category="RT02")

    # Unknown season / missing season+date / invalid day_type / invalid date / invalid hour
    with pytest.raises(DispatchError, match="not found"):
        build_hourly_rates(rtod, season="Monsoon", rate_category="RT02")
    with pytest.raises(DispatchError, match="provide either season or date"):
        build_hourly_rates(rtod, rate_category="RT02")
    with pytest.raises(DispatchError, match="day_type must be one of"):
        build_hourly_rates(rtod, season="Summer", day_type="funday", rate_category="RT02")
    with pytest.raises(DispatchError, match="invalid ISO date"):
        build_hourly_rates(rtod, on_date="not-a-date", rate_category="RT02")
    with pytest.raises(DispatchError, match="hour must be an integer between 0 and 23"):
        lookup_hourly_rate(rtod, 24, on_date="2026-07-15", rate_category="RT02")
    with pytest.raises(DispatchError, match="hour must be an integer between 0 and 23"):
        lookup_hourly_rate(rtod, True, on_date="2026-07-15", rate_category="RT02")


def test_der_profile_validation_and_infeasible_charge() -> None:
    with pytest.raises(DispatchError, match="max_charge_kw must be greater than 0"):
        DerProfile(max_charge_kw=Decimal("0"), charge_needed_kwh=Decimal("10"))
    with pytest.raises(DispatchError, match="charge_needed_kwh cannot be negative"):
        DerProfile(max_charge_kw=Decimal("5"), charge_needed_kwh=Decimal("-1"))
    with pytest.raises(DispatchError, match="battery_kwh cannot be negative"):
        DerProfile(max_charge_kw=Decimal("5"), battery_kwh=Decimal("-1"))
    with pytest.raises(DispatchError, match="max_discharge_kw cannot be negative"):
        DerProfile(
            max_charge_kw=Decimal("5"),
            charge_needed_kwh=Decimal("10"),
            max_discharge_kw=Decimal("-1"),
        )
    with pytest.raises(DispatchError, match="at least one of charge_needed_kwh or battery_kwh"):
        DerProfile(max_charge_kw=Decimal("5"))
    with pytest.raises(DispatchError, match="round_trip_efficiency must be in"):
        DerProfile(
            max_charge_kw=Decimal("5"),
            charge_needed_kwh=Decimal("10"),
            round_trip_efficiency=Decimal("1.1"),
        )

    rtod = load(PARSED_DIR / "smud-r-tod.json")
    with pytest.raises(DispatchError, match="cannot deliver"):
        plan_dispatch(
            rtod,
            DerProfile(max_charge_kw=Decimal("1"), charge_needed_kwh=Decimal("25")),
            on_date="2026-07-15",
            rate_category="RT02",
        )


# ---------------------------------------------------------------------------
# CLI integration for `ca-tariff-parse dispatch`
# ---------------------------------------------------------------------------


def test_cli_dispatch_text_json_and_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(
        [
            "dispatch",
            "smud-r-tod",
            "--baseline-dir",
            str(PARSED_DIR),
            "--date",
            "2026-07-15",
            "--rate-category",
            "RT02",
            "--charge-kwh",
            "20",
            "--max-charge-kw",
            "10",
        ]
    )
    assert code == EXIT_OK
    out = capsys.readouterr().out
    assert "Schedule: smud-r-tod (R-TOD)" in out
    assert "$3.1000" in out

    out_file = tmp_path / "plan.json"
    code = main(
        [
            "dispatch",
            str(PARSED_DIR / "smud-r-tod.json"),
            "--date",
            "2026-07-15",
            "--rate-category",
            "RT02",
            "--charge-kwh",
            "20",
            "--max-charge-kw",
            "10",
            "--max-discharge-kw",
            "5",
            "--battery-kwh",
            "10",
            "--json",
            "-o",
            str(out_file),
        ]
    )
    assert code == EXIT_OK
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["charging"]["optimal_cost"] == "3.1000"
    assert payload["arbitrage"]["net_daily_savings"] != "0.0000"

    # Fail closed on missing file or bad decimal
    assert main(["dispatch", "nonexistent-schedule", "--max-charge-kw", "5"]) == EXIT_ERROR
    assert "error:" in capsys.readouterr().err

    assert (
        main(
            [
                "dispatch",
                str(PARSED_DIR / "smud-r-tod.json"),
                "--date",
                "2026-07-15",
                "--rate-category",
                "RT02",
                "--charge-kwh",
                "abc",
                "--max-charge-kw",
                "5",
            ]
        )
        == EXIT_ERROR
    )
    assert "invalid decimal" in capsys.readouterr().err
