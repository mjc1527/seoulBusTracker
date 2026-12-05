"""걷는 길(TMAP 보행자 경로 안내의 응답)을 읽어서, 걷는 거리와 가는 길에 건너는 횡단보도를 뽑는다.

TMAP의 응답은 점(Point)과 선(LineString)이 번갈아 나오는 목록이다. 선마다 그 구간의 거리와
종류(일반 보도, 지하보도, 횡단보도 등)가 붙어 있다. 종류가 횡단보도인 선이 "여기서 건넌다"는 뜻이다.
(2026-11-29에 숭실대 일대의 실제 응답 세 개로 확인했다)

    parse_tmap_route()       응답 → 걷는 거리, 평지로 친 거리, 횡단보도 목록
    match_crossing()         횡단보도 하나를 횡단보도 자료의 어느 줄인지 잇는다
    crosswalks_on_route()    runornot.time_to_stop()에 넣을 횡단보도 목록을 만든다
    intersections_on_route() 걷는 길 위의 횡단보도가 딸린 신호 교차로를 찾는다 (실시간 신호를 받을 곳)
    crosswalks_with_signals() 받아 온 실시간 신호와 재 둔 모양으로 횡단보도 목록을 만든다

이 파일은 계산만 한다. TMAP을 부르는 코드는 여기에 없다.
TMAP에서 받은 자료는 약관에 따라 24시간 넘게 저장해 두고 쓰지 않는다.
"""
import logging
import math
from typing import NamedTuple

import runornot
from crosswalks import CrosswalkInfo, crosses_along, place_key, to_crosswalk
from geometry import distance_m
from runornot import Crosswalk, Signal
import signal_taps
from signal_wait import guess_wait
from signals import Intersection, names_for_crossing, nearest_intersection, pick_for_crossing, relative_to
from signalstore import _read_entry as read_entry, contradicts, get_pattern, patterns_at

log = logging.getLogger("run-or-not")

FACILITY_CROSSWALK = "15"  # TMAP의 시설물 유형: 15 = 횡단보도 (11 일반 보도, 12 육교, 14 지하보도, 17 계단)

# ---------------------------------------------------------------- 설정값
# 구간의 종류마다 평지보다 얼마나 느린가. 0.80은 "평지 속도의 0.80배로 간다"는 뜻이다.
# 모두 TMAP이 구간마다 준 거리와 시간에서 얻었다. (2026-11-29, 숭실대 일대의 실제 응답 8개)
#     차도와 나뉜 일반 보도   219 m에 157초, 33 m에 24초      → 약 1.39 m/s (기준)
#     지하보도 (14)           85 m에 85초, 54 m에 54초         → 약 1.00 m/s → 0.72배
#     계단 (17)               72 m에 65초                      → 약 1.11 m/s → 0.80배
#     육교 (12)               39 m에 35초                      → 약 1.11 m/s → 0.80배
# 계단과 육교는 응답 하나씩에서 얻은 값이다. TMAP이 그 종류에 정해 둔 속도로 보이고, 그 장소를 잰 값은 아니다.
# 장소마다 실제로 다른 부분(계단 수, 오르막인지 내리막인지, 에스컬레이터)은 이 값으로 맞출 수 없다.
SLOW_FACTOR = {"12": 0.80, "14": 0.72, "17": 0.80}

# 길 안내(TMAP·OSM)는 횡단보도라고 하지만 실제로는 횡단보도가 없는 곳 (위도, 경도, 까닭). 이 둘레 NOT_CROSSWALK_M 안에
# 가운데가 있는 건넘은 보통 길로 본다 — 지도에 표시하지 않고, 신호를 기다리지 않는다.
# 자료만으로는 가를 수 없어(TMAP·전국 자료가 모두 횡단보도라고 한다) 사용자가 본 것을 하나씩 적는다.
NOT_CROSSWALKS = (
    (37.495226, 126.956625, "2026-12-05 사당로 숭실대정문(2589) 동쪽 골목 어귀 8 m. 사용자: 여기 횡단보도 없다. "
                            "TMAP은 횡단보도, 전국 자료 06-0000006275(사당로 18-1, 7.7 m, 보행등)가 13 m 옆"),
)
NOT_CROSSWALK_M = 10.0


def not_crosswalk(path) -> bool:
    """건너는 길(path)의 가운데가 NOT_CROSSWALKS 둘레에 있나."""
    if not path:
        return False
    first, last = path[0], path[-1]
    mid = ((first[0] + last[0]) / 2, (first[1] + last[1]) / 2)
    return any(distance_m(mid[0], mid[1], lat, lng) <= NOT_CROSSWALK_M for lat, lng, _ in NOT_CROSSWALKS)


class Crossing(NamedTuple):
    at_m: float      # 출발한 곳에서 이 횡단보도의 시작까지, 평지로 친 거리(m)
    length_m: float  # 횡단보도를 건너는 거리(m)
    path: tuple[tuple[float, float], ...]  # 건너는 길의 (위도, 경도)들. 시작부터 끝까지


class WalkRoute(NamedTuple):
    total_m: float                    # 출발한 곳에서 도착한 곳까지 실제로 걷는 거리(m)
    flat_m: float                     # 평지로 친 거리(m). 걸리는 시간을 구할 때는 이 값을 속도로 나눈다
    crossings: tuple[Crossing, ...]   # 가는 순서대로


