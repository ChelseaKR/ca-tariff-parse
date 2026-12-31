"""Static CSS and vanilla JavaScript assets for ``ca-tariff-parse site``.

Kept inside the Python package so an installed wheel can run
``ca-tariff-parse site --out site`` with zero external assets or runtime
dependencies.

Both palettes are exported as structured dictionaries so the test suite can
compute exact WCAG 2.2 relative luminance contrast ratios across every
foreground/background pair in both light and dark modes.
"""

from __future__ import annotations

__all__ = [
    "APP_JS",
    "CONTRAST_TEXT_PAIRS",
    "DARK_PALETTE",
    "LIGHT_PALETTE",
    "render_stylesheet",
]

LIGHT_PALETTE: dict[str, str] = {
    "bg": "#faf9f5",
    "surface": "#ffffff",
    "surface_alt": "#f1efe8",
    "text": "#14171a",
    "text_muted": "#3d434a",
    "accent": "#084c61",
    "accent_on": "#ffffff",
    "peak": "#8a1c14",
    "peak_bg": "#fdecea",
    "midpeak": "#664100",
    "midpeak_bg": "#fdf3dc",
    "offpeak": "#0b5536",
    "offpeak_bg": "#e7f5ee",
    "border": "#5c646d",
}

DARK_PALETTE: dict[str, str] = {
    "bg": "#0d1117",
    "surface": "#141a22",
    "surface_alt": "#1b232e",
    "text": "#f3f6fa",
    "text_muted": "#c6cfdb",
    "accent": "#82d8f8",
    "accent_on": "#091017",
    "peak": "#ffb0ab",
    "peak_bg": "#2d1414",
    "midpeak": "#f7cc74",
    "midpeak_bg": "#2b200a",
    "offpeak": "#80e8ba",
    "offpeak_bg": "#0e291e",
    "border": "#828e9e",
}

#: Every text/background token pair used in the stylesheet; all must hold >= 7.0:1 (WCAG 2.2 AAA).
CONTRAST_TEXT_PAIRS: tuple[tuple[str, str], ...] = (
    ("text", "bg"),
    ("text", "surface"),
    ("text", "surface_alt"),
    ("text_muted", "bg"),
    ("text_muted", "surface"),
    ("text_muted", "surface_alt"),
    ("accent", "bg"),
    ("accent", "surface"),
    ("accent", "surface_alt"),
    ("accent_on", "accent"),
    ("peak", "surface"),
    ("peak", "surface_alt"),
    ("peak", "peak_bg"),
    ("midpeak", "surface"),
    ("midpeak", "surface_alt"),
    ("midpeak", "midpeak_bg"),
    ("offpeak", "surface"),
    ("offpeak", "surface_alt"),
    ("offpeak", "offpeak_bg"),
)


def _css_vars(palette: dict[str, str]) -> str:
    return "\n".join(f"  --{key.replace('_', '-')}: {val};" for key, val in palette.items())


