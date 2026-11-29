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
from crosswalks import CrosswalkInfo, to_crosswalk
from geometry import distance_m
from runornot import Crosswalk, Signal
from signals import Intersection, names_for_crossing, nearest_intersection, pick_for_crossing, relative_to
from signalstore import contradicts, get_pattern, patterns_at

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
            crossings.append(Crossing(at_m=flat, length_m=distance, path=tuple(path)))
        walked += distance
        flat += distance / factor
    return WalkRoute(total_m=walked, flat_m=flat, crossings=tuple(crossings))


def match_crossing(
    crossing: Crossing, infos: list[CrosswalkInfo], max_m: float = 30.0, signal_only: bool = True
) -> CrosswalkInfo | None:
    """TMAP이 알려 준 횡단보도 하나가 횡단보도 자료의 어느 줄인지 찾는다. max_m 안에 없으면 None.

    건너는 길의 양 끝과 가운데에서 자료의 점까지의 거리를 재고, 가장 가까운 줄을 고른다.
    자료의 좌표는 횡단보도의 한가운데가 아니라 10 m쯤 벗어나 있는 경우가 있어서 넉넉하게 30 m까지 본다.
    그래서 횡단보도가 30 m 안에 여러 개 붙어 있는 곳에서는 옆의 것을 고를 수 있다.
    signal_only를 켜면(기본) 신호등이 있는 줄만 본다.
    """
    if not crossing.path:
        return None
    first, last = crossing.path[0], crossing.path[-1]
    spots = [first, last, ((first[0] + last[0]) / 2, (first[1] + last[1]) / 2)]

    best, best_m = None, max_m
    for info in infos:
        if signal_only and not info.has_signal:
            continue
        d = min(distance_m(lat, lng, info.lat, info.lng) for lat, lng in spots)
        if d <= best_m:
            best, best_m = info, d
    return best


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
            if match_crossing(crossing, infos, signal_only=False) is None:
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


def intersections_on_route(
    route: WalkRoute, intersections: list[Intersection], max_m: float = 40.0
) -> list[Intersection]:
    """걷는 길 위의 횡단보도마다 가장 가까운 신호 교차로를 찾아, 겹치지 않게 모은다.

    출발할 때 이 교차로들의 실시간 신호를 받는다. (서버는 앞의 몇 곳만 받고, 쓸 수 없는 값이면 한 번 더 받는다)
    횡단보도에서 max_m 안에 신호 교차로가 없으면 빠진다.
    """
    found: list[Intersection] = []
    for crossing in route.crossings:
        middle = _middle(crossing)
        item = nearest_intersection(middle[0], middle[1], intersections, max_m) if middle else None
        if item is not None and item not in found:
            found.append(item)
    return found


def crosswalks_with_signals(
    route: WalkRoute,
    infos: list[CrosswalkInfo],
    intersections: list[Intersection],
    store: dict,
    received: dict[str, tuple[float, dict]],
    departed_at: float,
    max_m: float = 40.0,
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
        3. 횡단보도 자료               crosswalks_on_route()처럼 "0초 ~ 자료의 빨강 시간"으로 계산한다
        4. 아무것도 없다               목록에 넣지 않고, 신호를 알 수 없는 횡단보도로 센다.
                                      부르는 쪽이 한 곳마다 runornot.UNKNOWN_SIGNAL_WAIT_SEC을 더한다

    재 둔 모양을 자료보다 먼저 쓰는 까닭: 횡단보도 자료의 좌표는 주소의 점이라 큰 교차로에서는 옆의 횡단보도가 잡히고,
    자료의 빨강 시간은 실제보다 짧은 곳이 있었다(62초와 34.5초가 번갈아 나오는 곳에 34초만 적혀 있었다).
    받은 값이 재 둔 모양과 어긋나면(모양이 바뀐 것이다) 그 모양을 쓰지 않고 경고를 로그에 남긴 뒤 3번으로 간다.
    횡단보도의 길이는 걷는 길에서 온 값을 쓴다.
    """
    result = []
    unknown = 0
    for crossing in route.crossings:
        made = None
        changed = False
        middle = _middle(crossing)
        item = nearest_intersection(middle[0], middle[1], intersections, max_m) if middle else None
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
        if made is None and item is not None and not changed:
            stored = patterns_at(store, item.itst_id, departed_at)
            names = names_for_crossing(stored, item.lat, item.lng, crossing.path)
            candidates = [stored[name] for name in names] or list(stored.values())
            if candidates:
                pattern = max(candidates, key=lambda p: max(r for _, r in p))
                made = Crosswalk(at_m=crossing.at_m, green_sec=pattern[0][0], red_sec=max(r for _, r in pattern),
                                 signal=None, length_m=crossing.length_m, pattern=pattern)
        if made is None:
            info = match_crossing(crossing, infos)
            if info is None:
                # 신호 교차로가 곁에 있는데 계산에 쓸 값을 얻지 못했거나, 자료에 아무 줄도 없으면 신호를 알 수 없는 것이다.
                # 자료에 신호등이 없는 줄만 있고 신호 교차로도 없으면 기다리지 않는 횡단보도다.
                if item is not None or match_crossing(crossing, infos, signal_only=False) is None:
                    unknown += 1
                continue
            made = to_crosswalk(info, crossing.at_m)
            if made is None:
                unknown += 1
                continue
            if crossing.length_m > 0:
                made = made._replace(length_m=crossing.length_m)
        result.append(made)
    return result, unknown
