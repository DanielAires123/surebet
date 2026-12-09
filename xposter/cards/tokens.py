"""Design tokens for the THEFLAMIA social cards (single source of truth: colours, type, spacing)."""

from __future__ import annotations

# --- canvas -------------------------------------------------------------------------------
WIDTH, HEIGHT = 1200, 675  # 16:9, X-friendly. Rendered at 2x device scale (2400x1350).
SCALE = 2

# --- colour -------------------------------------------------------------------------------
BG = "#0C0E12"
SURFACE = "#171B23"
BORDER = "#292E38"
ORANGE = "#FF8733"  # brand / valuebet
GREEN = "#2DD4A0"  # positive / surebet
TEXT = "#F4F6FA"
MUTED = "#94A3B8"
DIM = "#64748B"

# --- spacing: 8px grid --------------------------------------------------------------------
U = 8
MARGIN = 7 * U  # 56 outer margin
RADIUS = 12

# --- type ---------------------------------------------------------------------------------
FONT_DISPLAY = "'Space Grotesk','Inter','Segoe UI',Arial,sans-serif"
FONT_TEXT = "'Inter','Segoe UI',Arial,sans-serif"
FONT_URL = (
    "https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&"
    "family=Space+Grotesk:wght@500;600;700&display=swap"
)


def css() -> str:
    """Shared stylesheet. Every template uses only these classes."""
    return f"""
*{{box-sizing:border-box;margin:0;padding:0}}
:root{{--bg:{BG};--surface:{SURFACE};--border:{BORDER};--or:{ORANGE};--gr:{GREEN};--fg:{TEXT};--mut:{MUTED};--dim:{DIM};--accent:{ORANGE}}}
body{{width:{WIDTH}px;height:{HEIGHT}px;background:var(--bg);color:var(--fg);font-family:{FONT_TEXT};
  -webkit-font-smoothing:antialiased;overflow:hidden;position:relative;
  background-image:radial-gradient(760px 420px at 100% 0%,color-mix(in srgb,var(--accent) 13%,transparent),transparent 70%),
                   linear-gradient(180deg,rgba(255,255,255,.015),transparent 40%)}}
.frame{{position:absolute;inset:0;padding:{MARGIN - 8}px {MARGIN}px {MARGIN - 16}px;overflow:hidden}}
.inner{{display:flex;flex-direction:column;transform-origin:0 0;transform:scale(var(--fit,1));width:calc(100% / var(--fit,1));height:calc(100% / var(--fit,1))}}
.inner>*{{flex-shrink:0}}
.num{{font-family:{FONT_DISPLAY};font-variant-numeric:tabular-nums;letter-spacing:-.02em}}
.label{{font-size:13px;font-weight:600;letter-spacing:.12em;text-transform:uppercase;color:var(--mut)}}
.muted{{color:var(--mut)}}.dim{{color:var(--dim)}}
.gr{{color:var(--gr)}}.or{{color:var(--or)}}
/* header / footer */
.hdr{{display:flex;justify-content:space-between;align-items:center;height:40px}}
.mark{{display:flex;align-items:center;gap:10px;font-family:{FONT_DISPLAY};font-weight:700;font-size:20px;letter-spacing:.16em}}
.mark svg{{width:22px;height:22px}}
.pill{{display:inline-flex;align-items:center;gap:8px;height:32px;padding:0 16px;border-radius:999px;font-size:13px;font-weight:600;
  letter-spacing:.12em;text-transform:uppercase;color:var(--accent);background:color-mix(in srgb,var(--accent) 12%,transparent);
  border:1px solid color-mix(in srgb,var(--accent) 38%,transparent)}}
.ftr{{margin-top:auto;display:flex;justify-content:space-between;align-items:flex-end;gap:32px;padding-top:16px;border-top:1px solid var(--border)}}
.ftr .site{{font-family:{FONT_DISPLAY};font-weight:600;font-size:15px;letter-spacing:.14em;color:var(--mut);white-space:nowrap}}
.ftr .risk{{font-size:13px;line-height:1.45;color:var(--dim);text-align:right;max-width:760px}}
/* event block */
.meta{{display:flex;align-items:center;gap:12px;margin-top:24px;font-size:15px;color:var(--mut)}}
.meta svg{{width:20px;height:20px;stroke:var(--accent)}}
.meta .sep{{width:4px;height:4px;border-radius:50%;background:var(--dim)}}
.event{{font-family:{FONT_DISPLAY};font-weight:600;font-size:40px;line-height:1.12;letter-spacing:-.02em;margin-top:8px;max-width:100%}}
.event .vs{{color:var(--dim);font-weight:500;padding:0 .18em}}
.player{{display:inline-flex;align-items:center;gap:8px;margin-top:8px;font-size:17px;font-weight:500;color:var(--fg)}}
.player i{{font-style:normal;color:var(--mut);font-weight:400}}
/* panels */
.panel{{background:var(--surface);border:1px solid var(--border);border-radius:{RADIUS}px}}
.tbl{{margin-top:24px;overflow:hidden}}
.tr{{display:grid;grid-template-columns:var(--cols);align-items:center;column-gap:24px;padding:16px 24px;border-top:1px solid var(--border)}}
.tr.th{{border-top:0;padding-top:12px;padding-bottom:12px;background:rgba(255,255,255,.02)}}
.tr .r{{text-align:right}}
.bk{{font-size:20px;font-weight:600}}
.mk{{font-size:17px;line-height:1.3;color:#CBD5E1;overflow-wrap:anywhere}}
.od{{font-size:30px;font-weight:600;color:var(--or)}}
.st{{font-size:22px;font-weight:500}}
/* result strip */
.result{{display:grid;gap:16px;margin-top:16px;margin-bottom:16px}}
.cell{{padding:16px 24px;display:flex;flex-direction:column;justify-content:center}}
.cell .v{{font-size:44px;font-weight:700;line-height:1.05;margin-top:6px}}
.cell .s{{font-size:13px;color:var(--dim);margin-top:4px}}
.cell.hero{{background:linear-gradient(180deg,color-mix(in srgb,var(--accent) 10%,var(--surface)),var(--surface));
  border-color:color-mix(in srgb,var(--accent) 34%,var(--border))}}
/* valuebet */
.pick{{margin-top:24px;padding:20px 24px;display:grid;grid-template-columns:1fr auto;gap:24px;align-items:center}}
.pick .mk{{font-size:22px;color:var(--fg);font-weight:500;margin-top:4px}}
.odds2{{display:grid;grid-template-columns:1fr 1fr 1.15fr;gap:16px;margin-top:16px}}
.bars{{padding:16px 24px}}
.bar{{display:grid;grid-template-columns:96px 1fr 72px;align-items:center;column-gap:16px;margin-top:22px;font-size:15px}}
.bar:first-of-type{{margin-top:12px}}
.track{{height:12px;border-radius:6px;background:#222834;overflow:hidden}}
.track b{{display:block;height:100%;border-radius:6px}}
/* recap */
.rtop{{display:grid;grid-template-columns:auto 1fr;column-gap:40px;align-items:end;margin-top:24px}}
.hero-n{{font-size:76px;font-weight:700;line-height:1}}
.chart{{padding:12px 16px 4px}}
.kpis{{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;margin-top:16px}}
.kpi{{padding:14px 20px}}
.kpi .v{{font-size:30px;font-weight:700;margin-top:4px}}
.kpi .s{{font-size:12px;color:var(--dim);margin-top:2px}}
"""