def render_stylesheet() -> str:
    """Render deterministic ``styles.css`` from the verified AAA palettes."""
    light_vars = _css_vars(LIGHT_PALETTE)
    dark_vars = _css_vars(DARK_PALETTE)
    return f"""/* ca-tariff-parse static DER/EV dispatch & provenance explorer.
 * Zero external dependencies. WCAG 2.2 AAA (>= 7:1) text contrast in light & dark mode.
 */
:root,
:root[data-theme="light"] {{
  color-scheme: light;
{light_vars}
  --font-sans: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont,
    "Segoe UI", Roboto, sans-serif;
  --font-mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas,
    "Liberation Mono", monospace;
}}

@media (prefers-color-scheme: dark) {{
  :root:not([data-theme="light"]) {{
    color-scheme: dark;
{dark_vars}
  }}
}}

:root[data-theme="dark"] {{
  color-scheme: dark;
{dark_vars}
}}

*,
*::before,
*::after {{
  box-sizing: border-box;
}}

html {{
  font-family: var(--font-sans);
  font-size: 16px;
  line-height: 1.55;
  background-color: var(--bg);
  color: var(--text);
  -webkit-text-size-adjust: 100%;
}}

body {{
  margin: 0;
  padding: 0;
  min-width: 320px;
  background-color: var(--bg);
  color: var(--text);
}}

.skip-link {{
  position: absolute;
  left: -9999px;
  top: 0.5rem;
  z-index: 1000;
  padding: 0.75rem 1.25rem;
  min-height: 44px;
  background-color: var(--accent);
  color: var(--accent-on);
  font-weight: 700;
  text-decoration: none;
  border-radius: 6px;
}}

.skip-link:focus {{
  left: 0.75rem;
}}

:focus-visible {{
  outline: 3px solid var(--accent);
  outline-offset: 2px;
}}

.shell {{
  max-width: 1240px;
  margin: 0 auto;
  padding: 1rem;
}}

.site-header {{
  border-bottom: 2px solid var(--border);
  background-color: var(--surface);
}}

.header-inner {{
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 1rem;
}}

.eyebrow {{
  margin: 0 0 0.25rem 0;
  font-family: var(--font-mono);
  font-size: 0.85rem;
  font-weight: 700;
  letter-spacing: 0.03em;
  text-transform: uppercase;
  color: var(--accent);
}}

h1 {{
  margin: 0;
  font-size: clamp(1.45rem, 2.6vw, 2.1rem);
  line-height: 1.2;
}}

.lead {{
  margin: 0.5rem 0 0 0;
  max-width: 72ch;
  color: var(--text-muted);
}}

.header-actions {{
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  align-items: center;
}}

.nav-bar {{
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-top: 0.9rem;
  padding-top: 0.75rem;
  border-top: 1px solid var(--border);
}}

.nav-link,
.btn {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.35rem;
  min-height: 44px;
  min-width: 44px;
  padding: 0.55rem 0.9rem;
  font-family: inherit;
  font-size: 0.92rem;
  font-weight: 600;
  line-height: 1.2;
  border-radius: 6px;
  border: 1.5px solid var(--border);
  background-color: var(--surface);
  color: var(--text);
  text-decoration: none;
  cursor: pointer;
}}

.nav-link:hover,
.btn:hover {{
  border-color: var(--accent);
  background-color: var(--surface-alt);
}}

.btn-primary,
.btn[aria-pressed="true"] {{
  background-color: var(--accent);
  color: var(--accent-on);
  border-color: var(--accent);
}}

.btn-primary:hover,
.btn[aria-pressed="true"]:hover {{
  background-color: var(--accent);
  color: var(--accent-on);
}}

.disclaimer-banner {{
  margin: 1rem 0 1.25rem 0;
  padding: 0.85rem 1rem;
  border: 1.5px solid var(--border);
  border-left: 6px solid var(--peak);
  border-radius: 6px;
  background-color: var(--surface);
  font-size: 0.92rem;
}}

.disclaimer-banner strong {{
  color: var(--peak);
}}

.panel {{
  margin-bottom: 1.5rem;
  padding: 1.15rem;
  border: 1.5px solid var(--border);
  border-radius: 8px;
  background-color: var(--surface);
}}

.panel h2 {{
  margin: 0 0 0.4rem 0;
  font-size: 1.3rem;
}}

.panel-sub {{
  margin: 0 0 1rem 0;
  color: var(--text-muted);
  font-size: 0.95rem;
}}

.controls-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 0.85rem;
  margin-bottom: 1rem;
}}

.field {{
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
}}

.field label {{
  font-size: 0.88rem;
  font-weight: 700;
  color: var(--text);
}}

.field select,
.field input {{
  min-height: 44px;
  min-width: 44px;
  width: 100%;
  padding: 0.5rem 0.65rem;
  font-family: inherit;
  font-size: 0.95rem;
  border: 1.5px solid var(--border);
  border-radius: 6px;
  background-color: var(--bg);
  color: var(--text);
}}

.preset-row {{
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-bottom: 1rem;
  align-items: center;
}}

.preset-label {{
  font-size: 0.88rem;
  font-weight: 700;
  margin-right: 0.25rem;
}}

.explorer-split {{
  display: grid;
  grid-template-columns: minmax(0, 1.75fr) minmax(280px, 1fr);
  gap: 1.15rem;
  align-items: start;
}}

@media (max-width: 960px) {{
  .explorer-split {{
    grid-template-columns: minmax(0, 1fr);
  }}
}}

.metrics-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 0.75rem;
  margin-bottom: 1rem;
}}

.metric-card {{
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  text-align: left;
  min-height: 44px;
  min-width: 44px;
  width: 100%;
  padding: 0.85rem;
  border: 1.5px solid var(--border);
  border-radius: 8px;
  background-color: var(--surface-alt);
  color: var(--text);
  cursor: pointer;
  font-family: inherit;
}}

.metric-card:hover {{
  border-color: var(--accent);
}}

.metric-label {{
  font-size: 0.82rem;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.03em;
  color: var(--text-muted);
}}

.metric-value {{
  margin: 0.25rem 0;
  font-family: var(--font-mono);
  font-size: 1.35rem;
  font-weight: 700;
  color: var(--text);
}}

.metric-detail {{
  font-size: 0.84rem;
  color: var(--text-muted);
}}

.metric-cite-hint {{
  margin-top: 0.35rem;
  font-family: var(--font-mono);
  font-size: 0.78rem;
  font-weight: 700;
  color: var(--accent);
}}

.refusal-box {{
  margin: 0 0 1rem 0;
  padding: 1rem;
  border: 1.5px solid var(--peak);
  border-radius: 8px;
  background-color: var(--peak-bg);
  color: var(--peak);
}}

.refusal-box h3 {{
  margin: 0 0 0.35rem 0;
  font-size: 1.05rem;
}}

.refusal-box p {{
  margin: 0;
  color: var(--text);
}}

.chart-legend {{
  display: flex;
  flex-wrap: wrap;
  gap: 0.65rem;
  margin-bottom: 0.75rem;
  font-size: 0.85rem;
}}

.badge {{
  display: inline-block;
  padding: 0.15rem 0.45rem;
  border-radius: 4px;
  font-family: var(--font-mono);
  font-size: 0.78rem;
  font-weight: 700;
  border: 1px solid currentColor;
}}

.badge-peak {{
  background-color: var(--peak-bg);
  color: var(--peak);
}}

.badge-midpeak {{
  background-color: var(--midpeak-bg);
  color: var(--midpeak);
}}

.badge-offpeak {{
  background-color: var(--offpeak-bg);
  color: var(--offpeak);
}}

.hour-chart {{
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(92px, 1fr));
  gap: 0.45rem;
  margin-bottom: 1rem;
}}

@media (max-width: 420px) {{
  .hour-chart {{
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }}
}}

.hour-bar {{
  display: flex;
  flex-direction: column;
  align-items: stretch;
  justify-content: space-between;
  min-height: 84px;
  min-width: 44px;
  padding: 0.45rem;
  border: 1.5px solid var(--border);
  border-radius: 6px;
  background-color: var(--bg);
  color: var(--text);
  text-align: left;
  font-family: inherit;
  cursor: pointer;
}}

.hour-bar:hover,
.hour-bar[aria-pressed="true"] {{
  border-color: var(--accent);
  box-shadow: inset 0 0 0 1.5px var(--accent);
}}

.hour-top {{
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 0.25rem;
  font-family: var(--font-mono);
  font-size: 0.78rem;
  font-weight: 700;
}}

.hour-svg {{
  width: 100%;
  height: 14px;
  margin: 0.3rem 0;
  display: block;
}}

.bar-track {{
  fill: var(--surface-alt);
}}

.bar-fill-peak {{
  fill: var(--peak);
}}

.bar-fill-midpeak {{
  fill: var(--midpeak);
}}

.bar-fill-offpeak {{
  fill: var(--offpeak);
}}

.hour-rate {{
  font-family: var(--font-mono);
  font-size: 0.86rem;
  font-weight: 700;
}}

.hour-period {{
  font-size: 0.76rem;
  color: var(--text-muted);
}}

.cite-card {{
  position: sticky;
  top: 1rem;
  padding: 1rem;
  border: 2px solid var(--accent);
  border-radius: 8px;
  background-color: var(--surface-alt);
}}

.cite-card h3 {{
  margin: 0 0 0.35rem 0;
  font-size: 1.1rem;
}}

.cite-title {{
  margin: 0 0 0.75rem 0;
  font-family: var(--font-mono);
  font-size: 0.92rem;
  font-weight: 700;
  color: var(--accent);
}}

.cite-dl {{
  margin: 0;
  display: grid;
  grid-template-columns: 1fr;
  gap: 0.5rem;
}}

.cite-row {{
  padding-bottom: 0.45rem;
  border-bottom: 1px solid var(--border);
}}

.cite-row dt {{
  font-size: 0.78rem;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.03em;
  color: var(--text-muted);
}}

.cite-row dd {{
  margin: 0.15rem 0 0 0;
  font-family: var(--font-mono);
  font-size: 0.86rem;
  overflow-wrap: anywhere;
}}

.cite-disclaimer {{
  margin: 0.75rem 0 0 0;
  padding-top: 0.5rem;
  font-size: 0.82rem;
  font-weight: 700;
  color: var(--peak);
}}

.table-wrap {{
  width: 100%;
  overflow-x: auto;
  border: 1px solid var(--border);
  border-radius: 6px;
  margin-top: 0.75rem;
}}

table {{
  width: 100%;
  border-collapse: collapse;
  font-size: 0.88rem;
  background-color: var(--surface);
}}

caption {{
  padding: 0.65rem 0.75rem;
  text-align: left;
  font-weight: 700;
  background-color: var(--surface-alt);
  border-bottom: 1.5px solid var(--border);
}}

th,
td {{
  padding: 0.55rem 0.65rem;
  text-align: left;
  border-bottom: 1px solid var(--border);
  vertical-align: middle;
}}

th {{
  background-color: var(--surface-alt);
  font-weight: 700;
}}

.mono {{
  font-family: var(--font-mono);
}}

.schedule-pills {{
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem;
  margin-bottom: 0.85rem;
}}

.pipeline-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(185px, 1fr));
  gap: 0.75rem;
  margin-bottom: 1rem;
}}

.stage-box {{
  padding: 0.85rem;
  border: 1.5px solid var(--border);
  border-radius: 6px;
  background-color: var(--surface-alt);
}}

.stage-step {{
  font-family: var(--font-mono);
  font-size: 0.78rem;
  font-weight: 700;
  color: var(--accent);
}}

.stage-box h3 {{
  margin: 0.25rem 0;
  font-size: 1rem;
}}

.stage-box p {{
  margin: 0;
  font-size: 0.86rem;
  color: var(--text-muted);
}}

.site-footer {{
  margin-top: 2rem;
  padding: 1.25rem 0 2rem 0;
  border-top: 1.5px solid var(--border);
  font-size: 0.88rem;
  color: var(--text-muted);
}}

details summary {{
  cursor: pointer;
  min-height: 44px;
  display: inline-flex;
  align-items: center;
  font-weight: 700;
  padding: 0.4rem 0;
}}

@media (prefers-reduced-motion: reduce) {{
  *,
  *::before,
  *::after {{
    animation-duration: 0.01ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0.01ms !important;
    scroll-behavior: auto !important;
  }}
}}
"""


