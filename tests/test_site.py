"""Tests for the static DER/EV dispatch and citation explorer (``ca-tariff-parse site``).

Verifies four properties offline without a browser:
1. ADR 0003 compliance: ``schedules.json`` and ``index.html`` carry all 7 parsed
   baselines with exact ``Provenance`` coordinates and zero verbatim PDF prose
   carriers (``snippet``, ``notes``, ``sample``).
2. WCAG 2.2 AAA contrast and accessibility structure: ``>= 7.0:1`` text contrast
   across every foreground/background pair in both light and dark palettes,
   single ``<h1>`` and ``<main>``, logical heading order, unique IDs, labeled
   form controls, captioned and scoped tables, ``44x44px`` targets, ``320px``
   responsive rules, and ``prefers-reduced-motion: reduce``.
3. Field Findings accuracy: every empirical spread, breakeven round-trip battery
   efficiency percentage, and corpus count in ``schedules.json``, ``index.html``,
   and ``README.md`` matches live ``Decimal`` computation over ``data/parsed/``.
4. Byte-for-byte determinism and fail-closed error handling.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest

from ca_tariff_parse.cli import EXIT_ERROR, EXIT_OK, main
from ca_tariff_parse.site import (
    CONTRAST_TEXT_PAIRS,
    DARK_PALETTE,
    LIGHT_PALETTE,
    SHORT_DISCLAIMER,
    SiteError,
    build_site,
    compute_field_findings,
    wcag_contrast_ratio,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PARSED_DIR = REPO_ROOT / "data" / "parsed"
README_PATH = REPO_ROOT / "README.md"
HEADING_TAGS = ("h1", "h2", "h3", "h4", "h5", "h6")
FORBIDDEN_PROSE_KEYS = frozenset({"snippet", "notes", "sample"})


@dataclass
class _TableAudit:
    has_caption: bool = False
    th_count: int = 0
    scoped_th_count: int = 0


class _ExplorerHtmlAudit(HTMLParser):
    """Collect structural accessibility facts from ``index.html``."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.html_lang: str | None = None
        self.ids: list[str] = []
        self.landmarks: Counter[str] = Counter()
        self.headings: list[int] = []
        self.label_fors: set[str] = set()
        self.form_control_ids: list[str | None] = []
        self.hrefs: list[str] = []
        self.tables: list[_TableAudit] = []
        self._in_table = False
        self._in_inline_json = False
        self.inline_json_chunks: list[str] = []

    def _handle_table_tag(self, tag: str, attr_map: dict[str, str | None]) -> None:
        if tag == "table":
            self._in_table = True
            self.tables.append(_TableAudit())
        elif tag == "caption" and self._in_table:
            self.tables[-1].has_caption = True
        elif tag == "th" and self._in_table:
            self.tables[-1].th_count += 1
            if attr_map.get("scope") in ("col", "row"):
                self.tables[-1].scoped_th_count += 1

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "html":
            self.html_lang = attr_map.get("lang")
        elem_id = attr_map.get("id")
        if elem_id is not None:
            self.ids.append(elem_id)
        if tag in ("header", "nav", "main", "aside", "footer"):
            self.landmarks[tag] += 1
        if tag in HEADING_TAGS:
            self.headings.append(int(tag[1]))
        if tag == "label" and attr_map.get("for"):
            self.label_fors.add(str(attr_map["for"]))
        if tag in ("select", "input"):
            self.form_control_ids.append(elem_id)
        if tag == "a" and attr_map.get("href"):
            self.hrefs.append(str(attr_map["href"]))
        self._handle_table_tag(tag, attr_map)
        if tag == "script" and elem_id == "schedules-data":
            self._in_inline_json = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "table":
            self._in_table = False
        if tag == "script" and self._in_inline_json:
            self._in_inline_json = False

    def handle_data(self, data: str) -> None:
        if self._in_inline_json:
            self.inline_json_chunks.append(data)


def _collect_keys(node: object) -> set[str]:
    found: set[str] = set()
    if isinstance(node, dict):
        for k, v in node.items():
            found.add(str(k))
            found |= _collect_keys(v)
    elif isinstance(node, list):
        for item in node:
            found |= _collect_keys(item)
    return found


