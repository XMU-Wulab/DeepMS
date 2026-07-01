import re
from pathlib import Path

import openpyxl


SCRIPT_DIR = Path(__file__).resolve().parent
WORKBOOK = SCRIPT_DIR / "data" / "manual_vs_deepms_time.xlsx"
OUT = SCRIPT_DIR / "figures"


def parse_time(value):
    text = str(value).strip().replace(" ", "")
    nums = re.findall(r"[0-9]+(?:\.[0-9]+)?", text)
    if "+" in text and text.lower().endswith("min"):
        return sum(float(n) for n in nums)
    if "+" in text and text.lower().endswith("h"):
        return sum(float(n) for n in nums) * 60.0
    parts = re.findall(r"([0-9]+(?:\.[0-9]+)?)(h|min)", text, flags=re.I)
    if parts:
        total = 0.0
        for number, unit in parts:
            factor = 60.0 if unit.lower() == "h" else 1.0
            total += float(number) * factor
        return total
    return sum(float(n) for n in nums)


def load_data():
    wb = openpyxl.load_workbook(WORKBOOK, data_only=True)
    ws = wb[wb.sheetnames[0]]
    headers = [c.value for c in ws[2]]
    rows = []
    for row in ws.iter_rows(min_row=3, values_only=True):
        if not row[0]:
            continue
        item = {"Source": row[0]}
        for header, value in zip(headers[1:], row[1:]):
            item[header] = parse_time(value)
        rows.append(item)
    return headers, rows


def mean(values):
    return sum(values) / len(values)


def sd(values):
    if len(values) < 2:
        return 0.0
    m = mean(values)
    return (sum((v - m) ** 2 for v in values) / (len(values) - 1)) ** 0.5


def fmt(v):
    return f"{v:.1f}" if v >= 100 else f"{v:.2f}"


def xmap(v, left, width, xmax):
    return left + v / xmax * width


def choose_axis(max_value, total=False):
    scale = 1.0
    unit = "min"
    value = max_value
    if max_value >= 240:
        scale = 60.0
        unit = "h"
        value = max_value / scale

    if unit == "h":
        if value <= 18:
            return scale, unit, 18, [0, 5, 10, 15]
        return scale, unit, 24, [0, 6, 12, 18, 24]
    if total:
        if value <= 40:
            return scale, unit, 40, [0, 10, 20, 30, 40]
        if value <= 160:
            return scale, unit, 160, [0, 40, 80, 120, 160]
        return scale, unit, 200, [0, 50, 100, 150, 200]
    if value <= 10:
        return scale, unit, 10, [0, 5, 10]
    if value <= 16:
        return scale, unit, 16, [0, 4, 8, 12]
    if value <= 35:
        return scale, unit, 35, [0, 10, 20, 30]
    if value <= 130:
        return scale, unit, 130, [0, 40, 80, 120]
    return scale, unit, 160, [0, 40, 80, 120, 160]