APP_JS = """/* ca-tariff-parse zero-dependency DER/EV dispatch & citation explorer.
 * Uses scaled BigInt (1e12) decimal math so browser arithmetic matches Python Decimal.
 */
(function () {
  "use strict";

  const SCALE = 1000000000000n;
  const MONEY_QUANT = 100000000n; // 1e8 -> 4 decimal places

  function parseScaled(raw) {
    const text = String(raw == null ? "0" : raw).trim();
    if (!text) return 0n;
    const neg = text.startsWith("-");
    const clean = neg ? text.slice(1) : text;
    const parts = clean.split(".");
    const whole = BigInt(parts[0] || "0") * SCALE;
    const fracStr = ((parts[1] || "") + "000000000000").slice(0, 12);
    const val = whole + BigInt(fracStr);
    return neg ? -val : val;
  }

  function mulScaled(a, b) {
    return (a * b) / SCALE;
  }

  function divScaled(a, b) {
    if (b === 0n) return 0n;
    return (a * SCALE) / b;
  }

  function fmtMoney(scaled) {
    const neg = scaled < 0n;
    const abs = neg ? -scaled : scaled;
    const rounded = (abs + MONEY_QUANT / 2n) / MONEY_QUANT;
    const whole = rounded / 10000n;
    const frac = String(rounded % 10000n).padStart(4, "0");
    return (neg ? "-" : "") + whole.toString() + "." + frac;
  }

  function fmtKwh(scaled) {
    const rounded = (scaled + 500000000n) / 1000000000n; // 3 decimals
    const whole = rounded / 1000n;
    const frac = rounded % 1000n;
    if (frac === 0n) return whole.toString();
    return whole.toString() + "." + String(frac).padStart(3, "0").replace(/0+$/, "");
  }

  function allocateCharging(orderedHours, energyKwh, maxChargeKw) {
    if (energyKwh <= 0n || maxChargeKw <= 0n) {
      return { slots: [], totalCost: 0n };
    }
    let remaining = energyKwh;
    const slots = [];
    for (const hr of orderedHours) {
      if (remaining <= 0n) break;
      const take = remaining < maxChargeKw ? remaining : maxChargeKw;
      const rateScaled = parseScaled(hr.rate_per_kwh);
      const cost = mulScaled(take, rateScaled);
      slots.push({
        hour: hr.hour,
        period: hr.period,
        kwh: take,
        rate_per_kwh: hr.rate_per_kwh,
        cost: cost,
        rate_provenance: hr.rate_provenance,
        window_provenance: hr.window_provenance
      });
      remaining -= take;
    }
    slots.sort((a, b) => a.hour - b.hour);
    let totalCost = 0n;
    for (const s of slots) totalCost += s.cost;
    return { slots, totalCost };
  }

  function planArbitrage(hourlyRates, batteryKwh, maxChargeKw, maxDischargeKw, effScaled) {
    if (batteryKwh <= 0n || maxChargeKw <= 0n || maxDischargeKw <= 0n || effScaled <= 0n) {
      return { pairs: [], netSavings: 0n, totalChargeKwh: 0n, totalDischargeKwh: 0n };
    }
    const cheapest = [...hourlyRates].sort((a, b) => {
      const da = parseScaled(a.rate_per_kwh);
      const db = parseScaled(b.rate_per_kwh);
      return da < db ? -1 : da > db ? 1 : a.hour - b.hour;
    });
    const priciest = [...hourlyRates].sort((a, b) => {
      const da = parseScaled(a.rate_per_kwh);
      const db = parseScaled(b.rate_per_kwh);
      return da > db ? -1 : da < db ? 1 : a.hour - b.hour;
    });
    const chargeCap = new Map();
    const dischargeCap = new Map();
    for (const h of hourlyRates) {
      chargeCap.set(h.hour, maxChargeKw);
      dischargeCap.set(h.hour, maxDischargeKw);
    }
    let remaining = batteryKwh;
    const pairs = [];
    let ci = 0;
    let di = 0;
    while (ci < cheapest.length && di < priciest.length && remaining > 0n) {
      const ch = cheapest[ci];
      const dh = priciest[di];
      const chRate = parseScaled(ch.rate_per_kwh);
      const dhRate = parseScaled(dh.rate_per_kwh);
      if (ch.hour === dh.hour || mulScaled(dhRate, effScaled) <= chRate) {
        break;
      }
      const cAvail = remaining < chargeCap.get(ch.hour) ? remaining : chargeCap.get(ch.hour);
      const maxDisFromCharge = mulScaled(cAvail, effScaled);
      let chargeKwh;
      let dischargeKwh;
      if (maxDisFromCharge <= dischargeCap.get(dh.hour)) {
        chargeKwh = cAvail;
        dischargeKwh = maxDisFromCharge;
        chargeCap.set(ch.hour, chargeCap.get(ch.hour) - chargeKwh);
        dischargeCap.set(dh.hour, dischargeCap.get(dh.hour) - dischargeKwh);
      } else {
        dischargeKwh = dischargeCap.get(dh.hour);
        chargeKwh = divScaled(dischargeKwh, effScaled);
        chargeCap.set(ch.hour, chargeCap.get(ch.hour) - chargeKwh);
        dischargeCap.set(dh.hour, 0n);
      }
      const chargeCost = mulScaled(chargeKwh, chRate);
      const dischargeVal = mulScaled(dischargeKwh, dhRate);
      pairs.push({
        charge_hour: ch.hour,
        charge_period: ch.period,
        charge_kwh: chargeKwh,
        charge_rate: ch.rate_per_kwh,
        charge_provenance: ch.rate_provenance,
        discharge_hour: dh.hour,
        discharge_period: dh.period,
        discharge_kwh: dischargeKwh,
        discharge_rate: dh.rate_per_kwh,
        discharge_provenance: dh.rate_provenance,
        net_savings: dischargeVal - chargeCost
      });
      remaining -= chargeKwh;
      if (chargeCap.get(ch.hour) <= 0n) ci += 1;
      if (dischargeCap.get(dh.hour) <= 0n) di += 1;
    }
    let netSavings = 0n;
    let totalChargeKwh = 0n;
    let totalDischargeKwh = 0n;
    for (const p of pairs) {
      netSavings += p.net_savings;
      totalChargeKwh += p.charge_kwh;
      totalDischargeKwh += p.discharge_kwh;
    }
    return { pairs, netSavings, totalChargeKwh, totalDischargeKwh };
  }

  function periodTier(period) {
    const p = String(period || "").toLowerCase();
    if (p.includes("mid") || p.includes("part")) return "midpeak";
    if (p.includes("off") || p.includes("flat") || p.includes("saver")) return "offpeak";
    if (p.includes("peak")) return "peak";
    return "offpeak";
  }

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function loadEmbeddedCorpus() {
    const el = document.getElementById("schedules-data");
    if (!el) return null;
    try {
      return JSON.parse(el.textContent || "{}");
    } catch (_err) {
      return null;
    }
  }

  function boot(corpus) {
    if (!corpus || !Array.isArray(corpus.schedules)) return;
    const schedulesById = new Map(corpus.schedules.map((s) => [s.document_id, s]));

    const selSchedule = document.getElementById("ctrl-schedule");
    const selOption = document.getElementById("ctrl-option");
    const selEffective = document.getElementById("ctrl-effective");
    const selSeason = document.getElementById("ctrl-season");
    const selDayType = document.getElementById("ctrl-day-type");
    const inpEvKwh = document.getElementById("ctrl-ev-kwh");
    const inpBatKwh = document.getElementById("ctrl-battery-kwh");
    const inpChargeKw = document.getElementById("ctrl-charge-kw");
    const inpDischargeKw = document.getElementById("ctrl-discharge-kw");
    const inpEff = document.getElementById("ctrl-efficiency");

    const refusalWrap = document.getElementById("dispatch-refusal");
    const metricsWrap = document.getElementById("dispatch-metrics");
    const chartWrap = document.getElementById("hour-chart");
    const hourlyBody = document.getElementById("hourly-table-body");
    const chargesBody = document.getElementById("charges-table-body");
    const windowsBody = document.getElementById("windows-table-body");
    const holidaysBody = document.getElementById("holidays-table-body");
    const inspectorHeading = document.getElementById("inspector-schedule-heading");

    let activeHour = 17;

    function showCitation(card) {
      const set = (id, val) => {
        const node = document.getElementById(id);
        if (node) node.textContent = val || "Not stated";
      };
      set("cite-item-title", card.title);
      set("cite-publisher", card.publisher);
      set("cite-schedule", card.scheduleLabel);
      set("cite-effective", card.effective);
      set("cite-source", card.sourceFile);
      set("cite-sha256", card.sha256);
      set("cite-coords", card.coords);
      set("cite-locator", card.locator);
      set("cite-rule", card.rule);
      set("cite-disclaimer", corpus.short_disclaimer);
    }

    function cardFromProvenance(sched, prov, extra) {
      const p = prov || {};
      const coords = p.page
        ? "Page " + p.page +
          (p.sheet ? " | Sheet " + p.sheet : "") +
          " | Section " + p.section +
          " | Line " + p.line + (p.end_line && p.end_line !== p.line ? "-" + p.end_line : "")
        : "Schedule-level record";
      return {
        title: extra.title,
        publisher: sched.publisher || "Unknown publisher",
        scheduleLabel:
          sched.document_id + (sched.schedule_code ? " (" + sched.schedule_code + ")" : ""),
        effective: extra.effective || sched.effective || "Per cited sheet",
        sourceFile:
          (sched.filename || sched.document_id) +
          (sched.retrieved_at ? " (retrieved " + sched.retrieved_at + ")" : ""),
        sha256: p.document_sha256 || sched.sha256,
        coords: coords,
        locator: p.locator || sched.document_id,
        rule: extra.rule
      };
    }

    function populateContextSelectors(sched) {
      const contexts = sched.dispatch_contexts || [];
      const options = [...new Set(contexts.map((c) => c.option_key))];
      const prevOpt = selOption.value;
      selOption.innerHTML = options.length
        ? options.map((o) => '<option value="' + esc(o) + '">' + esc(o) + "</option>").join("")
        : '<option value="">None (24h dispatch refused)</option>';
      selOption.disabled = options.length === 0;
      if (options.includes(prevOpt)) selOption.value = prevOpt;

      const activeOpt = selOption.value;
      const byOpt = contexts.filter((c) => c.option_key === activeOpt);
      const effs = [...new Set(byOpt.map((c) => c.effective_from))];
      const prevEff = selEffective.value;
      selEffective.innerHTML = effs.length
        ? effs.map((e) => '<option value="' + esc(e) + '">' + esc(e) + "</option>").join("")
        : '<option value="">Per sheet</option>';
      selEffective.disabled = effs.length === 0;
      if (effs.includes("January 1, 2026") && !effs.includes(prevEff)) {
        selEffective.value = "January 1, 2026";
      } else if (effs.includes(prevEff)) {
        selEffective.value = prevEff;
      }

      const byEff = byOpt.filter((c) => c.effective_from === selEffective.value);
      const seasons = [...new Set(byEff.map((c) => c.season_short))];
      const prevSea = selSeason.value;
      selSeason.innerHTML = seasons.length
        ? seasons.map((s) => '<option value="' + esc(s) + '">' + esc(s) + "</option>").join("")
        : '<option value="">Unstated</option>';
      selSeason.disabled = seasons.length === 0;
      if (seasons.includes(prevSea)) selSeason.value = prevSea;
      else if (seasons.includes("Summer")) selSeason.value = "Summer";
      selDayType.disabled = contexts.length === 0;
    }

    function renderScheduleTables(sched) {
      if (inspectorHeading) {
        inspectorHeading.textContent =
          sched.document_id +
          (sched.schedule_code ? " (" + sched.schedule_code + ")" : "") +
          ": " + sched.charges.length + " parsed charges, " +
          sched.tou_windows.length + " TOU windows, " +
          sched.holidays.length + " holidays (" + sched.citation_count + " citations)";
      }

      if (!sched.charges.length) {
        chargesBody.innerHTML =
          '<tr><td colspan="7">0 charges emitted (fail-closed refusal: ' +
          esc(sched.refusal_reason || "no tabular charges matched") + ")</td></tr>";
      } else {
        chargesBody.innerHTML = sched.charges.map((ch, idx) => {
          const scope = [ch.rate_category, ch.group, ch.applies_to, ch.season, ch.tou_period]
            .filter(Boolean)
            .join(" · ") || "Schedule-wide";
          return (
            "<tr>" +
            '<th scope="row">' + esc(ch.label) + "</th>" +
            '<td class="mono">' + esc(ch.kind) + "</td>" +
            '<td class="mono">$' + esc(ch.amount) + " (" + esc(ch.unit) + ")</td>" +
            "<td>" + esc(scope) + "</td>" +
            "<td>" + esc(ch.effective_from) + "</td>" +
            '<td class="mono">' + esc(ch.amount_provenance.locator) + "</td>" +
            '<td><button type="button" class="btn cite-charge-btn" data-idx="' + idx + '">' +
            "Cite</button></td>" +
            "</tr>"
          );
        }).join("");
      }

      chargesBody.querySelectorAll(".cite-charge-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          const ch = sched.charges[Number(btn.getAttribute("data-idx"))];
          if (!ch) return;
          showCitation(cardFromProvenance(sched, ch.amount_provenance, {
            title: ch.label + ": $" + ch.amount + " " + ch.unit,
            effective: ch.effective_from + " [" + ch.effective_provenance.locator + "]",
            rule: "Kind: " + ch.kind +
              (ch.rate_category ? " | Category: " + ch.rate_category : "") +
              (ch.group ? " | Group: " + ch.group : "") +
              (ch.applies_to ? " | Column: " + ch.applies_to : "") +
              (ch.season ? " | Season: " + ch.season : "") +
              (ch.tou_period ? " | Period: " + ch.tou_period : "")
          }));
        });
      });

      if (!sched.tou_windows.length) {
        windowsBody.innerHTML =
          '<tr><td colspan="5">0 TOU windows emitted for ' + esc(sched.document_id) + ".</td></tr>";
      } else {
        windowsBody.innerHTML = sched.tou_windows.map((w, idx) => (
          "<tr>" +
          '<th scope="row">' + esc(w.period) + "</th>" +
          "<td>" + esc(w.season) + "</td>" +
          '<td class="mono">' + esc(w.structured_rule) + "</td>" +
          '<td class="mono">' + esc(w.provenance.locator) + "</td>" +
          '<td><button type="button" class="btn cite-win-btn" data-idx="' +
          idx + '">Cite</button></td>' +
          "</tr>"
        )).join("");
      }

      windowsBody.querySelectorAll(".cite-win-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          const w = sched.tou_windows[Number(btn.getAttribute("data-idx"))];
          if (!w) return;
          showCitation(cardFromProvenance(sched, w.provenance, {
            title: "TOU Window: " + w.period + " (" + w.season + ")",
            effective: sched.effective || "Per schedule",
            rule: w.structured_rule
          }));
        });
      });

      if (!sched.holidays.length) {
        holidaysBody.innerHTML =
          '<tr><td colspan="4">0 holiday rules listed on ' + esc(sched.document_id) + ".</td></tr>";
      } else {
        holidaysBody.innerHTML = sched.holidays.map((h, idx) => (
          "<tr>" +
          '<th scope="row">' + esc(h.name) + "</th>" +
          "<td>" + esc(h.month) + " · " + esc(h.day_rule) + "</td>" +
          '<td class="mono">' + esc(h.provenance.locator) + "</td>" +
          '<td><button type="button" class="btn cite-hol-btn" data-idx="' +
          idx + '">Cite</button></td>' +
          "</tr>"
        )).join("");
      }

      holidaysBody.querySelectorAll(".cite-hol-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          const h = sched.holidays[Number(btn.getAttribute("data-idx"))];
          if (!h) return;
          showCitation(cardFromProvenance(sched, h.provenance, {
            title: "Holiday Rule: " + h.name,
            effective: sched.effective || "Per schedule",
            rule: "Month: " + h.month + " | Day rule: " + h.day_rule
          }));
        });
      });
    }

    function renderDispatch() {
      const sched = schedulesById.get(selSchedule.value) || corpus.schedules[0];
      document.querySelectorAll(".sched-pill").forEach((pill) => {
        pill.setAttribute(
          "aria-pressed",
          pill.getAttribute("data-schedule") === sched.document_id ? "true" : "false"
        );
      });
      renderScheduleTables(sched);

      const ctx = (sched.dispatch_contexts || []).find(
        (c) =>
          c.option_key === selOption.value &&
          c.effective_from === selEffective.value &&
          c.season_short === selSeason.value &&
          c.day_type === selDayType.value
      );

      if (!ctx) {
        refusalWrap.hidden = false;
        refusalWrap.innerHTML =
          "<h3>Fail-Closed 24-Hour Dispatch Refusal (" + esc(sched.document_id) + ")</h3>" +
          "<p>" +
          esc(
            sched.refusal_reason ||
            "This schedule does not define unambiguous 24-hour TOU energy windows."
          ) +
          " Inspect all " + sched.charges.length + " cited charges and " + sched.citation_count +
          " provenance citations in the Rate-Table Citation Inspector below.</p>";
        metricsWrap.innerHTML = "";
        chartWrap.innerHTML = "";
        hourlyBody.innerHTML =
          '<tr><td colspan="6">24-hour dispatch unavailable: ' +
          esc(sched.refusal_reason || "fail-closed refusal") + "</td></tr>";
        const firstCharge = sched.charges[0];
        if (firstCharge) {
          showCitation(cardFromProvenance(sched, firstCharge.amount_provenance, {
            title: firstCharge.label + ": $" + firstCharge.amount + " " + firstCharge.unit,
            effective: firstCharge.effective_from,
            rule: "24h dispatch refused (" + (sched.refusal_reason || "no 24h window closure") + ")"
          }));
        } else {
          showCitation(cardFromProvenance(sched, sched.identity_provenance, {
            title: sched.document_id + " (0 tabular charges emitted)",
            effective: sched.effective || "Unstated",
            rule: sched.refusal_reason || "Prose price refused per ADR 0011"
          }));
        }
        return;
      }

      const evKwh = parseScaled(inpEvKwh.value || "0");
      const batKwh = parseScaled(inpBatKwh.value || "0");
      const maxChgKw = parseScaled(inpChargeKw.value || "0");
      const maxDisKw = parseScaled(inpDischargeKw.value || "0");
      const effPct = Number(inpEff.value || "90");
      const effClamped = Math.min(100, Math.max(1, effPct));
      const effScaled = parseScaled((effClamped / 100).toFixed(4));

      const chargeTarget = evKwh > 0n ? evKwh : batKwh;
      if (maxChgKw <= 0n || (evKwh <= 0n && batKwh <= 0n) || chargeTarget > maxChgKw * 24n) {
        refusalWrap.hidden = false;
        const msg = maxChgKw <= 0n
          ? "Max charge power (kW) must be greater than 0."
          : (evKwh <= 0n && batKwh <= 0n)
          ? "Set EV energy needed or battery capacity above 0 kWh."
          : "Cannot deliver " + fmtKwh(chargeTarget) + " kWh in 24 hours at " +
            fmtKwh(maxChgKw) + " kW max charge power.";
        refusalWrap.innerHTML = "<h3>DER Profile Infeasible</h3><p>" + esc(msg) + "</p>";
        return;
      }
      refusalWrap.hidden = true;

      const hrs = ctx.hourly_rates;
      const cheapest = [...hrs].sort((a, b) => {
        const da = parseScaled(a.rate_per_kwh);
        const db = parseScaled(b.rate_per_kwh);
        return da < db ? -1 : da > db ? 1 : a.hour - b.hour;
      });
      const priciest = [...hrs].sort((a, b) => {
        const da = parseScaled(a.rate_per_kwh);
        const db = parseScaled(b.rate_per_kwh);
        return da > db ? -1 : da < db ? 1 : a.hour - b.hour;
      });

      const opt = allocateCharging(cheapest, chargeTarget, maxChgKw);
      const naive = allocateCharging(priciest, chargeTarget, maxChgKw);
      const evSavings = naive.totalCost - opt.totalCost;
      const arbCap = batKwh > 0n ? batKwh : evKwh;
      const arb = maxDisKw > 0n
        ? planArbitrage(hrs, arbCap, maxChgKw, maxDisKw, effScaled)
        : { pairs: [], netSavings: 0n, totalChargeKwh: 0n, totalDischargeKwh: 0n };

      const minHr = cheapest[0];
      const maxHr = priciest[0];
      const minScaled = parseScaled(minHr.rate_per_kwh);
      const maxScaled = parseScaled(maxHr.rate_per_kwh);
      const spreadScaled = maxScaled - minScaled;
      const breakevenPct = maxScaled > 0n
        ? (Number(divScaled(minScaled * 100n, maxScaled)) / Number(SCALE)).toFixed(1)
        : "100.0";

      const evChargeByHour = new Map(opt.slots.map((s) => [s.hour, s.kwh]));
      const arbChargeByHour = new Map();
      const arbDisByHour = new Map();
      for (const p of arb.pairs) {
        arbChargeByHour.set(
          p.charge_hour,
          (arbChargeByHour.get(p.charge_hour) || 0n) + p.charge_kwh
        );
        arbDisByHour.set(
          p.discharge_hour,
          (arbDisByHour.get(p.discharge_hour) || 0n) + p.discharge_kwh
        );
      }

      metricsWrap.innerHTML =
        '<button type="button" class="metric-card" id="metric-ev">' +
          '<span class="metric-label">Optimal Charging Cost (' +
          esc(fmtKwh(chargeTarget)) + " kWh)</span>" +
          '<span class="metric-value">$' + esc(fmtMoney(opt.totalCost)) + "</span>" +
          '<span class="metric-detail">Saves $' + esc(fmtMoney(evSavings)) +
          " vs naive peak ($" + esc(fmtMoney(naive.totalCost)) + ")</span>" +
          '<span class="metric-cite-hint">Click to cite off-peak rate [' +
          esc(minHr.rate_provenance.locator) + "]</span>" +
        "</button>" +
        '<button type="button" class="metric-card" id="metric-arb">' +
          '<span class="metric-label">Daily Battery Arbitrage (' + effClamped + "% RTE)</span>" +
          '<span class="metric-value">$' + esc(fmtMoney(arb.netSavings)) + "</span>" +
          '<span class="metric-detail">' +
          (arb.pairs.length
            ? arb.pairs.length + " pair(s) · " + fmtKwh(arb.totalDischargeKwh) + " kWh peak export"
            : "0 pairs (spread below RTE threshold)") +
          "</span>" +
          '<span class="metric-cite-hint">Click to cite peak rate [' +
          esc(maxHr.rate_provenance.locator) + "]</span>" +
        "</button>" +
        '<button type="button" class="metric-card" id="metric-spread">' +
          '<span class="metric-label">Peak-to-Off-Peak Spread</span>' +
          '<span class="metric-value">$' + esc(fmtMoney(spreadScaled)) + "/kWh</span>" +
          '<span class="metric-detail">Breakeven RTE: ' + esc(breakevenPct) + "% ($" +
          esc(minHr.rate_per_kwh) + " vs $" + esc(maxHr.rate_per_kwh) + ")</span>" +
          '<span class="metric-cite-hint">Click to cite spread provenance</span>' +
        "</button>" +
        '<button type="button" class="metric-card" id="metric-cov">' +
          '<span class="metric-label">Schedule Coverage & Citations</span>' +
          '<span class="metric-value">' + sched.citation_count + " cites</span>" +
          '<span class="metric-detail">' + sched.recognized_lines + "/" + sched.content_lines +
          " lines (" + sched.line_ratio_pct + "%) recognized</span>" +
          '<span class="metric-cite-hint">Click to inspect document digest</span>' +
        "</button>";

      document.getElementById("metric-ev").addEventListener("click", () => {
        showCitation(cardFromProvenance(sched, minHr.rate_provenance, {
          title: "Optimal Charging Rate: $" + minHr.rate_per_kwh + "/kWh (" + minHr.period + ")",
          effective: ctx.effective_from,
          rule: "Optimal cost $" + fmtMoney(opt.totalCost) + " vs naive peak $" +
            fmtMoney(naive.totalCost) + " (savings $" + fmtMoney(evSavings) + ")"
        }));
      });
      document.getElementById("metric-arb").addEventListener("click", () => {
        showCitation(cardFromProvenance(sched, maxHr.rate_provenance, {
          title: "Peak Discharge Rate: $" + maxHr.rate_per_kwh + "/kWh (" + maxHr.period + ")",
          effective: ctx.effective_from,
          rule: "Net daily battery arbitrage $" + fmtMoney(arb.netSavings) +
            " at " + effClamped + "% RTE; off-peak source [" + minHr.rate_provenance.locator + "]"
        }));
      });
      document.getElementById("metric-spread").addEventListener("click", () => {
        showCitation(cardFromProvenance(sched, maxHr.rate_provenance, {
          title:
            "Tariff Spread: $" + fmtMoney(spreadScaled) +
            "/kWh (Breakeven RTE " + breakevenPct + "%)",
          effective: ctx.effective_from,
          rule: "Peak $" + maxHr.rate_per_kwh + " [" + maxHr.rate_provenance.locator +
            "] minus Off-Peak $" + minHr.rate_per_kwh + " [" + minHr.rate_provenance.locator + "]"
        }));
      });
      document.getElementById("metric-cov").addEventListener("click", () => {
        const idProv = sched.identity_provenance || maxHr.rate_provenance;
        showCitation(cardFromProvenance(sched, idProv, {
          title:
            sched.document_id + " Coverage: " +
            sched.recognized_lines + "/" + sched.content_lines + " lines",
          effective: ctx.effective_from,
          rule:
            sched.citation_count +
            " verified Provenance objects; 0 verbatim PDF prose snippets (ADR 0003)"
        }));
      });

      const denom = maxScaled > 0n ? Number(maxScaled) : 1;
      chartWrap.innerHTML = hrs.map((hr) => {
        const tier = periodTier(hr.period);
        const pct = Math.max(12, Math.round((Number(parseScaled(hr.rate_per_kwh)) / denom) * 100));
        const evChg = evChargeByHour.get(hr.hour) || 0n;
        const arbChg = arbChargeByHour.get(hr.hour) || 0n;
        const arbDis = arbDisByHour.get(hr.hour) || 0n;
        let actionTag = "IDLE";
        if (arbDis > 0n) actionTag = "DIS " + fmtKwh(arbDis) + "kWh";
        else if (evChg > 0n && arbChg > 0n) actionTag = "CHG EV+BAT";
        else if (evChg > 0n) actionTag = "CHG " + fmtKwh(evChg) + "kWh";
        else if (arbChg > 0n) actionTag = "BAT +" + fmtKwh(arbChg) + "kWh";
        const hLabel = String(hr.hour).padStart(2, "0") + ":00";
        const pressed = hr.hour === activeHour ? "true" : "false";
        return (
          '<button type="button" class="hour-bar" data-hour="' + hr.hour +
          '" aria-pressed="' + pressed + '"' +
          ' aria-label="Hour ' + hLabel + ", $" + esc(hr.rate_per_kwh) + " per kWh, " +
          esc(hr.period) + ", " + esc(actionTag) + ', click to inspect citation">' +
            '<span class="hour-top"><span>' + hLabel +
            '</span><span class="badge badge-' + tier + '">' +
            esc(actionTag) + "</span></span>" +
            '<svg class="hour-svg" viewBox="0 0 100 12" ' +
            'preserveAspectRatio="none" aria-hidden="true">' +
              '<rect class="bar-track" x="0" y="0" width="100" height="12" rx="3"></rect>' +
              '<rect class="bar-fill-' + tier + '" x="0" y="0" width="' +
              pct + '" height="12" rx="3"></rect>' +
            "</svg>" +
            '<span class="hour-rate">$' + esc(hr.rate_per_kwh) + "/kWh</span>" +
            '<span class="hour-period">' + esc(hr.period) + "</span>" +
          "</button>"
        );
      }).join("");

      hourlyBody.innerHTML = hrs.map((hr) => {
        const hStart = String(hr.hour).padStart(2, "0") + ":00";
        const hEnd = String(hr.hour + 1).padStart(2, "0") + ":00";
        const evChg = evChargeByHour.get(hr.hour) || 0n;
        const arbChg = arbChargeByHour.get(hr.hour) || 0n;
        const arbDis = arbDisByHour.get(hr.hour) || 0n;
        const actions = [];
        if (evChg > 0n) actions.push("EV charge " + fmtKwh(evChg) + " kWh");
        if (arbChg > 0n) actions.push("Battery charge " + fmtKwh(arbChg) + " kWh");
        if (arbDis > 0n) actions.push("Battery discharge " + fmtKwh(arbDis) + " kWh");
        const actText = actions.length ? actions.join("; ") : "Idle";
        return (
          "<tr>" +
          '<th scope="row" class="mono">' + hStart + "-" + hEnd + "</th>" +
          "<td>" + esc(hr.period) + "</td>" +
          '<td class="mono">$' + esc(hr.rate_per_kwh) + "</td>" +
          "<td>" + esc(actText) + "</td>" +
          '<td class="mono">' + esc(hr.rate_provenance.locator) + "</td>" +
          '<td><button type="button" class="btn cite-hour-btn" data-hour="' +
          hr.hour + '">Cite</button></td>' +
          "</tr>"
        );
      }).join("");

      function inspectHour(hIdx) {
        activeHour = hIdx;
        chartWrap.querySelectorAll(".hour-bar").forEach((b) => {
          const isCur = Number(b.getAttribute("data-hour")) === hIdx;
          b.setAttribute("aria-pressed", isCur ? "true" : "false");
        });
        const hr = hrs[hIdx];
        if (!hr) return;
        const winLoc = hr.window_provenance
          ? hr.window_provenance.locator
          : "Flat all-hours schedule";
        showCitation(cardFromProvenance(sched, hr.rate_provenance, {
          title:
            "Hour " + String(hr.hour).padStart(2, "0") + ":00-" +
            String(hr.hour + 1).padStart(2, "0") + ":00 | $" +
            hr.rate_per_kwh + "/kWh (" + hr.period + ")",
          effective: ctx.effective_from + (ctx.option_key ? " | " + ctx.option_key : ""),
          rule: "Season: " + ctx.season + " | Day type: " + ctx.day_type +
            " | TOU window citation: [" + winLoc + "]"
        }));
      }

      chartWrap.querySelectorAll(".hour-bar").forEach((btn) => {
        btn.addEventListener("click", () => inspectHour(Number(btn.getAttribute("data-hour"))));
      });
      hourlyBody.querySelectorAll(".cite-hour-btn").forEach((btn) => {
        btn.addEventListener("click", () => inspectHour(Number(btn.getAttribute("data-hour"))));
      });

      inspectHour(activeHour >= 0 && activeHour < 24 ? activeHour : 17);
    }

    document.querySelectorAll(".preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pid = btn.getAttribute("data-preset");
        const preset = (corpus.presets || []).find((p) => p.id === pid);
        if (!preset) return;
        document.querySelectorAll(".preset-btn").forEach((b) => {
          b.setAttribute("aria-pressed", b === btn ? "true" : "false");
        });
        inpEvKwh.value = preset.charge_needed_kwh;
        inpBatKwh.value = preset.battery_kwh;
        inpChargeKw.value = preset.max_charge_kw;
        inpDischargeKw.value = preset.max_discharge_kw;
        inpEff.value = preset.efficiency_pct;
        renderDispatch();
      });
    });

    document.querySelectorAll(".sched-pill").forEach((pill) => {
      pill.addEventListener("click", () => {
        const sid = pill.getAttribute("data-schedule");
        if (!sid || !schedulesById.has(sid)) return;
        selSchedule.value = sid;
        populateContextSelectors(schedulesById.get(sid));
        renderDispatch();
      });
    });

    document.querySelectorAll(".cite-finding-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-finding-idx"));
        const bm = (corpus.field_findings && corpus.field_findings.benchmarks || [])[idx];
        if (!bm) return;
        const sched = schedulesById.get(bm.document_id) || corpus.schedules[0];
        showCitation(cardFromProvenance(sched, bm.peak_provenance, {
          title:
            bm.label + ": $" + bm.spread_per_kwh +
            "/kWh spread (" + bm.breakeven_rte_pct + "% min RTE)",
          effective: bm.effective_from,
          rule: "Peak $" + bm.peak_per_kwh + "/kWh [" + bm.peak_provenance.locator +
            "] vs Off-Peak $" + bm.offpeak_per_kwh + "/kWh [" + bm.offpeak_provenance.locator + "]"
        }));
      });
    });

    selSchedule.addEventListener("change", () => {
      const sched = schedulesById.get(selSchedule.value);
      if (sched) populateContextSelectors(sched);
      renderDispatch();
    });
    selOption.addEventListener("change", () => {
      const sched = schedulesById.get(selSchedule.value);
      if (sched) populateContextSelectors(sched);
      renderDispatch();
    });
    selEffective.addEventListener("change", renderDispatch);
    selSeason.addEventListener("change", renderDispatch);
    selDayType.addEventListener("change", renderDispatch);
    [inpEvKwh, inpBatKwh, inpChargeKw, inpDischargeKw, inpEff].forEach((inp) => {
      inp.addEventListener("input", () => {
        document.querySelectorAll(".preset-btn").forEach((b) => {
          b.setAttribute("aria-pressed", "false");
        });
        renderDispatch();
      });
    });

    const themeBtn = document.getElementById("theme-toggle");
    if (themeBtn) {
      themeBtn.addEventListener("click", () => {
        const root = document.documentElement;
        const current = root.getAttribute("data-theme");
        const mq = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)");
        const prefersDark = Boolean(mq && mq.matches);
        const isDark = current === "dark" || (!current && prefersDark);
        const next = isDark ? "light" : "dark";
        root.setAttribute("data-theme", next);
        themeBtn.textContent = next === "dark" ? "Theme: Dark" : "Theme: Light";
      });
    }

    const initialSched = schedulesById.get(selSchedule.value) || corpus.schedules[0];
    populateContextSelectors(initialSched);
    renderDispatch();
  }

  const inlineData = loadEmbeddedCorpus();
  if (inlineData) {
    boot(inlineData);
  } else {
    fetch("./schedules.json")
      .then((r) => r.json())
      .then(boot)
      .catch(() => {});
  }
})();
"""
