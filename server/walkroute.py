"""걷는 길(TMAP 보행자 경로 안내의 응답)을 읽어서, 걷는 거리와 가는 길에 건너는 횡단보도를 뽑는다.

TMAP의 응답은 점(Point)과 선(LineString)이 번갈아 나오는 목록이다. 선마다 그 구간의 거리와
종류(일반 보도, 지하보도, 횡단보도 등)가 붙어 있다. 종류가 횡단보도인 선이 "여기서 건넌다"는 뜻이다.
(2026-11-29에 숭실대 일대의 실제 응답 세 개로 확인했다)

    parse_tmap_route()       응답 → 걷는 거리, 평지로 친 거리, 횡단보도 목록
    match_crossing()         횡단보도 하나를 횡단보도 자료의 어느 줄인지 잇는다
    crosswalks_on_route()    runornot.time_to_stop()에 넣을 횡단보도 목록을 만든다
    realtime_targets()       실시간 신호를 받아 올 횡단보도를 고른다

이 파일은 계산만 한다. TMAP을 부르는 코드는 여기에 없다.
TMAP에서 받은 자료는 약관에 따라 24시간 넘게 저장해 두고 쓰지 않는다.
"""
import math
from typing import NamedTuple

import runornot
from crosswalks import CrosswalkInfo, to_crosswalk
from geometry import distance_m
from runornot import Crosswalk, Signal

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
    거리가 수가 아닌 선은 0 m로 본다. 좌표가 이상한 점은 빼고 읽는다.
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
        geometry, props = feature.get("geometry") or {}, feature.get("properties") or {}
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
            for point in geometry.get("coordinates") or []:
                try:
                    lng, lat = float(point[0]), float(point[1])
                except (TypeError, ValueError, IndexError):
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

    신호를 알 수 없는 횡단보도가 있으면 기다리는 시간이 빠진 채로 계산된다.
    그 수가 0이 아니면 답이 실제보다 빠르게 나올 수 있으므로, 부르는 쪽이 그것을 알려야 한다.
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


def realtime_targets(
    route: WalkRoute, infos: list[CrosswalkInfo], min_red_sec: float | None = None
) -> list[CrosswalkInfo]:
    """걷는 길 위의 횡단보도 가운데 실시간 신호를 받아 올 것을 고른다.

    빨강 시간이 min_red_sec보다 긴 횡단보도만 고른다. 주지 않으면 설정값 runornot.REALTIME_RED_SEC을 쓴다.
    빨강이 짧은 곳은 "0초 ~ 빨강 시간"으로 두어도 답이 크게 달라지지 않고, 실시간 신호는 하루에 받을 수 있는 횟수가 정해져 있어서다.
    같은 횡단보도가 두 번 나오면 한 번만 넣는다.
    """
    if min_red_sec is None:
        min_red_sec = runornot.REALTIME_RED_SEC
    targets: list[CrosswalkInfo] = []
    for crossing in route.crossings:
        info = match_crossing(crossing, infos)
        if info is not None and info.red_sec is not None and info.red_sec > min_red_sec and info not in targets:
            targets.append(info)
    return targets
