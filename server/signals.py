"""실시간 보행 신호(서울 T Data의 C-ITS 신호정보 및 잔여시간)를 계산에 쓸 수 있는 꼴로 바꾼다.

    pedestrian_readings()   응답 한 줄 → 방향마다의 보행 신호
    pick_for_crossing()     응답 한 줄 + 내가 건너는 자리 → 그 횡단보도의 (방향 이름, 보행 신호)
    names_for_crossing()    방향 이름들 가운데 내가 건너는 횡단보도의 것 (실시간 값이 없을 때도 쓴다)
    signal_for_crossing()   위와 같되 보행 신호만
    patterns_by_direction() 여러 번 받은 응답 → 방향 이름마다의 모양
    parse_pedestrian()      응답 한 줄 → 보행 신호가 하나뿐인 교차로의 신호 한 번
    measure_pattern()       여러 번 받은 값 → 그 횡단보도의 신호가 되풀이되는 모양 (Pattern)
    load_intersections()    신호 교차로의 목록을 파일에서 읽는다
    nearest_intersection()  어떤 좌표에서 가장 가까운 신호 교차로

이 파일은 계산만 한다. T Data를 부르는 코드는 여기에 없다.

응답의 모양 (2026-11-28~29에 실제 응답으로 확인했다):
    trsmUtcTime        이 값이 만들어진 시각. UTC, 밀리초
    ntPdsgStatNm       북쪽 보행 신호의 상태. 앞의 두 글자가 방향이다 (nt 북, et 동, st 남, wt 서, ne, se, sw, nw)
    ntPdsgRmdrCs       그 상태가 끝날 때까지 남은 시간. 0.1초 단위
상태는 세 가지다.
    stop-And-Remain                빨강
    protected-Movement-Allowed     초록
    permissive-Movement-Allowed    깜빡이는 초록
초록과 깜빡이는 초록의 남은 시간은 둘 다 "초록 전체가 끝나는 시각"을 가리킨다. 그래서 둘을 초록으로 묶는다.

제공 기관은 이 값이 실제와 다를 수 있으니 참고용이라고 밝혔다.
"""
import csv
import math
from typing import NamedTuple

from geometry import bearing_deg, distance_m
from runornot import Pattern, Signal

# ---------------------------------------------------------------- 설정값
MAX_SIGNAL_AGE_SEC = 60.0  # 만들어진 지 이보다 오래된 값은 멈춘 자료로 보고 버린다 (몇 달 전에 멈춘 교차로가 있었다)
MIN_REMAIN_SEC = 2.0       # 남은 시간이 이보다 짧은 값은 믿지 않는다 (아래 pedestrian_readings의 설명)
MAX_REMAIN_SEC = 600.0     # 남은 시간이 이보다 길면 값이 아니라 "모른다"는 표시다 (3600.1초로 오는 교차로가 있었다)
AGREE_SEC = 1.5            # 방향마다의 남은 시간이 이 안에서 같으면 같은 신호로 본다
MIN_OFFSET_M = 5.0         # 건너는 자리가 교차로 가운데에서 이보다 가까우면 어느 갈래인지 가릴 수 없다
MAX_TURN_DEG = 45.0        # 방향을 고를 때 허용하는 각도 차이
PATTERN_TOLERANCE_SEC = 3.0  # 되풀이되는지 볼 때, 길이가 이만큼까지 달라도 같은 것으로 본다

GREEN_WORD = "Movement-Allowed"  # 초록과 깜빡이는 초록의 상태 이름에 모두 들어 있는 말
PEDESTRIAN_REMAIN = "PdsgRmdrCs"
PEDESTRIAN_STATUS = "PdsgStatNm"

# 방향 이름과 그 방향의 방위각(북쪽 0, 시계 방향)
DIRECTIONS = {"nt": 0, "ne": 45, "et": 90, "se": 135, "st": 180, "sw": 225, "wt": 270, "nw": 315}


