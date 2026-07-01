from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path

import openpyxl
from PIL import Image, ImageDraw, ImageFont


SCRIPT_DIR = Path(__file__).resolve().parent
SOURCE_XLSX = SCRIPT_DIR / "data" / "cross_platform_reproducibility.xlsx"
OUT_DIR = SCRIPT_DIR / "figures"
OUT_PNG = OUT_DIR / "platform_recall_from_sheet2.png"
OUT_SVG = OUT_DIR / "platform_recall_from_sheet2.svg"
OUT_CSV = OUT_DIR / "platform_recall_from_sheet2_values.csv"


SERIES = [
    ("QE", "Positive", "QE Positive", "#27998E", "solid", "circle"),
    ("QE", "Negative", "QE Negative", "#49AEA6", "dash", "square"),
    ("QTOF", "Positive", "QTOF Positive", "#3579BB", "solid", "circle"),
    ("QTOF", "Negative", "QTOF Negative", "#4F86C5", "dash", "square"),
]

END_LABEL_Y_OFFSET = {
    ("QE", "Positive"): 3,
    ("QE", "Negative"): -20,
    ("QTOF", "Positive"): 8,
    ("QTOF", "Negative"): 38,
}


def load_recall_values() -> dict[tuple[str, str], dict[str, object]]:
    wb = openpyxl.load_workbook(SOURCE_XLSX, data_only=True, read_only=True)
    ws = wb["Sheet2"]
    headers = [cell.value for cell in next(ws.iter_rows(min_row=2, max_row=2))]
    grouped: dict[tuple[str, str], list[dict[str, object]]] = defaultdict(list)

    for row in ws.iter_rows(min_row=3, values_only=True):
        rec = dict(zip(headers, row))
        platform = rec.get("Platform")
        mode = rec.get("Mode")
        name = rec.get("True_name")
        if not platform or not mode or not name:
            continue
        grouped[(str(platform), str(mode))].append(rec)

    results: dict[tuple[str, str], dict[str, object]] = {}
    for key, records in grouped.items():
        total = len(records)
        hits = []
        for k in range(1, 6):
            hit_count = 0
            for rec in records:
                rank = rec.get("Annotation_rank")
                hit = rec.get("Recall5_hit")
                if hit is True and isinstance(rank, (int, float)) and 1 <= rank <= k:
                    hit_count += 1
            hits.append(hit_count)
        results[key] = {
            "total": total,
            "hits": hits,
            "percent": [h / total * 100 for h in hits],
        }
    return results


def save_values_csv(values: dict[tuple[str, str], dict[str, object]]) -> None:
    with OUT_CSV.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Platform", "Mode", "k", "hit", "total", "recall_percent"])
        for platform, mode, _, _, _, _ in SERIES:
            item = values[(platform, mode)]
            for k, hit, pct in zip(range(1, 6), item["hits"], item["percent"]):
                writer.writerow([platform, mode, k, hit, item["total"], f"{pct:.6f}"])


def svg_text(x: float, y: float, text: str, size: int, weight: str = "400",
             fill: str = "#231F20", anchor: str = "middle") -> str:
    escaped = (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}" '
        f'font-family="Arial, Helvetica, sans-serif" font-size="{size}" '
        f'font-weight="{weight}" fill="{fill}">{escaped}</text>'
    )


