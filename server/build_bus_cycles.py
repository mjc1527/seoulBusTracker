"""모은 버스 위치(collect_many.py --save-dir의 .jsonl)로, 곁에 C-ITS가 없는 신호등 횡단보도의 주기를 어림한다 (2026-12-04).

    .venv/Scripts/python server/build_bus_cycles.py ../bus-data/collect_*.jsonl [--out deploy-data/bus_cycles.json]

하는 일 (seoul-crosswalk-signal buses.py, Fable 검토 2번 반영):
    1. 차량마다 좌표(GPS 시각 dataTm, 원래 좌표, 정류장인가 stopFlag)를 시각순으로. 같은 시각의 겹친 좌표는 한 번만.
    2. 신호등 횡단보도(deploy-data/crosswalks.csv, 이름은 crosswalks.place_key) 가운데 150 m 안에 C-ITS 교차로가
       없는 곳마다, 버스가 그 자리를 빠르게(5 m/s 이상) 지나간 순간(초록 증거)과, 정류장이 아닌 곳에서 그 앞에 서 있다가
       지나간 때(빨강 증거, stops_before)를 찾는다.
    3. 평일·주말 × 시간대 칸(taps.BANDS, 걸으며 배우는 칸과 같다)마다, 날짜·방위 묶음별로 따로 접어 주기를 고른다.
       (날마다 따로: 86400이 주기로 나누어떨어지지 않으면 날이 바뀔 때 에포크 위상이 밀린다)
    4. 남기는 기준:
         - 150~600 m 안에 C-ITS가 있으면: 통과 MIN_PASSES개·확률 MIN_PROB 이상이고, 가장 가까운 그 C-ITS의 그 칸 주기와
           같을 때만 (검토: 간선은 연동이라 같다 — 정밀도 96% → 100%. "상류와 같으면 버림"은 맞은 것을 버려 쓰지 않는다)
         - 600 m 안에 C-ITS가 없으면: 통과 FAR_MIN_PASSES개·확률 FAR_MIN_PROB 이상
결과 {"built", "days", "windows", "cycles": {이름: {"weekday": {"칸": {"cycle", "prob", "passes", "stops",
      "greenCenter", "quietSec"}}}}}.
greenCenter는 그 주기로 접었을 때 버스가 한 번도 안 지나간 가장 긴 구간의 가운데(자정부터 센 초 mod 주기, 맨 처음 날 기준이
아니라 날마다 자정부터 센 초로 접는다) — 큰길 가운데의 단일로 횡단보도라면 보행 초록 가운데다(검토: 오차 중앙 15초).
crossing_log가 곁에 C-ITS가 없을 때만 걸으며 배울 때의 처음 짐작(prior_cycle)과 초록 위치 짐작(green_hint)으로 쓴다.
"""
import argparse
import csv
import json
import math
import os
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from seoul_crosswalk_signal.buses import MAX_GAP_SEC, MIN_SPEED_MPS, fold_cycle, passes_through, quiet_window, stops_before
from seoul_crosswalk_signal.history import day_type, kst_midnight
from seoul_crosswalk_signal.taps import band_of

from build_signal_taps import signal_crosswalks
from crosswalks import place_key

KST = timezone(timedelta(hours=9))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "deploy-data")
NEIGHBOR_M = 150.0      # 이 안에 C-ITS가 있으면 그 주기를 쓴다 (버스 안 씀)
RING_M = 600.0          # 이 안의 가장 가까운 C-ITS 주기와 같아야 남긴다
MIN_PASSES, MIN_PROB = 20, 0.9
FAR_MIN_PASSES, FAR_MIN_PROB = 30, 0.99
CELL = 0.002            # 격자 칸 (약 200 m)
TRACK_M = 300.0         # 서 있던 버스를 찾을 때 그 둘레만 본다


def load_tracks(paths: list[str]) -> dict[str, list[tuple[float, float, float, int]]]:
    tracks: dict[str, set] = defaultdict(set)
    for path in paths:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    buses = (json.loads(line).get("data") or {}).get("buses") or []
                except ValueError:
                    continue
                for b in buses:
                    tm, la, ln = b.get("dataTm"), b.get("rawLat"), b.get("rawLng")
                    if not tm or la is None or ln is None:
                        continue
                    t = datetime.strptime(tm, "%Y%m%d%H%M%S").replace(tzinfo=KST).timestamp()
                    tracks[b.get("vehId")].add((t, float(la), float(ln), 1 if b.get("stopFlag") == 1 else 0))
    return {v: sorted(p) for v, p in tracks.items()}


def far_m(a, b) -> float:
    return math.hypot((a[0] - b[0]) * 110_540, (a[1] - b[1]) * 111_320 * math.cos(math.radians(a[0])))


def cell(la, ln):
    return math.floor(la / CELL), math.floor(ln / CELL)


def vehicle_grid(tracks) -> dict:
    """빠르게 움직인 이어진 두 점이 지나는 격자 칸 → 그 차량 번호들."""
    grid: dict = defaultdict(set)
    for v, pts in tracks.items():
        for (ta, la, na, _), (tb, lb, nb, _) in zip(pts, pts[1:]):
            dt = tb - ta
            if not 0 < dt <= MAX_GAP_SEC or far_m((la, na), (lb, nb)) / dt < MIN_SPEED_MPS:
                continue
            for cy in range(math.floor(min(la, lb) / CELL) - 1, math.floor(max(la, lb) / CELL) + 2):
                for cx in range(math.floor(min(na, nb) / CELL) - 1, math.floor(max(na, nb) / CELL) + 2):
                    grid[(cy, cx)].add(v)
    return grid