def _number(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


# ---------------------------------------------------------------- 응답 한 줄 읽기
def pedestrian_readings(
    row: dict, now: float, max_age_sec: float | None = None, min_remain_sec: float | None = None
) -> dict[str, Signal]:
    """T Data 응답의 한 줄에서 방향마다의 보행 신호를 읽는다. {"nt": Signal, "st": Signal, ...}

    now는 지금 시각(에포크 초)이다. 돌려주는 Signal의 t는 값이 만들어진 시각(에포크 초)이다.
    계산에 넣을 때는 relative_to()로 "출발한 순간을 0으로 잰 시각"으로 바꾼다.

    쓸 수 없는 값은 뺀다. 하나도 남지 않으면 빈 것을 돌려준다.
        만들어진 시각이 없거나, 지금보다 MAX_SIGNAL_AGE_SEC 넘게 오래됐다   멈춘 자료다. 전부 버린다
        남은 시간이 MAX_REMAIN_SEC보다 길다   값이 아니라 "모른다"는 표시다 (3600.1초로 왔다)
        남은 시간이 MIN_REMAIN_SEC보다 짧다   색이 바뀌는 순간에는 상태가 먼저 바뀌고 남은 시간이 뒤따라 바뀌는 것을 봤다.
                                              "빨강, 0.5초 남음"으로 왔는데 실제로는 빨강이 막 켜져 34초가 남은 경우였다.
                                              그래서 이런 값은 버린다. 서버는 버려진 값이 하나라도 있으면 2.5초 뒤에
                                              한 번 더 받는다. (runornot_api.usable_signal, any_dropped)
    """
    if max_age_sec is None:
        max_age_sec = MAX_SIGNAL_AGE_SEC
    if min_remain_sec is None:
        min_remain_sec = MIN_REMAIN_SEC
    if not isinstance(row, dict):
        return {}
    stamped_ms = _number(row.get("trsmUtcTime"))
    if stamped_ms is None:
        return {}
    stamped = stamped_ms / 1000
    if now - stamped > max_age_sec:
        return {}

    readings = {}
    for key, value in row.items():
        if not key.endswith(PEDESTRIAN_REMAIN):
            continue
        code = key[: -len(PEDESTRIAN_REMAIN)]
        remain_tenths = _number(value)
        status = row.get(code + PEDESTRIAN_STATUS)
        if code not in DIRECTIONS or remain_tenths is None or not isinstance(status, str) or not status:
            continue
        remain_sec = remain_tenths / 10
        if min_remain_sec <= remain_sec <= MAX_REMAIN_SEC:
            readings[code] = Signal(t=stamped, is_green=GREEN_WORD in status, remain_sec=remain_sec)
    return readings


def _all_agree(readings: dict[str, Signal]) -> bool:
    values = list(readings.values())
    return all(v.is_green == values[0].is_green and abs(v.remain_sec - values[0].remain_sec) <= AGREE_SEC
               for v in values[1:])


def any_dropped(row: dict, now: float) -> bool:
    """방향마다의 값 가운데, 남은 시간이 너무 짧아 버려진 것이 하나라도 있는가.

    버려진 것이 내가 건널 방향일 수 있다. 그래서 서버는 이럴 때 잠깐 뒤에 다시 받는다.
    """
    return len(pedestrian_readings(row, now, min_remain_sec=0.0)) > len(pedestrian_readings(row, now))


def parse_pedestrian(
    row: dict, now: float, max_age_sec: float | None = None, min_remain_sec: float | None = None
) -> Signal | None:
    """보행 신호가 하나뿐인 교차로의 신호를 읽는다. 방향마다 값이 다르면 None.

    방향이 여러 개여도 값이 모두 같으면 신호가 하나인 것이다. (숭실대정문은 북·남 두 방향이 같은 값으로 온다)
    값이 다른 교차로는 내가 어디를 건너는지 알아야 고를 수 있다. 그때는 pick_for_crossing()을 쓴다.
    "모두 같다"는 버려진 값까지 놓고 본다. 한 방향이 버려져 하나만 남았다고 신호가 하나인 교차로가 되는 것은 아니다.
    """
    readings = pedestrian_readings(row, now, max_age_sec, min_remain_sec)
    everything = pedestrian_readings(row, now, max_age_sec, 0.0)
    if not readings or len(readings) != len(everything) or not _all_agree(everything):
        return None
    return next(iter(readings.values()))


def _angle_between(a: float, b: float) -> float:
    """두 방위각이 벌어진 정도(0 ~ 180도)."""
    return abs((a - b + 180) % 360 - 180)


def _name_bearings(center_lat: float, center_lng: float, path) -> list[float]:
    """이 횡단보도의 신호 이름이 가리킬 수 있는 방위각들. 하나면 정해진 것이고, 둘이면 어느 쪽인지 모르는 것이다.

    T Data의 방향 이름은 두 가지를 따른다. (crossing_direction()의 설명)
        이름은 걷는 방향과 나란하다          남북으로 걷는 횡단보도는 북 아니면 남
        둘 가운데 어느 쪽인지는 갈래가 정한다  갈래의 방향에서 시계 방향으로 90도 돈 쪽
    """
    if not path:
        return []
    first, last = path[0], path[-1]
    mid_lat, mid_lng = (first[0] + last[0]) / 2, (first[1] + last[1]) / 2
    walking = bearing_deg(first[0], first[1], last[0], last[1]) if first != last else None
    if distance_m(center_lat, center_lng, mid_lat, mid_lng) < MIN_OFFSET_M:
        # 교차로 가운데에 있는 횡단보도(길 한가운데의 횡단보도 등): 갈래를 알 수 없다. 걷는 방향의 양쪽이 다 될 수 있다
        return [] if walking is None else [walking, (walking + 180) % 360]
    leg = bearing_deg(center_lat, center_lng, mid_lat, mid_lng)  # 교차로 가운데에서 본 횡단보도의 방향 = 갈래의 방향
    wanted = (leg + 90) % 360
    if walking is None:
        return [wanted]
    if _angle_between(walking, wanted) > 90:
        walking = (walking + 180) % 360  # 걷는 방향의 양쪽 가운데 wanted에 가까운 쪽
    if _angle_between(walking, wanted) > MAX_TURN_DEG:
        return []  # 걷는 방향이 갈래와 나란하다. 갈래를 가로지르는 횡단보도가 아니다. 갈래를 잘못 짚은 것이다
    return [walking]


def crossing_direction(
    center_lat: float, center_lng: float, path: tuple[tuple[float, float], ...] | list
) -> str | None:
    """내가 건너는 횡단보도의 보행 신호가 어느 방향 이름으로 오는지 정한다. 가릴 수 없으면 None.

    T Data의 방향 이름은 "횡단보도가 교차로의 어느 갈래에 있는가"를 시계 방향으로 90도 돌린 것이다.

        동쪽 갈래의 횡단보도 → 남(st)      남쪽 갈래 → 서(wt)
        서쪽 갈래의 횡단보도 → 북(nt)      북쪽 갈래 → 동(et)

    문서에서 확인한 뜻이 아니다. 동작구의 교차로에서 실제로 받은 값으로 얻고 확인한 규칙이다. (2026-11-29)
        방향마다 잰 초록 시간을 횡단보도 자료와 맞대어 본 것   다섯 곳
        "동만 온다", "북과 서만 온다" 같은 교차로에서 횡단보도의 자리와 맞대어 본 것   다섯 곳
    네 방향 모두 서로 다른 값이나 자리로 가려 확인했다. 북동·남동 같은 비스듬한 이름은 걷는 방향과
    나란하다는 것까지만 봤다.

    path는 건너는 길의 (위도, 경도)들이다. 이렇게 고른다.

        1. 건너는 길의 가운데가 교차로 가운데에서 어느 쪽인지 본다 = 갈래의 방향
        2. 거기서 시계 방향으로 90도 돌린 방향을 구한다
        3. 횡단보도의 신호 이름은 걷는 방향과 나란하다. (남북으로 걷는 횡단보도는 북 아니면 남)
           그래서 걷는 방향의 양쪽 가운데 2번에 가까운 쪽을 고른다

    3번 덕분에 건너는 자리가 갈래의 한가운데에서 조금 비켜 있어도 이름이 한 칸 어긋나지 않는다.
    (대방천사거리의 동쪽 갈래 횡단보도는 가운데에서 남동쪽에 있었다. 자리만 보면 "남서"가 되지만 남북으로 걷는 횡단보도라 "남"이다)

    가릴 수 없으면 None을 돌려준다.
        건너는 길의 가운데가 교차로 가운데에서 MIN_OFFSET_M보다 가깝다   어느 갈래인지 알 수 없다
        걷는 방향이 갈래의 방향과 나란하다   갈래를 가로지르는 횡단보도가 아니다. 갈래를 잘못 짚은 것이다

    여기서 돌려주는 이름은 여덟 방향 가운데 가장 가까운 것이다. 비스듬히 놓인 교차로는 실제 이름이 한 칸
    옆일 수 있다(30도쯤 돌아앉은 교차로가 "북"으로 왔다). 그래서 신호를 고를 때는 이 이름을 그대로 찾지 않고,
    pick_for_crossing()이 실제로 온 이름들 가운데 방위각이 가장 가까운 것을 고른다.
    """
    bearings = _name_bearings(center_lat, center_lng, path)
    if len(bearings) != 1:
        return None
    return min(DIRECTIONS, key=lambda code: _angle_between(DIRECTIONS[code], bearings[0]))


def names_for_crossing(
    codes, center_lat: float, center_lng: float, path: tuple[tuple[float, float], ...] | list
) -> list[str]:
    """방향 이름들(codes) 가운데 내가 건너는 횡단보도의 신호일 수 있는 것을 고른다. 없으면 빈 목록.

    crossing_direction()의 규칙으로 이 횡단보도의 이름이 가리킬 방위각을 구하고, codes 가운데 방위각이
    가장 가까운 것을 고른다. MAX_TURN_DEG 넘게 벌어지면 고르지 않는다.
    갈래를 알 수 없는 횡단보도(교차로 가운데)는 걷는 방향의 양쪽을 다 보므로 둘이 나올 수 있다.
    """
    codes = [c for c in codes if c in DIRECTIONS]
    found: list[str] = []
    if not codes:
        return found
    for bearing in _name_bearings(center_lat, center_lng, path):
        code = min(codes, key=lambda c: _angle_between(DIRECTIONS[c], bearing))
        if _angle_between(DIRECTIONS[code], bearing) <= MAX_TURN_DEG and code not in found:
            found.append(code)
    return found


def pick_for_crossing(
    row: dict,
    now: float,
    center_lat: float,
    center_lng: float,
    path: tuple[tuple[float, float], ...] | list,
    max_age_sec: float | None = None,
    min_remain_sec: float | None = None,
) -> tuple[str, Signal] | None:
    """T Data 응답의 한 줄에서, 내가 건너는 횡단보도의 (방향 이름, 보행 신호)를 고른다. 고를 수 없으면 None.

    center는 그 신호 교차로의 가운데 좌표, path는 건너는 길의 (위도, 경도)들이다. (걷는 길에서 얻는다)

        방향마다의 값이 모두 같다   신호가 하나다. 그 값을 쓴다
        값이 다르다                 names_for_crossing()으로 이 횡단보도의 방향 이름을 고른다
        갈래를 알 수 없다           (교차로 가운데의 횡단보도) 걷는 방향의 양쪽 이름을 다 본다.
                                    한쪽만 있거나 양쪽의 값이 같으면 그 값을 쓰고, 값이 다르면 쓰지 않는다

    "값이 모두 같은가"와 "어느 이름인가"는 버려진 값까지 놓고 정한다. 그렇게 고른 방향의 값이 버려진 것이면
    (색이 바뀌는 순간이라 믿을 수 없으면) None을 돌려준다. 남아 있는 다른 방향의 값을 대신 쓰지 않는다.

    None이면 그 횡단보도는 실시간 신호 없이 계산한다. (walkroute.crosswalks_with_signals)
    방향 이름은 재 둔 모양을 꺼낼 때 쓴다. (signalstore.get_pattern)
    """
    readings = pedestrian_readings(row, now, max_age_sec, min_remain_sec)
    everything = pedestrian_readings(row, now, max_age_sec, 0.0)
    if not readings:
        return None
    if _all_agree(everything):
        return next(iter(readings.items()))

    names = names_for_crossing(everything, center_lat, center_lng, path)
    if not names or any(name not in readings for name in names):
        return None
    found = {name: readings[name] for name in names}
    if not _all_agree(found):
        return None
    return next(iter(found.items()))


def signal_for_crossing(
    row: dict,
    now: float,
    center_lat: float,
    center_lng: float,
    path: tuple[tuple[float, float], ...] | list,
    max_age_sec: float | None = None,
    min_remain_sec: float | None = None,
) -> Signal | None:
    """pick_for_crossing()과 같되 보행 신호만 돌려준다. 고를 수 없으면 None."""
    picked = pick_for_crossing(row, now, center_lat, center_lng, path, max_age_sec, min_remain_sec)
    return None if picked is None else picked[1]


def relative_to(signal: Signal, departed_at: float) -> Signal:
    """Signal의 시각을 "출발한 순간(에포크 초)을 0으로 잰 시각"으로 바꾼다. 4초 전에 만들어진 값이면 t가 −4가 된다."""
    return signal._replace(t=signal.t - departed_at)


# ---------------------------------------------------------------- 되풀이되는 모양 재기
def phase_lengths(samples: list[Signal]) -> list[tuple[bool, float]] | None:
    """여러 번 받은 값에서, 색마다 켜져 있던 시간을 가는 순서대로 뽑는다. [(초록인가, 길이), ...]

    맨 처음 본 색은 언제 켜졌는지 모르므로 빠진다. 끝나는 시각이 거꾸로 가면(색을 건너뛰었거나 값이 이상하면) None.
    """
    ends: list[tuple[bool, float]] = []  # (색, 그 색이 끝나는 시각). 같은 색이 이어지면 마지막 값만 남긴다
    for s in sorted(samples, key=lambda s: s.t):
        end = (s.is_green, s.t + s.remain_sec)
        if ends and ends[-1][0] == s.is_green:
            ends[-1] = end
        else:
            ends.append(end)
    phases = []
    for (_, before), (is_green, end) in zip(ends, ends[1:]):
        if end <= before:
            return None
        phases.append((is_green, end - before))
    return phases


def measure_pattern(samples: list[Signal], tolerance_sec: float | None = None) -> Pattern | None:
    """한 횡단보도의 실시간 신호를 여러 번 받은 값으로, 신호가 되풀이되는 모양을 잰다.

        어떤 색이 끝나는 시각 = 값이 만들어진 시각 + 남은 시간
        어떤 색이 켜져 있던 시간 = 그 색이 끝나는 시각 − 바로 앞의 색이 끝나는 시각

    이렇게 얻은 길이를 차례로 늘어놓고(빨강 62, 초록 22, 빨강 34.5, 초록 21.5, 빨강 62 …)
    몇 개마다 같은 길이가 다시 나오는지 찾는다. 위의 예는 4개마다 되풀이되므로
    ((초록 22, 빨강 34.5), (초록 21.5, 빨강 62))가 한 바퀴다. 같은 자리의 값이 여러 번 나왔으면 평균을 낸다.

    되풀이되는 것을 한 번이라도 확인하지 못하면 None을 돌려준다. 한 바퀴보다 길게 받아야 한다.
    받아 둔 실제 기록으로 보면 3분으로는 셋 가운데 둘을 못 쟀고, 4분 30초로는 거의 다, 5분으로는 모두 쟀다.
    받는 간격이 초록 시간보다 길면 색 하나를 통째로 건너뛰어도 알 수 없으므로, 간격을 초록 시간보다 짧게 둔다.
    평소 판정에 쓰는 것이 아니다. 횡단보도마다 미리 한 번 재 두는 데 쓴다.
    """
    if tolerance_sec is None:
        tolerance_sec = PATTERN_TOLERANCE_SEC
    phases = phase_lengths(samples)
    if phases is None:
        return None

    for period in range(2, len(phases), 2):  # 초록·빨강이 한 쌍이므로 2개, 4개, 6개 …마다 되풀이되는지 본다
        if all(abs(phases[i][1] - phases[i + period][1]) <= tolerance_sec for i in range(len(phases) - period)):
            first_green = next(i for i in range(period) if phases[i][0])
            lengths = []
            for offset in range(period):
                same = [phases[i][1] for i in range((first_green + offset) % period, len(phases), period)]
                lengths.append(sum(same) / len(same))
            return tuple((lengths[i], lengths[i + 1]) for i in range(0, period, 2))
    return None


def patterns_by_direction(received: list[tuple[float, dict]], tolerance_sec: float | None = None) -> dict[str, Pattern]:
    """한 교차로를 여러 번 받은 응답으로, 방향 이름마다 신호가 되풀이되는 모양을 잰다. {"nt": 모양, "st": 모양, ...}

    received는 (받은 시각(에포크 초), 응답의 한 줄)들이다. 5초쯤의 간격으로 한 바퀴 반 넘게(4~5분) 받은 것을 넣는다.
    모양을 재지 못한 방향은 빠진다. 멈춘 자료나 색이 바뀌는 순간의 값은 pedestrian_readings()가 걸러 낸다.
    """
    series: dict[str, list[Signal]] = {}
    for got, row in received:
        for code, signal in pedestrian_readings(row, got).items():
            series.setdefault(code, []).append(signal)
    result = {}
    for code, samples in series.items():
        pattern = measure_pattern(sorted(set(samples), key=lambda s: s.t), tolerance_sec)
        if pattern is not None:
            result[code] = pattern
    return result


# ---------------------------------------------------------------- 횡단보도와 교차로 잇기
class Intersection(NamedTuple):
    itst_id: str   # T Data의 교차로 번호 (itstId). 신호를 받을 때 이 번호를 넣는다
    name: str
    lat: float
    lng: float


def nearest_intersection(
    lat: float, lng: float, intersections: list[Intersection], max_m: float = 40.0
) -> Intersection | None:
    """(lat, lng)에서 가장 가까운 신호 교차로를 찾는다. max_m 안에 없으면 None.

    횡단보도를 건너는 자리의 좌표를 넣어, 그 횡단보도의 신호를 어느 교차로 번호로 받을지 정한다.
    숭실대정문 교차로는 그 앞 횡단보도에서 약 18 m 떨어져 있었다.
    """
    best, best_m = None, max_m
    for item in intersections:
        d = distance_m(lat, lng, item.lat, item.lng)
        if d <= best_m:
            best, best_m = item, d
    return best


def load_intersections(path: str) -> list[Intersection]:
    """신호 교차로의 목록을 CSV 파일에서 읽는다. 칸 이름은 itstId, itstNm, lat, lon이다. (UTF-8)

    T Data의 "교차로 Map 정보"에서 번호·이름·가운데 좌표만 뽑아 둔 파일이다. 저장소에는 넣지 않는다.
    좌표가 없거나 수가 아닌 줄은 건너뛴다. 필요한 칸이 없는 파일은 다른 자료이므로 ValueError를 낸다.
    """
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = [name for name in ("itstId", "lat", "lon") if name not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"신호 교차로 목록이 아닌 것 같다. 없는 칸: {', '.join(missing)}")
        result = []
        for row in reader:
            lat, lng = _number(row.get("lat")), _number(row.get("lon"))
            if lat is None or lng is None or not (-90 <= lat <= 90 and -180 <= lng <= 180) or not row.get("itstId"):
                continue
            result.append(Intersection(str(row["itstId"]).strip(), str(row.get("itstNm") or "").strip(), lat, lng))
    return result
