"""Static browser DER/EV dispatch and tariff citation explorer builder.

Builds a self-contained, zero-external-dependency static site (``index.html``,
``styles.css``, ``app.js``, ``schedules.json``) directly from committed watch
baselines under ``data/parsed/*.json``.

Honors ADR 0003 strictly: reads only parsed JSON baselines (never raw PDFs) and
omits all verbatim utility prose carriers (``snippet``, ``notes``,
``unparsed[].sample``, and raw prose paragraphs), shipping only structured
tariff charges, time-of-use rules, holiday rules, and exact ``Provenance``
coordinates (document ID, SHA-256, page, sheet, section, line, locator).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal
from html import escape
from pathlib import Path
from typing import Any

from .dispatch import (
    DerProfile,
    DispatchError,
    _normalize_season_key,
    _parse_window,
    build_hourly_rates,
    plan_dispatch,
)
from .loader import load as load_parse
from .mcp_server import DEFAULT_BASELINE_DIR, _count_citations
from .model import DISCLAIMER, Charge, Holiday, ParsedSchedule, Provenance, TouWindow
from .parser import PARSER_VERSION
from .site_assets import (
    APP_JS,
    CONTRAST_TEXT_PAIRS,
    DARK_PALETTE,
    LIGHT_PALETTE,
    render_stylesheet,
)

__all__ = [
    "CONTRAST_TEXT_PAIRS",
    "DARK_PALETTE",
    "DER_PRESETS",
    "EXPLORER_LIVE_URL",
    "LIGHT_PALETTE",
    "SHORT_DISCLAIMER",
    "SiteError",
    "build_site",
    "build_site_corpus",
    "compute_field_findings",
    "wcag_contrast_ratio",
]

SHORT_DISCLAIMER = "Not rate advice; not a bill estimate; unaffiliated with any utility."
EXPLORER_LIVE_URL = "https://chelseakr.github.io/ca-tariff-parse/"

DER_PRESETS: tuple[dict[str, str], ...] = (
    {
        "id": "vpp-arbitrage-ev",
        "label": "VPP Peak-Window Arbitrage + EV",
        "charge_needed_kwh": "40",
        "battery_kwh": "13.5",
        "max_charge_kw": "10",
        "max_discharge_kw": "5",
        "efficiency_pct": "90",
    },
    {
        "id": "home-battery",
        "label": "Home Battery 13.5 kWh + 5 kW",
        "charge_needed_kwh": "0",
        "battery_kwh": "13.5",
        "max_charge_kw": "5",
        "max_discharge_kw": "5",
        "efficiency_pct": "90",
    },
    {
        "id": "overnight-ev",
        "label": "Overnight EV 40 kWh @ 7.2 kW",
        "charge_needed_kwh": "40",
        "battery_kwh": "0",
        "max_charge_kw": "7.2",
        "max_discharge_kw": "0",
        "efficiency_pct": "90",
    },
)

#: Canonical display ordering so dispatchable residential/commercial TOU schedules appear first.
SCHEDULE_DISPLAY_ORDER: tuple[str, ...] = (
    "smud-r-tod",
    "smud-ci-tod1",
    "pge-e-tou-c",
    "smud-r",
    "pge-b-1",
    "pge-e-1",
    "smud-ssr",
)


class SiteError(ValueError):
    """Raised when the static site cannot be rendered from ``parsed_dir``."""


def _srgb_channel(byte_val: int) -> float:
    scaled = byte_val / 255.0
    return scaled / 12.92 if scaled <= 0.04045 else float(((scaled + 0.055) / 1.055) ** 2.4)


def _relative_luminance(hex_color: str) -> float:
    clean = hex_color.strip().lstrip("#")
    if len(clean) != 6:
        raise SiteError(f"expected 6-digit hex color, got {hex_color!r}")
    r = _srgb_channel(int(clean[0:2], 16))
    g = _srgb_channel(int(clean[2:4], 16))
    b = _srgb_channel(int(clean[4:6], 16))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def wcag_contrast_ratio(foreground_hex: str, background_hex: str) -> float:
    """Compute exact WCAG 2.2 relative luminance contrast ratio (>= 1.0)."""
    lum_a = _relative_luminance(foreground_hex)
    lum_b = _relative_luminance(background_hex)
    bright, dark = (lum_a, lum_b) if lum_a >= lum_b else (lum_b, lum_a)
    return (bright + 0.05) / (dark + 0.05)


def _cite_dict(prov: Provenance) -> dict[str, object]:
    """Serialize exact citation coordinates with zero verbatim PDF prose (ADR 0003)."""
    return {
        "document_id": prov.document_id,
        "document_sha256": prov.document_sha256,
        "page": prov.page,
        "sheet": prov.sheet,
        "section": prov.section,
        "line": prov.line,
        "end_line": prov.end_line,
        "locator": prov.locator,
    }


def _short_season_name(season_label: str) -> str:
    key = _normalize_season_key(season_label)
    if key == "non-summer":
        return "Non-Summer"
    if key == "summer":
        return "Summer"
    if key == "winter":
        return "Winter"
    if key == "all year":
        return "All Year"
    return season_label.strip()


def _structured_window_rule(win: TouWindow) -> str:
    if win.residual:
        return "Residual period (all unassigned hours)"
    try:
        parsed = _parse_window(win)
    except DispatchError:
        return "Unenumerated rule (see cited sheet and line)"
    days = "/".join(sorted(parsed.day_types))
    hours = f"{parsed.start_hour:02d}:00-{parsed.end_hour:02d}:00"
    qualifiers: list[str] = []
    if parsed.except_period:
        qualifiers.append(f"except {parsed.except_period}")
    if parsed.excludes_holidays:
        qualifiers.append("excludes holidays")
    suffix = f" ({', '.join(qualifiers)})" if qualifiers else ""
    return f"{days} {hours}{suffix}"


def _serialize_charge(charge: Charge) -> dict[str, object]:
    return {
        "label": charge.label.value,
        "label_provenance": _cite_dict(charge.label.provenance),
        "kind": charge.kind,
        "amount": charge.price.amount.value,
        "amount_provenance": _cite_dict(charge.price.amount.provenance),
        "currency": charge.price.currency,
        "unit": charge.price.unit.value,
        "unit_provenance": _cite_dict(charge.price.unit.provenance),
        "effective_from": charge.effective_from.value,
        "effective_provenance": _cite_dict(charge.effective_from.provenance),
        "rate_category": charge.rate_category.value if charge.rate_category else None,
        "season": charge.season.value if charge.season else None,
        "tou_period": charge.tou_period.value if charge.tou_period else None,
        "applies_to": charge.applies_to.value if charge.applies_to else None,
        "group": charge.group.value if charge.group else None,
    }


def _serialize_window(win: TouWindow) -> dict[str, object]:
    return {
        "season": win.season.value,
        "season_short": _short_season_name(win.season.value),
        "period": win.period.value,
        "residual": win.residual,
        "structured_rule": _structured_window_rule(win),
        "provenance": _cite_dict(win.definition.provenance),
    }


def _serialize_holiday(hol: Holiday) -> dict[str, object]:
    return {
        "name": hol.name.value,
        "month": hol.month.value,
        "day_rule": hol.day_rule.value,
        "provenance": _cite_dict(hol.name.provenance),
    }


def _option_key(cat: str | None, grp: str | None) -> str:
    if cat and grp:
        return f"{cat} | {grp}"
    if cat:
        return cat
    if grp:
        return grp
    return "Standard"


def _precompute_dispatch_contexts(
    schedule: ParsedSchedule,
) -> tuple[list[dict[str, object]], str | None]:
    energy = [c for c in schedule.charges if c.kind == "energy_usage"]
    cats: Sequence[str | None] = sorted(
        {c.rate_category.value for c in energy if c.rate_category is not None}
    ) or [None]
    grps: Sequence[str | None] = sorted({c.group.value for c in energy if c.group is not None}) or [
        None
    ]
    effs: Sequence[str | None] = sorted({c.effective_from.value for c in energy}) or [None]
    seasons = sorted({w.season.value for w in schedule.tou_windows}) or sorted(
        {c.season.value for c in energy if c.season is not None}
    )

    contexts: list[dict[str, object]] = []
    for cat in cats:
        for grp in grps:
            for eff in effs:
                for sea in seasons:
                    for day_type in ("weekday", "weekend"):
                        ctx = _try_build_context(schedule, cat, grp, eff, sea, day_type)
                        if ctx is not None:
                            contexts.append(ctx)

    if contexts:
        return contexts, None
    return [], _refusal_reason_for(schedule)


def _try_build_context(
    schedule: ParsedSchedule,
    cat: str | None,
    grp: str | None,
    eff: str | None,
    sea: str,
    day_type: str,
) -> dict[str, object] | None:
    try:
        hourly, meta = build_hourly_rates(
            schedule,
            season=sea,
            day_type=day_type,
            rate_category=cat,
            group=grp,
            effective_from=eff,
        )
    except DispatchError:
        return None
    resolved_sea = meta["season"] or sea
    return {
        "option_key": _option_key(meta["rate_category"], meta["group"]),
        "rate_category": meta["rate_category"],
        "group": meta["group"],
        "effective_from": meta["effective_from"] or (eff or ""),
        "season": resolved_sea,
        "season_short": _short_season_name(resolved_sea),
        "day_type": meta["day_type"] or day_type,
        "hourly_rates": [
            {
                "hour": hr.hour,
                "period": hr.period,
                "rate_per_kwh": str(hr.rate_per_kwh),
                "unit": hr.unit,
                "rate_provenance": _cite_dict(hr.rate_provenance),
                "window_provenance": (
                    _cite_dict(hr.window_provenance) if hr.window_provenance is not None else None
                ),
            }
            for hr in hourly
        ],
    }


def _refusal_reason_for(schedule: ParsedSchedule) -> str:
    try:
        build_hourly_rates(schedule, season="Summer", day_type="weekday")
    except DispatchError as exc:
        return str(exc)
    return "24-hour dispatch unavailable"  # pragma: no cover


def _load_sorted_schedules(
    parsed_dir: Path,
) -> list[tuple[ParsedSchedule, dict[str, Any]]]:
    if not parsed_dir.is_dir():
        raise SiteError(f"parsed baseline directory does not exist: {parsed_dir}")
    paths = sorted(p for p in parsed_dir.glob("*.json") if p.is_file())
    if not paths:
        raise SiteError(f"no parsed schedule JSON files found in {parsed_dir}")
    order_rank = {doc_id: idx for idx, doc_id in enumerate(SCHEDULE_DISPLAY_ORDER)}
    loaded: list[tuple[ParsedSchedule, dict[str, Any]]] = []
    for path in paths:
        raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        parsed = load_parse(raw)
        loaded.append((parsed, raw))
    loaded.sort(
        key=lambda pair: (
            order_rank.get(pair[0].source.document_id, 999),
            pair[0].source.document_id,
        )
    )
    return loaded


def _find_charge(
    schedule: ParsedSchedule,
    *,
    effective_from: str,
    label: str | None = None,
    rate_category: str | None = None,
    season_prefix: str | None = None,
    tou_period: str | None = None,
    group: str | None = None,
    applies_to: str | None = None,
) -> Charge | None:
    for ch in schedule.charges:
        if ch.kind != "energy_usage" or ch.effective_from.value != effective_from:
            continue
        if label is not None and ch.label.value != label:
            continue
        if rate_category is not None and (
            ch.rate_category is None or ch.rate_category.value != rate_category
        ):
            continue
        if season_prefix is not None and (
            ch.season is None or not ch.season.value.startswith(season_prefix)
        ):
            continue
        if tou_period is not None and (ch.tou_period is None or ch.tou_period.value != tou_period):
            continue
        if group is not None and (ch.group is None or ch.group.value != group):
            continue
        if applies_to is not None and (ch.applies_to is None or ch.applies_to.value != applies_to):
            continue
        return ch
    return None


def _make_spread_benchmark(
    benchmark_id: str,
    label: str,
    schedule: ParsedSchedule,
    peak_charge: Charge,
    offpeak_charge: Charge,
) -> dict[str, object]:
    peak_dec = Decimal(peak_charge.price.amount.value)
    off_dec = Decimal(offpeak_charge.price.amount.value)
    spread = peak_dec - off_dec
    ratio_val = (peak_dec / off_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    rte_ratio = (off_dec / peak_dec).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    rte_pct = (off_dec * Decimal("100") / peak_dec).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return {
        "id": benchmark_id,
        "label": label,
        "document_id": schedule.source.document_id,
        "schedule_code": (
            schedule.identity.schedule_code.value if schedule.identity.schedule_code else None
        ),
        "publisher": schedule.source.publisher,
        "effective_from": peak_charge.effective_from.value,
        "peak_per_kwh": str(peak_dec),
        "offpeak_per_kwh": str(off_dec),
        "spread_per_kwh": str(spread),
        "peak_to_offpeak_ratio": f"{ratio_val:.2f}",
        "breakeven_rte_ratio": f"{rte_ratio:.4f}",
        "breakeven_rte_pct": f"{rte_pct:.1f}",
        "peak_provenance": _cite_dict(peak_charge.price.amount.provenance),
        "offpeak_provenance": _cite_dict(offpeak_charge.price.amount.provenance),
    }


#: Declarative benchmark definitions resolved live against ``data/parsed/*.json``.
BENCHMARK_SPECS: tuple[dict[str, str | None], ...] = (
    {
        "id": "smud_rtod_summer",
        "doc": "smud-r-tod",
        "label": "SMUD R-TOD (RT02) Summer weekday",
        "eff": "January 1, 2026",
        "cat": "RT02",
        "season": "Summer Season",
        "peak_tou": "Peak",
        "off_tou": "Off-Peak",
    },
    {
        "id": "smud_rtod_nonsummer",
        "doc": "smud-r-tod",
        "label": "SMUD R-TOD (RT02) Non-Summer weekday",
        "eff": "January 1, 2026",
        "cat": "RT02",
        "season": "Non-Summer Season",
        "peak_tou": "Peak",
        "off_tou": "Off-Peak",
    },
    {
        "id": "smud_citod1_summer",
        "doc": "smud-ci-tod1",
        "label": "SMUD CI-TOD1 (CITS-0) Summer weekday",
        "eff": "January 1, 2026",
        "cat": "CITS-0",
        "season": "Summer Season",
        "peak_tou": "Peak",
        "off_tou": "Off-Peak",
    },
    {
        "id": "smud_citod1_nonsummer_saver",
        "doc": "smud-ci-tod1",
        "label": "SMUD CI-TOD1 (CITS-0) Non-Summer Peak vs Saver",
        "eff": "January 1, 2026",
        "cat": "CITS-0",
        "season": "Non-Summer Season",
        "peak_tou": "Peak",
        "off_tou": "Off-Peak Saver",
    },
    {
        "id": "pge_b1_standard_summer",
        "doc": "pge-b-1",
        "label": "PG&E B-1 (Standard B-1 Rates) Summer",
        "eff": "March 1, 2026",
        "group": "Total TOU Energy Rates",
        "applies": "B-1 Rates",
        "peak_label": "Peak Summer",
        "off_label": "Off-Peak Summer",
    },
    {
        "id": "pge_b1_storage_summer",
        "doc": "pge-b-1",
        "label": "PG&E B-1 (B1-ST Storage Option) Summer",
        "eff": "March 1, 2026",
        "group": "Total TOU Energy Rates",
        "applies": "B1-ST Rates",
        "peak_label": "Peak Summer",
        "off_label": "Off-Peak Summer",
    },
    {
        "id": "pge_b1_standard_winter",
        "doc": "pge-b-1",
        "label": "PG&E B-1 (Standard B-1 Rates) Winter",
        "eff": "March 1, 2026",
        "group": "Total TOU Energy Rates",
        "applies": "B-1 Rates",
        "peak_label": "Peak Winter",
        "off_label": "Super Off-Peak Winter",
    },
    {
        "id": "pge_b1_storage_winter",
        "doc": "pge-b-1",
        "label": "PG&E B-1 (B1-ST Storage Option) Winter",
        "eff": "March 1, 2026",
        "group": "Total TOU Energy Rates",
        "applies": "B1-ST Rates",
        "peak_label": "Peak Winter",
        "off_label": "Super Off-Peak Winter",
    },
    {
        "id": "pge_etouc_generation_summer",
        "doc": "pge-e-tou-c",
        "label": "PG&E E-TOU-C (Generation component) Summer",
        "eff": "March 1, 2026",
        "group": "Generation:",
        "peak_label": "Summer (all usage)",
        "off_label": "Summer (all usage)",
        "peak_applies": "PEAK",
        "off_applies": "OFF-PEAK",
    },
    {
        "id": "pge_etouc_distribution_summer",
        "doc": "pge-e-tou-c",
        "label": "PG&E E-TOU-C (Distribution component) Summer",
        "eff": "March 1, 2026",
        "group": "Distribution**:",
        "peak_label": "Summer (all usage)",
        "off_label": "Summer (all usage)",
        "peak_applies": "PEAK",
        "off_applies": "OFF-PEAK",
    },
)


def _resolve_benchmark(
    by_id: Mapping[str, ParsedSchedule],
    spec: Mapping[str, str | None],
) -> dict[str, object] | None:
    doc_id = spec.get("doc")
    eff = spec.get("eff")
    if not doc_id or not eff or doc_id not in by_id:
        return None
    sched = by_id[doc_id]
    peak_ch = _find_charge(
        sched,
        effective_from=eff,
        label=spec.get("peak_label"),
        rate_category=spec.get("cat"),
        season_prefix=spec.get("season"),
        tou_period=spec.get("peak_tou"),
        group=spec.get("group"),
        applies_to=spec.get("peak_applies") or spec.get("applies"),
    )
    off_ch = _find_charge(
        sched,
        effective_from=eff,
        label=spec.get("off_label"),
        rate_category=spec.get("cat"),
        season_prefix=spec.get("season"),
        tou_period=spec.get("off_tou"),
        group=spec.get("group"),
        applies_to=spec.get("off_applies") or spec.get("applies"),
    )
    if peak_ch is None or off_ch is None:
        return None
    return _make_spread_benchmark(
        str(spec["id"]),
        str(spec["label"]),
        sched,
        peak_ch,
        off_ch,
    )


def compute_field_findings(parsed_dir: Path = DEFAULT_BASELINE_DIR) -> dict[str, object]:
    """Compute exact deterministic empirical findings across ``data/parsed/*.json``."""
    loaded = _load_sorted_schedules(parsed_dir)
    schedules = [pair[0] for pair in loaded]
    by_id = {s.source.document_id: s for s in schedules}

    rec_lines = sum(s.coverage.recognized_lines for s in schedules)
    content_lines = sum(s.coverage.content_lines for s in schedules)
    ratio_pct = (
        (Decimal(rec_lines) * Decimal("100") / Decimal(content_lines)).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
        if content_lines
        else Decimal("0.0")
    )
    publishers = sorted({s.source.publisher for s in schedules if s.source.publisher})
    total_citations = sum(_count_citations(raw) for _, raw in loaded)

    dispatchable = 0
    for sched in schedules:
        ctxs, _ = _precompute_dispatch_contexts(sched)
        if ctxs:
            dispatchable += 1

    benchmarks = [
        bm for spec in BENCHMARK_SPECS if (bm := _resolve_benchmark(by_id, spec)) is not None
    ]

    return {
        "corpus": {
            "schedule_count": len(schedules),
            "publisher_count": len(publishers),
            "dispatchable_schedule_count": dispatchable,
            "refused_24h_schedule_count": len(schedules) - dispatchable,
            "total_recognized_lines": rec_lines,
            "total_content_lines": content_lines,
            "corpus_line_ratio_pct": f"{ratio_pct:.1f}",
            "total_charges": sum(len(s.charges) for s in schedules),
            "energy_usage_charges": sum(
                sum(1 for c in s.charges if c.kind == "energy_usage") for s in schedules
            ),
            "fixed_charges": sum(
                sum(1 for c in s.charges if c.kind == "fixed_charge") for s in schedules
            ),
            "credit_charges": sum(
                sum(1 for c in s.charges if c.kind == "credit") for s in schedules
            ),
            "total_tou_windows": sum(len(s.tou_windows) for s in schedules),
            "total_holidays": sum(len(s.holidays) for s in schedules),
            "total_proration_rules": sum(len(s.proration) for s in schedules),
            "total_conditions": sum(len(s.conditions) for s in schedules),
            "total_citations": total_citations,
        },
        "benchmarks": benchmarks,
    }


def build_site_corpus(parsed_dir: Path = DEFAULT_BASELINE_DIR) -> dict[str, object]:
    """Build the clean structured ``schedules.json`` payload (zero verbatim PDF prose)."""
    loaded = _load_sorted_schedules(parsed_dir)
    schedules_out: list[dict[str, object]] = []
    for sched, raw in loaded:
        contexts, refusal_reason = _precompute_dispatch_contexts(sched)
        line_pct = (
            Decimal(sched.coverage.recognized_lines)
            * Decimal("100")
            / Decimal(max(1, sched.coverage.content_lines))
        ).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        id_prov = (
            _cite_dict(sched.identity.schedule_code.provenance)
            if sched.identity.schedule_code is not None
            else (
                _cite_dict(sched.identity.sheets[0].provenance) if sched.identity.sheets else None
            )
        )
        schedules_out.append(
            {
                "document_id": sched.source.document_id,
                "schedule_code": (
                    sched.identity.schedule_code.value if sched.identity.schedule_code else None
                ),
                "publisher": sched.source.publisher,
                "filename": sched.source.filename,
                "sha256": sched.source.sha256,
                "retrieved_at": sched.source.retrieved_at,
                "page_count": sched.source.page_count,
                "byte_size": sched.source.byte_size,
                "effective": sched.identity.effective.value if sched.identity.effective else None,
                "identity_provenance": id_prov,
                "recognized_lines": sched.coverage.recognized_lines,
                "content_lines": sched.coverage.content_lines,
                "line_ratio_pct": f"{line_pct:.1f}",
                "citation_count": _count_citations(raw),
                "dispatchable": bool(contexts),
                "refusal_reason": refusal_reason,
                "dispatch_contexts": contexts,
                "charges": [_serialize_charge(c) for c in sched.charges],
                "tou_windows": [_serialize_window(w) for w in sched.tou_windows],
                "holidays": [_serialize_holiday(h) for h in sched.holidays],
            }
        )

    return {
        "schema": "ca-tariff-parse/site-corpus/v1",
        "parser_version": PARSER_VERSION,
        "short_disclaimer": SHORT_DISCLAIMER,
        "disclaimer": DISCLAIMER,
        "presets": list(DER_PRESETS),
        "field_findings": compute_field_findings(parsed_dir),
        "schedules": schedules_out,
    }


def _render_initial_dispatch_rows(schedules: Sequence[ParsedSchedule]) -> str:
    """Render static SSR 24-hour rows for the first dispatchable schedule."""
    for sched in schedules:
        ctxs, _ = _precompute_dispatch_contexts(sched)
        if not ctxs:
            continue
        first = ctxs[0]
        for cand in ctxs:
            if cand["effective_from"] == "January 1, 2026" and cand["season_short"] == "Summer":
                first = cand
                break
        profile = DerProfile(
            max_charge_kw=Decimal("10"),
            charge_needed_kwh=Decimal("40"),
            battery_kwh=Decimal("13.5"),
            max_discharge_kw=Decimal("5"),
            round_trip_efficiency=Decimal("0.90"),
        )
        plan = plan_dispatch(
            sched,
            profile,
            season=str(first["season"]),
            day_type=str(first["day_type"]),
            rate_category=first["rate_category"],  # type: ignore[arg-type]
            group=first["group"],  # type: ignore[arg-type]
            effective_from=str(first["effective_from"]),
        )
        opt_hours = {s.hour: s.kwh for s in plan.optimal_charging_slots}
        dis_hours = (
            {p.discharge_hour: p.discharge_kwh for p in plan.arbitrage.pairs}
            if plan.arbitrage
            else {}
        )
        rows: list[str] = []
        for hr in plan.hourly_rates:
            act = "Idle"
            if hr.hour in opt_hours:
                act = f"EV charge {opt_hours[hr.hour].normalize():f} kWh"
            elif hr.hour in dis_hours:
                act = f"Battery discharge {dis_hours[hr.hour].normalize():f} kWh"
            rows.append(
                f"<tr>"
                f'<th scope="row" class="mono">{hr.hour:02d}:00-{hr.hour + 1:02d}:00</th>'
                f"<td>{escape(hr.period)}</td>"
                f'<td class="mono">${escape(str(hr.rate_per_kwh))}</td>'
                f"<td>{escape(act)}</td>"
                f'<td class="mono">{escape(hr.rate_provenance.locator)}</td>'
                f'<td><button type="button" class="btn cite-hour-btn" data-hour="{hr.hour}">'
                f"Cite</button></td>"
                f"</tr>"
            )
        return "\n".join(rows)
    return '<tr><td colspan="6">No 24-hour dispatchable schedules in corpus.</td></tr>'


def _render_findings_rows(benchmarks: Sequence[Mapping[str, Any]]) -> str:
    rows: list[str] = []
    for idx, bm in enumerate(benchmarks):
        peak_prov = bm["peak_provenance"]
        off_prov = bm["offpeak_provenance"]
        rows.append(
            "<tr>"
            f'<th scope="row">{escape(str(bm["label"]))}</th>'
            f'<td class="mono">${escape(str(bm["peak_per_kwh"]))}</td>'
            f'<td class="mono">${escape(str(bm["offpeak_per_kwh"]))}</td>'
            f'<td class="mono">${escape(str(bm["spread_per_kwh"]))} '
            f"({escape(str(bm['peak_to_offpeak_ratio']))}x)</td>"
            f'<td class="mono">{escape(str(bm["breakeven_rte_pct"]))}%</td>'
            f'<td class="mono">{escape(str(peak_prov["locator"]))} / '
            f"{escape(str(off_prov['locator']))}</td>"
            f'<td><button type="button" class="btn cite-finding-btn" data-finding-idx="{idx}">'
            f"Cite</button></td>"
            "</tr>"
        )
    return "\n".join(rows)


def _render_html(
    corpus: Mapping[str, Any],
    parsed_schedules: Sequence[ParsedSchedule],
) -> str:
    schedules: list[Mapping[str, Any]] = list(corpus["schedules"])
    default_sched = schedules[0]
    findings: Mapping[str, Any] = corpus["field_findings"]
    f_corpus: Mapping[str, Any] = findings["corpus"]
    benchmarks: Sequence[Mapping[str, Any]] = findings["benchmarks"]

    def _opt_label(s: Mapping[str, Any]) -> str:
        code = f" ({escape(str(s['schedule_code']))})" if s.get("schedule_code") else ""
        mode = " [24h Dispatch]" if s.get("dispatchable") else " [Rate Table Only]"
        return (
            f'<option value="{escape(str(s["document_id"]))}">'
            f"{escape(str(s['document_id']))}{code}"
            f" - {escape(str(s['publisher'] or 'Synthetic'))}{mode}</option>"
        )

    schedule_options = "\n".join(_opt_label(s) for s in schedules)
    schedule_pills = "\n".join(
        f'<button type="button" class="btn sched-pill" '
        f'data-schedule="{escape(str(s["document_id"]))}" '
        f'aria-pressed="{"true" if i == 0 else "false"}">'
        f"{escape(str(s['schedule_code'] or s['document_id']))} "
        f"({s['citation_count']} cites)</button>"
        for i, s in enumerate(schedules)
    )
    preset_buttons = "\n".join(
        f'<button type="button" class="btn preset-btn" '
        f'data-preset="{escape(p["id"])}" '
        f'aria-pressed="{"true" if i == 0 else "false"}">'
        f"{escape(p['label'])}</button>"
        for i, p in enumerate(DER_PRESETS)
    )

    initial_rows = _render_initial_dispatch_rows(parsed_schedules)
    findings_rows = _render_findings_rows(benchmarks)
    inline_json = json.dumps(corpus, ensure_ascii=False).replace("</", "<\\/")

    default_prov = default_sched.get("identity_provenance") or {
        "locator": default_sched["document_id"],
        "page": 1,
        "sheet": None,
        "section": "front",
        "line": 1,
    }

    default_code = (
        f" ({escape(str(default_sched['schedule_code']))})"
        if default_sched.get("schedule_code")
        else ""
    )
    default_id = escape(str(default_sched["document_id"]))
    default_pub = escape(str(default_sched["publisher"] or "Synthetic"))
    default_eff = escape(str(default_sched["effective"] or "Per cited sheet"))
    default_src = escape(str(default_sched["filename"] or default_sched["document_id"]))
    default_sha = escape(str(default_sched["sha256"]))
    default_sec = escape(str(default_prov["section"]))
    default_loc = escape(str(default_prov["locator"]))
    ver_esc = escape(PARSER_VERSION)
    short_disc = escape(SHORT_DISCLAIMER)
    full_disc = escape(DISCLAIMER)
    n_sched = f_corpus["schedule_count"]
    n_pub = f_corpus["publisher_count"]
    n_cites = f"{f_corpus['total_citations']:,}"
    n_rec = f_corpus["total_recognized_lines"]
    n_cont = f_corpus["total_content_lines"]
    n_chg = f_corpus["total_charges"]
    n_win = f_corpus["total_tou_windows"]
    n_hol = f_corpus["total_holidays"]

    html_lines = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '  <meta charset="utf-8">',
        '  <meta name="viewport" content="width=device-width, initial-scale=1">',
        "  <title>ca-tariff-parse | Cited California DER/EV Dispatch &amp; Tariff Explorer</title>",
        '  <meta name="description" content="Deterministic DER/EV dispatch calculator and '
        'click-to-cite provenance explorer for parsed California electricity rate schedules.">',
        '  <link rel="stylesheet" href="styles.css">',
        "</head>",
        "<body>",
        '  <a class="skip-link" href="#main-content">Skip to main content</a>',
        '  <header class="site-header">',
        '    <div class="shell">',
        '      <div class="header-inner">',
        "        <div>",
        f'          <p class="eyebrow">ca-tariff-parse v{ver_esc} · Offline Cited Baselines</p>',
        "          <h1>California DER/EV Dispatch &amp; Tariff Citation Explorer</h1>",
        '          <p class="lead">',
        "            Every hourly electricity price, time-of-use window, and battery or EV",
        "            dispatch figure traces to the published utility document, page, sheet,",
        "            section, and line. Ambiguous rules fail closed.",
        "          </p>",
        "        </div>",
        '        <div class="header-actions">',
        '          <button type="button" class="btn" id="theme-toggle">Theme: Auto</button>',
        '          <a class="nav-link" href="https://github.com/ChelseaKR/ca-tariff-parse">'
        "Source Repository</a>",
        "        </div>",
        "      </div>",
        '      <nav class="nav-bar" aria-label="Section navigation">',
        '        <a class="nav-link" href="#dispatch-explorer">Dispatch &amp; Cite Explorer</a>',
        '        <a class="nav-link" href="#schedule-inspector">7-Schedule Rate Inspector</a>',
        '        <a class="nav-link" href="#field-findings">Field Findings</a>',
        '        <a class="nav-link" href="#architecture-scale">Architecture &amp; Scale</a>',
        "      </nav>",
        "    </div>",
        "  </header>",
        '  <main id="main-content" class="shell">',
        '    <div class="disclaimer-banner" role="note">',
        f"      <strong>{short_disc}</strong> {full_disc}",
        "    </div>",
        '    <section class="panel" id="dispatch-explorer" aria-labelledby="heading-explorer">',
        '      <h2 id="heading-explorer">'
        "Interactive 24-Hour DER/EV Dispatch &amp; Provenance Explorer</h2>",
        '      <p class="panel-sub">',
        "        Choose any parsed schedule, tariff vintage, season, day type, and EV or battery",
        "        profile. Click any hour bar, summary dollar figure, or rate-table row to inspect",
        "        its exact document provenance.",
        "      </p>",
        '      <div class="preset-row" role="group" aria-label="Load and DER profile presets">',
        '        <span class="preset-label">DER / EV Presets:</span>',
        f"        {preset_buttons}",
        "      </div>",
        '      <form class="controls-grid" id="dispatch-form" '
        'aria-label="Tariff and DER parameters">',
        '        <div class="field">',
        f'          <label for="ctrl-schedule">Tariff Schedule (all {n_sched} baselines)</label>',
        '          <select id="ctrl-schedule" name="schedule">',
        f"            {schedule_options}",
        "          </select>",
        "        </div>",
        '        <div class="field">',
        '          <label for="ctrl-option">Rate Category / Component</label>',
        '          <select id="ctrl-option" name="option">',
        '            <option value="RT02">RT02</option>',
        "          </select>",
        "        </div>",
        '        <div class="field">',
        '          <label for="ctrl-effective">Effective Vintage</label>',
        '          <select id="ctrl-effective" name="effective">',
        '            <option value="January 1, 2026">January 1, 2026</option>',
        "          </select>",
        "        </div>",
        '        <div class="field">',
        '          <label for="ctrl-season">Season</label>',
        '          <select id="ctrl-season" name="season">',
        '            <option value="Summer">Summer</option>',
        '            <option value="Non-Summer">Non-Summer</option>',
        "          </select>",
        "        </div>",
        '        <div class="field">',
        '          <label for="ctrl-day-type">Day Type</label>',
        '          <select id="ctrl-day-type" name="day_type">',
        '            <option value="weekday">weekday</option>',
        '            <option value="weekend">weekend</option>',
        "          </select>",
        "        </div>",
        '        <div class="field">',
        '          <label for="ctrl-ev-kwh">EV Energy Needed (kWh)</label>',
        '          <input id="ctrl-ev-kwh" name="ev_kwh" type="number" '
        'min="0" max="240" step="0.5" value="40">',
        "        </div>",
        '        <div class="field">',
        '          <label for="ctrl-battery-kwh">Battery Capacity (kWh)</label>',
        '          <input id="ctrl-battery-kwh" name="battery_kwh" type="number" '
        'min="0" max="200" step="0.5" value="13.5">',
        "        </div>",
        '        <div class="field">',
        '          <label for="ctrl-charge-kw">Max Charge Power (kW)</label>',
        '          <input id="ctrl-charge-kw" name="charge_kw" type="number" '
        'min="0.5" max="100" step="0.1" value="10">',
        "        </div>",
        '        <div class="field">',
        '          <label for="ctrl-discharge-kw">Max Discharge Power (kW)</label>',
        '          <input id="ctrl-discharge-kw" name="discharge_kw" type="number" '
        'min="0" max="100" step="0.1" value="5">',
        "        </div>",
        '        <div class="field">',
        '          <label for="ctrl-efficiency">Round-Trip Efficiency (%)</label>',
        '          <input id="ctrl-efficiency" name="efficiency" type="number" '
        'min="1" max="100" step="1" value="90">',
        "        </div>",
        "      </form>",
        '      <div class="explorer-split">',
        "        <div>",
        '          <div id="dispatch-refusal" class="refusal-box" hidden></div>',
        '          <div id="dispatch-metrics" class="metrics-grid" '
        'aria-label="Dispatch summary figures"></div>',
        '          <div class="chart-legend" aria-label="Time-of-use period legend">',
        '            <span><span class="badge badge-offpeak">CHG / Off-Peak</span> '
        "Lowest-cost charging hours</span>",
        '            <span><span class="badge badge-midpeak">Mid-Peak</span> Shoulder hours</span>',
        '            <span><span class="badge badge-peak">DIS / Peak</span> '
        "High-cost peak / battery discharge hours</span>",
        "          </div>",
        '          <div id="hour-chart" class="hour-chart" role="group" '
        'aria-label="24-hour electricity rate and DER dispatch bars"></div>',
        "          <details open>",
        "            <summary>24-Hour Cited Rate &amp; Dispatch Table View</summary>",
        '            <div class="table-wrap" role="region" '
        'aria-label="24-hour dispatch table" tabindex="0">',
        "              <table>",
        "                <caption>24-hour cited tariff rates and DER/EV dispatch actions</caption>",
        "                <thead>",
        "                  <tr>",
        '                    <th scope="col">Hour</th>',
        '                    <th scope="col">TOU Period</th>',
        '                    <th scope="col">Rate ($/kWh)</th>',
        '                    <th scope="col">DER / EV Action</th>',
        '                    <th scope="col">Provenance Locator</th>',
        '                    <th scope="col">Inspect</th>',
        "                  </tr>",
        "                </thead>",
        '                <tbody id="hourly-table-body">',
        f"                  {initial_rows}",
        "                </tbody>",
        "              </table>",
        "            </div>",
        "          </details>",
        "        </div>",
        '        <aside class="cite-card" aria-labelledby="heading-cite-card" aria-live="polite">',
        '          <h3 id="heading-cite-card">Click-to-Cite Provenance Inspector</h3>',
        f'          <p class="cite-title" id="cite-item-title">{default_id} baseline ready</p>',
        '          <dl class="cite-dl">',
        '            <div class="cite-row"><dt>Publisher</dt>'
        f'<dd id="cite-publisher">{default_pub}</dd></div>',
        '            <div class="cite-row"><dt>Schedule ID &amp; Code</dt>'
        f'<dd id="cite-schedule">{default_id}{default_code}</dd></div>',
        '            <div class="cite-row"><dt>Effective Date</dt>'
        f'<dd id="cite-effective">{default_eff}</dd></div>',
        '            <div class="cite-row"><dt>Source Document</dt>'
        f'<dd id="cite-source">{default_src}</dd></div>',
        '            <div class="cite-row"><dt>Document SHA-256</dt>'
        f'<dd id="cite-sha256">{default_sha}</dd></div>',
        '            <div class="cite-row"><dt>Page · Sheet · Section · Line</dt>'
        f'<dd id="cite-coords">Page {default_prov["page"]} | '
        f"Section {default_sec} | Line {default_prov['line']}</dd></div>",
        '            <div class="cite-row"><dt>Canonical Locator</dt>'
        f'<dd id="cite-locator">{default_loc}</dd></div>',
        '            <div class="cite-row"><dt>Rate / Window Rule</dt>'
        '<dd id="cite-rule">Click any hour bar, summary figure, or table row '
        "to inspect its exact citation.</dd></div>",
        "          </dl>",
        f'          <p class="cite-disclaimer" id="cite-disclaimer">{short_disc}</p>',
        "        </aside>",
        "      </div>",
        "    </section>",
        '    <section class="panel" id="schedule-inspector" aria-labelledby="heading-inspector">',
        '      <h2 id="heading-inspector">'
        "Full 7-Schedule Rate-Table, TOU Window &amp; Holiday Citation Inspector</h2>",
        '      <p class="panel-sub">',
        "        Inspect every parsed charge, structured time-of-use rule, and holiday definition",
        f"        across all {n_sched} committed schedules ({n_cites} citations total, zero",
        "        verbatim PDF prose redistributed under ADR 0003).",
        "      </p>",
        '      <div class="schedule-pills" role="group" '
        'aria-label="Quick-select schedule baseline">',
        f"        {schedule_pills}",
        "      </div>",
        f'      <h3 id="inspector-schedule-heading">{default_id} parsed records</h3>',
        '      <div class="table-wrap" role="region" '
        'aria-label="Parsed charges table" tabindex="0">',
        "        <table>",
        "          <caption>Parsed tariff charges with page, sheet, section, and line</caption>",
        "          <thead>",
        "            <tr>",
        '              <th scope="col">Charge Label</th>',
        '              <th scope="col">Kind</th>',
        '              <th scope="col">Amount &amp; Unit</th>',
        '              <th scope="col">Scope (Category · Group · Season · Period)</th>',
        '              <th scope="col">Effective From</th>',
        '              <th scope="col">Locator</th>',
        '              <th scope="col">Inspect</th>',
        "            </tr>",
        "          </thead>",
        '          <tbody id="charges-table-body">',
        '            <tr><td colspan="7">Pick a schedule above to view parsed charges.</td></tr>',
        "          </tbody>",
        "        </table>",
        "      </div>",
        '      <div class="table-wrap" role="region" '
        'aria-label="Parsed time-of-use windows table" tabindex="0">',
        "        <table>",
        "          <caption>Structured time-of-use period rules and citations</caption>",
        "          <thead>",
        "            <tr>",
        '              <th scope="col">Period</th>',
        '              <th scope="col">Season</th>',
        '              <th scope="col">Structured Rule</th>',
        '              <th scope="col">Locator</th>',
        '              <th scope="col">Inspect</th>',
        "            </tr>",
        "          </thead>",
        '          <tbody id="windows-table-body">',
        '            <tr><td colspan="5">Pick a schedule above to view TOU rules.</td></tr>',
        "          </tbody>",
        "        </table>",
        "      </div>",
        '      <div class="table-wrap" role="region" '
        'aria-label="Parsed holiday rules table" tabindex="0">',
        "        <table>",
        "          <caption>Parsed off-peak holiday calendar rules and citations</caption>",
        "          <thead>",
        "            <tr>",
        '              <th scope="col">Holiday</th>',
        '              <th scope="col">Rule</th>',
        '              <th scope="col">Locator</th>',
        '              <th scope="col">Inspect</th>',
        "            </tr>",
        "          </thead>",
        '          <tbody id="holidays-table-body">',
        '            <tr><td colspan="4">Pick a schedule above to view holiday rules.</td></tr>',
        "          </tbody>",
        "        </table>",
        "      </div>",
        "    </section>",
        '    <section class="panel" id="field-findings" aria-labelledby="heading-findings">',
        '      <h2 id="heading-findings">'
        "Field Findings: Empirical TOU Spreads, Breakeven Battery Efficiency &amp; Citations</h2>",
        '      <p class="panel-sub">',
        f"        Deterministic measurements across the {n_sched} committed SMUD and PG&amp;E",
        f"        baselines ({n_rec}/{n_cont} content lines recognized, {n_chg} charges,",
        f"        {n_win} TOU windows, {n_hol} holidays, {n_cites} provenance citations).",
        "      </p>",
        "      <ul>",
        "        <li>",
        "          <strong>Residential summer spread vs winter floor (SMUD R-TOD):</strong>",
        "          On SMUD <code>R-TOD</code> (<code>RT02</code>, January 1, 2026), summer Peak",
        "          (<code>$0.3765/kWh</code>) vs Off-Peak (<code>$0.1550/kWh</code>) yields a",
        "          <code>$0.2215/kWh</code> spread (<code>2.43x</code>) and requires only",
        "          <code>41.2%</code> minimum round-trip battery efficiency; Non-Summer",
        "          (<code>$0.1776</code> vs <code>$0.1285</code>) narrows to",
        "          <code>$0.0491/kWh</code> (<code>1.38x</code>, <code>72.4%</code> min RTE).",
        "        </li>",
        "        <li>",
        "          <strong>Commercial TOU vs storage option (PG&amp;E B-1 vs B1-ST):</strong>",
        "          Standard <code>B-1 Rates</code> (March 1, 2026) carry a",
        "          <code>$0.07004/kWh</code> summer spread (<code>85.1%</code> min RTE) and a",
        "          <code>$0.03254/kWh</code> winter spread requiring <code>91.8%</code> RTE",
        "          (unprofitable at <code>90%</code> RTE). Optional <code>B1-ST Rates</code>",
        "          widen summer spread to <code>$0.18863/kWh</code> (<code>61.8%</code> min RTE)",
        "          and winter spread to <code>$0.13497/kWh</code> (<code>65.9%</code> min RTE).",
        "        </li>",
        "        <li>",
        "          <strong>Unbundled component asymmetry (PG&amp;E E-TOU-C):</strong>",
        "          On PG&amp;E <code>E-TOU-C</code> (March 1, 2026), <code>Generation:</code>",
        "          carries a <code>$0.10300/kWh</code> summer spread (<code>50.4%</code> min RTE),",
        "          five times wider than <code>Distribution**:</code> at",
        "          <code>$0.02000/kWh</code> (<code>90.2%</code> min RTE).",
        "        </li>",
        "      </ul>",
        '      <div class="table-wrap" role="region" '
        'aria-label="Empirical tariff spread benchmarks" tabindex="0">',
        "        <table>",
        "          <caption>2026 peak-to-off-peak spreads and minimum round-trip efficiency"
        "</caption>",
        "          <thead>",
        "            <tr>",
        '              <th scope="col">Schedule &amp; Rate Context</th>',
        '              <th scope="col">Peak ($/kWh)</th>',
        '              <th scope="col">Off-Peak ($/kWh)</th>',
        '              <th scope="col">Spread (Ratio)</th>',
        '              <th scope="col">Min RTE</th>',
        '              <th scope="col">Citations (Peak / Off-Peak)</th>',
        '              <th scope="col">Inspect</th>',
        "            </tr>",
        "          </thead>",
        "          <tbody>",
        f"            {findings_rows}",
        "          </tbody>",
        "        </table>",
        "      </div>",
        "    </section>",
        '    <section class="panel" id="architecture-scale" aria-labelledby="heading-arch">',
        '      <h2 id="heading-arch">Architecture &amp; Operational Scale</h2>',
        '      <p class="panel-sub">',
        "        Deterministic pipeline from published PDF geometry to cited",
        "        <code>Decimal</code> DER/EV dispatch, zero-dependency <code>stdio</code> MCP",
        "        tools, and static browser inspection.",
        "      </p>",
        '      <div class="pipeline-grid" role="list" '
        'aria-label="Deterministic tariff parsing and dispatch architecture">',
        '        <div class="stage-box" role="listitem">',
        '          <span class="stage-step">Stage 1 · Pin &amp; Extract</span>',
        "          <h3>PDF Geometry</h3>",
        "          <p>SHA-256 manifest verification, word coordinates, and ruled cell borders"
        " via lazy <code>pdfplumber</code>.</p>",
        "        </div>",
        '        <div class="stage-box" role="listitem">',
        '          <span class="stage-step">Stage 2 · Segment</span>',
        "          <h3>Profile Outline Reader</h3>",
        "          <p>Statute roman outlines and keyword-column sheets segmented without"
        " hardcoded page coordinates.</p>",
        "        </div>",
        '        <div class="stage-box" role="listitem">',
        '          <span class="stage-step">Stage 3 · Recognize &amp; Refuse</span>',
        "          <h3>Fail-Closed Recognizers</h3>",
        "          <p>Independent recognizers emit <code>Cited</code> values or trigger named"
        " refusal fences (<code>explain --fences</code>).</p>",
        "        </div>",
        '        <div class="stage-box" role="listitem">',
        '          <span class="stage-step">Stage 4 · Audit &amp; Project</span>',
        "          <h3>ParsedSchedule Baselines</h3>",
        "          <p>Dual provenance audit (<code>assert_fully_cited</code>) and ADR 0003"
        " prose-free baselines in <code>data/parsed/</code>.</p>",
        "        </div>",
        '        <div class="stage-box" role="listitem">',
        '          <span class="stage-step">Stage 5 · Compute &amp; Serve</span>',
        "          <h3>Dispatch + MCP + Static Site</h3>",
        "          <p>Zero-dep stdlib <code>Decimal</code> optimizer, <code>stdio</code>"
        " JSON-RPC MCP server, and WCAG 2.2 AAA explorer.</p>",
        "        </div>",
        "      </div>",
        '      <div class="table-wrap" role="region" '
        'aria-label="Operational telemetry and guarantees" tabindex="0">',
        "        <table>",
        "          <caption>Operational telemetry, dependency footprint, and fail-closed"
        " guarantees</caption>",
        "          <thead>",
        "            <tr>",
        '              <th scope="col">Dimension</th>',
        '              <th scope="col">Measured Value / Guarantee</th>',
        "            </tr>",
        "          </thead>",
        "          <tbody>",
        "            <tr>",
        '              <th scope="row">Pinned corpus</th>',
        f"              <td>{n_sched} schedules across {n_pub} California utilities (SMUD,"
        f" PG&amp;E); {n_chg} charges, {n_win} TOU windows, {n_hol} holidays,"
        f" {n_cites} citations</td>",
        "            </tr>",
        "            <tr>",
        '              <th scope="row">Runtime dependencies</th>',
        "              <td>0 external dependencies for baseline loader, <code>Decimal</code>"
        " dispatch engine, <code>stdio</code> MCP server, and static explorer"
        " (<code>pdfplumber</code> loaded lazily only for raw PDF extraction)</td>",
        "            </tr>",
        "            <tr>",
        '              <th scope="row">Arithmetic &amp; determinism</th>',
        "              <td>Exact Python <code>Decimal</code> and browser scaled"
        " <code>BigInt</code> fixed-point math; byte-identical JSON, CSV, iCalendar,"
        " and HTML builds</td>",
        "            </tr>",
        "            <tr>",
        '              <th scope="row">Fail-closed guarantees</th>',
        "              <td>Dual provenance gate (<code>Cited</code> +"
        " <code>assert_fully_cited</code>), named refusal fences, 3-state structural"
        " checker, and CI MCP <code>tool_use</code> evaluation gate</td>",
        "            </tr>",
        "            <tr>",
        '              <th scope="row">Redistribution &amp; privacy</th>',
        "              <td>ADR 0003 compliant: zero source PDFs and zero verbatim PDF prose"
        " snippets shipped; zero network calls, analytics, or cookies</td>",
        "            </tr>",
        "          </tbody>",
        "        </table>",
        "      </div>",
        "    </section>",
        "  </main>",
        '  <footer class="site-footer">',
        '    <div class="shell">',
        f"      <p><strong>{short_disc}</strong></p>",
        f"      <p>Built deterministically by <code>ca-tariff-parse site</code> (v{ver_esc})"
        " from committed watch baselines under <code>data/parsed/</code>."
        " Licensed under Apache-2.0.</p>",
        "    </div>",
        "  </footer>",
        f'  <script id="schedules-data" type="application/json">{inline_json}</script>',
        '  <script src="app.js" defer></script>',
        "</body>",
        "</html>",
    ]
    return "\n".join(html_lines) + "\n"


def build_site(
    out_dir: Path,
    *,
    parsed_dir: Path = DEFAULT_BASELINE_DIR,
) -> dict[str, Path]:
    """Render ``index.html``, ``styles.css``, ``app.js``, and ``schedules.json``."""
    loaded = _load_sorted_schedules(parsed_dir)
    parsed_schedules = [pair[0] for pair in loaded]
    corpus = build_site_corpus(parsed_dir)

    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "index.html": out_dir / "index.html",
        "styles.css": out_dir / "styles.css",
        "app.js": out_dir / "app.js",
        "schedules.json": out_dir / "schedules.json",
    }
    paths["schedules.json"].write_text(
        json.dumps(corpus, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    paths["styles.css"].write_text(render_stylesheet(), encoding="utf-8")
    paths["app.js"].write_text(APP_JS, encoding="utf-8")
    paths["index.html"].write_text(_render_html(corpus, parsed_schedules), encoding="utf-8")
    return paths