def _num(value) -> float | None:
    """셈에 쓸 수 있는 0 이상의 수이면 그 값을, 아니면 None을 돌려준다."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return None
    return float(value)


def parse_tmap_route(data: dict, slow_factor: dict[str, float] | None = None) -> WalkRoute | None:
    """TMAP 보행자 경로 안내의 응답(GeoJSON)에서 걷는 거리와 횡단보도를 뽑는다.

        걷는 거리             선마다 붙은 거리(distance)를 모두 더한 값
        평지로 친 거리        선마다 거리 ÷ 그 종류의 비율을 더한 값
                              (지하보도 85 m, 비율 0.72 → 평지 약 118 m를 걷는 것과 같은 시간이 걸린다)
        횡단보도까지의 거리   그 횡단보도보다 앞에 있는 선들을 평지로 친 거리
        횡단보도의 길이       종류가 횡단보도인 선의 거리

    slow_factor를 주지 않으면 설정값 SLOW_FACTOR를 쓴다. 거기에 없는 종류는 평지(비율 1)로 본다.
    TMAP이 준 시간(time)은 쓰지 않는다. 신호를 기다리는 시간이 섞여 있고, 우리는 그것을 따로 계산한다.

    선이 하나도 없거나 응답의 모양이 다르면 None을 돌려준다.
    거리가 수가 아닌 선은 0 m로 본다. 좌표가 이상한 점은 빼고 읽는다. 모양이 다른 항목은 건너뛴다.
    응답이 어떤 모양으로 와도 오류를 내지 않는다. (slow_factor의 값이 틀렸을 때만 ValueError를 낸다)
    """
    if slow_factor is None:
        slow_factor = SLOW_FACTOR
    features = data.get("features") if isinstance(data, dict) else None
    if not isinstance(features, list):
        return None

    lines = []
    for feature in features:
        if not isinstance(feature, dict):
            continue
        geometry, props = feature.get("geometry"), feature.get("properties")
        if not isinstance(geometry, dict) or not isinstance(props, dict):
            continue
        if geometry.get("type") == "LineString":
            lines.append((_num(props.get("index")) or 0.0, geometry, props))
    if not lines:
        return None
    lines.sort(key=lambda item: item[0])  # 가는 순서대로

    walked = 0.0  # 실제로 걸은 거리
    flat = 0.0    # 평지로 친 거리
    crossings = []
    for _, geometry, props in lines:
        distance = _num(props.get("distance")) or 0.0
        kind = str(props.get("facilityType"))
        factor = slow_factor.get(kind, 1.0)
        if not 0 < factor <= 1:
            raise ValueError(f"구간의 비율은 0보다 크고 1 이하여야 한다: {kind} = {factor}")
        if kind == FACILITY_CROSSWALK:
            path = []
            coordinates = geometry.get("coordinates")
            for point in coordinates if isinstance(coordinates, list) else []:
                try:
                    lng, lat = float(point[0]), float(point[1])
                except (TypeError, ValueError, IndexError, KeyError):
                    continue
                if math.isfinite(lat) and math.isfinite(lng):
                    path.append((lat, lng))
            if not not_crosswalk(path):   # 실제로는 횡단보도가 없는 곳이면 보통 길로 (NOT_CROSSWALKS)
                crossings.append(Crossing(at_m=flat, length_m=distance, path=tuple(path)))
        walked += distance
        flat += distance / factor
    return WalkRoute(total_m=walked, flat_m=flat, crossings=tuple(crossings))


def road_crossing_marks(data: dict | None) -> list[dict]:
    """걷는 길에서 횡단보도 없이 차도(골목)를 건너는 곳의 지도 표시들 (osmwalk가 "plain"을 단 조각, 2026-12-05).
    시간 계산에는 넣지 않는다(기다리지 않는다). 지도가 횡단보도와 다르게 그리게 kind는 "road"다.
    {"lat", "lng"(가운데), "kind": "road", "lengthM", "ends": [[위도, 경도], [위도, 경도]]}"""
    out = []
    for feature in (data.get("features") if isinstance(data, dict) else None) or []:
        props = feature.get("properties") if isinstance(feature, dict) else None
        geometry = feature.get("geometry") if isinstance(feature, dict) else None
        if not (isinstance(props, dict) and props.get("plain") and isinstance(geometry, dict)):
            continue
        coords = geometry.get("coordinates") or []
        try:
            pts = [[round(float(c[1]), 6), round(float(c[0]), 6)] for c in coords]
        except (TypeError, ValueError, IndexError):
            continue
        if len(pts) < 2:
            continue
        a, b = pts[0], pts[-1]
        out.append({"lat": round((a[0] + b[0]) / 2, 6), "lng": round((a[1] + b[1]) / 2, 6), "kind": "road",
                    "source": None, "lengthM": round(_num(props.get("distance")) or 0.0), "ends": [a, b]})
    return out


def walk_line(data: dict | None) -> list[list[float]]:
    """TMAP 보행자 경로 안내의 응답에서 걷는 길 전체를 [[위도, 경도], ...]로 (가는 순서). 지도에 회색 선으로 그린다.
    모양이 다르거나 선이 없으면 빈 목록. 이어지는 같은 점은 한 번만 넣는다."""
    features = data.get("features") if isinstance(data, dict) else None
    lines = []
    for feature in features if isinstance(features, list) else []:
        geometry = feature.get("geometry") if isinstance(feature, dict) else None
        props = feature.get("properties") if isinstance(feature, dict) else None
        if isinstance(geometry, dict) and geometry.get("type") == "LineString":
            lines.append((_num((props or {}).get("index")) or 0.0, geometry.get("coordinates")))
    out: list[list[float]] = []
    for _, coordinates in sorted(lines, key=lambda item: item[0]):
        for point in coordinates if isinstance(coordinates, list) else []:
            try:
                lat, lng = round(float(point[1]), 6), round(float(point[0]), 6)
            except (TypeError, ValueError, IndexError, KeyError):
                continue
            if math.isfinite(lat) and math.isfinite(lng) and (not out or out[-1] != [lat, lng]):
                out.append([lat, lng])
    return out


EXIT_TOUCH_M = 25.0   # 걷는 길이 지하철 출구에서 이 거리 안을 지나면 그 출구로 들어간다(나온다)고 본다


def _ordered_lines(data) -> list[dict]:
    features = data.get("features") if isinstance(data, dict) else None
    lines = [f for f in (features if isinstance(features, list) else [])
             if isinstance(f, dict) and isinstance(f.get("geometry"), dict) and f["geometry"].get("type") == "LineString"
             and isinstance(f["geometry"].get("coordinates"), list)]
    return sorted(lines, key=lambda f: _num((f.get("properties") or {}).get("index")) or 0.0)


def _line_m(coords) -> float:
    total = 0.0
    for p, q in zip(coords, coords[1:]):
        total += distance_m(p[1], p[0], q[1], q[0])
    return total


def _part(feature: dict, coords: list) -> dict:
    """선 하나의 일부(coords)만 남긴 새 선. 거리(distance)는 남긴 길이의 비율만큼 줄인다."""
    full = _line_m(feature["geometry"]["coordinates"])
    props = dict(feature.get("properties") or {})
    dist = _num(props.get("distance")) or 0.0
    props["distance"] = dist * (_line_m(coords) / full) if full > 0 else 0.0
    return {**feature, "geometry": {**feature["geometry"], "coordinates": coords}, "properties": props}


def cut_at_exit(data, exits, at_end: bool = True, radius_m: float = EXIT_TOUCH_M):
    """걷는 길(TMAP 응답)을 지하철 출구에서 끊는다. (끊은 응답, 닿은 출구 또는 None)

    역 가운데 한 점까지 받은 길은 출구를 지나쳐 길을 건너기도 한다 (2026-12-03 숭실대입구: 4번 출구 곁을 지나
    상도로 횡단보도를 건너 역 가운데로 갔다). TMAP을 출구마다 부르지 않고, 받은 길에서 출구에 닿는 곳을 찾는다.
        at_end=True   역으로 들어갈 때: 처음으로 출구에 닿는 곳까지만 남긴다
        at_end=False  역에서 나올 때: 마지막으로 출구에 닿는 곳부터 남긴다
    exits는 subway_data.Exit들 (lat, lng 속성). 닿는 출구가 없으면 응답을 그대로 돌려준다.
    """
    lines = _ordered_lines(data)
    if not lines or not exits:
        return data, None
    points = [(i, k, c) for i, f in enumerate(lines) for k, c in enumerate(f["geometry"]["coordinates"])
              if isinstance(c, (list, tuple)) and len(c) >= 2]
    order = points if at_end else list(reversed(points))
    for i, k, c in order:
        try:
            lat, lng = float(c[1]), float(c[0])
        except (TypeError, ValueError):
            continue
        hit = next((e for e in exits if distance_m(lat, lng, e.lat, e.lng) <= radius_m), None)
        if hit is None:
            continue
        coords = lines[i]["geometry"]["coordinates"]
        if at_end:
            kept = lines[:i] + ([_part(lines[i], coords[:k + 1])] if k > 0 else [])
        else:
            kept = ([_part(lines[i], coords[k:])] if k < len(coords) - 1 else []) + lines[i + 1:]
        if not kept:
            return data, None
        return {**data, "features": kept}, hit
    return data, None


# 받아 둔 걷는 길에서 이 거리 안에 있으면 그 길을 지금 위치부터 잘라 다시 쓴다.
# 30 m였을 때는 서울 큰길(폭 20~30 m) 건너편에 서 있어도 같은 길로 봐서, 건널 필요 없는 횡단보도가 남거나
# 건너야 할 횡단보도가 빠졌다 (2026-12-04 버그 점검). 바깥 GPS 오차(10 m 안팎)는 넘고 길 폭보다는 좁게 둔다
WALK_REUSE_M = 15.0


def walk_from(data, start: tuple[float, float], radius_m: float = WALK_REUSE_M):
    """받아 둔 걷는 길(TMAP 응답)을 start에서 가까운 점부터 남긴 응답. start가 길에서 radius_m보다 멀면 None.

    자를 자리는 길 전체에서 가장 가까운 점이 아니라, 길을 따라가며 처음으로 radius_m 안에 든 구간(이어진 선분들)에서
    가장 가까운 점이다. 좁은 길을 건너는 횡단보도 앞에서는 건넌 뒤의 맞은편 인도도 radius_m 안이라, GPS가 몇 m
    맞은편으로 흔들리면 횡단보도 뒤부터 남아 횡단보도가 안내에서 빠졌다 (2026-12-04 상도로, 떴다 안 떴다 했다).

    TMAP 경로안내는 하루 1,000번이다(2026-12-03 오후 2시 반에 80%를 넘겼다). 안내 중 30초마다 지금 위치에서 다시 받고
    있었는데, 그사이 사람은 그 길을 따라 걸을 뿐이라 같은 길의 남은 부분이면 된다. 길에서 벗어났으면 새로 받는다.
    """
    lines = _ordered_lines(data)
    kx = 111320.0 * math.cos(math.radians(start[0]))   # 경도 1도의 m (이 근처에서)
    ky = 110540.0
    best, best_m = None, radius_m
    run_over = False   # 처음 radius_m 안에 든 구간이 끝났는가. 끝난 뒤의 선분은 보지 않는다
    for i, f in enumerate(lines):
        if run_over:
            break
        coords = f["geometry"]["coordinates"]
        for k in range(len(coords) - 1):
            try:
                ax, ay = (float(coords[k][0]) - start[1]) * kx, (float(coords[k][1]) - start[0]) * ky
                bx, by = (float(coords[k + 1][0]) - start[1]) * kx, (float(coords[k + 1][1]) - start[0]) * ky
            except (TypeError, ValueError, IndexError):
                continue
            # 선분 a→b 위에서 start(원점)에 가장 가까운 점
            dx, dy = bx - ax, by - ay
            t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / (dx * dx + dy * dy)))
            px, py = ax + t * dx, ay + t * dy
            d = math.hypot(px, py)
            if d <= radius_m:
                if d <= best_m:
                    best, best_m = (i, k, [start[1] + px / kx, start[0] + py / ky]), d
            elif best is not None:
                run_over = True
                break
        # 횡단보도는 넘겨 보지 않는다: 건너기 전(이나 횡단보도 위)에서 자리를 찾았으면 그 뒤 맞은편 인도는 보지 않는다
        if best is not None and str((f.get("properties") or {}).get("facilityType")) == FACILITY_CROSSWALK:
            break
    if best is None:
        return None
    i, k, spot = best
    coords = lines[i]["geometry"]["coordinates"]
    rest = [spot] + coords[k + 1:]
    kept = ([_part(lines[i], rest)] if _line_m(rest) > 0 else []) + lines[i + 1:]
    if not kept:
        return None   # 이미 끝에 닿았다. 새로 받는 편이 낫다
    return {**data, "features": kept}



LOOP_BACK_M = 25.0    # 길이 출발점에서 이 거리 안으로 다시 돌아오고
LOOP_EXTRA_M = 40.0   # 거기까지 걸은 거리가 곧은 거리보다 이만큼 더 길면, 출발 쪽에서 한 바퀴 돈 것이다
PLAIN_KINDS = {"11", "None", ""}   # 잘라 내도 되는 조각: 그냥 걷는 길 (횡단보도·육교·지하보도·계단이 있으면 자르지 않는다)


def trim_start_loop(data, start: tuple[float, float]):
    """걷는 길이 출발 쪽에서 크게 돌아 출발점 가까이(LOOP_BACK_M)로 되돌아오면, 되돌아온 자리부터 쓰고 출발점에서 그 자리까지 곧게 잇는다.
    고칠 것이 없으면 data를 그대로 돌려준다.

    TMAP은 출발점을 가장 가까운 길에 붙인다. 건물 안에서 찾으면 건물 뒤쪽 단지 길에 붙어 건물을 한 바퀴 돌아 나오는 길이 온다
    (2026-12-04 숭실대 레지던스홀 앞: 건물에서 나오는데 둘러 가는 길). 잘라 낼 앞부분에 횡단보도·육교·지하보도·계단이 있으면
    곧게 이으면 길을 무단으로 건너는 것이 되므로 자르지 않는다.
    """
    lines = _ordered_lines(data)
    if not lines:
        return data
    kx = 111320.0 * math.cos(math.radians(start[0]))
    ky = 110540.0
    walked = 0.0
    best = None
    for i, f in enumerate(lines):
        kind = str((f.get("properties") or {}).get("facilityType"))
        coords = f["geometry"]["coordinates"]
        for k in range(len(coords) - 1):
            try:
                ax, ay = (float(coords[k][0]) - start[1]) * kx, (float(coords[k][1]) - start[0]) * ky
                bx, by = (float(coords[k + 1][0]) - start[1]) * kx, (float(coords[k + 1][1]) - start[0]) * ky
            except (TypeError, ValueError, IndexError):
                continue
            dx, dy = bx - ax, by - ay
            seg = math.hypot(dx, dy)
            t = 0.0 if seg == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / (seg * seg)))
            d = math.hypot(ax + t * dx, ay + t * dy)
            if d <= LOOP_BACK_M and walked + t * seg >= d + LOOP_EXTRA_M:
                best = (i, k, [start[1] + (ax + t * dx) / kx, start[0] + (ay + t * dy) / ky], d)
            walked += seg
        if kind not in PLAIN_KINDS:
            break   # 이 뒤로는 자르지 않는다 (이 조각까지는 되돌아온 자리를 찾되, 자를 때 아래에서 다시 본다)
    if best is None:
        return data
    i, k, spot, d = best
    if any(str((f.get("properties") or {}).get("facilityType")) not in PLAIN_KINDS for f in lines[:i + 1]):
        return data
    coords = lines[i]["geometry"]["coordinates"]
    rest = [spot] + coords[k + 1:]
    index = _num((lines[i].get("properties") or {}).get("index")) or 0.0
    joint = {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[start[1], start[0]], spot]},
             "properties": {"index": index - 0.5, "distance": round(d, 1), "facilityType": "11", "trimmed": True}}
    kept = [joint] + ([_part(lines[i], rest)] if _line_m(rest) > 0 else []) + lines[i + 1:]
    return {**data, "features": kept}

STATION_CROSS_M = 150.0  # 역 가운데에서 이 거리 안의 횡단보도를 "역 앞에서 건넌다"로 본다
SIDE_EXIT_M = 80.0       # 건너기 전 지점에서 이 거리 안의 출구라야 "건너지 않고 들어갈 출구"로 본다
SIDE_EXTRA_M = 150.0     # 같은 편 출구로 가는 길이 이보다 더 길어지면 쓰지 않는다 (평지로 친 거리)


def station_crossings(data, station: tuple[float, float]) -> list[Crossing]:
    """걷는 길에서 역(station) 앞 STATION_CROSS_M 안에서 건너는 횡단보도들."""
    route = parse_tmap_route(data) if data is not None else None
    return [c for c in (route.crossings if route else ())
            if any(distance_m(p[0], p[1], station[0], station[1]) <= STATION_CROSS_M for p in c.path)]


def side_exit(data, exits, station: tuple[float, float], at_end: bool = True):
    """걷는 길이 역 앞에서 길을 건너면, 건너기 전 쪽(나올 때는 건넌 뒤 쪽)에 있는 가장 가까운 출구. 없으면 None.

    2026-12-03 숭실대입구: 사당로 북쪽 길가로 와서 상도로를 건너 역 가운데로 갔는데, 3번 출구는 건너기 전 쪽에
    (길에서 30 m) 있었다. 건너는 곳의 이쪽 끝보다 저쪽 끝에 더 가까운 출구는 길 건너 출구라 고르지 않는다.
    """
    near = station_crossings(data, station)
    if not near or not exits:
        return None
    cross = near[0] if at_end else near[-1]
    here, there = (cross.path[0], cross.path[-1]) if at_end else (cross.path[-1], cross.path[0])
    best, best_m = None, SIDE_EXIT_M
    for e in exits:
        d = distance_m(here[0], here[1], e.lat, e.lng)
        if d <= best_m and d < distance_m(there[0], there[1], e.lat, e.lng):
            best, best_m = e, d
    return best


DETOUR_RATIO = 1.6   # 역 ↔ 목적지 걷는 길이 직선의 이만큼보다 길면 "크게 돌아간다"로 본다
DETOUR_MIN_M = 300.0  # 그리고 이보다 길 때만 (짧은 길은 조금 돌아도 차이가 작다)


def is_detour(data, station: tuple[float, float], place: tuple[float, float]) -> bool:
    """역 가운데 기준으로 받은 걷는 길이 크게 돌아가는가.
    2026-12-03 고속터미널: 7호선 승강장(역의 남쪽 끝) 3번 출구로 나와 신세계·터미널 블록을 돌아 1 km 넘게 걸었다.
    터미널까지 직선은 450 m이고, 북쪽 1번 출구로 나오면 훨씬 가깝다."""
    route = parse_tmap_route(data) if data is not None else None
    if route is None:
        return False
    return route.total_m > DETOUR_MIN_M and route.total_m > DETOUR_RATIO * distance_m(*station, *place)


def with_underground(data, station: tuple[float, float], gate, at_end: bool):
    """출구 ↔ 땅 위 걷는 길(TMAP 응답)에 역 가운데 ↔ 출구를 잇는 역 안 길(직선)을 붙인다. 붙인 거리만큼 더 걷는다.
    at_end=True면 길 끝(출구 → 역 가운데), False면 길 앞(역 가운데 → 출구)에 붙인다."""
    lines = _ordered_lines(data)
    if not lines:
        return data
    a, b = [station[1], station[0]], [gate.lng, gate.lat]
    coords = [b, a] if at_end else [a, b]
    first = _num((lines[0].get("properties") or {}).get("index")) or 0.0
    last = _num((lines[-1].get("properties") or {}).get("index")) or 0.0
    under = {"type": "Feature", "geometry": {"type": "LineString", "coordinates": coords},
             "properties": {"index": last + 1 if at_end else first - 1, "distance": _line_m(coords),
                            "description": "역 안"}}
    return {**data, "features": (lines + [under]) if at_end else ([under] + lines)}


def underground_m(station: tuple[float, float], gate) -> float:
    return distance_m(station[0], station[1], gate.lat, gate.lng) if gate is not None else 0.0


def side_is_better(side_data, data, station: tuple[float, float]) -> bool:
    """같은 편 출구로 가는 길(side_data)이 원래 길(data)보다 역 앞에서 덜 건너고, 너무 길어지지 않는가."""
    a, b = parse_tmap_route(side_data), parse_tmap_route(data)
    if a is None or b is None:
        return False
    return (len(station_crossings(side_data, station)) < len(station_crossings(data, station))
            and a.flat_m <= b.flat_m + SIDE_EXTRA_M)


def crossing_bearing(crossing: Crossing) -> float | None:
    """건너는 길의 방향 (첫 점 → 끝 점, 북쪽에서 시계 방향 0~180도). 2 m보다 짧으면 None."""
    if not crossing.path or len(crossing.path) < 2:
        return None
    (a, b), (c, d) = crossing.path[0], crossing.path[-1]
    dy, dx = (c - a) * 111_320.0, (d - b) * 111_320.0 * math.cos(math.radians(a))
    if math.hypot(dx, dy) < 2.0:
        return None
    return math.degrees(math.atan2(dx, dy)) % 180.0


def _aligned(crossing: Crossing, infos: list[CrosswalkInfo]) -> list[CrosswalkInfo]:
    """infos 가운데 이 길과 같은 쪽으로 건너는 횡단보도만 (방향을 모르는 줄은 그대로 둔다). 점은 가까워도 방향이
    다르면 다른 횡단보도다 — 큰길을 건너는 길에 옆 골목 어귀의 횡단보도를 붙이지 않는다 (2026-12-04 상도로62길)."""
    bearing = crossing_bearing(crossing)
    return infos if bearing is None else [i for i in infos if crosses_along(i, bearing)]


def match_crossing(
    crossing: Crossing, infos: list[CrosswalkInfo], max_m: float = 30.0, signal_only: bool = True,
    timed_first: bool = True,
) -> CrosswalkInfo | None:
    """TMAP이 알려 준 횡단보도 하나가 횡단보도 자료의 어느 줄인지 찾는다. max_m 안에 없으면 None.

    건너는 길의 양 끝과 가운데에서 자료의 점까지의 거리를 재고, 가장 가까운 줄을 고른다.
    자료의 좌표는 횡단보도의 한가운데가 아니라 10 m쯤 벗어나 있는 경우가 있어서 넉넉하게 30 m까지 본다.
    그래서 횡단보도가 30 m 안에 여러 개 붙어 있는 곳에서는 옆의 것을 고를 수 있다.
    signal_only를 켜면(기본) 신호등이 있는 줄만 본다.
    timed_first를 끄면 신호 시간이 적힌 줄을 먼저 쓰지 않고 가장 가까운 줄을 고른다 (위치만 필요할 때).
    """
    if not crossing.path:
        return None
    infos = _aligned(crossing, infos)
    first, last = crossing.path[0], crossing.path[-1]
    spots = [first, last, ((first[0] + last[0]) / 2, (first[1] + last[1]) / 2)]

    best, best_m = None, max_m
    timed, timed_m = None, max_m
    for info in infos:
        if signal_only and not info.has_signal:
            continue
        d = min(distance_m(lat, lng, info.lat, info.lng) for lat, lng in spots)
        if d <= best_m:
            best, best_m = info, d
        if signal_only and info.green_sec is not None and info.red_sec is not None and d <= timed_m:
            timed, timed_m = info, d
    # 신호등 있는 줄 가운데 신호 시간이 적힌 줄(전국 자료)을 먼저 쓴다. 서울시 자료의 줄은 시간이 비어 있다 (build_crosswalks.py)
    return (timed or best) if timed_first else best


FREE_MATCH_M = 20.0   # 횡단보도 둘레 이 안의 자료가 모두 "보행등 없음"이면 기다리지 않는 횡단보도로 본다


def unsignalized(crossing: Crossing, infos: list[CrosswalkInfo], max_m: float = FREE_MATCH_M) -> bool:
    """걷는 길의 횡단보도가 보행등이 없는 곳인가: 건너는 길의 양 끝·가운데에서 max_m 안에 자료의 줄이 있고,
    그 줄들이 모두 보행등 없음일 때만 True (2026-12-03 서울시 횡단보도 자료로 서울 전체에서 쓸 수 있게 됨).
    보행등 있는 줄이 하나라도 가까이 있으면 False — 옆 횡단보도를 잘못 집어 0초로 빠르게 답하지 않게.
    "보행등 없음"이라도 면 양 끝에 보행등이 있는 줄(pole_ends)이 가까이 있으면 False (2026-12-04)."""
    if not crossing.path:
        return False
    infos = _aligned(crossing, infos)
    first, last = crossing.path[0], crossing.path[-1]
    spots = [first, last, ((first[0] + last[0]) / 2, (first[1] + last[1]) / 2)]
    near = [i for i in infos if min(distance_m(a, b, i.lat, i.lng) for a, b in spots) <= max_m]
    return bool(near) and not any(i.has_signal or i.pole_ends for i in near)


def pole_ends_near(crossing: Crossing, infos: list[CrosswalkInfo], max_m: float = FREE_MATCH_M) -> bool:
    """건너는 길의 양 끝·가운데에서 max_m 안에 보행등추정 줄이 있나 (2026-12-04)."""
    if not crossing.path:
        return False
    infos = _aligned(crossing, infos)
    first, last = crossing.path[0], crossing.path[-1]
    spots = [first, last, ((first[0] + last[0]) / 2, (first[1] + last[1]) / 2)]
    return any(i.pole_ends and min(distance_m(a, b, i.lat, i.lng) for a, b in spots) <= max_m for i in infos)


SHORT_FREE_M = 12.0     # 이보다 짧은 건넘(2차로 이하 골목·단지 입구)은 보행등 자료가 없으면 기다리지 않는다
COVERED_M = 150.0       # 둘레 이 안에 횡단보도 자료가 한 줄이라도 있으면 자료가 있는 곳(서울)으로 본다


def short_free(crossing: Crossing, infos: list[CrosswalkInfo]) -> bool:
    """좁은 길을 건너는데, 자료가 있는 곳이면서 같은 방향으로 건너는 보행등 줄(30 m 안)·양 끝 보행등 면이 없나.
    서울 횡단보도 자료는 보행등 유무를 모두 적어 두어, 그런 줄이 없는 좁은 건넘은 신호 없이 건넌다고 본다.
    (2026-12-05 숭실대 서쪽 단지 입구: OSM 횡단보도 점만 있고 자료는 없는데 "신호를 알 수 없어요"로 어림 기다림을 더했다)"""
    if not crossing.path or crossing.length_m <= 0 or crossing.length_m > SHORT_FREE_M:
        return False
    mid = _middle(crossing)
    if mid is None or not any(distance_m(mid[0], mid[1], i.lat, i.lng) <= COVERED_M for i in infos):
        return False   # 자료가 없는 곳(서울 밖)은 모른다
    return match_crossing(crossing, infos) is None and not pole_ends_near(crossing, infos)


def crosswalks_on_route(
    route: WalkRoute, infos: list[CrosswalkInfo], signals: dict[str, Signal] | None = None
) -> tuple[list[Crosswalk], int]:
    """걷는 길 위의 횡단보도를 runornot.time_to_stop()에 넣을 목록으로 만든다.

    (횡단보도 목록, 신호를 알 수 없는 횡단보도의 수)를 돌려준다.

    signals는 {횡단보도관리번호: 실시간 신호}다. 받아 둔 것이 있으면 넣는다.
    횡단보도의 길이는 TMAP이 준 값을 쓴다. 실제로 걷는 길에서 잰 값이기 때문이다. 없으면 자료의 값을 쓴다.

    횡단보도마다 자료에서 이렇게 가른다.
        신호등이 있는 줄을 찾았다                     목록에 넣는다
        신호등이 없는 줄만 찾았다                     기다리지 않는 횡단보도다. 목록에 넣지 않는다
        아무 줄도 못 찾았거나, 신호 시간이 비어 있다   신호를 알 수 없다. 목록에 넣지 않고 수를 센다

    신호를 알 수 없는 횡단보도는 이 목록에 없으므로, 부르는 쪽이 그 수만큼 기다리는 시간을 따로 더해야 한다.
    (서버는 한 곳마다 runornot.UNKNOWN_SIGNAL_WAIT_SEC을 더한다)
    """
    signals = signals or {}
    result = []
    unknown = 0
    for crossing in route.crossings:
        info = match_crossing(crossing, infos)
        if info is None:
            if match_crossing(crossing, infos, signal_only=False) is None or pole_ends_near(crossing, infos):
                unknown += 1
            continue
        made = to_crosswalk(info, crossing.at_m, signals.get(info.crosswalk_id))
        if made is None:
            unknown += 1
            continue
        if crossing.length_m > 0:
            made = made._replace(length_m=crossing.length_m)
        result.append(made)
    return result, unknown


def _middle(crossing: Crossing) -> tuple[float, float] | None:
    if not crossing.path:
        return None
    first, last = crossing.path[0], crossing.path[-1]
    return (first[0] + last[0]) / 2, (first[1] + last[1]) / 2


def _crossing_sig(cw_key: str | None, length_m=0) -> str | None:
    """cwKey의 서명 (usage_log.sign_crossing). 걸으며 잡은 기록을 보낼 때 같이 보낸다."""
    if not cw_key:
        return None
    from usage_log import sign_crossing
    return sign_crossing(cw_key, length_m=length_m)


def fresh_signs(marks: list | None) -> list | None:
    """기억해 둔 횡단보도 표시들의 cwSig를 지금 시각으로 다시 단 새 목록. 서명은 TICKET_SEC(4시간)만 통하는데
    걷는 구간은 6시간 기억한다(trip_api._walk_segment) — 내보낼 때마다 다시 서명한다 (3차 검토)."""
    if not marks:
        return marks
    return [{**m, "cwSig": _crossing_sig(m.get("cwKey"), m.get("lengthM"))} if isinstance(m, dict) and m.get("cwKey") else m
            for m in marks]


def crosswalk_key(crossing: Crossing, infos: list[CrosswalkInfo]) -> str | None:
    """그 횡단보도에 맞는 신호등 자료 줄의 이름 "관리번호@위도,경도" (crosswalks.place_key — 번호만으로는 전국에서 겹친다)."""
    info = match_crossing(crossing, infos, timed_first=False)
    return None if info is None or not info.crosswalk_id else place_key(info.crosswalk_id, info.lat, info.lng)


def intersection_for(crossing: Crossing, intersections: list[Intersection], infos: list[CrosswalkInfo] | None = None,
                     max_m: float = 40.0) -> Intersection | None:
    """그 횡단보도의 신호를 받을 신호 교차로. 없으면 None.

    먼저 건너는 길의 가운데에서 max_m 안의 가장 가까운 교차로. 없으면 그 횡단보도에 맞는 횡단보도 자료 줄
    (match_crossing, 신호등 있는 줄 가운데 가장 가까운 것)의 점에서 다시 찾는다.
    까닭: 도로망(OSM) 길은 같은 횡단보도를 30 m쯤 옆에 그리기도 한다. 2026-12-04 사당로 숭실대후문(2590) 앞
    횡단보도가 TMAP 길에서는 교차로에서 25 m, OSM 길에서는 56 m라 붙지 못하고 자료의 짧은 빨강(34초, 실제 39·67초)을
    썼다. 그 횡단보도의 자료 줄(서울시 19356)은 교차로에서 28 m다.
    가장 가까운 줄 하나만 보지 않고, 그 횡단보도에 맞는(match_crossing과 같은 30 m 안·방향) 신호등 있는 줄을 모두 본다.
    같은 횡단보도가 전국 자료와 서울시 자료에 따로 다른 점으로 적혀 있다. 2026-12-05 같은 횡단보도에서 전국 자료 줄
    (06-0000019356, 교차로에서 51 m)이 더 가까워 그것만 보고 붙지 못했다 — 화면에 "지금 신호를 알 수 없어요".
    """
    middle = _middle(crossing)
    item = nearest_intersection(middle[0], middle[1], intersections, max_m) if middle else None
    if item is None and infos and crossing.path:
        first, last = crossing.path[0], crossing.path[-1]
        spots = [first, last, ((first[0] + last[0]) / 2, (first[1] + last[1]) / 2)]
        best_m = math.inf
        for info in _aligned(crossing, infos):
            if not info.has_signal or min(distance_m(a, b, info.lat, info.lng) for a, b in spots) > 30.0:
                continue
            near = nearest_intersection(info.lat, info.lng, intersections, max_m)
            if near is not None and (d := distance_m(info.lat, info.lng, near.lat, near.lng)) < best_m:
                item, best_m = near, d
    return item


def intersections_on_route(
    route: WalkRoute, intersections: list[Intersection], max_m: float = 40.0, infos: list[CrosswalkInfo] | None = None
) -> list[Intersection]:
    """걷는 길 위의 횡단보도마다 신호 교차로를 찾아(intersection_for), 겹치지 않게 모은다.

    출발할 때 이 교차로들의 실시간 신호를 받는다. (서버는 앞의 몇 곳만 받고, 쓸 수 없는 값이면 한 번 더 받는다)
    횡단보도에서 max_m 안에 신호 교차로가 없으면 빠진다.
    """
    found: list[Intersection] = []
    for crossing in route.crossings:
        item = intersection_for(crossing, intersections, infos, max_m)
        if item is not None and item not in found:
            found.append(item)
    return found


LEARNED_SLOW_MPS = 0.8   # 배운 신호를 쓸 때 "늦어도 이때까지 닿는다"를 셀 느린 걷는 속도


def crosswalks_with_signals(
    route: WalkRoute,
    infos: list[CrosswalkInfo],
    intersections: list[Intersection],
    store: dict,
    received: dict[str, tuple[float, dict]],
    departed_at: float,
    max_m: float = 40.0,
    marks: list | None = None,
    guesses: list | None = None,
) -> tuple[list[Crosswalk], int]:
    """걷는 길 위의 횡단보도를, 받아 온 실시간 신호와 재 둔 모양으로 runornot.time_to_stop()에 넣을 목록으로 만든다.

    (횡단보도 목록, 신호를 알 수 없는 횡단보도의 수)를 돌려준다.

        infos           횡단보도 자료 (crosswalks.load_crosswalks)
        intersections   신호 교차로의 목록
        store           재 둔 모양 (signalstore.load_store)
        received        {교차로 번호: (받은 시각(에포크 초), T Data 응답의 한 줄)}. 출발할 때 받은 것
        departed_at     출발한 시각(에포크 초)

    횡단보도마다 위에서부터 되는 것을 쓴다.

        1. 재 둔 모양 + 실시간 신호   가까운 신호 교차로가 있고, 그 실시간 신호에서 이 횡단보도의 값을 고를 수 있고,
                                      그 방향·그 시간대에 재 둔 모양이 있고, 받은 값이 그 모양과 어긋나지 않을 때.
                                      닿는 순간의 신호를 계산한다. 가장 정확하다
        2. 재 둔 모양만               실시간 값을 못 썼지만 그 교차로·그 시간대에 재 둔 모양이 있을 때.
                                      "0초 ~ 그 모양의 가장 긴 빨강"으로 계산한다.
                                      어느 방향인지도 모르면 재 둔 방향들 가운데 빨강이 가장 긴 것을 쓴다
        2.5 직접 재서 배운 신호        실시간 신호가 없는 신호등을 그 자리에서 재서 배운 것(signal_taps). 출발할 때의 신호를
                                      계산하고, 초록을 앞뒤로 4초씩 좁혀 본다. 횡단보도 자료의 숫자보다 믿을 만하다
        3. 횡단보도 자료               crosswalks_on_route()처럼 "0초 ~ 자료의 빨강 시간"으로 계산한다
        4. 아무것도 없다               목록에 넣지 않고, 신호를 알 수 없는 횡단보도로 센다.
                                      부르는 쪽이 한 곳마다 어림한 기다림(guesses)을 더한다

    재 둔 모양을 자료보다 먼저 쓰는 까닭: 횡단보도 자료의 좌표는 주소의 점이라 큰 교차로에서는 옆의 횡단보도가 잡히고,
    자료의 빨강 시간은 실제보다 짧은 곳이 있었다(62초와 34.5초가 번갈아 나오는 곳에 34초만 적혀 있었다).
    받은 값이 재 둔 모양과 어긋나면(모양이 바뀐 것이다) 그 모양을 쓰지 않고 경고를 로그에 남긴 뒤 3번으로 간다.
    횡단보도의 길이는 걷는 길에서 온 값을 쓴다.

    marks에 빈 목록을 주면 횡단보도마다 지도에 띄울 표시 하나씩을 가는 순서대로 담는다 (crossing_mark).
    guesses에 빈 목록을 주면 신호를 알 수 없는 횡단보도마다 기다릴 시간의 어림(signal_wait.guess_wait, 초)을 담는다.
    곁의 C-ITS 교차로·횡단보도 길이·시간(시)으로 어림한다. 부르는 쪽은 30초씩 대신 이 값들의 합을 더한다.
    """
    result = []

    def unknown_here(item):   # 지금 보고 있는 crossing의 어림을 담는다
        if guesses is not None:
            guesses.append(guess_wait(item.itst_id if item is not None else None, crossing.length_m, departed_at))

    unknown = 0
    for crossing in route.crossings:
        if unsignalized(crossing, infos):
            _add_mark(marks, crossing, "free")   # 보행등이 없다: 기다리지 않는다
            continue
        made = None
        changed = False
        button = push_button_near(crossing, infos)
        cw_key = crosswalk_key(crossing, infos)
        middle = _middle(crossing)
        item = intersection_for(crossing, intersections, infos, max_m)
        got_row = received.get(item.itst_id) if item is not None else None
        if got_row is not None:
            got, row = got_row
            picked = pick_for_crossing(row, got, item.lat, item.lng, crossing.path)
            if picked is not None:
                code, signal = picked
                pattern = get_pattern(store, item.itst_id, code, departed_at)
                if pattern is not None and contradicts(signal, pattern):
                    changed = True
                    log.warning("stored signal pattern contradicted, measure again itst=%s code=%s", item.itst_id, code)
                elif pattern is not None:
                    made = Crosswalk(
                        at_m=crossing.at_m, green_sec=pattern[0][0], red_sec=max(r for _, r in pattern),
                        signal=relative_to(signal, departed_at), length_m=crossing.length_m, pattern=pattern,
                    )
                if made is None:
                    # 1.5 실시간 신호 + 빌린 길이 (2026-12-04). 이 시간대에 재 둔 모양이 없거나 어긋나도 실시간 신호는 맞다.
                    #     지금 색이 바뀔 때까지는 실시간 값 그대로, 그 뒤의 초록·빨강 길이만 빌린다 (live_lengths)
                    lengths = live_lengths(store, item.itst_id, code, departed_at, signal, match_crossing(crossing, infos))
                    if lengths is not None:
                        made = Crosswalk(
                            at_m=crossing.at_m, green_sec=lengths[0][0], red_sec=max(r for _, r in lengths),
                            signal=relative_to(signal, departed_at), length_m=crossing.length_m, pattern=lengths,
                        )
        if made is None and item is not None and not changed:
            stored = patterns_at(store, item.itst_id, departed_at)
            names = names_for_crossing(stored, item.lat, item.lng, crossing.path)
            candidates = [stored[name] for name in names] or list(stored.values())
            if candidates:
                pattern = max(candidates, key=lambda p: max(r for _, r in p))
                made = Crosswalk(at_m=crossing.at_m, green_sec=pattern[0][0], red_sec=max(r for _, r in pattern),
                                 signal=None, length_m=crossing.length_m, pattern=pattern)
        source = "live" if made is not None and made.signal is not None else "pattern" if made is not None else None
        learned = (signal_taps.lookup(cw_key, middle[0] if middle else None, middle[1] if middle else None)
                   if made is None else None)
        if learned is not None:
            # 직접 재서 배운 신호 (signal_taps). 늦게 걸어도(LEARNED_SLOW_MPS) 같은 시간대 칸 안에 닿을 때만 쓴다
            got = signal_taps.for_walk(learned, departed_at, departed_at + crossing.at_m / LEARNED_SLOW_MPS)
            if got is not None:
                signal, green, red = got
                made = Crosswalk(at_m=crossing.at_m, green_sec=green, red_sec=red, signal=signal,
                                 length_m=crossing.length_m, pattern=((green, red),))
                source = "learned"
        if made is None:
            info = match_crossing(crossing, infos)
            if info is None:
                # 신호 교차로가 곁에 있는데 계산에 쓸 값을 얻지 못했거나, 자료에 아무 줄도 없으면 신호를 알 수 없는 것이다.
                # 자료에 신호등이 없는 줄만 있고 신호 교차로도 없으면 기다리지 않는 횡단보도다.
                if short_free(crossing, infos):
                    _add_mark(marks, crossing, "free")   # 좁은 길(골목·단지 입구)을 건너는데 둘레에 보행등 자료가 없다
                elif (item is not None or match_crossing(crossing, infos, signal_only=False) is None
                        or pole_ends_near(crossing, infos)):
                    unknown += 1
                    unknown_here(item)
                    _add_mark(marks, crossing, "unknown", itst=item, button=button, cw_key=cw_key)
                else:
                    _add_mark(marks, crossing, "free")
                continue
            made = to_crosswalk(info, crossing.at_m)
            if made is None:
                unknown += 1
                unknown_here(item)
                _add_mark(marks, crossing, "unknown", itst=item, button=button, cw_key=cw_key)
                continue
            if crossing.length_m > 0:
                made = made._replace(length_m=crossing.length_m)
            source = "data"
        result.append(made)
        _add_mark(marks, crossing, "signal", made, source, itst=item, button=button,
                  learned=learned if source == "learned" else None, cw_key=cw_key)
    return result, unknown


def live_lengths(store: dict, itst_id: str, code: str, at: float, signal: Signal,
                 info: CrosswalkInfo | None) -> tuple[tuple[float, float], ...] | None:
    """실시간 신호는 받았는데 이 시간대에 재 둔 모양이 없을 때, 색이 바뀐 뒤에 쓸 초록·빨강 길이. 없으면 None.

    위에서부터 되는 것을 쓴다.
        1. 같은 교차로·같은 방향을 다른 시간대에 재 둔 모양 — 빨강이 가장 긴 것 (예: 숭실대후문은 평일 낮에만 쟀다)
        2. 횡단보도 자료의 (초록, 빨강)
    받은 신호와 어긋나면(남은 시간이 그 색보다 길면) 그 색의 길이를 남은 시간까지 늘린다.
    (2026-12-04 숭실대후문: 자료는 빨강 52초인데 실시간은 "빨강 70.6초 남음"이었다. 실제 빨강은 39·67초가 번갈아 나온다)
    지금 색이 끝날 때까지는 실시간 값 그대로이므로, 처음 기다림은 길이와 상관없이 맞다.
    """
    by_band = store.get(str(itst_id)) if isinstance(store, dict) else None
    measured = []
    for band in (by_band.values() if isinstance(by_band, dict) else ()):
        entry = band.get(code) if isinstance(band, dict) else None
        if isinstance(entry, dict):
            got = read_entry(entry, at)   # 값이 이상하거나 너무 오래된 것은 None
            if got is not None:
                measured.append(got)
    if measured:
        lengths = max(measured, key=lambda p: max(r for _, r in p))
    else:
        made = to_crosswalk(info, 0.0) if info is not None else None
        if made is None:
            return None
        lengths = ((made.green_sec, made.red_sec),)
    if contradicts(signal, lengths):
        lengths = tuple(
            (max(g, signal.remain_sec), r) if signal.is_green else (g, max(r, signal.remain_sec)) for g, r in lengths
        )
    return lengths


def push_button_near(crossing: Crossing, infos: list[CrosswalkInfo], max_m: float = FREE_MATCH_M) -> bool:
    """건너는 길의 양 끝·가운데에서 max_m 안에 버튼식(보행자작동신호기) 횡단보도 줄이 있나 (2026-12-04)."""
    if not crossing.path:
        return False
    infos = _aligned(crossing, infos)
    first, last = crossing.path[0], crossing.path[-1]
    spots = [first, last, ((first[0] + last[0]) / 2, (first[1] + last[1]) / 2)]
    return any(i.push_button and min(distance_m(a, b, i.lat, i.lng) for a, b in spots) <= max_m for i in infos)


def crossing_mark(crossing: Crossing, kind: str, made: Crosswalk | None = None, source: str | None = None,
                  itst: Intersection | None = None, button: bool = False, learned: str | None = None,
                  cw_key: str | None = None) -> dict | None:
    """지도에 띄울 횡단보도 표시 하나. 위치가 없으면 None.

        kind     signal: 신호등이 있다 · free: 신호등이 없다(기다리지 않는다) · unknown: 신호를 알 수 없다
        source   signal일 때 그 값을 어디서 얻었나. live(실시간+재 둔 모양), pattern(재 둔 모양),
                 learned(직접 재서 배운 신호, signal_taps), data(횡단보도 자료)
        learnedKey  learned일 때 배운 신호등 번호. 화면이 아이콘을 누르면 이 번호로 지금 신호를 묻는다 (/api/signal-learned)
        cwKey    신호등 횡단보도 자료 줄의 이름 "관리번호@위도,경도". 화면이 걸으며 잡은 출발·건넘 기록을 이 이름으로 보낸다
                 (crossing_log.py). 신호등 있는 자료 줄이 30 m 안에 없으면 None
        cwSig    cwKey의 서명. 서버가 길 안내에 실제로 넣어 준 횡단보도의 기록만 받으려고 같이 보낸다
        lightAt  live일 때 받은 순간의 신호 {"green", "remainSec"}
        itstId   곁에 신호 교차로가 있으면 그 번호. 화면이 아이콘을 누르면 이 번호와 ends로 지금 신호를 묻는다 (/api/signal)
        ends     건너는 길의 처음과 끝 [[위도, 경도], [위도, 경도]]. 교차로의 어느 방향 신호인지 고를 때 쓴다
        button   버튼을 눌러야 초록이 오는 횡단보도(보행자작동신호기)인가. 화면·소리가 "버튼을 누르세요"를 알릴 때 쓴다
    """
    middle = _middle(crossing)
    if middle is None:
        return None
    mark = {"lat": round(middle[0], 6), "lng": round(middle[1], 6), "atM": round(crossing.at_m),
            "lengthM": round(crossing.length_m), "kind": kind, "source": source,
            "greenSec": None, "redSec": None, "pattern": None, "lightAt": None,
            "itstId": itst.itst_id if itst is not None else None,
            "ends": [[round(p[0], 6), round(p[1], 6)] for p in (crossing.path[0], crossing.path[-1])],
            "button": button, "learnedKey": learned, "cwKey": cw_key,
            "cwSig": _crossing_sig(cw_key, round(crossing.length_m))}   # 길이도 같이 서명 (lengthM과 같은 값)
    if made is not None:
        mark["greenSec"], mark["redSec"] = round(made.green_sec), round(made.red_sec)
        if made.pattern:
            mark["pattern"] = [[round(g, 1), round(r, 1)] for g, r in made.pattern]
        if made.signal is not None:
            mark["lightAt"] = {"green": made.signal.is_green, "remainSec": round(made.signal.remain_sec)}
    return mark


def _add_mark(marks: list | None, crossing: Crossing, kind: str, made: Crosswalk | None = None,
              source: str | None = None, itst: Intersection | None = None, button: bool = False,
              learned: str | None = None, cw_key: str | None = None) -> None:
    if marks is not None:
        mark = crossing_mark(crossing, kind, made, source, itst, button, learned, cw_key)
        if mark is not None:
            marks.append(mark)
