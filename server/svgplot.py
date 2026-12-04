"""측정 결과를 그림(SVG)으로 그린다. 새 라이브러리 없이 글자로 SVG를 만든다.

cache_bench.py와 plot_metrics.py가 쓴다. 그림은 흰 바탕이라 어디에 붙여도 같게 보인다.
"""
from html import escape

FONT = "'Malgun Gothic', 'Apple SD Gothic Neo', 'Noto Sans KR', sans-serif"
INK, MUTED, GRID = "#1f2933", "#616e7c", "#e4e7eb"
BLUE, ORANGE, GREY = "#2563eb", "#ea580c", "#9aa5b1"

W, H = 640, 360
LEFT, RIGHT, TOP, BOTTOM = 64, 24, 56, 64


def _nice_step(top: float) -> float:
    """눈금 간격: 1·2·5 × 10^k 가운데 눈금이 4~6개쯤 되는 것."""
    if top <= 0:
        return 1
    raw = top / 5
    mag = 10 ** len(str(int(raw))) / 10 if raw >= 1 else 0.1
    while mag > raw:
        mag /= 10
    for m in (1, 2, 5, 10):
        if m * mag >= raw:
            return m * mag
    return 10 * mag


def _fmt(v: float) -> str:
    return f"{v:,.0f}" if abs(v - round(v)) < 1e-9 else f"{v:,.1f}"