def cycle_at(schedules: dict, itst: str, at: float) -> int | None:
    """지난 날 기록 시간표에서 그 교차로·그 시각의 주기."""
    midnight = kst_midnight(at)
    sec = at - midnight
    for key, segs in schedules.get(day_type(midnight), {}).items():
        if key.split("|")[0] == itst:
            seg = next((s for s in segs if s["begin"] <= sec < s["finish"]), None)
            if seg:
                return round(seg["cycle"])
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--out", default=os.path.join(DATA, "bus_cycles.json"))
    a = ap.parse_args()

    tracks = load_tracks(a.logs)
    grid = vehicle_grid(tracks)
    stamps = sorted(t for p in tracks.values() for t, *_ in p)
    days = sorted({datetime.fromtimestamp(t, KST).strftime("%Y-%m-%d") for t in stamps})
    minutes = sorted({datetime.fromtimestamp(t, KST).hour * 60 + datetime.fromtimestamp(t, KST).minute for t in stamps})
    windows, start = [], None   # 모은 시간대(분 단위로 이어진 구간) — 그 밖의 시각엔 주기가 바뀌었을 수 있다
    for i, m in enumerate(minutes):
        if start is None:
            start = m
        if i + 1 == len(minutes) or minutes[i + 1] > m + 5:
            windows.append(f"{start // 60:02d}:{start % 60:02d}-{m // 60:02d}:{m % 60:02d}")
            start = None
    cits = {}
    with open(os.path.join(DATA, "cits_intersections.csv"), encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            cits[r["itstId"]] = (float(r["lat"]), float(r["lon"]))
    cits_grid: dict = defaultdict(list)
    for i, q in cits.items():
        cits_grid[cell(*q)].append((i, q))
    with open(os.path.join(DATA, "signal_history.json"), encoding="utf-8") as f:
        schedules = json.load(f).get("schedules", {})

    def nearest_cits(p):
        cy, cx = cell(*p)
        r = int(RING_M / 200) + 1
        found = [(far_m(p, q), i) for dy in range(-r, r + 1) for dx in range(-r, r + 1)
                 for i, q in cits_grid.get((cy + dy, cx + dx), ())]
        return min(found, default=(1e9, None))

    out: dict = {}
    checked = 0
    for cid, la, ln, _ in signal_crosswalks(os.path.join(DATA, "crosswalks.csv")):
        vehicles = grid.get(cell(la, ln))
        if not vehicles:
            continue
        near_d, near_id = nearest_cits((la, ln))
        if near_d <= NEIGHBOR_M:
            continue
        checked += 1
        passes, stops = [], []
        for v in vehicles:
            pts = [p for p in tracks[v] if far_m((la, ln), (p[1], p[2])) <= TRACK_M]
            passes += passes_through([(t, x, y) for t, x, y, _ in pts], la, ln)
            stops += stops_before(pts, la, ln)
        slots: dict = defaultdict(lambda: ([], []))
        for kind_i, items in ((0, passes), (1, stops)):
            for t, h in sorted(set(items)):
                midnight = kst_midnight(t)
                slots[(day_type(midnight), band_of(t - midnight))][kind_i].append((t, h))
        ring = near_id if near_d <= RING_M else None
        need_n, need_p = (MIN_PASSES, MIN_PROB) if ring else (FAR_MIN_PASSES, FAR_MIN_PROB)
        for (kind, band), (sp, ss) in slots.items():
            if len(sp) < need_n:
                continue
            day = lambda t: datetime.fromtimestamp(t, KST).strftime("%Y%m%d")
            sec = lambda t: t - kst_midnight(t)   # 날마다 자정부터 센 초로 접는다
            got = fold_cycle([sec(t) for t, _ in sp], [h for _, h in sp], days=[day(t) for t, _ in sp],
                             stops=[sec(t) for t, _ in ss], stop_headings=[h for _, h in ss],
                             stop_days=[day(t) for t, _ in ss])
            if not got or got[1] < need_p:
                continue
            if ring is not None and cycle_at(schedules, ring, sp[len(sp) // 2][0]) != got[0]:
                continue   # 곁(150~600 m) C-ITS와 주기가 다르면 상류 신호를 집은 것일 수 있다
            entry = {"cycle": got[0], "prob": round(got[1], 4), "passes": len(sp), "stops": len(ss)}
            quiet = quiet_window([sec(t) for t, _ in sp], got[0])
            if quiet is not None:
                entry["greenCenter"], entry["quietSec"] = round(quiet[0], 1), round(quiet[1], 1)
            out.setdefault(place_key(cid, la, ln), {}).setdefault(kind, {})[str(band)] = entry
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump({"built": time.strftime("%Y-%m-%d %H:%M"), "days": days, "windows": windows, "cycles": out}, f,
                  ensure_ascii=False, separators=(",", ":"))
    slots_n = sum(len(b) for k in out.values() for b in k.values())
    print(f"버스 기록 {len(days)}일({', '.join(windows)}) · 차량 {len(tracks)}대 · 버스가 지나는 신호등 횡단보도"
          f"(곁 C-ITS 없음) {checked}곳 → 주기 확신 {len(out)}곳·{slots_n}칸 → {a.out}")


if __name__ == "__main__":
    main()