def step_svg(path, title, manual_vals, deep_vals):
    W, H = 640, 185
    left, right = 148, 64
    plot_w = W - left - right
    y_manual, y_deep = 66, 110
    axis_y = 138
    bar_h = 31
    max_raw = max(max(manual_vals), max(deep_vals))
    scale, unit, xmax, ticks = choose_axis(max_raw)
    manual_vals_s = [v / scale for v in manual_vals]
    deep_vals_s = [v / scale for v in deep_vals]
    manual_m, deep_m = mean(manual_vals_s), mean(deep_vals_s)
    manual_sd, deep_sd = sd(manual_vals_s), sd(deep_vals_s)

    def circle_group(vals, y, klass):
        offsets = [-11, -4, 4, 11]
        return "\n".join(
            f'<circle class="{klass}" cx="{xmap(v, left, plot_w, xmax):.1f}" cy="{y + offsets[i % len(offsets)]}" r="4.2"/>'
            for i, v in enumerate(vals)
        )

    ticks_svg = []
    for t in ticks:
        x = xmap(t, left, plot_w, xmax)
        ticks_svg.append(f'<line x1="{x:.1f}" y1="{axis_y}" x2="{x:.1f}" y2="{axis_y + 6}" class="tick"/>')
        ticks_svg.append(f'<text x="{x:.1f}" y="{axis_y + 27}" class="ticktext" text-anchor="middle">{t:g}</text>')

    manual_lo, manual_hi = max(0, manual_m - manual_sd), manual_m + manual_sd
    deep_lo, deep_hi = max(0, deep_m - deep_sd), deep_m + deep_sd
    svg = f'''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
  <rect width="100%" height="100%" fill="#fff"/>
  <defs>
    <linearGradient id="manualGrad" x1="0" x2="1">
      <stop offset="0" stop-color="#d7eef8"/><stop offset="0.36" stop-color="#c2e4f2"/><stop offset="0.37" stop-color="#a7d4e9"/><stop offset="1" stop-color="#82bdd7"/>
    </linearGradient>
  </defs>
  <style>
    .title{{font:700 20px Arial,Helvetica,sans-serif;fill:#3d6099}}
    .yl1{{font:700 21px Arial,Helvetica,sans-serif;fill:#202020}}
    .yl2{{font:700 21px Arial,Helvetica,sans-serif;fill:#3d6099}}
    .axis{{stroke:#777;stroke-width:1.15}}
    .tick{{stroke:#777;stroke-width:1.05}}
    .ticktext{{font:17px Arial,Helvetica,sans-serif;fill:#222}}
    .xlab{{font:700 17px Arial,Helvetica,sans-serif;fill:#222}}
    .val{{font:700 16px Arial,Helvetica,sans-serif;fill:#222}}
    .err{{stroke:#555;stroke-width:1.05}}
    .pt{{fill:#fff;stroke:#2d5a83;stroke-width:1.1}}
  </style>
  <text x="{left + 3}" y="27" class="title">{title}</text>
  <text x="58" y="{y_manual + 8}" class="yl1">Experts</text>
  <text x="58" y="{y_deep + 8}" class="yl2">DeepMS</text>
  <rect x="{left}" y="{y_manual - bar_h / 2}" width="{xmap(manual_m, left, plot_w, xmax) - left:.1f}" height="{bar_h}" fill="url(#manualGrad)"/>
  <rect x="{left}" y="{y_deep - bar_h / 2}" width="{xmap(deep_m, left, plot_w, xmax) - left:.1f}" height="{bar_h}" fill="#405f98"/>
  <line x1="{left}" y1="55" x2="{left}" y2="{axis_y}" class="axis"/>
  <line x1="{left}" y1="{axis_y}" x2="{left + plot_w}" y2="{axis_y}" class="axis"/>
  {''.join(ticks_svg)}
  <text x="{left + plot_w - 58}" y="{axis_y + 27}" class="xlab">Time ({unit})</text>
  <line x1="{xmap(manual_lo, left, plot_w, xmax):.1f}" y1="{y_manual}" x2="{xmap(manual_hi, left, plot_w, xmax):.1f}" y2="{y_manual}" class="err"/>
  <line x1="{xmap(manual_lo, left, plot_w, xmax):.1f}" y1="{y_manual - 10}" x2="{xmap(manual_lo, left, plot_w, xmax):.1f}" y2="{y_manual + 10}" class="err"/>
  <line x1="{xmap(manual_hi, left, plot_w, xmax):.1f}" y1="{y_manual - 10}" x2="{xmap(manual_hi, left, plot_w, xmax):.1f}" y2="{y_manual + 10}" class="err"/>
  <line x1="{xmap(deep_lo, left, plot_w, xmax):.1f}" y1="{y_deep}" x2="{xmap(deep_hi, left, plot_w, xmax):.1f}" y2="{y_deep}" class="err"/>
  <line x1="{xmap(deep_lo, left, plot_w, xmax):.1f}" y1="{y_deep - 10}" x2="{xmap(deep_lo, left, plot_w, xmax):.1f}" y2="{y_deep + 10}" class="err"/>
  <line x1="{xmap(deep_hi, left, plot_w, xmax):.1f}" y1="{y_deep - 10}" x2="{xmap(deep_hi, left, plot_w, xmax):.1f}" y2="{y_deep + 10}" class="err"/>
  {circle_group(manual_vals_s, y_manual, "pt")}
  {circle_group(deep_vals_s, y_deep, "pt")}
  <text x="{min(xmap(manual_m, left, plot_w, xmax) + 15, W - 62):.1f}" y="{y_manual + 6}" class="val">{fmt(manual_m)}</text>
  <text x="{min(xmap(deep_m, left, plot_w, xmax) + 15, W - 62):.1f}" y="{y_deep + 6}" class="val">{fmt(deep_m)}</text>
</svg>
'''
    path.write_text(svg, encoding="utf-8")


