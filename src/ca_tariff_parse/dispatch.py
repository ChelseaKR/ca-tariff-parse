"""Deterministic, cited DER and EV dispatch calculator.

Computes exact 24-hour electricity rate schedules, optimal EV/battery charging
windows, and battery arbitrage windows directly from a :class:`ParsedSchedule`.

Every hourly rate and every charge/discharge decision carries the verbatim
:class:`Provenance` citation from the parsed tariff document. Nothing is
interpolated or defaulted to zero: if any hour lacks a parsed rate, or if
multiple charges match ambiguously without disambiguation, this module fails
closed with :class:`DispatchError`.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from .calendar import _month, _nth_weekday, _season_months, _time
from .model import DISCLAIMER, Charge, Holiday, ParsedSchedule, Provenance, TouWindow

__all__ = [
    "ArbitragePair",
    "ArbitragePlan",
    "ChargeSlot",
    "DerProfile",
    "DispatchError",
    "DispatchPlan",
    "HourlyRate",
    "build_hourly_rates",
    "format_dispatch_summary",
    "lookup_hourly_rate",
    "plan_dispatch",
]

VALID_DAY_TYPES = frozenset({"weekday", "weekend"})

#: Matches "May 1, 2025", "January 1, 2026", "March 1, 2026", etc.
EFFECTIVE_DATE_RE = re.compile(r"\A([A-Za-z]+)\.?\s+(\d{1,2}),\s*(\d{4})\Z")

#: Matches prose window definitions such as:
#: - "Weekdays between noon and midnight except during the Peak hours."
#: - "Weekdays between 4:00 p.m. and 9:00 p.m., excluding holidays"
#: - "Every day between 9:00 a.m. and 4:00 p.m., including holidays"
PROSE_WINDOW_RE = re.compile(
    r"\A(?P<days>weekdays|weekends|every\s+day|all\s+days|daily)\s+"
    r"between\s+(?P<start>noon|midnight|\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?)\s+"
    r"and\s+(?P<end>noon|midnight|\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?)"
    r"(?:(?:,\s*|\s+)(?P<tail>.+?))?\.?\Z",
    re.IGNORECASE,
)

EXCEPT_PERIOD_RE = re.compile(
    r"\Aexcept\s+during\s+(?:the\s+)?(?P<period>.+?)\s+hours?\Z",
    re.IGNORECASE,
)

HOLIDAY_CLAUSE_RE = re.compile(
    r"\A(?P<mode>including|excluding)\s+holidays?\Z",
    re.IGNORECASE,
)

ORDINAL_DAY_RE = re.compile(
    r"\A(first|second|third|fourth|fifth)\s+"
    r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\Z",
    re.IGNORECASE,
)
LAST_DAY_RE = re.compile(
    r"\Alast\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\Z",
    re.IGNORECASE,
)
FIXED_DAY_RE = re.compile(r"\A(\d{1,2})\Z")

WEEKDAY_NAMES = {
    "monday": "MO",
    "tuesday": "TU",
    "wednesday": "WE",
    "thursday": "TH",
    "friday": "FR",
    "saturday": "SA",
    "sunday": "SU",
}
ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5}

DAY_TYPE_MATCHERS: dict[str, frozenset[str]] = {
    "weekdays": frozenset({"weekday"}),
    "weekends": frozenset({"weekend"}),
    "every day": frozenset({"weekday", "weekend"}),
    "all days": frozenset({"weekday", "weekend"}),
    "daily": frozenset({"weekday", "weekend"}),
}


class DispatchError(ValueError):
    """Raised when dispatch or rate lookup cannot be computed honestly."""


@dataclass(frozen=True, slots=True)
class DerProfile:
    """Parameters for an EV charger and/or stationary battery."""

    max_charge_kw: Decimal
    charge_needed_kwh: Decimal = Decimal("0")
    battery_kwh: Decimal = Decimal("0")
    max_discharge_kw: Decimal = Decimal("0")
    round_trip_efficiency: Decimal = Decimal("0.90")

    def __post_init__(self) -> None:
        if self.max_charge_kw <= 0:
            raise DispatchError("max_charge_kw must be greater than 0")
        if self.charge_needed_kwh < 0:
            raise DispatchError("charge_needed_kwh cannot be negative")
        if self.battery_kwh < 0:
            raise DispatchError("battery_kwh cannot be negative")
        if self.max_discharge_kw < 0:
            raise DispatchError("max_discharge_kw cannot be negative")
        if self.charge_needed_kwh == 0 and self.battery_kwh == 0:
            raise DispatchError("at least one of charge_needed_kwh or battery_kwh must be > 0")
        if not (Decimal("0") < self.round_trip_efficiency <= Decimal("1")):
            raise DispatchError("round_trip_efficiency must be in (0, 1]")


@dataclass(frozen=True, slots=True)
class HourlyRate:
    """Exact cited rate for a single clock hour (0 = 00:00-01:00 .. 23 = 23:00-24:00)."""

    hour: int
    period: str
    rate_per_kwh: Decimal
    unit: str
    rate_provenance: Provenance
    window_provenance: Provenance | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "hour": self.hour,
            "period": self.period,
            "rate_per_kwh": str(self.rate_per_kwh),
            "unit": self.unit,
            "rate_provenance": self.rate_provenance.to_json(),
            "window_provenance": (
                self.window_provenance.to_json() if self.window_provenance is not None else None
            ),
        }


@dataclass(frozen=True, slots=True)
class ChargeSlot:
    """One hour of scheduled EV or battery charging."""

    hour: int
    period: str
    kwh: Decimal
    rate_per_kwh: Decimal
    cost: Decimal
    rate_provenance: Provenance
    window_provenance: Provenance | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "hour": self.hour,
            "period": self.period,
            "kwh": _fmt_decimal(self.kwh),
            "rate_per_kwh": str(self.rate_per_kwh),
            "cost": _fmt_money(self.cost),
            "rate_provenance": self.rate_provenance.to_json(),
            "window_provenance": (
                self.window_provenance.to_json() if self.window_provenance is not None else None
            ),
        }


@dataclass(frozen=True, slots=True)
class ArbitragePair:
    """One profitable charge-then-discharge arbitrage pairing."""

    charge_hour: int
    charge_period: str
    charge_kwh: Decimal
    charge_rate_per_kwh: Decimal
    charge_cost: Decimal
    charge_provenance: Provenance
    discharge_hour: int
    discharge_period: str
    discharge_kwh: Decimal
    discharge_rate_per_kwh: Decimal
    discharge_value: Decimal
    discharge_provenance: Provenance
    net_savings: Decimal

    def to_dict(self) -> dict[str, object]:
        return {
            "charge_hour": self.charge_hour,
            "charge_period": self.charge_period,
            "charge_kwh": _fmt_decimal(self.charge_kwh),
            "charge_rate_per_kwh": str(self.charge_rate_per_kwh),
            "charge_cost": _fmt_money(self.charge_cost),
            "charge_provenance": self.charge_provenance.to_json(),
            "discharge_hour": self.discharge_hour,
            "discharge_period": self.discharge_period,
            "discharge_kwh": _fmt_decimal(self.discharge_kwh),
            "discharge_rate_per_kwh": str(self.discharge_rate_per_kwh),
            "discharge_value": _fmt_money(self.discharge_value),
            "discharge_provenance": self.discharge_provenance.to_json(),
            "net_savings": _fmt_money(self.net_savings),
        }


@dataclass(frozen=True, slots=True)
class ArbitragePlan:
    """Daily battery arbitrage / peak-shaving plan."""

    pairs: tuple[ArbitragePair, ...]
    total_charge_kwh: Decimal
    total_discharge_kwh: Decimal
    total_charge_cost: Decimal
    total_discharge_value: Decimal
    net_daily_savings: Decimal
    round_trip_efficiency: Decimal

    def to_dict(self) -> dict[str, object]:
        return {
            "pairs": [pair.to_dict() for pair in self.pairs],
            "total_charge_kwh": _fmt_decimal(self.total_charge_kwh),
            "total_discharge_kwh": _fmt_decimal(self.total_discharge_kwh),
            "total_charge_cost": _fmt_money(self.total_charge_cost),
            "total_discharge_value": _fmt_money(self.total_discharge_value),
            "net_daily_savings": _fmt_money(self.net_daily_savings),
            "round_trip_efficiency": _fmt_decimal(self.round_trip_efficiency),
        }


@dataclass(frozen=True, slots=True)
class DispatchPlan:
    """Complete deterministic DER / EV dispatch result with full provenance."""

    document_id: str
    schedule_code: str | None
    publisher: str | None
    season: str
    day_type: str
    on_date: str | None
    rate_category: str | None
    effective_from: str
    group: str | None
    hourly_rates: tuple[HourlyRate, ...]
    charge_needed_kwh: Decimal
    battery_kwh: Decimal
    max_charge_kw: Decimal
    max_discharge_kw: Decimal
    round_trip_efficiency: Decimal
    optimal_charging_slots: tuple[ChargeSlot, ...]
    optimal_charging_cost: Decimal
    naive_peak_charging_slots: tuple[ChargeSlot, ...]
    naive_peak_charging_cost: Decimal
    charging_savings: Decimal
    arbitrage: ArbitragePlan | None
    disclaimer: str = DISCLAIMER

    def to_dict(self) -> dict[str, object]:
        return {
            "document_id": self.document_id,
            "schedule_code": self.schedule_code,
            "publisher": self.publisher,
            "season": self.season,
            "day_type": self.day_type,
            "on_date": self.on_date,
            "rate_category": self.rate_category,
            "effective_from": self.effective_from,
            "group": self.group,
            "profile": {
                "charge_needed_kwh": _fmt_decimal(self.charge_needed_kwh),
                "battery_kwh": _fmt_decimal(self.battery_kwh),
                "max_charge_kw": _fmt_decimal(self.max_charge_kw),
                "max_discharge_kw": _fmt_decimal(self.max_discharge_kw),
                "round_trip_efficiency": _fmt_decimal(self.round_trip_efficiency),
            },
            "hourly_rates": [slot.to_dict() for slot in self.hourly_rates],
            "charging": {
                "optimal_slots": [slot.to_dict() for slot in self.optimal_charging_slots],
                "optimal_cost": _fmt_money(self.optimal_charging_cost),
                "naive_peak_slots": [slot.to_dict() for slot in self.naive_peak_charging_slots],
                "naive_peak_cost": _fmt_money(self.naive_peak_charging_cost),
                "savings": _fmt_money(self.charging_savings),
            },
            "arbitrage": self.arbitrage.to_dict() if self.arbitrage is not None else None,
            "disclaimer": self.disclaimer,
        }


@dataclass(frozen=True, slots=True)
class _ParsedWindow:
    window: TouWindow
    day_types: frozenset[str]
    start_hour: int
    end_hour: int
    except_period: str | None
    excludes_holidays: bool


def _fmt_decimal(value: Decimal) -> str:
    normalized = value.normalize()
    text = format(normalized, "f")
    return "0" if text in ("-0", "-0.0") else text


def _fmt_money(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.0001')):.4f}"


def _to_decimal(value: Decimal | float | int | str, field: str) -> Decimal:
    if isinstance(value, bool):
        raise DispatchError(f"{field} must be a number, not bool")
    try:
        return Decimal(str(value))
    except InvalidOperation as exc:
        raise DispatchError(f"invalid decimal for {field}: {value!r}") from exc


def _parse_iso_date(value: dt.date | str | None) -> dt.date | None:
    if value is None:
        return None
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(value.strip())
    except ValueError as exc:
        raise DispatchError(f"invalid ISO date {value!r}; expected YYYY-MM-DD") from exc


def _parse_effective_date(label: str) -> dt.date | None:
    match = EFFECTIVE_DATE_RE.match(label.strip())
    if match is None:
        return None
    month = _month(match.group(1))
    if month is None:
        return None
    try:
        return dt.date(int(match.group(3)), month, int(match.group(2)))
    except ValueError:
        return None


def _is_schedule_holiday(on_date: dt.date, holidays: Sequence[Holiday]) -> bool:
    for holiday in holidays:
        month = _month(holiday.month.value)
        if month != on_date.month:
            continue
        rule = holiday.day_rule.value.strip()
        fixed = FIXED_DAY_RE.match(rule)
        if fixed and int(fixed.group(1)) == on_date.day:
            return True
        ordinal = ORDINAL_DAY_RE.match(rule)
        if ordinal:
            wd = WEEKDAY_NAMES[ordinal.group(2).lower()]
            pos = ORDINALS[ordinal.group(1).lower()]
            if _nth_weekday_in_year(on_date.year, month, wd, pos) == on_date.day:
                return True
        last = LAST_DAY_RE.match(rule)
        if last:
            wd = WEEKDAY_NAMES[last.group(1).lower()]
            if _nth_weekday_in_year(on_date.year, month, wd, -1) == on_date.day:
                return True
    return False


def _nth_weekday_in_year(year: int, month: int, weekday: str, ordinal: int) -> int:
    # Check using calendar._nth_weekday logic for the actual target year.
    order = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
    target = order.index(weekday)
    days = []
    for day in range(1, 32):
        try:
            candidate = dt.date(year, month, day)
        except ValueError:
            break
        if candidate.weekday() == target:
            days.append(day)
    if not days:  # pragma: no cover
        return _nth_weekday(month, weekday, ordinal)
    return days[-1] if ordinal == -1 else days[ordinal - 1]


def _normalize_season_key(text: str) -> str:
    lower = text.strip().lower()
    if lower.startswith("non-summer"):
        return "non-summer"
    if lower.startswith("summer"):
        return "summer"
    if lower.startswith("winter"):
        return "winter"
    if lower.startswith("all year"):
        return "all year"
    return lower.split("(")[0].strip()


def _season_months_loose(text: str) -> tuple[int, ...] | None:
    strict = _season_months(text)
    if strict is not None:
        return strict
    # Handle "Summer (service from June 1 through September 30)" or "(June - September)"
    cleaned = re.sub(r"\bthrough\b", "-", text, flags=re.IGNORECASE)
    strict = _season_months(cleaned)
    if strict is not None:
        return strict
    pair = re.search(r"\(([A-Za-z]+)\s*(?:-|–|—|to)\s*([A-Za-z]+)\)", text)
    if pair is None:
        return None
    start_m = _month(pair.group(1))
    end_m = _month(pair.group(2))
    if start_m is None or end_m is None:
        return None
    months = []
    current = start_m
    for _ in range(12):
        months.append(current)
        if current == end_m:
            return tuple(months)
        current = current % 12 + 1
    return None  # pragma: no cover


def _available_seasons(schedule: ParsedSchedule) -> list[str]:
    seen: list[str] = []
    for window in schedule.tou_windows:
        if window.season.value not in seen:
            seen.append(window.season.value)
    if seen:
        return seen
    for charge in _energy_charges(schedule):
        if charge.season is not None and charge.season.value not in seen:
            seen.append(charge.season.value)
    return seen


def _resolve_season(
    schedule: ParsedSchedule,
    season: str | None,
    on_date: dt.date | None,
) -> str:
    available = _available_seasons(schedule)
    if not available:
        raise DispatchError(
            f"schedule {schedule.source.document_id!r} states no seasons for energy rates"
        )
    if season is not None:
        wanted = _normalize_season_key(season)
        matches = [
            cand
            for cand in available
            if cand.lower() == season.strip().lower() or _normalize_season_key(cand) == wanted
        ]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise DispatchError(f"season {season!r} is ambiguous; matches: {', '.join(matches)}")
        raise DispatchError(
            f"season {season!r} not found in {schedule.source.document_id!r}; "
            f"available: {', '.join(available)}"
        )
    if on_date is None:
        raise DispatchError(
            "provide either season or date to resolve the tariff season; "
            f"available seasons: {', '.join(available)}"
        )
    matched = [
        cand
        for cand in available
        if (months := _season_months_loose(cand)) is not None and on_date.month in months
    ]
    if len(matched) == 1:
        return matched[0]
    raise DispatchError(
        f"cannot uniquely resolve season for date {on_date.isoformat()} in "
        f"{schedule.source.document_id!r}; available: {', '.join(available)}"
    )


def _resolve_day_type(
    schedule: ParsedSchedule,
    day_type: str | None,
    on_date: dt.date | None,
) -> tuple[str, bool]:
    """Return ``(day_type, is_holiday)``."""
    is_holiday = on_date is not None and _is_schedule_holiday(on_date, schedule.holidays)
    if day_type is not None:
        normalized = day_type.strip().lower()
        if normalized not in VALID_DAY_TYPES:
            raise DispatchError(
                f"day_type must be one of {sorted(VALID_DAY_TYPES)}, got {day_type!r}"
            )
        return normalized, is_holiday
    if on_date is not None:
        if is_holiday or on_date.weekday() >= 5:
            return "weekend", is_holiday
        return "weekday", False
    return "weekday", False


def _hour_from_clock(text: str, *, is_end: bool) -> int | None:
    parsed = _time(text)
    if parsed is None:
        return None
    hour, minute = parsed
    if minute != 0:
        return None
    if is_end and hour == 0:
        return 24
    return hour


def _parse_window(window: TouWindow) -> _ParsedWindow:
    if window.start is not None and window.end is not None and window.day_type is not None:
        days = DAY_TYPE_MATCHERS.get(window.day_type.value.strip().lower())
        start_h = _hour_from_clock(window.start.value, is_end=False)
        end_h = _hour_from_clock(window.end.value, is_end=True)
        if days is not None and start_h is not None and end_h is not None and end_h > start_h:
            return _ParsedWindow(window, days, start_h, end_h, None, False)

    match = PROSE_WINDOW_RE.match(window.definition.value.strip())
    if match is None:
        raise DispatchError(
            f"cannot parse TOU window {window.period.value!r} at "
            f"{window.definition.provenance.locator}: {window.definition.value!r}"
        )
    days_key = " ".join(match.group("days").lower().split())
    days = DAY_TYPE_MATCHERS.get(days_key)
    start_h = _hour_from_clock(match.group("start"), is_end=False)
    end_h = _hour_from_clock(match.group("end"), is_end=True)
    if days is None or start_h is None or end_h is None or end_h <= start_h:
        raise DispatchError(
            f"unsupported TOU window hours for {window.period.value!r} at "
            f"{window.definition.provenance.locator}: {window.definition.value!r}"
        )
    except_period: str | None = None
    excludes_holidays = False
    tail = match.group("tail")
    if tail:
        exc_match = EXCEPT_PERIOD_RE.match(tail.strip())
        hol_match = HOLIDAY_CLAUSE_RE.match(tail.strip())
        if exc_match is not None:
            except_period = exc_match.group("period").strip()
        elif hol_match is not None:
            excludes_holidays = hol_match.group("mode").lower() == "excluding"
        else:
            raise DispatchError(
                f"unsupported TOU window qualifier {tail!r} at "
                f"{window.definition.provenance.locator}"
            )
    return _ParsedWindow(window, days, start_h, end_h, except_period, excludes_holidays)


def _place_window_hours(
    assigned: dict[int, tuple[str, Provenance]],
    pw: _ParsedWindow,
    day_type: str,
    is_holiday: bool,
) -> None:
    if day_type not in pw.day_types or (is_holiday and pw.excludes_holidays):
        return
    for hour in range(pw.start_hour, pw.end_hour):
        if hour in assigned:
            if (
                pw.except_period is not None
                and assigned[hour][0].lower() == pw.except_period.lower()
            ):
                continue
            raise DispatchError(
                f"ambiguous TOU hour {hour:02d}:00 matches both "
                f"{assigned[hour][0]!r} and {pw.window.period.value!r}"
            )
        assigned[hour] = (pw.window.period.value, pw.window.definition.provenance)


def _assign_period_hours(
    windows: Sequence[TouWindow],
    day_type: str,
    is_holiday: bool,
) -> dict[int, tuple[str, Provenance]]:
    residuals = [w for w in windows if w.residual]
    if len(residuals) > 1:
        raise DispatchError("multiple residual TOU windows stated for the same season")
    parsed = [_parse_window(w) for w in windows if not w.residual]
    assigned: dict[int, tuple[str, Provenance]] = {}

    for pw in parsed:
        if pw.except_period is None:
            _place_window_hours(assigned, pw, day_type, is_holiday)
    for pw in parsed:
        if pw.except_period is not None:
            _place_window_hours(assigned, pw, day_type, is_holiday)

    if residuals:
        residual = residuals[0]
        for hour in range(24):
            if hour not in assigned:
                assigned[hour] = (residual.period.value, residual.definition.provenance)

    missing = [hour for hour in range(24) if hour not in assigned]
    if missing:
        raise DispatchError(f"TOU windows do not cover all 24 hours; missing hours: {missing}")
    return assigned


def _energy_charges(schedule: ParsedSchedule) -> list[Charge]:
    return [c for c in schedule.charges if c.kind == "energy_usage"]


def _charge_season_matches(charge: Charge, season_key: str) -> bool:
    if charge.season is not None:
        return _normalize_season_key(charge.season.value) == season_key
    label_key = _normalize_season_key(charge.label.value)
    return label_key == season_key


def _charge_period_matches(charge: Charge, period: str) -> bool:
    target = period.strip().lower()
    if charge.tou_period is not None:
        return charge.tou_period.value.strip().lower() == target
    if charge.applies_to is not None:
        return charge.applies_to.value.strip().lower() == target
    return False


def _select_rate_category(
    charges: Sequence[Charge],
    rate_category: str | None,
) -> tuple[list[Charge], str | None]:
    categories = sorted({c.rate_category.value for c in charges if c.rate_category is not None})
    if rate_category is not None:
        filtered = [
            c
            for c in charges
            if c.rate_category is not None
            and c.rate_category.value.lower() == rate_category.strip().lower()
        ]
        if not filtered:
            raise DispatchError(
                f"rate_category {rate_category!r} not found; available: {', '.join(categories)}"
            )
        return filtered, filtered[0].rate_category.value  # type: ignore[union-attr]
    if not categories:
        return list(charges), None
    if len(categories) == 1:
        return list(charges), categories[0]
    raise DispatchError(
        "schedule has multiple rate categories; specify rate_category from: "
        + ", ".join(categories)
    )


def _select_group(
    charges: Sequence[Charge],
    group: str | None,
) -> tuple[list[Charge], str | None]:
    groups = sorted({c.group.value for c in charges if c.group is not None})
    if group is not None:
        filtered = [
            c
            for c in charges
            if c.group is not None and c.group.value.lower() == group.strip().lower()
        ]
        if not filtered:
            raise DispatchError(f"group {group!r} not found; available: {', '.join(groups)}")
        return filtered, filtered[0].group.value  # type: ignore[union-attr]
    return list(charges), groups[0] if len(groups) == 1 else None


def _select_effective_from(
    charges: Sequence[Charge],
    effective_from: str | None,
    on_date: dt.date | None,
) -> tuple[list[Charge], str]:
    labels = sorted({c.effective_from.value for c in charges})
    if not labels:
        raise DispatchError("no energy charges available after filtering")
    if effective_from is not None:
        filtered = [
            c for c in charges if c.effective_from.value.lower() == effective_from.strip().lower()
        ]
        if not filtered:
            raise DispatchError(
                f"effective_from {effective_from!r} not found; available: {', '.join(labels)}"
            )
        return filtered, filtered[0].effective_from.value
    if len(labels) == 1:
        return list(charges), labels[0]
    if on_date is None:
        raise DispatchError(
            "schedule has multiple effective dates; specify effective_from or date. "
            f"Available: {', '.join(labels)}"
        )
    dated: list[tuple[dt.date, str]] = []
    for label in labels:
        parsed = _parse_effective_date(label)
        if parsed is not None and parsed <= on_date:
            dated.append((parsed, label))
    if not dated:
        raise DispatchError(
            f"no effective date is on or before {on_date.isoformat()}; "
            f"available: {', '.join(labels)}"
        )
    dated.sort(key=lambda item: item[0])
    chosen = dated[-1][1]
    return [c for c in charges if c.effective_from.value == chosen], chosen


def _match_single_charge(
    charges: Sequence[Charge],
    period: str | None,
    season_label: str,
) -> Charge:
    if period is None:
        matched = [c for c in charges if c.tou_period is None]
    else:
        matched = [c for c in charges if _charge_period_matches(c, period)]
    if not matched:
        what = f"period {period!r}" if period else "flat energy usage"
        raise DispatchError(f"no parsed energy rate found for {what} in season {season_label!r}")
    if len(matched) > 1:
        groups = sorted({c.group.value for c in matched if c.group is not None})
        hint = f" (disambiguate with group from: {', '.join(groups)})" if len(groups) > 1 else ""
        what = f"period {period!r}" if period else "flat energy usage"
        raise DispatchError(
            f"ambiguous energy rate for {what} in season {season_label!r}: "
            f"{len(matched)} charges matched{hint}"
        )
    return matched[0]


def _resolved_context(
    schedule: ParsedSchedule,
    *,
    season: str | None,
    on_date: dt.date | str | None,
    day_type: str | None,
    rate_category: str | None,
    effective_from: str | None,
    group: str | None,
) -> tuple[str, str, dt.date | None, bool, list[Charge], str | None, str, str | None]:
    parsed_date = _parse_iso_date(on_date)
    energy = _energy_charges(schedule)
    if not energy:
        raise DispatchError(
            f"schedule {schedule.source.document_id!r} has no parsed energy_usage charges"
        )
    resolved_season = _resolve_season(schedule, season, parsed_date)
    resolved_day, is_holiday = _resolve_day_type(schedule, day_type, parsed_date)
    season_key = _normalize_season_key(resolved_season)
    seasonal = [c for c in energy if _charge_season_matches(c, season_key)]
    if not seasonal:
        raise DispatchError(
            f"no energy charges found for season {resolved_season!r} "
            f"in {schedule.source.document_id!r}"
        )
    by_cat, chosen_cat = _select_rate_category(seasonal, rate_category)
    by_group, chosen_group = _select_group(by_cat, group)
    by_eff, chosen_eff = _select_effective_from(by_group, effective_from, parsed_date)
    return (
        resolved_season,
        resolved_day,
        parsed_date,
        is_holiday,
        by_eff,
        chosen_cat,
        chosen_eff,
        chosen_group,
    )


def build_hourly_rates(
    schedule: ParsedSchedule,
    *,
    season: str | None = None,
    on_date: dt.date | str | None = None,
    day_type: str | None = None,
    rate_category: str | None = None,
    effective_from: str | None = None,
    group: str | None = None,
) -> tuple[tuple[HourlyRate, ...], dict[str, str | None]]:
    """Build a 24-hour cited rate schedule, failing closed on any gap or ambiguity."""
    (
        resolved_season,
        resolved_day,
        parsed_date,
        is_holiday,
        charges,
        chosen_cat,
        chosen_eff,
        chosen_group,
    ) = _resolved_context(
        schedule,
        season=season,
        on_date=on_date,
        day_type=day_type,
        rate_category=rate_category,
        effective_from=effective_from,
        group=group,
    )
    meta: dict[str, str | None] = {
        "season": resolved_season,
        "day_type": resolved_day,
        "on_date": parsed_date.isoformat() if parsed_date is not None else None,
        "rate_category": chosen_cat,
        "effective_from": chosen_eff,
        "group": chosen_group,
    }
    if not schedule.tou_windows:
        charge = _match_single_charge(charges, None, resolved_season)
        rate = _to_decimal(charge.price.amount.value, "charge.price.amount")
        hourly = tuple(
            HourlyRate(
                hour=h,
                period="Flat",
                rate_per_kwh=rate,
                unit=charge.price.unit.value,
                rate_provenance=charge.price.amount.provenance,
                window_provenance=None,
            )
            for h in range(24)
        )
        return hourly, meta

    season_key = _normalize_season_key(resolved_season)
    season_windows = [
        w for w in schedule.tou_windows if _normalize_season_key(w.season.value) == season_key
    ]
    if not season_windows:
        raise DispatchError(
            f"no TOU windows found for season {resolved_season!r} "
            f"in {schedule.source.document_id!r}"
        )
    hour_map = _assign_period_hours(season_windows, resolved_day, is_holiday)
    period_charges: dict[str, Charge] = {}
    hourly_list: list[HourlyRate] = []
    for hour in range(24):
        period_name, window_prov = hour_map[hour]
        if period_name not in period_charges:
            period_charges[period_name] = _match_single_charge(
                charges, period_name, resolved_season
            )
        charge = period_charges[period_name]
        hourly_list.append(
            HourlyRate(
                hour=hour,
                period=period_name,
                rate_per_kwh=_to_decimal(charge.price.amount.value, "charge.price.amount"),
                unit=charge.price.unit.value,
                rate_provenance=charge.price.amount.provenance,
                window_provenance=window_prov,
            )
        )
    return tuple(hourly_list), meta


def lookup_hourly_rate(
    schedule: ParsedSchedule,
    hour: int,
    *,
    season: str | None = None,
    on_date: dt.date | str | None = None,
    day_type: str | None = None,
    rate_category: str | None = None,
    effective_from: str | None = None,
    group: str | None = None,
) -> tuple[HourlyRate, dict[str, str | None]]:
    """Return the exact cited hourly rate for a single hour (0-23)."""
    if isinstance(hour, bool) or not isinstance(hour, int) or not (0 <= hour <= 23):
        raise DispatchError(f"hour must be an integer between 0 and 23, got {hour!r}")
    hourly, meta = build_hourly_rates(
        schedule,
        season=season,
        on_date=on_date,
        day_type=day_type,
        rate_category=rate_category,
        effective_from=effective_from,
        group=group,
    )
    return hourly[hour], meta


def _allocate_charging(
    ordered_hours: Sequence[HourlyRate],
    energy_kwh: Decimal,
    max_charge_kw: Decimal,
) -> tuple[tuple[ChargeSlot, ...], Decimal]:
    if energy_kwh == 0:
        return (), Decimal("0")
    remaining = energy_kwh
    slots: list[ChargeSlot] = []
    for hr in ordered_hours:
        if remaining <= 0:
            break
        take = min(remaining, max_charge_kw)
        cost = take * hr.rate_per_kwh
        slots.append(
            ChargeSlot(
                hour=hr.hour,
                period=hr.period,
                kwh=take,
                rate_per_kwh=hr.rate_per_kwh,
                cost=cost,
                rate_provenance=hr.rate_provenance,
                window_provenance=hr.window_provenance,
            )
        )
        remaining -= take
    slots.sort(key=lambda s: s.hour)
    total_cost = sum((s.cost for s in slots), Decimal("0"))
    return tuple(slots), total_cost


def _plan_arbitrage(
    hourly_rates: Sequence[HourlyRate],
    battery_kwh: Decimal,
    max_charge_kw: Decimal,
    max_discharge_kw: Decimal,
    efficiency: Decimal,
) -> ArbitragePlan:
    cheapest = sorted(hourly_rates, key=lambda h: (h.rate_per_kwh, h.hour))
    priciest = sorted(hourly_rates, key=lambda h: (-h.rate_per_kwh, h.hour))
    charge_cap = {h.hour: max_charge_kw for h in hourly_rates}
    discharge_cap = {h.hour: max_discharge_kw for h in hourly_rates}
    remaining_battery = battery_kwh
    pairs: list[ArbitragePair] = []

    ci = 0
    di = 0
    while ci < len(cheapest) and di < len(priciest) and remaining_battery > 0:
        ch = cheapest[ci]
        dh = priciest[di]
        if ch.hour == dh.hour or dh.rate_per_kwh * efficiency <= ch.rate_per_kwh:
            break
        max_charge_avail = min(remaining_battery, charge_cap[ch.hour])
        max_discharge_from_charge = max_charge_avail * efficiency
        if max_discharge_from_charge <= discharge_cap[dh.hour]:
            charge_kwh = max_charge_avail
            discharge_kwh = max_discharge_from_charge
            charge_cap[ch.hour] -= charge_kwh
            discharge_cap[dh.hour] -= discharge_kwh
        else:
            discharge_kwh = discharge_cap[dh.hour]
            charge_kwh = discharge_kwh / efficiency
            charge_cap[ch.hour] -= charge_kwh
            discharge_cap[dh.hour] = Decimal("0")
        charge_cost = charge_kwh * ch.rate_per_kwh
        discharge_val = discharge_kwh * dh.rate_per_kwh
        pairs.append(
            ArbitragePair(
                charge_hour=ch.hour,
                charge_period=ch.period,
                charge_kwh=charge_kwh,
                charge_rate_per_kwh=ch.rate_per_kwh,
                charge_cost=charge_cost,
                charge_provenance=ch.rate_provenance,
                discharge_hour=dh.hour,
                discharge_period=dh.period,
                discharge_kwh=discharge_kwh,
                discharge_rate_per_kwh=dh.rate_per_kwh,
                discharge_value=discharge_val,
                discharge_provenance=dh.rate_provenance,
                net_savings=discharge_val - charge_cost,
            )
        )
        remaining_battery -= charge_kwh
        if charge_cap[ch.hour] <= 0:
            ci += 1
        if discharge_cap[dh.hour] <= 0:
            di += 1

    return ArbitragePlan(
        pairs=tuple(pairs),
        total_charge_kwh=sum((p.charge_kwh for p in pairs), Decimal("0")),
        total_discharge_kwh=sum((p.discharge_kwh for p in pairs), Decimal("0")),
        total_charge_cost=sum((p.charge_cost for p in pairs), Decimal("0")),
        total_discharge_value=sum((p.discharge_value for p in pairs), Decimal("0")),
        net_daily_savings=sum((p.net_savings for p in pairs), Decimal("0")),
        round_trip_efficiency=efficiency,
    )


def plan_dispatch(
    schedule: ParsedSchedule,
    profile: DerProfile,
    *,
    season: str | None = None,
    on_date: dt.date | str | None = None,
    day_type: str | None = None,
    rate_category: str | None = None,
    effective_from: str | None = None,
    group: str | None = None,
) -> DispatchPlan:
    """Compute optimal EV/battery charging and optional battery arbitrage."""
    charge_target = (
        profile.charge_needed_kwh if profile.charge_needed_kwh > 0 else profile.battery_kwh
    )
    if charge_target > profile.max_charge_kw * Decimal("24"):
        raise DispatchError(
            f"cannot deliver {charge_target} kWh in 24 hours at max_charge_kw="
            f"{profile.max_charge_kw} kW (24h capacity is {profile.max_charge_kw * 24} kWh)"
        )
    hourly_rates, meta = build_hourly_rates(
        schedule,
        season=season,
        on_date=on_date,
        day_type=day_type,
        rate_category=rate_category,
        effective_from=effective_from,
        group=group,
    )
    cheapest_first = sorted(hourly_rates, key=lambda h: (h.rate_per_kwh, h.hour))
    priciest_first = sorted(hourly_rates, key=lambda h: (-h.rate_per_kwh, h.hour))
    opt_slots, opt_cost = _allocate_charging(cheapest_first, charge_target, profile.max_charge_kw)
    naive_slots, naive_cost = _allocate_charging(
        priciest_first, charge_target, profile.max_charge_kw
    )

    arbitrage: ArbitragePlan | None = None
    if profile.max_discharge_kw > 0:
        arb_capacity = profile.battery_kwh if profile.battery_kwh > 0 else profile.charge_needed_kwh
        arbitrage = _plan_arbitrage(
            hourly_rates,
            arb_capacity,
            profile.max_charge_kw,
            profile.max_discharge_kw,
            profile.round_trip_efficiency,
        )

    return DispatchPlan(
        document_id=schedule.source.document_id,
        schedule_code=(
            schedule.identity.schedule_code.value
            if schedule.identity.schedule_code is not None
            else None
        ),
        publisher=schedule.source.publisher,
        season=meta["season"] or "",
        day_type=meta["day_type"] or "weekday",
        on_date=meta["on_date"],
        rate_category=meta["rate_category"],
        effective_from=meta["effective_from"] or "",
        group=meta["group"],
        hourly_rates=hourly_rates,
        charge_needed_kwh=charge_target,
        battery_kwh=profile.battery_kwh,
        max_charge_kw=profile.max_charge_kw,
        max_discharge_kw=profile.max_discharge_kw,
        round_trip_efficiency=profile.round_trip_efficiency,
        optimal_charging_slots=opt_slots,
        optimal_charging_cost=opt_cost,
        naive_peak_charging_slots=naive_slots,
        naive_peak_charging_cost=naive_cost,
        charging_savings=naive_cost - opt_cost,
        arbitrage=arbitrage,
    )


def format_dispatch_summary(plan: DispatchPlan) -> str:
    """Format a human-readable summary with exact dollar figures and citations."""
    lines = [
        f"Schedule: {plan.document_id}"
        + (f" ({plan.schedule_code})" if plan.schedule_code else ""),
        f"Season: {plan.season} | Day type: {plan.day_type}"
        + (f" | Date: {plan.on_date}" if plan.on_date else ""),
        f"Effective: {plan.effective_from}"
        + (f" | Rate category: {plan.rate_category}" if plan.rate_category else "")
        + (f" | Group: {plan.group}" if plan.group else ""),
        "",
        f"Optimal charging ({_fmt_decimal(plan.charge_needed_kwh)} kWh @ "
        f"{_fmt_decimal(plan.max_charge_kw)} kW max):",
    ]
    for slot in plan.optimal_charging_slots:
        lines.append(
            f"  {slot.hour:02d}:00-{slot.hour + 1:02d}:00  {_fmt_decimal(slot.kwh)} kWh  "
            f"@ ${slot.rate_per_kwh}/kWh ({slot.period}) = ${_fmt_money(slot.cost)}  "
            f"[{slot.rate_provenance.locator}]"
        )
    lines.extend(
        [
            f"  Optimal charging cost:    ${_fmt_money(plan.optimal_charging_cost)}",
            f"  Naive peak charging cost: ${_fmt_money(plan.naive_peak_charging_cost)}",
            f"  Charging savings:         ${_fmt_money(plan.charging_savings)}",
        ]
    )
    if plan.arbitrage is not None:
        lines.append("")
        lines.append(
            f"Battery arbitrage (efficiency {_fmt_decimal(plan.arbitrage.round_trip_efficiency)}):"
        )
        if not plan.arbitrage.pairs:
            lines.append("  No profitable arbitrage spread exceeds round-trip efficiency loss.")
        else:
            for pair in plan.arbitrage.pairs:
                lines.append(
                    f"  Charge {pair.charge_hour:02d}:00 ({_fmt_decimal(pair.charge_kwh)} kWh @ "
                    f"${pair.charge_rate_per_kwh}/kWh [{pair.charge_provenance.locator}]) -> "
                    f"Discharge {pair.discharge_hour:02d}:00 "
                    f"({_fmt_decimal(pair.discharge_kwh)} kWh @ "
                    f"${pair.discharge_rate_per_kwh}/kWh [{pair.discharge_provenance.locator}]) "
                    f"| net ${_fmt_money(pair.net_savings)}"
                )
        lines.append(
            f"  Net daily arbitrage savings: ${_fmt_money(plan.arbitrage.net_daily_savings)}"
        )
    lines.extend(["", plan.disclaimer])
    return "\n".join(lines) + "\n"
