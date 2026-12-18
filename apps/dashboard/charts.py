import math

PALETTE = ["#2563eb", "#10b981", "#f59e0b", "#ef4444", "#8b5cf6", "#06b6d4", "#ec4899", "#84cc16"]


def _fmt(value):
    value = float(value)
    return str(int(value)) if value.is_integer() else f"{value:.2f}"


def bar_chart(items, *, width=520, height=240, color=None):
    """items: [(label, value)]. Returns a dict the _bar.html template draws."""
    data = [(str(label), max(float(value), 0.0)) for label, value in items]
    top = max((v for _l, v in data), default=0.0)
    if not data or top <= 0:
        return {"empty": True}
    left, bottom, head = 30, 40, 20
    plot_h = height - bottom - head
    slot = (width - left - 10) / len(data)
    bar_w = max(4.0, slot * 0.6)
    bars = []
    for i, (label, value) in enumerate(data):
        h = value / top * plot_h
        x = left + i * slot + (slot - bar_w) / 2
        y = height - bottom - h
        bars.append({
            "label": label, "short": label if len(label) <= 9 else label[:8] + "...",
            "display": _fmt(value),
            "x": f"{x:.1f}", "y": f"{y:.1f}", "w": f"{bar_w:.1f}", "h": f"{h:.1f}",
            "cx": f"{x + bar_w / 2:.1f}", "ty": f"{max(y - 3, 10):.1f}",
            "color": color or PALETTE[0],
        })
    return {"empty": False, "width": width, "height": height, "baseline": height - bottom,
            "label_y": height - bottom + 14, "bars": bars}


def pie_chart(items):
    """items: [(label, value)] or [(label, value, color)]. Zero values are dropped."""
    data = []
    for item in items:
        value = float(item[1])
        if value > 0:
            data.append((str(item[0]), value, item[2] if len(item) > 2 else None))
    total = sum(v for _l, v, _c in data)
    if not data or total <= 0:
        return {"empty": True}
    cx = cy = 100
    r = 90
    angle = -math.pi / 2
    slices = []
    for i, (label, value, color) in enumerate(data):
        fraction = value / total
        piece = {"label": label, "display": _fmt(value), "pct": f"{fraction * 100:.1f}",
                 "color": color or PALETTE[i % len(PALETTE)], "path": ""}
        if len(data) > 1:
            end = angle + fraction * 2 * math.pi
            x1, y1 = cx + r * math.cos(angle), cy + r * math.sin(angle)
            x2, y2 = cx + r * math.cos(end), cy + r * math.sin(end)
            large = 1 if fraction > 0.5 else 0
            piece["path"] = f"M {cx} {cy} L {x1:.2f} {y1:.2f} A {r} {r} 0 {large} 1 {x2:.2f} {y2:.2f} Z"
            angle = end
        slices.append(piece)
    return {"empty": False, "full": len(data) == 1, "full_color": slices[0]["color"],
            "slices": slices}