def stacked_svg(path, title, components, manual_vals_by_component, deep_vals_by_component):
    W, H = 690, 210
    left, right = 150, 72
    plot_w = W - left - right
    y_manual, y_deep = 78, 128
    bar_h = 31
    raw_manual_means = [mean(v) for v in manual_vals_by_component]
    raw_deep_means = [mean(v) for v in deep_vals_by_component]
    raw_manual_total = sum(raw_manual_means)
    raw_deep_total = sum(raw_deep_means)
    raw_manual_totals = [sum(vals) for vals in zip(*manual_vals_by_component)]
    raw_deep_totals = [sum(vals) for vals in zip(*deep_vals_by_component)]
    max_raw = max(raw_manual_total, raw_deep_total, max(raw_manual_totals), max(raw_deep_totals))
    scale, unit, xmax, ticks = choose_axis(max_raw, total=True)
    manual_means = [v / scale for v in raw_manual_means]
    deep_means = [v / scale for v in raw_deep_means]
    manual_total = sum(manual_means)
    deep_total = sum(deep_means)
    manual_totals = [v / scale for v in raw_manual_totals]
    deep_totals = [v / scale for v in raw_deep_totals]
    manual_total_sd = sd(manual_totals)
    deep_total_sd = sd(deep_totals)
    axis_y = 162
    colors_m = ["#b9dced", "#86bfdc", "#5399c4"]
    colors_d = ["#405f98", "#345388", "#253e70"]

    def segments(y, vals, colors, text_class):
        x0 = left
        out = []
        for label, val, color in zip(components, vals, colors):
            w = xmap(val, 0, plot_w, xmax)
            out.append(f'<rect x="{x0:.1f}" y="{y - bar_h / 2}" width="{w:.1f}" height="{bar_h}" fill="{color}"/>')
            if x0 > left:
                out.append(f'<line x1="{x0:.1f}" y1="{y - bar_h / 2}" x2="{x0:.1f}" y2="{y + bar_h / 2}" class="divider"/>')
            label_text = f"{label} {fmt(val)}" if w > 75 else label
            out.append(f'<text x="{x0 + w / 2:.1f}" y="{y + 6}" class="{text_class}" text-anchor="middle">{label_text}</text>')
            x0 += w
        return "\n".join(out)

    def total_points(vals, y):
        offsets = [-14, -5, 5, 14]
        return "\n".join(
            f'<circle class="totalpt" cx="{xmap(v, left, plot_w, xmax):.1f}" cy="{y + offsets[i % 4]}" r="4.5"/>'
            for i, v in enumerate(vals)
        )

    ticks_svg = []
    for t in ticks:
        x = xmap(t, left, plot_w, xmax)
        ticks_svg.append(f'<line x1="{x:.1f}" y1="{axis_y}" x2="{x:.1f}" y2="{axis_y + 7}" class="tick"/>')
        ticks_svg.append(f'<text x="{x:.1f}" y="{axis_y + 29}" class="ticktext" text-anchor="middle">{t:g}</text>')

    svg = f'''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
  <rect width="100%" height="100%" fill="#fff"/>
  <style>
    .title{{font:700 20px Arial,Helvetica,sans-serif;fill:#3d6099}}
    .row{{font:700 21px Arial,Helvetica,sans-serif;fill:#222}}
    .row2{{font:700 21px Arial,Helvetica,sans-serif;fill:#3d6099}}
    .axis{{stroke:#777;stroke-width:1.2}}
    .tick{{stroke:#777;stroke-width:1.05}}
    .ticktext{{font:17px Arial,Helvetica,sans-serif;fill:#222}}
    .xlab{{font:700 17px Arial,Helvetica,sans-serif;fill:#222}}
    .seg{{font:700 14px Arial,Helvetica,sans-serif;fill:#fff}}
    .segdark{{font:700 14px Arial,Helvetica,sans-serif;fill:#fff}}
    .val{{font:700 16px Arial,Helvetica,sans-serif;fill:#222}}
    .legend{{font:15px Arial,Helvetica,sans-serif;fill:#222}}
    .divider{{stroke:#fff;stroke-width:3}}
    .totalpt{{fill:#fff;stroke:#111;stroke-width:1.25}}
  </style>
  <text x="{left + 3}" y="28" class="title">{title}</text>
  <rect x="430" y="17" width="16" height="11" fill="{colors_m[0]}"/><text x="452" y="28" class="legend">{components[0]}</text>
  <rect x="510" y="17" width="16" height="11" fill="{colors_m[1]}"/><text x="532" y="28" class="legend">{components[1]}</text>
  <rect x="590" y="17" width="16" height="11" fill="{colors_m[2]}"/><text x="612" y="28" class="legend">{components[2]}</text>
  <line x1="{left}" y1="{axis_y}" x2="{left + plot_w}" y2="{axis_y}" class="axis"/>
  <line x1="{left}" y1="49" x2="{left}" y2="{axis_y}" class="axis"/>
  {''.join(ticks_svg)}
  <text x="{left + plot_w - 58}" y="{axis_y + 29}" class="xlab">Time ({unit})</text>
  <text x="60" y="{y_manual + 8}" class="row">Experts</text>
  {segments(y_manual, manual_means, colors_m, "seg")}
  {total_points(manual_totals, y_manual)}
  <text x="{min(xmap(manual_total, left, plot_w, xmax) + 18, W - 72):.1f}" y="{y_manual + 7}" class="val">{fmt(manual_total)}</text>
  <text x="60" y="{y_deep + 8}" class="row2">DeepMS</text>
  {segments(y_deep, deep_means, colors_d, "segdark")}
  {total_points(deep_totals, y_deep)}
  <text x="{min(xmap(deep_total, left, plot_w, xmax) + 18, W - 72):.1f}" y="{y_deep + 7}" class="val">{fmt(deep_total)}</text>
</svg>
'''
    path.write_text(svg, encoding="utf-8")