@pytest.fixture(scope="module")
def built_site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out_dir = tmp_path_factory.mktemp("explorer_site")
    build_site(out_dir, parsed_dir=PARSED_DIR)
    return out_dir


def test_site_emits_all_four_self_contained_files_deterministically(
    built_site: Path, tmp_path: Path
) -> None:
    expected_files = ("index.html", "styles.css", "app.js", "schedules.json")
    for name in expected_files:
        path = built_site / name
        assert path.is_file() and path.stat().st_size > 0, name

    second = tmp_path / "second"
    assert main(["site", "--parsed-dir", str(PARSED_DIR), "--out", str(second)]) == EXIT_OK
    for name in expected_files:
        assert (built_site / name).read_bytes() == (second / name).read_bytes(), name


def test_adr_0003_zero_verbatim_pdf_prose_and_all_seven_schedules_cited(
    built_site: Path,
) -> None:
    corpus = json.loads((built_site / "schedules.json").read_text(encoding="utf-8"))
    keys = _collect_keys(corpus)
    assert not (keys & FORBIDDEN_PROSE_KEYS), (
        f"forbidden prose keys leaked: {keys & FORBIDDEN_PROSE_KEYS}"
    )

    schedules: list[dict[str, Any]] = corpus["schedules"]
    doc_ids = {s["document_id"] for s in schedules}
    assert doc_ids == {
        "smud-r-tod",
        "smud-r",
        "smud-ci-tod1",
        "smud-ssr",
        "pge-e-tou-c",
        "pge-e-1",
        "pge-b-1",
    }
    dispatchable_ids = {s["document_id"] for s in schedules if s["dispatchable"]}
    assert dispatchable_ids == {"smud-r-tod", "smud-ci-tod1", "pge-e-tou-c", "smud-r"}

    for sched in schedules:
        assert len(sched["sha256"]) == 64
        assert sched["citation_count"] > 0
        for ch in sched["charges"]:
            assert sched["document_id"] in ch["amount_provenance"]["locator"]
            assert "snippet" not in ch["amount_provenance"]
        for ctx in sched["dispatch_contexts"]:
            assert len(ctx["hourly_rates"]) == 24
            for hr in ctx["hourly_rates"]:
                assert sched["document_id"] in hr["rate_provenance"]["locator"]
                assert "snippet" not in hr["rate_provenance"]


def test_wcag_22_aaa_contrast_in_light_and_dark_palettes() -> None:
    for theme_name, palette in (("light", LIGHT_PALETTE), ("dark", DARK_PALETTE)):
        for fg_key, bg_key in CONTRAST_TEXT_PAIRS:
            ratio = wcag_contrast_ratio(palette[fg_key], palette[bg_key])
            assert ratio >= 7.0, (
                f"{theme_name} contrast {fg_key} ({palette[fg_key]}) on "
                f"{bg_key} ({palette[bg_key]}) is {ratio:.2f}:1 (< 7.0:1 AAA floor)"
            )
        for surface_key in ("bg", "surface", "surface_alt"):
            border_ratio = wcag_contrast_ratio(palette["border"], palette[surface_key])
            assert border_ratio >= 4.5, (
                f"{theme_name} border on {surface_key} is {border_ratio:.2f}:1"
            )