def render_svg(values: dict[tuple[str, str], dict[str, object]]) -> None:
    width, height = 840, 560
    left, right, top, bottom = 105, 120, 38, 86
    plot_w = width - left - right
    plot_h = height - top - bottom
    y_min, y_max = 45, 102

    def x_map(k: int) -> float:
        return left + (k - 1) / 4 * plot_w

    def y_map(pct: float) -> float:
        return top + (y_max - pct) / (y_max - y_min) * plot_h

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="white"/>',
        f'<rect x="{left}" y="{top}" width="{plot_w}" height="{plot_h}" '
        'fill="none" stroke="#231F20" stroke-width="3"/>',
    ]

    for tick in [50, 60, 70, 80, 90, 100]:
        y = y_map(tick)
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{left - 10}" y2="{y:.1f}" '
                     'stroke="#6B7892" stroke-width="4"/>')
        parts.append(svg_text(left - 18, y + 8, tick, 30, "700", anchor="end"))

    for k in range(1, 6):
        x = x_map(k)
        parts.append(f'<line x1="{x:.1f}" y1="{top + plot_h}" x2="{x:.1f}" '
                     f'y2="{top + plot_h + 10}" stroke="#6B7892" stroke-width="4"/>')
        parts.append(svg_text(x, top + plot_h + 43, k, 30, "700"))

    # Axis labels.
    parts.append(svg_text(left + plot_w / 2, height - 12, "k", 32, "700"))
    parts.append(
        f'<text x="36" y="{top + plot_h / 2:.1f}" text-anchor="middle" '
        'font-family="Arial, Helvetica, sans-serif" font-size="32" font-weight="700" '
        'fill="#231F20" transform="rotate(-90 36 '
        f'{top + plot_h / 2:.1f})">Recall@k (%)</text>'
    )

    for platform, mode, label, color, line_style, marker in SERIES:
        item = values[(platform, mode)]
        points = [(x_map(k), y_map(pct)) for k, pct in zip(range(1, 6), item["percent"])]
        dash = ' stroke-dasharray="28 16"' if line_style == "dash" else ""
        point_string = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
        parts.append(
            f'<polyline points="{point_string}" fill="none" stroke="{color}" '
            f'stroke-width="7" stroke-linecap="round" stroke-linejoin="round"{dash}/>'
        )
        for x, y in points:
            if marker == "circle":
                parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="9" fill="{color}"/>')
            else:
                parts.append(f'<rect x="{x - 8:.1f}" y="{y - 8:.1f}" width="16" height="16" fill="{color}"/>')

        final_hit = item["hits"][-1]
        final_total = item["total"]
        final_y = points[-1][1]
        final_y += END_LABEL_Y_OFFSET[(platform, mode)]
        parts.append(svg_text(points[-1][0] + 16, final_y - 8, f"{final_hit}/{final_total}", 22, "700", color, "start"))

    # Legend, manually placed in two columns to match the reference.
    legend = [
        (250, 400, SERIES[0]),
        (500, 400, SERIES[1]),
        (250, 442, SERIES[2]),
        (500, 442, SERIES[3]),
    ]
    for x, y, (_, _, label, color, line_style, marker) in legend:
        dash = ' stroke-dasharray="18 10"' if line_style == "dash" else ""
        parts.append(f'<line x1="{x}" y1="{y}" x2="{x + 44}" y2="{y}" stroke="{color}" stroke-width="7"{dash}/>')
        if marker == "circle":
            parts.append(f'<circle cx="{x + 22}" cy="{y}" r="8" fill="{color}"/>')
        else:
            parts.append(f'<rect x="{x + 14}" y="{y - 8}" width="16" height="16" fill="{color}"/>')
        parts.append(svg_text(x + 58, y + 8, label, 26, "700", "#000000", "start"))

    parts.append("</svg>")
    OUT_SVG.write_text("\n".join(parts), encoding="utf-8")