def stacked_svg(path, title, components, manual_vals_by_component, deep_vals_by_component):
    W, H = 820, 340
    left, right = 150, 70
    plot_w = W - left - right
    y_manual, y_deep = 88, 158
    bar_h = 36
    raw_manual_means = [mean(v) for v in manual_vals_by_component]
    raw_deep_means = [mean(v) for v in deep_vals_by_component]
    raw_manual_total = sum(raw_manual_means)
    raw_deep_total = sum(raw_deep_means)
    raw_manual_totals = [sum(vals) for vals in zip(*manual_vals_by_component)]
    raw_deep_totals = [sum(vals) for vals in zip(*deep_vals_by_component)]
    max_raw = max(raw_manual_total, raw_deep_total, max(raw_manual_totals), max(raw_deep_totals))
    scale, unit, xmax, ticks = choose_axis(max_raw, total=True)

    manual_means = [v / scale for v in raw_manual_means]
    deep_means = [v / scale for v in raw_deep_means]
    manual_total = sum(manual_means)
    deep_total = sum(deep_means)
    manual_totals = [v / scale for v in raw_manual_totals]
    deep_totals = [v / scale for v in raw_deep_totals]
    manual_total_sd = sd(manual_totals)
    deep_total_sd = sd(deep_totals)
    axis_y = 205
    colors_m = ["#c7e8f4", "#83c4df", "#3d91bf"]
    colors_d = ["#4a69a6", "#314f8d", "#1c3268"]

    def nice_value(v):
        return f"{v:.2f}" if v < 10 else f"{v:.1f}"

    def ticks_svg():
        out = []
        for t in ticks:
            x = xmap(t, left, plot_w, xmax)
            out.append(f'<line x1="{x:.1f}" y1="{axis_y}" x2="{x:.1f}" y2="{axis_y + 7}" class="tick"/>')
            out.append(f'<text x="{x:.1f}" y="{axis_y + 29}" class="ticktext" text-anchor="middle">{t:g}</text>')
        return "\n".join(out)

    def segments(y, vals, colors, text_class):
        x0 = left
        out = []
        centers = []
        for label, val, color in zip(components, vals, colors):
            w = xmap(val, 0, plot_w, xmax)
            centers.append((label, val, x0 + w / 2, w))
            out.append(f'<rect x="{x0:.1f}" y="{y - bar_h / 2}" width="{w:.1f}" height="{bar_h}" fill="{color}" stroke="#ffffff" stroke-width="2.2"/>')
            if w > 58:
                out.append(f'<text x="{x0 + w / 2:.1f}" y="{y + 5}" class="{text_class}" text-anchor="middle">{label}</text>')
            x0 += w
        return "\n".join(out), centers

    def callouts(centers, y, above=True):
        out = []
        # Spread labels so tiny early segments do not sit on top of each other.
        forced = [left + 18, left + 112, left + 206]
        for i, (label, val, cx, w) in enumerate(centers):
            if w > 58:
                continue
            lx = forced[i] if forced[i] is not None else min(max(cx, left + 20), left + plot_w - 20)
            ly = y - 33 if above else y + 42
            y2 = y - bar_h / 2 if above else y + bar_h / 2
            out.append(f'<path d="M {cx:.1f} {y2:.1f} L {lx:.1f} {ly - (8 if above else -8):.1f}" class="leader"/>')
            out.append(f'<text x="{lx:.1f}" y="{ly:.1f}" class="callout" text-anchor="middle">{label}</text>')
        return "\n".join(out)

    def errorbar(total, total_sd, y):
        lo = max(0, total - total_sd)
        hi = total + total_sd
        x1 = xmap(lo, left, plot_w, xmax)
        x2 = xmap(hi, left, plot_w, xmax)
        return (
            f'<line x1="{x1:.1f}" y1="{y}" x2="{x2:.1f}" y2="{y}" class="err"/>'
            f'<line x1="{x1:.1f}" y1="{y - 13}" x2="{x1:.1f}" y2="{y + 13}" class="err"/>'
            f'<line x1="{x2:.1f}" y1="{y - 13}" x2="{x2:.1f}" y2="{y + 13}" class="err"/>'
        )

    def total_points(vals, y):
        offsets = [-12, -4, 5, 13]
        return "\n".join(
            f'<circle class="totalpt" cx="{xmap(v, left, plot_w, xmax):.1f}" cy="{y + offsets[i % 4]}" r="4.6"/>'
            for i, v in enumerate(vals)
        )

    def zoom_inset(y, vals, colors, label):
        # The inset expands the first two steps only, which are almost invisible
        # when the analysis component is hours-long.
        zoom_left, zoom_w = left + 58, 250
        zoom_h = 16
        early = vals[:2]
        early_total = max(sum(early), 1e-9)
        x0 = zoom_left
        out = [f'<text x="{left}" y="{y + 13}" class="zoomlabel">{label} start</text>']
        for comp, val, color in zip(components[:2], early, colors[:2]):
            w = val / early_total * zoom_w
            out.append(f'<rect x="{x0:.1f}" y="{y}" width="{w:.1f}" height="{zoom_h}" fill="{color}" stroke="#fff" stroke-width="2"/>')
            out.append(f'<text x="{x0 + w / 2:.1f}" y="{y + 12}" class="zoomtext" text-anchor="middle">{comp}</text>')
            x0 += w
        out.append(f'<rect x="{zoom_left:.1f}" y="{y}" width="{zoom_w}" height="{zoom_h}" fill="none" stroke="#777" stroke-width="0.8"/>')
        return "\n".join(out)

    manual_seg, manual_centers = segments(y_manual, manual_means, colors_m, "seg")
    deep_seg, deep_centers = segments(y_deep, deep_means, colors_d, "segdark")
    inset_needed = max(manual_means[:2] + deep_means[:2]) / xmax < 0.05
    inset_svg = ""
    if inset_needed:
        inset_svg = zoom_inset(255, manual_means, colors_m, "Experts") + "\n" + zoom_inset(283, deep_means, colors_d, "DeepMS")

    svg = f'''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
  <rect width="100%" height="100%" fill="#fff"/>
  <style>
    .title{{font:700 21px Arial,Helvetica,sans-serif;fill:#3d6099}}
    .row{{font:700 22px Arial,Helvetica,sans-serif;fill:#222}}
    .row2{{font:700 22px Arial,Helvetica,sans-serif;fill:#3d6099}}
    .axis{{stroke:#777;stroke-width:1.2}}
    .tick{{stroke:#777;stroke-width:1.05}}
    .ticktext{{font:17px Arial,Helvetica,sans-serif;fill:#222}}
    .xlab{{font:700 17px Arial,Helvetica,sans-serif;fill:#222}}
    .seg{{font:700 15px Arial,Helvetica,sans-serif;fill:#fff}}
    .segdark{{font:700 15px Arial,Helvetica,sans-serif;fill:#fff}}
    .val{{font:700 17px Arial,Helvetica,sans-serif;fill:#222}}
    .legend{{font:15px Arial,Helvetica,sans-serif;fill:#222}}
    .totalpt{{fill:#fff;stroke:#111;stroke-width:1.25}}
    .err{{stroke:#555;stroke-width:1.3;fill:none}}
    .leader{{stroke:#555;stroke-width:1;fill:none}}
    .callout{{font:700 13px Arial,Helvetica,sans-serif;fill:#222}}
    .zoomlabel{{font:700 13px Arial,Helvetica,sans-serif;fill:#555}}
    .zoomtext{{font:700 11px Arial,Helvetica,sans-serif;fill:#fff}}
  </style>
  <text x="{left + 3}" y="28" class="title">{title}</text>
  <rect x="490" y="17" width="16" height="11" fill="{colors_m[0]}"/><text x="512" y="28" class="legend">{components[0]}</text>
  <rect x="585" y="17" width="16" height="11" fill="{colors_m[1]}"/><text x="607" y="28" class="legend">{components[1]}</text>
  <rect x="675" y="17" width="16" height="11" fill="{colors_m[2]}"/><text x="697" y="28" class="legend">{components[2]}</text>
  <line x1="{left}" y1="{axis_y}" x2="{left + plot_w}" y2="{axis_y}" class="axis"/>
  <line x1="{left}" y1="48" x2="{left}" y2="{axis_y}" class="axis"/>
  {ticks_svg()}
  <text x="{left + plot_w - 58}" y="{axis_y + 29}" class="xlab">Time ({unit})</text>
  <text x="54" y="{y_manual + 8}" class="row">Experts</text>
  {manual_seg}
  {errorbar(manual_total, manual_total_sd, y_manual)}
  {total_points(manual_totals, y_manual)}
  <text x="{min(xmap(manual_total, left, plot_w, xmax) + 20, W - 62):.1f}" y="{y_manual + 7}" class="val">{nice_value(manual_total)}</text>
  <text x="54" y="{y_deep + 8}" class="row2">DeepMS</text>
  {deep_seg}
  {errorbar(deep_total, deep_total_sd, y_deep)}
  {total_points(deep_totals, y_deep)}
  <text x="{min(xmap(deep_total, left, plot_w, xmax) + 20, W - 62):.1f}" y="{y_deep + 7}" class="val">{nice_value(deep_total)}</text>
  {inset_svg}
</svg>
'''
    path.write_text(svg, encoding="utf-8")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    headers, rows = load_data()
    manual_rows = [r for r in rows if str(r["Source"]).startswith("Manual") and "Average" not in str(r["Source"])]
    deep_rows = [r for r in rows if str(r["Source"]).startswith("DeepMS") and "Average" not in str(r["Source"])]

    quant_cols = [
        ("Prepare", "Quantitative Prepare parameters & Run list set time"),
        ("LC-MS", "Quantitative LC-MS parameters"),
        ("Analysis", "Quantitative analysis"),
    ]
    qual_cols = [
        ("Prepare", "Qualititative Prepare parameters & Run list set time"),
        ("LC-MS", "Qualititative LC-MS parameters"),
        ("Analysis", "Qualitative analysis"),
    ]

    title_names = {
        "Prepare": "Pretreatment method setup",
        "LC-MS": "LC-MS/MS method setup",
        "Analysis": "analysis",
    }

    for prefix, label, cols in [
        ("quantitative", "Quantitative", quant_cols),
        ("qualitative", "Qualitative", qual_cols),
    ]:
        manual_component_vals = []
        deep_component_vals = []
        for short, col in cols:
            manual_vals = [r[col] for r in manual_rows]
            deep_vals = [r[col] for r in deep_rows]
            manual_component_vals.append(manual_vals)
            deep_component_vals.append(deep_vals)
            step_svg(
                OUT / f"{prefix}_{short.lower().replace('-', '')}_time.svg",
                title_names[short] if short != "Analysis" else f"{label} {title_names[short]}",
                manual_vals,
                deep_vals,
            )
        stacked_svg(
            OUT / f"{prefix}_total_time_stacked.svg",
            "All Time",
            [c[0] for c in cols],
            manual_component_vals,
            deep_component_vals,
        )

    summary = ["Figure source: first sheet of 附表7-人工agent对比.xlsx", ""]
    for prefix, label, cols in [
        ("quantitative", "Quantitative", quant_cols),
        ("qualitative", "Qualitative", qual_cols),
    ]:
        summary.append(label)
        m_total, d_total = 0.0, 0.0
        for short, col in cols:
            m_vals = [r[col] for r in manual_rows]
            d_vals = [r[col] for r in deep_rows]
            m, d = mean(m_vals), mean(d_vals)
            m_total += m
            d_total += d
            summary.append(f"{short}: Experts {m:.3f} min; DeepMS {d:.3f} min")
        summary.append(f"Total: Experts {m_total:.3f} min; DeepMS {d_total:.3f} min")
        summary.append("")
    (OUT / "real_time_figure_summary.txt").write_text("\n".join(summary), encoding="utf-8")


if __name__ == "__main__":
    main()