def _frame(title: str, subtitle: str, x_label: str, y_label: str, y_top: float) -> tuple[list[str], float]:
    """제목·축·가로 눈금선을 그리고, 위쪽 끝 값(y_max)을 돌려준다."""
    step = _nice_step(y_top)
    y_max = step * max(1, -(-y_top // step))
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
        f'font-family="{FONT}">',
        f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
        f'<text x="{LEFT}" y="24" font-size="16" font-weight="700" fill="{INK}">{escape(title)}</text>',
        f'<text x="{LEFT}" y="44" font-size="12" fill="{MUTED}">{escape(subtitle)}</text>',
    ]
    plot_h = H - TOP - BOTTOM
    v = 0.0
    while v <= y_max + 1e-9:
        y = TOP + plot_h * (1 - v / y_max)
        out.append(f'<line x1="{LEFT}" x2="{W - RIGHT}" y1="{y:.1f}" y2="{y:.1f}" stroke="{GRID}"/>')
        out.append(f'<text x="{LEFT - 8}" y="{y + 4:.1f}" font-size="11" fill="{MUTED}" '
                   f'text-anchor="end">{_fmt(v)}</text>')
        v += step
    out.append(f'<text x="{(LEFT + W - RIGHT) / 2}" y="{H - 14}" font-size="12" fill="{MUTED}" '
               f'text-anchor="middle">{escape(x_label)}</text>')
    out.append(f'<text x="16" y="{TOP + plot_h / 2}" font-size="12" fill="{MUTED}" text-anchor="middle" '
               f'transform="rotate(-90 16 {TOP + plot_h / 2})">{escape(y_label)}</text>')
    return out, y_max


def histogram(values: list[float], *, bin_width: float, x_max: float, title: str, subtitle: str,
              x_label: str, y_label: str = "건수", marker: float | None = None,
              marker_label: str = "") -> str:
    """막대그래프 하나짜리 분포. x_max를 넘는 값은 맨 오른쪽 칸("이상")에 모은다.

    marker를 주면 그 값(예: 중앙값)에 주황 세로선과 이름을 그린다.
    """
    n_bins = int(round(x_max / bin_width))
    counts = [0] * (n_bins + 1)                  # 마지막 칸 = x_max 이상
    for v in values:
        i = int(v // bin_width) if v >= 0 else 0
        counts[min(i, n_bins)] += 1
    if not counts[-1]:
        counts.pop()
    out, y_max = _frame(title, subtitle, x_label, y_label, max(counts) if counts else 1)
    plot_w, plot_h = W - LEFT - RIGHT, H - TOP - BOTTOM
    bw = plot_w / len(counts)
    for i, c in enumerate(counts):
        h = plot_h * c / y_max
        x = LEFT + i * bw
        color = GREY if i == n_bins else BLUE
        out.append(f'<rect x="{x + 1:.1f}" y="{TOP + plot_h - h:.1f}" width="{bw - 2:.1f}" height="{h:.1f}" '
                   f'fill="{color}"><title>{_fmt(i * bin_width)}~: {c:,}</title></rect>')
    # 가로축 눈금: 칸 경계에, 글자가 겹치지 않게 몇 칸마다 하나
    every = max(1, round(len(counts) / 8))
    for i in range(0, n_bins + 1, every):
        x = LEFT + i * bw
        out.append(f'<text x="{x:.1f}" y="{TOP + plot_h + 16}" font-size="11" fill="{MUTED}" '
                   f'text-anchor="middle">{_fmt(i * bin_width)}</text>')
    if len(counts) > n_bins:
        out.append(f'<text x="{LEFT + (n_bins + 0.5) * bw:.1f}" y="{TOP + plot_h + 30}" font-size="10" '
                   f'fill="{MUTED}" text-anchor="middle">이상</text>')
    if marker is not None:
        x = LEFT + bw * min(marker, x_max) / bin_width
        out.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{TOP}" y2="{TOP + plot_h}" stroke="{ORANGE}" '
                   f'stroke-width="2" stroke-dasharray="5 3"/>')
        anchor = "start" if x < LEFT + plot_w * 0.7 else "end"
        dx = 6 if anchor == "start" else -6
        out.append(f'<text x="{x + dx:.1f}" y="{TOP + 14}" font-size="12" font-weight="700" fill="{ORANGE}" '
                   f'text-anchor="{anchor}" stroke="#ffffff" stroke-width="4" paint-order="stroke">{escape(marker_label)}</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def bars(groups: list[str], series: list[tuple[str, str, list[float]]], *, title: str, subtitle: str,
         x_label: str, y_label: str, value_fmt=_fmt) -> str:
    """묶음 막대그래프. series = [(이름, 색, 묶음마다 값), ...]. 막대 위에 값을 쓴다."""
    top = max((v for _, _, vals in series for v in vals), default=1)
    out, y_max = _frame(title, subtitle, x_label, y_label, top * 1.12)
    plot_w, plot_h = W - LEFT - RIGHT, H - TOP - BOTTOM
    gw = plot_w / len(groups)
    bw = gw * 0.7 / len(series)
    for gi, g in enumerate(groups):
        gx = LEFT + gi * gw + gw * 0.15
        for si, (_, color, vals) in enumerate(series):
            v = vals[gi]
            h = plot_h * v / y_max
            x = gx + si * bw
            out.append(f'<rect x="{x + 1:.1f}" y="{TOP + plot_h - h:.1f}" width="{bw - 2:.1f}" height="{h:.1f}" '
                       f'fill="{color}"/>')
            out.append(f'<text x="{x + bw / 2:.1f}" y="{TOP + plot_h - h - 5:.1f}" font-size="12" '
                       f'font-weight="700" fill="{INK}" text-anchor="middle">{escape(value_fmt(v))}</text>')
        out.append(f'<text x="{LEFT + gi * gw + gw / 2:.1f}" y="{TOP + plot_h + 18}" font-size="12" '
                   f'fill="{INK}" text-anchor="middle">{escape(g)}</text>')
    # 범례: 제목 줄 오른쪽 위 (막대가 한 종류면 그리지 않는다)
    x = W - RIGHT
    for name, color, _ in (reversed(series) if len(series) > 1 else []):
        width = 14 + 12 * len(name) + 12
        x -= width
        out.append(f'<rect x="{x:.1f}" y="31" width="10" height="10" fill="{color}"/>')
        out.append(f'<text x="{x + 14:.1f}" y="40" font-size="12" fill="{INK}">{escape(name)}</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"