def render_png(values: dict[tuple[str, str], dict[str, object]]) -> None:
    scale = 3
    width, height = 840, 560
    left, right, top, bottom = 105, 120, 38, 86
    plot_w = width - left - right
    plot_h = height - top - bottom
    y_min, y_max = 45, 102

    def sx(v: float) -> int:
        return round(v * scale)

    def x_map(k: int) -> float:
        return left + (k - 1) / 4 * plot_w

    def y_map(pct: float) -> float:
        return top + (y_max - pct) / (y_max - y_min) * plot_h

    def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
        candidates = [
            Path(r"C:\Windows\Fonts\arialbd.ttf") if bold else Path(r"C:\Windows\Fonts\arial.ttf"),
            Path(r"C:\Windows\Fonts\calibrib.ttf") if bold else Path(r"C:\Windows\Fonts\calibri.ttf"),
        ]
        for candidate in candidates:
            if candidate.exists():
                return ImageFont.truetype(str(candidate), sx(size))
        return ImageFont.load_default()

    def text_center(draw: ImageDraw.ImageDraw, xy: tuple[float, float], txt: str,
                    size: int, fill: str = "#231F20", bold: bool = False) -> None:
        fnt = font(size, bold)
        bbox = draw.textbbox((0, 0), txt, font=fnt)
        x, y = xy
        draw.text((sx(x) - (bbox[2] - bbox[0]) / 2, sx(y) - (bbox[3] - bbox[1]) / 2), txt, fill=fill, font=fnt)

    def text_left(draw: ImageDraw.ImageDraw, xy: tuple[float, float], txt: str,
                  size: int, fill: str = "#231F20", bold: bool = False) -> None:
        draw.text((sx(xy[0]), sx(xy[1])), txt, fill=fill, font=font(size, bold))

    img = Image.new("RGB", (width * scale, height * scale), "white")
    draw = ImageDraw.Draw(img)
    black = "#231F20"
    tick_color = "#6B7892"

    draw.rectangle([sx(left), sx(top), sx(left + plot_w), sx(top + plot_h)], outline=black, width=sx(3))
    for tick in [50, 60, 70, 80, 90, 100]:
        y = y_map(tick)
        draw.line([sx(left), sx(y), sx(left - 10), sx(y)], fill=tick_color, width=sx(4))
        text_center(draw, (left - 28, y), str(tick), 30, black, True)

    for k in range(1, 6):
        x = x_map(k)
        draw.line([sx(x), sx(top + plot_h), sx(x), sx(top + plot_h + 10)], fill=tick_color, width=sx(4))
        text_center(draw, (x, top + plot_h + 33), str(k), 30, black, True)

    text_center(draw, (left + plot_w / 2, height - 24), "k", 32, black, True)
    label = "Recall@k (%)"
    label_img = Image.new("RGBA", (sx(330), sx(60)), (255, 255, 255, 0))
    label_draw = ImageDraw.Draw(label_img)
    label_draw.text((0, 0), label, fill=black, font=font(32, True))
    label_img = label_img.rotate(90, expand=True)
    img.paste(label_img, (sx(15), sx(155)), label_img)

    for platform, mode, label, color, line_style, marker in SERIES:
        item = values[(platform, mode)]
        points = [(x_map(k), y_map(pct)) for k, pct in zip(range(1, 6), item["percent"])]
        scaled_points = [(sx(x), sx(y)) for x, y in points]
        if line_style == "dash":
            for (x1, y1), (x2, y2) in zip(points[:-1], points[1:]):
                segments = 18
                for i in range(segments):
                    if i % 2 == 0:
                        xa = x1 + (x2 - x1) * i / segments
                        ya = y1 + (y2 - y1) * i / segments
                        xb = x1 + (x2 - x1) * (i + 1) / segments
                        yb = y1 + (y2 - y1) * (i + 1) / segments
                        draw.line([sx(xa), sx(ya), sx(xb), sx(yb)], fill=color, width=sx(7))
        else:
            draw.line(scaled_points, fill=color, width=sx(7), joint="curve")
        for x, y in points:
            if marker == "circle":
                draw.ellipse([sx(x - 9), sx(y - 9), sx(x + 9), sx(y + 9)], fill=color)
            else:
                draw.rectangle([sx(x - 8), sx(y - 8), sx(x + 8), sx(y + 8)], fill=color)
        label_y = points[-1][1] + END_LABEL_Y_OFFSET[(platform, mode)]
        text_left(draw, (points[-1][0] + 16, label_y - 22), f"{item['hits'][-1]}/{item['total']}", 22, color, True)

    legend = [
        (250, 400, SERIES[0]),
        (500, 400, SERIES[1]),
        (250, 442, SERIES[2]),
        (500, 442, SERIES[3]),
    ]
    for x, y, (_, _, label, color, line_style, marker) in legend:
        if line_style == "dash":
            draw.line([sx(x), sx(y), sx(x + 18), sx(y)], fill=color, width=sx(7))
            draw.line([sx(x + 28), sx(y), sx(x + 44), sx(y)], fill=color, width=sx(7))
        else:
            draw.line([sx(x), sx(y), sx(x + 44), sx(y)], fill=color, width=sx(7))
        if marker == "circle":
            draw.ellipse([sx(x + 14), sx(y - 8), sx(x + 30), sx(y + 8)], fill=color)
        else:
            draw.rectangle([sx(x + 14), sx(y - 8), sx(x + 30), sx(y + 8)], fill=color)
        text_left(draw, (x + 58, y - 15), label, 26, "#000000", True)

    img = img.resize((width, height), Image.Resampling.LANCZOS)
    img.save(OUT_PNG, dpi=(300, 300))


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    values = load_recall_values()
    save_values_csv(values)
    render_svg(values)
    render_png(values)
    for platform, mode, label, _, _, _ in SERIES:
        item = values[(platform, mode)]
        hit_labels = ", ".join(f"{h}/{item['total']}" for h in item["hits"])
        pct_labels = ", ".join(f"{p:.2f}" for p in item["percent"])
        print(f"{label}: hits [{hit_labels}], recall% [{pct_labels}]")
    print(f"Saved {OUT_PNG}")
    print(f"Saved {OUT_SVG}")
    print(f"Saved {OUT_CSV}")


if __name__ == "__main__":
    main()
