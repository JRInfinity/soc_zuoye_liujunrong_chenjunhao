"""Draw the predetermined case from its exported per-slice counters only."""

import argparse
from html import escape
from pathlib import Path

from media_boundary import csv_rows


WIDTH = 1120
LEFT, RIGHT = 122, 1084
PANELS = ("self", "shuffle", "strict")
COLORS = dict(slots="#264c82", media="#aa5425", npu0="#00786c", npu1="#8a3e82", low="#ad3a35")


def rounded_limit(values, step):
    return ((max(values) + step - 1) // step) * step


def plot(folder):
    data = csv_rows(folder / "figure.csv")
    if tuple(r["control"] for r in data) != PANELS:
        raise ValueError("Expected one self, shuffle and strict row in order")
    arrays = [{k: list(map(int, r[k].split("|"))) for k in ("slots", "media", "npu0", "npu1")} for r in data]
    if any(len(p) != 340 for arr in arrays for p in arr.values()) or any(len(r["low_mask"]) != 340 for r in data):
        raise ValueError("Traces must include exactly 340 real segments")
    budget_max = rounded_limit([t for arr in arrays for key in ("slots", "media") for t in arr[key]], 500)
    tiles_max = rounded_limit([t for arr in arrays for key in ("npu0", "npu1") for t in arr[key]], 25)
    scale = (RIGHT-LEFT)/340
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="1010" viewBox="0 0 {WIDTH} 1010">',
           '<title>Stage 3B, predetermined 90 Hz case</title>',
           '<rect width="100%" height="100%" fill="white"/>',
           '<style>text{font-family:Arial,sans-serif;fill:#182338;font-size:12px}.headline{font-size:22px;font-weight:bold}.panel{font-size:16px;font-weight:bold}.grid{stroke:#e5e9ef;stroke-width:1}</style>']

    def word(x, y, label, css="", anchor="start"):
        svg.append(f'<text x="{x}" y="{y}" class="{css}" text-anchor="{anchor}">{escape(label)}</text>')

    def grid(x1, y1, x2, y2):
        svg.append(f'<line class="grid" x1="{x1}" x2="{x2}" y1="{y1}" y2="{y2}"/>')

    def series(key, values, y, height, limit):
        path = []
        for i, value in enumerate(values):
            xa, xb = LEFT+i*scale, LEFT+(i+1)*scale
            point = y+height*(1-value/limit)
            path.extend((f'{"M" if i == 0 else "L"}{xa:.2f},{point:.2f}', f'H{xb:.2f}'))
        svg.append(f'<path d="{" ".join(path)}" fill="none" stroke="{COLORS[key]}" stroke-width="1.35"/>')

    word(32, 35, "Equal DMA totals, different issue timing", "headline")
    word(32, 59, "75/90 Hz study · 90 Hz quarter-line · 256 cycles · seed 3 · guard1024 · 34 ms ROI")
    for i, (key, label) in enumerate((("slots", "Issue opportunities"), ("media", "Media new requests"),
                                       ("npu0", "NPU0 tiles"), ("npu1", "NPU1 tiles"), ("low", "Core IPC < 90%"))):
        x = 33+212*i
        svg.append(f'<rect x="{x}" y="75" width="15" height="9" fill="{COLORS[key]}"/>')
        word(x+21, 84, label)

    for index, (row, arr) in enumerate(zip(data, arrays, strict=True)):
        top = 115+index*284
        word(33, top+16, row["control"], "panel")
        word(LEFT, top+16, f'{sum(arr["slots"]):,} opportunities  ·  {sum(arr["npu0"])+sum(arr["npu1"]):,} tiles')
        for tick in (0, 5, 10, 15, 20, 25, 30, 34):
            x = LEFT+tick*10*scale
            grid(x, top+31, x, top+246)
            word(x, top+260, str(tick), anchor="middle")
        for y, height, maximum, title, keys in ((top+32, 72, budget_max, "Requests / 100 µs", ("slots", "media")),
                                                (top+120, 69, tiles_max, "Tiles / 100 µs", ("npu0", "npu1"))):
            word(33, y+22, title)
            for tick in (0, maximum//2, maximum):
                mark = y+height*(1-tick/maximum)
                grid(LEFT, mark, RIGHT, mark)
                word(LEFT-7, mark+4, str(tick), anchor="end")
            for key in keys:
                series(key, arr[key], y, height, maximum)
        for i in range(4):
            y = top+195+12*i
            word(LEFT-8, y+8, f"CPU{i}", anchor="end")
            for j, mask in enumerate(row["low_mask"]):
                if int(mask, 16) & (1 << i):
                    x = LEFT+j*scale
                    svg.append(f'<rect x="{x:.2f}" y="{y}" width="{scale:.2f}" height="8" fill="{COLORS["low"]}"/>')
    word((LEFT+RIGHT)//2, 983, "Elapsed ROI time (ms)", anchor="middle")
    svg.append("</svg>")
    (folder / "predetermined_timeline.svg").write_text("\n".join(svg)+"\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    plot(parser.parse_args().batch)