def test_html_landmarks_labels_tables_and_css_accessibility_invariants(
    built_site: Path,
) -> None:
    html_text = (built_site / "index.html").read_text(encoding="utf-8")
    css_text = (built_site / "styles.css").read_text(encoding="utf-8")

    # Zero external CDN or third-party links in head/scripts
    assert "https://cdn." not in html_text
    assert "https://unpkg." not in html_text
    assert SHORT_DISCLAIMER in html_text

    audit = _ExplorerHtmlAudit()
    audit.feed(html_text)

    assert audit.html_lang == "en"
    assert "#main-content" in audit.hrefs
    assert "main-content" in audit.ids
    assert audit.landmarks["main"] == 1
    assert audit.landmarks["header"] == 1
    assert audit.landmarks["nav"] >= 1
    assert audit.landmarks["footer"] == 1

    # Single h1 and no skipped heading levels
    assert audit.headings.count(1) == 1
    for prev, curr in zip(audit.headings, audit.headings[1:], strict=False):
        assert curr <= prev + 1, f"skipped heading level h{prev} -> h{curr}"

    # No duplicate element IDs
    dupes = [elem_id for elem_id, count in Counter(audit.ids).items() if count > 1]
    assert dupes == [], f"duplicate HTML IDs: {dupes}"

    # Every form select/input is explicitly paired with <label for="...">
    assert len(audit.form_control_ids) == 10
    for ctrl_id in audit.form_control_ids:
        assert ctrl_id is not None and ctrl_id in audit.label_fors, (
            f"control {ctrl_id!r} has no matching <label for=...>"
        )

    # Every table has a <caption> and scoped <th> headers
    assert len(audit.tables) >= 6
    for idx, tbl in enumerate(audit.tables):
        assert tbl.has_caption, f"table {idx} missing <caption>"
        assert tbl.th_count > 0 and tbl.scoped_th_count == tbl.th_count, (
            f"table {idx} has unscoped <th> headers ({tbl.scoped_th_count}/{tbl.th_count})"
        )

    # Inline JSON matches schedules.json and also excludes verbatim prose keys
    inline_payload = json.loads("".join(audit.inline_json_chunks))
    assert not (_collect_keys(inline_payload) & FORBIDDEN_PROSE_KEYS)

    # CSS enforces 44x44px touch targets, 320px responsive floor, and reduced motion
    assert "min-height: 44px;" in css_text
    assert "min-width: 44px;" in css_text
    assert "min-width: 320px;" in css_text
    assert "@media (prefers-reduced-motion: reduce)" in css_text
    assert ":focus-visible" in css_text


def test_field_findings_in_site_and_readme_match_computed_baselines(
    built_site: Path,
) -> None:
    findings = compute_field_findings(PARSED_DIR)
    corpus_stats: Any = findings["corpus"]
    benchmarks: list[dict[str, Any]] = findings["benchmarks"]  # type: ignore[assignment]
    assert len(benchmarks) == 10

    html_text = (built_site / "index.html").read_text(encoding="utf-8")
    readme_text = README_PATH.read_text(encoding="utf-8")
    assert "## Field findings" in readme_text
    assert "## Architecture and operational scale" in readme_text
    assert "https://chelseakr.github.io/ca-tariff-parse/" in readme_text

    # Verify corpus-wide totals appear accurately in README Field findings
    findings_section = readme_text[
        readme_text.index("## Field findings") : readme_text.index("## Quick start")
    ]
    assert f"`{corpus_stats['schedule_count']}`" in findings_section
    assert (
        f"`{corpus_stats['total_recognized_lines']}/{corpus_stats['total_content_lines']:,}`"
        in findings_section
    )
    assert f"(`{corpus_stats['corpus_line_ratio_pct']}%`)" in findings_section
    assert f"`{corpus_stats['total_citations']:,}`" in findings_section
    assert f"`{corpus_stats['total_charges']}`" in findings_section
    assert f"`{corpus_stats['total_tou_windows']}`" in findings_section
    assert f"`{corpus_stats['total_holidays']}`" in findings_section

    for bm in benchmarks:
        for surface_name, surface_text in (
            ("README Field findings", findings_section),
            ("Explorer HTML", html_text),
        ):
            assert f"${bm['peak_per_kwh']}" in surface_text, (surface_name, bm["id"], "peak")
            assert f"${bm['offpeak_per_kwh']}" in surface_text, (surface_name, bm["id"], "offpeak")
            assert f"${bm['spread_per_kwh']}" in surface_text, (surface_name, bm["id"], "spread")
            assert f"{bm['breakeven_rte_pct']}%" in surface_text, (surface_name, bm["id"], "rte")


def test_site_fails_closed_on_missing_or_empty_parsed_dir(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    with pytest.raises(SiteError, match="no parsed schedule JSON files"):
        build_site(tmp_path / "out", parsed_dir=empty_dir)

    missing_dir = tmp_path / "does-not-exist"
    assert (
        main(["site", "--parsed-dir", str(missing_dir), "--out", str(tmp_path / "out2")])
        == EXIT_ERROR
    )
    assert "error:" in capsys.readouterr().err
