"""bus_log.db의 측정 지표를 그림(SVG)으로 그린다. 표는 metrics.py, 그림은 이 파일.

사용법 (server 폴더에서):

    python plot_metrics.py bus_log.db --route 100100118 \\
        --since "2026-11-28 19:50" --until "2026-11-28 20:30" \\
        --out-dir ../results --prefix 2026-11-28_100100118

그림 네 장을 만든다: 갱신 간격, 지연, 노선 이탈 거리, 위치가 바뀌는 데 걸린 호출 수.
기록 파일에는 여러 날·여러 노선이 섞여 있으니 --route·--since·--until로 잘라서 그린다.
읽기 전용으로 열고, 새 라이브러리는 쓰지 않는다 (metrics.py와 svgplot.py).
"""
import argparse
import os
import statistics
from collections import Counter
from datetime import datetime, timedelta, timezone

import metrics
import svgplot

KST = timezone(timedelta(hours=9))


def parse_kst(text: str | None) -> float | None:
    return None if not text else datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=KST).timestamp()


def select(fetches, observations, route: str | None, since: float | None, until: float | None):
    """노선·시간으로 자른다. 시간은 서버가 받은 시각(ts) 기준."""
    def keep(row) -> bool:
        return ((route is None or row.route_id == route)
                and (since is None or row.ts >= since) and (until is None or row.ts <= until))
    return [f for f in fetches if keep(f)], [o for o in observations if keep(o)]


def charts(fetches, observations, label: str) -> dict[str, str]:
    """그림 이름 → SVG 글. 자료가 없는 그림은 빠진다."""
    pairs = metrics.pairs_by_vehicle(observations)
    pos = [f for f in fetches if f.kind == "pos"]
    gaps = [b.data_ts - a.data_ts for a, b in pairs if a.data_ts is not None and b.data_ts is not None]
    delays = [o.ts - o.data_ts for o in observations if o.data_ts is not None]
    off = [o.off_line_m for o in observations if o.off_line_m is not None]
    out = {}
    if gaps:
        med = statistics.median(gaps)
        out["update_interval"] = svgplot.histogram(
            gaps, bin_width=3, x_max=60, marker=med, marker_label=f"중앙값 {med:.0f}초",
            title="갱신 간격 — 같은 차량의 좌표 시각 차이",
            subtitle=f"{label} · {len(gaps):,}쌍 · 평균 {statistics.mean(gaps):.1f}초 (제안서 가정 15초)",
            x_label="초 (3초 칸)")
    if delays:
        med = statistics.median(delays)
        out["delay"] = svgplot.histogram(
            delays, bin_width=2, x_max=50, marker=med, marker_label=f"중앙값 {med:.1f}초",
            title="지연 — 좌표 시각에서 서버가 받을 때까지",
            subtitle=f"{label} · {len(delays):,}건 · 평균 {statistics.mean(delays):.1f}초",
            x_label="초 (2초 칸)")
    if off:
        med = statistics.median(off)
        out["off_line"] = svgplot.histogram(
            off, bin_width=1, x_max=20, marker=med, marker_label=f"중앙값 {med:.1f} m",
            title="노선 이탈 거리 — 받은 좌표와 노선 선 사이",
            subtitle=f"{label} · {len(off):,}건 · 95% {metrics.percentile(off, 95):.1f} m 이내",
            x_label="m (1 m 칸)")
    poll_gaps = [b.ts - a.ts for a, b in zip(pos, pos[1:])]
    if pairs and poll_gaps:
        typical = statistics.median(poll_gaps)
        every = Counter(round((b.ts - a.ts) / typical) for a, b in pairs)
        total = sum(every.values())
        keys = [k for k in sorted(every) if k <= 6]
        out["update_every"] = svgplot.bars(
            [f"{k}번 (≈{k * typical:.0f}초)" for k in keys],
            [("비율", svgplot.BLUE, [100 * every[k] / total for k in keys])],
            title="한 차량의 위치가 바뀌는 데 걸린 호출 수",
            subtitle=f"{label} · 서버를 {typical:.0f}초마다 부름 · {total:,}쌍",
            x_label="새 좌표가 오기까지 호출 수", y_label="% (쌍)",
            value_fmt=lambda v: f"{v:.1f}%")
    return out


def main() -> None:
    p = argparse.ArgumentParser(description="bus_log.db의 측정 지표를 SVG 그림으로 그린다.")
    p.add_argument("db", nargs="?", default="bus_log.db")
    p.add_argument("--route", help="노선 ID (없으면 모든 노선)")
    p.add_argument("--since", help='시작 "YYYY-MM-DD HH:MM" (한국 시각)')
    p.add_argument("--until", help='끝 "YYYY-MM-DD HH:MM" (한국 시각)')
    p.add_argument("--out-dir", default=".", help="그림을 저장할 폴더")
    p.add_argument("--prefix", default="metrics", help="파일 이름 앞부분 (예: 2026-11-28_100100118)")
    args = p.parse_args()

    fetches, observations = select(*metrics.load(args.db), args.route,
                                   parse_kst(args.since), parse_kst(args.until))
    if not observations:
        raise SystemExit("고른 범위에 관측이 없다. --route·--since·--until을 확인한다.")
    start = datetime.fromtimestamp(min(o.ts for o in observations), KST)
    label = f"노선 {args.route or '전체'} · {start:%Y-%m-%d %H:%M}부터"
    os.makedirs(args.out_dir, exist_ok=True)
    for name, svg in charts(fetches, observations, label).items():
        path = os.path.join(args.out_dir, f"{args.prefix}_{name}.svg")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(svg)
        print(f"저장함: {path}")


if __name__ == "__main__":
    main()
