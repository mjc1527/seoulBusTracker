"""직접 잰 신호(client/public/tap.html에서 "복사"한 JSON)로 실시간 신호가 없는 신호등의 시간표를 만든다 (2026-12-04).

    .venv/Scripts/python server/build_signal_taps.py 잰기록1.json [잰기록2.json ...] [--out deploy-data/signal_taps.json]

하는 일
    1. 기록마다(한 곳에서 잰 것) 재기 시작할 때의 위치에서 가장 가까운 신호등 횡단보도(deploy-data/crosswalks.csv,
       보행자신호등유무 Y, 40 m 안)를 고른다. 횡단보도관리번호가 그 신호등의 이름이 된다.
    2. 곁(150 m 안)에 지난 날 기록이 있는 C-ITS 교차로가 있으면 그 시각의 주기를 처음 짐작으로 쓴다
       (교차로끼리 150 m 안이면 같은 주기일 확률 90%, 2026-12-04 검증).
    3. seoul-crosswalk-signal의 TapLearner로 요일 종류·시간대 칸마다 주기·위상·초록 길이를 맞춘다.
       사람이 그 자리에서 몇 주기를 지켜본 기록이라 같은 날 기록만으로도 쓴다(min_days=1). 켜짐이 3번 이상 맞아야 한다.
    4. 이미 있는 결과 파일의 기록("raw")에 새 기록을 더해 다시 맞춘다. 같은 순간(0.5초 안)은 한 번만 센다.

결과 {"built": ..., "raw": {번호: {"starts": [...], "ends": [...]}}, "where": {번호: [위도, 경도, 길이 m]},
      "fits": TapLearner.fit() 결과}. 서버가 읽어 실시간 신호가 없는 신호등을 계산한다.
"""
import argparse
import csv
import json
import math
import os
import time

from seoul_crosswalk_signal.history import day_type, kst_midnight
from seoul_crosswalk_signal.taps import TapLearner

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "deploy-data")
MATCH_M = 40.0
NEIGHBOR_M = 150.0


def far_m(a, b) -> float:
    return math.hypot((a[0] - b[0]) * 111_000, (a[1] - b[1]) * 111_000 * math.cos(math.radians(a[0])))


def signal_crosswalks(path: str) -> list[tuple[str, float, float, float]]:
    out = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r.get("보행자신호등유무") != "Y":
                continue
            try:
                out.append((r["횡단보도관리번호"], float(r["위도"]), float(r["경도"]), float(r.get("횡단보도연장") or 0)))
            except ValueError:
                continue
    return out


def neighbor_cycle(where, at: float, intersections, schedules, max_m: float = NEIGHBOR_M) -> float | None:
    """150 m 안 C-ITS 교차로 가운데 가까운 순으로, 그 시각에 지난 날 기록 시간표가 있는 곳의 주기."""
    midnight = kst_midnight(at)
    schedule = schedules.get(day_type(midnight), {})
    second = at - midnight
    for _, itst in sorted((far_m(where, pos), itst) for itst, pos in intersections.items()
                          if far_m(where, pos) <= max_m):
        for key, segs in schedule.items():
            if key.split("|")[0] == itst:
                seg = next((s for s in segs if s["begin"] <= second < s["finish"]), None)
                if seg is not None:
                    return float(seg["cycle"])
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("recordings", nargs="+")
    ap.add_argument("--out", default=os.path.join(DATA, "signal_taps.json"))
    a = ap.parse_args()

    old = {}
    if os.path.exists(a.out):
        with open(a.out, encoding="utf-8") as f:
            old = json.load(f)
    raw = {k: {"starts": list(v["starts"]), "ends": list(v["ends"])} for k, v in old.get("raw", {}).items()}
    where = dict(old.get("where", {}))

    crosswalks = signal_crosswalks(os.path.join(DATA, "crosswalks.csv"))
    for path in a.recordings:
        with open(path, encoding="utf-8") as f:
            sessions = json.load(f).get("sessions", [])
        for s in sessions:
            if not s.get("starts") or s.get("lat") is None:
                print(f"  건너뜀: 켜짐 기록이나 위치가 없다 ({len(s.get('starts', []))}번)")
                continue
            here = (s["lat"], s["lng"])
            dist, cw = min(((far_m(here, (c[1], c[2])), c) for c in crosswalks), key=lambda x: x[0])
            if dist > MATCH_M:
                print(f"  건너뜀: {MATCH_M:.0f} m 안에 신호등 횡단보도가 없다 (가장 가까운 곳 {dist:.0f} m, 위치 오차 ±{s.get('acc')} m)")
                continue
            key = cw[0]
            where[key] = [cw[1], cw[2], cw[3]]
            got = raw.setdefault(key, {"starts": [], "ends": []})
            for kind in ("starts", "ends"):
                for t in s.get(kind, []):
                    if all(abs(t - u) > 0.5 for u in got[kind]):
                        got[kind].append(t)
            print(f"  {key} ({dist:.0f} m): 켜짐 {len(s['starts'])}번, 꺼짐 {len(s.get('ends', []))}번")

    intersections = {}
    with open(os.path.join(DATA, "cits_intersections.csv"), encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            intersections[r["itstId"]] = (float(r["lat"]), float(r["lon"]))
    with open(os.path.join(DATA, "signal_history.json"), encoding="utf-8") as f:
        schedules = json.load(f).get("schedules", {})

    learner = TapLearner(sigma=1.0, min_days=1)
    priors, lengths = {}, {}
    for key, v in raw.items():
        for t in v["starts"]:
            learner.add(key, t)
        for t in v["ends"]:
            learner.add(key, t, kind="end")
        lat, lng, length = where[key]
        lengths[key] = length or None
        if v["starts"]:
            c = neighbor_cycle((lat, lng), sorted(v["starts"])[len(v["starts"]) // 2], intersections, schedules)
            if c is not None:
                priors[key] = c
    fits = learner.fit(priors, lengths)
    for key, kinds in sorted(fits.items()):
        for kind, bands in kinds.items():
            for band, f in sorted(bands.items()):
                mark = "✅" if f["usable"] else "❌"
                print(f"{mark} {key} {kind} 칸{band}: 주기 {f['cycle']:g}초 (확률 {f['prob']:.2f}) 초록 {f['green']:g}초 · "
                      f"켜짐 {f['inliers']}/{f['taps']} 맞음" + (f" · 곁 교차로 주기 {priors[key]:g}초" if key in priors else ""))
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump({"built": time.strftime("%Y-%m-%d %H:%M"), "raw": raw, "where": where, "fits": fits}, f,
                  ensure_ascii=False, separators=(",", ":"))
    print(f"→ {a.out}")


if __name__ == "__main__":
    main()
