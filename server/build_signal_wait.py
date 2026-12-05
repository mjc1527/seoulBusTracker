"""신호를 알 수 없는 횡단보도에서 기다릴 시간의 어림표(deploy-data/signal_wait.json)를 만든다 (2026-12-04).

    .venv/Scripts/python server/build_signal_wait.py <시간표 JSON> deploy-data/cits_intersections.csv deploy-data/crosswalks_national.csv deploy-data/signal_wait.json

두 방식을 같이 쓴다.
    계산   보행 신호가 한 바퀴(cycle)에 초록 g초 · 빨강 r초로 돌고 아무 때나 닿는다면 기다리는 시간의 평균은
               r / cycle (빨강에 닿을 확률)  ×  r / 2 (빨강의 가운데쯤에 닿는다)  =  r² / (2·cycle)
    학습   cycle과 g를 모르는 곳은 아는 곳에서 배운다.
               C-ITS 교차로        그 교차로의 그 시간(시)의 값. 없으면 가장 가까운 교차로 다섯 곳의 그 시간 값(가운데 값)
                                   (seoul-crosswalk-signal의 history로 T Data 신호 이력에서 뽑은 시간표)
               그 밖의 횡단보도   전국횡단보도표준데이터의 서울 줄(신호 시간·길이가 있다)로 길이 구간마다 평균 기다림
                                   (큰 교차로가 아닌 곳은 빨강이 짧다: 서울 줄 가운데 값 빨강 79초 vs C-ITS 곁 114초)

검증 (2026-12-04, 12-01 시간표, 교차로를 다섯 묶음으로 나눠 한 묶음을 빼고 배워 맞혀 보기):
    C-ITS 교차로의 평균 기다림   가운데 값 48초. 30초로 두면 평균 19초 틀리고, 가까운 다섯 곳으로 어림하면 7.6초
"""
import csv
import json
import math
import statistics
import sys

HOURS = 24
NEIGHBORS = 5
MIN_HOUR_SEC = 900       # 시간표 구간이 그 시간(시) 안에 이만큼은 걸쳐야 그 시간의 값으로 쓴다
LENGTH_EDGES = (10.0, 20.0, 30.0)   # 길이 구간 (m): ~10, 10~20, 20~30, 30~
RUN_MPS = 2.2                       # 건너는 속도 = runornot.SPEEDS_MPS["run"] (이 스크립트는 서버 모듈을 불러오지 않는다)


def expected_wait(cycle: float, green: float) -> float:
    red = max(cycle - green, 0.0)
    return red * red / (2 * cycle) if cycle > 0 else 0.0


def hour_values(schedule: dict) -> dict[str, list[tuple[float, float] | None]]:
    """시간표 {"교차로|신호": [구간...]} → {교차로: 시간(시)마다 (cycle, green) 또는 None}.
    한 교차로의 여러 보행 신호는 기다림이 가운데인 것을 쓴다 (어느 방향을 건널지 모르므로)."""
    seen: dict[str, list[list]] = {}
    for key, segments in schedule.items():
        itst = key.split("|")[0]
        hours = seen.setdefault(itst, [[] for _ in range(HOURS)])
        for h in range(HOURS):
            a, b = h * 3600, (h + 1) * 3600
            best = max(segments, key=lambda s: min(b, s["finish"]) - max(a, s["begin"]))
            if min(b, best["finish"]) - max(a, best["begin"]) < MIN_HOUR_SEC:
                continue
            cg = (best["cycle"], best["green"])
            if not 0 < cg[1] < cg[0]:
                continue
            hours[h].append(cg)
    out = {}
    for itst, hours in seen.items():
        out[itst] = [sorted(v, key=lambda cg: expected_wait(*cg))[(len(v) - 1) // 2] if v else None for v in hours]
    return out


def fill_by_neighbors(own: dict[str, list], positions: dict[str, tuple[float, float]]) -> dict[str, list]:
    """빈 시간을 가까운 교차로 NEIGHBORS곳의 그 시간 값(cycle·green 각각 가운데 값)으로 채운다."""
    def far(a, b):
        (la, lo), (lb, mb) = positions[a], positions[b]
        return math.hypot((la - lb) * 111_000, (lo - mb) * 88_000)

    known_at = [[i for i, hours in own.items() if hours[h] is not None and i in positions] for h in range(HOURS)]
    filled = {}
    for itst in positions:
        hours = list(own.get(itst, [None] * HOURS))
        for h in range(HOURS):
            if hours[h] is not None or not known_at[h]:
                continue
            near = sorted((i for i in known_at[h] if i != itst), key=lambda i: far(i, itst))[:NEIGHBORS]
            if near:
                hours[h] = (statistics.median(own[i][h][0] for i in near), statistics.median(own[i][h][1] for i in near))
        filled[itst] = hours
    return filled


def length_waits(national_csv: str) -> list[float]:
    """전국 자료의 서울 줄로 길이 구간마다 평균 기다림의 가운데 값."""
    bins: list[list[float]] = [[] for _ in range(len(LENGTH_EDGES) + 1)]
    with open(national_csv, encoding="cp949", newline="") as f:
        for r in csv.DictReader(f):
            if not r["소재지도로명주소"].startswith("서울") or r["보행자신호등유무"] != "Y":
                continue
            try:
                g, red, length = float(r["녹색신호시간"]), float(r["적색신호시간"]), float(r["횡단보도연장"])
            except ValueError:
                continue
            if g <= 0 or red <= 0 or length <= 0:
                continue
            # 건너기에 모자란 끝 초록은 빼고 센다 (signal_wait.usable_green, 2026-12-04)
            bins[sum(length >= e for e in LENGTH_EDGES)].append(expected_wait(g + red, max(0.0, g - length / RUN_MPS)))
    return [round(statistics.median(b), 1) for b in bins]


def main(schedule_json: str, intersections_csv: str, national_csv: str, out_json: str) -> None:
    with open(schedule_json, encoding="utf-8") as f:
        schedule = json.load(f)
    with open(intersections_csv, encoding="utf-8-sig", newline="") as f:
        positions = {r["itstId"]: (float(r["lat"]), float(r["lon"])) for r in csv.DictReader(f)}
    own = hour_values(schedule)
    filled = fill_by_neighbors(own, positions)
    model = {
        "built": schedule_json.replace("\\", "/").rsplit("/", 1)[-1],
        "lengthEdges": list(LENGTH_EDGES),
        "lengthWaits": length_waits(national_csv),
        # 교차로마다 0~23시의 [cycle, green] (모르면 null)
        "cits": {i: [None if v is None else [round(v[0], 1), round(v[1], 1)] for v in hours] for i, hours in filled.items()},
    }
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(model, f, ensure_ascii=False, separators=(",", ":"))
    mine = sum(1 for hours in own.values() if any(hours))
    print(f"교차로 {len(filled)}곳 (자기 값이 있는 곳 {mine}) · 길이 구간 기다림 {model['lengthWaits']} → {out_json}")


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    main(*sys.argv[1:])
