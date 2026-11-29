"""달릴지 말지 — 정류소까지 걸어도 되는지, 뛰어야 하는지, 못 타는지를 계산한다.

계산만 하는 함수들이다. 서울시 API나 브라우저를 부르지 않는다.
값을 받아서 값을 돌려주기 때문에 pytest로 확인할 수 있다.

    버스가 오는 시간   서울시 도착 예측. 버스가 한 정거장 앞이면 eta_one_stop_away()
    내가 닿는 시간     times_by_speed() — 속도마다 time_to_stop()을 구해 하나씩 고른다
                       time_to_stop() = 건물 나오는 시간 + 걷는 길 ÷ 속도 + 횡단보도 대기
    판정               decide() — 느린 속도부터 맞춰 봐서 버스보다 먼저 닿는 첫 속도
    알리는 말          message()

노선과 정류소를 고정하지 않고 값으로 받는다.

잘못된 값을 다루는 방식:
    바깥에서 온 자료(정류소 응답, 버스 위치)가 이상하면   그 줄만 건너뛰거나 "쓸 수 없다"고 답한다
    계산할 수 없는 값(속도 0, 신호 주기 0 등)이 들어오면   ValueError를 낸다. 틀린 답을 조용히 내지 않는다
"""
import math
from typing import NamedTuple

from geometry import distance_m

# ---------------------------------------------------------------- 설정값
# 모두 임시 값이다. 숭실대 일대에서 시연해 보고 고친다. 고칠 값은 이 묶음에만 있다.
SPEEDS_MPS = {"walk": 1.2, "run": 2.2, "sprint": 3.5}  # 걷기·뛰기·전속력의 기준 속도(m/s). 조금 느리게 잡았다
MARGIN_SEC = 30.0         # 버스가 예측보다 일찍 올 때를 대비해 두는 여유(초)
MAX_DATA_AGE_SEC = 60.0   # 버스 위치가 이보다 오래됐으면 계산에 쓰지 않는다(초)
REALTIME_RED_SEC = 60.0   # 빨강이 이보다 긴 횡단보도만 실시간 신호를 받는다(초)
WAIT_POLICY = "worst"     # 걸리는 시간이 범위일 때 판정에 쓸 값. "worst"(가장 길 때) 또는 "middle"(가운데)
SIGNAL_TOLERANCE_SEC = 2.0  # 실시간 신호의 남은 시간이 자료의 길이보다 이만큼까지 길어도 같은 구간으로 본다(초)

ORDER = ("walk", "run", "sprint")  # 느린 속도부터
ANSWERS = {
    "walk": "걸어도 됩니다",
    "run": "뛰면 탑니다",
    "sprint": "전속력으로 뛰어야 합니다",
    "miss": "못 탑니다",
}


def _is_number(value) -> bool:
    """셈에 쓸 수 있는 수인가. None, 글자, nan, 무한대는 아니다."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


# ---------------------------------------------------------------- 1. 정류소 목록
class Stop(NamedTuple):
    seq: int          # 노선 안의 순번 (1부터)
    stop_id: str      # 정류소 ID. 버스 위치 응답의 nextStId와 같은 값이다
    ars_id: str       # 정류소 번호 (정류소 표지판에 적힌 번호)
    name: str
    lat: float
    lng: float
    direction: str    # 가는 방향의 이름 (예: 753번은 "상도동" 또는 "구산동")
    dist_m: float     # 앞 정류소에서 이 정류소까지의 거리(m)
    speed_kmh: float  # 그 구간의 속도. 서울시가 주는 값이고 호출할 때마다 바뀐다


def parse_stops(items: list[dict]) -> list[Stop]:
    """노선정보조회(getStaionByRoute)의 항목들을 순번 순서의 정류소 목록으로 바꾼다.

    응답의 값은 모두 글자라서 숫자로 바꾼다. (예: "seq": "52", "gpsY": "37.4953183557")
    항목이 빠졌거나 숫자가 아니거나 좌표가 범위 밖인 줄은 건너뛴다.
    한 줄이 잘못됐다고 목록 전체를 못 쓰게 되지 않게 하려는 것이다.
    """
    stops = []
    for item in items:
        try:
            stop = Stop(
                seq=int(item["seq"]),
                stop_id=str(item["station"]),
                ars_id=str(item["arsId"]),
                name=str(item["stationNm"]),
                lat=float(item["gpsY"]),
                lng=float(item["gpsX"]),
                direction=str(item["direction"]),
                dist_m=float(item["fullSectDist"]),
                speed_kmh=float(item["sectSpd"]),
            )
        except (KeyError, TypeError, ValueError):
            continue
        numbers_ok = all(math.isfinite(v) for v in (stop.lat, stop.lng, stop.dist_m, stop.speed_kmh))
        if numbers_ok and -90 <= stop.lat <= 90 and -180 <= stop.lng <= 180:
            stops.append(stop)
    return sorted(stops, key=lambda s: s.seq)


def find_stop(stops: list[Stop], stop_id: str) -> Stop | None:
    """정류소 ID로 정류소를 찾는다. 없으면 None."""
    for stop in stops:
        if stop.stop_id == str(stop_id):
            return stop
    return None


# ---------------------------------------------------------------- 3·4. 버스 쪽
def exclude_reason(bus: dict, max_age_sec: float | None = None) -> str | None:
    """이 버스를 계산에서 빼야 하면 이유를, 써도 되면 None을 돌려준다.

    bus는 우리 서버(GET /api/buses/{route_id})가 주는 버스 하나다.
    max_age_sec을 주지 않으면 설정값 MAX_DATA_AGE_SEC을 쓴다.
    기점에서 출발을 기다리는 버스는 아직 가려내지 못한다. (도착 API의 응답을 확인한 뒤에 넣는다)
    """
    if max_age_sec is None:
        max_age_sec = MAX_DATA_AGE_SEC
    if not bus.get("isRunning"):
        return "운행 중이 아니다"
    age = bus.get("dataAgeSec")
    if not _is_number(age) or age > max_age_sec:  # 나이를 모르면 쓰지 않는다
        return "위치가 오래됐다"
    return None


def eta_one_stop_away(bus_lat: float, bus_lng: float, stop: Stop, data_age_sec: float) -> float | None:
    """버스가 내 정류소의 바로 앞 구간에 있을 때, 도착까지 남은 시간(초)을 계산한다.

        남은 시간 = 버스에서 정류소까지의 거리 ÷ 구간 속도 − 위치가 찍힌 뒤 지난 시간

    거리는 직선 거리다. 실제 길보다 짧으므로 버스가 조금 일찍 오는 쪽으로 계산된다.
    구간 속도는 km/h로 보고 쓴다. (서울시 응답의 sectSpd. 단위는 문서로 확인하지 못했다)
    구간 속도가 0이거나 좌표·나이가 수가 아니면 계산할 수 없으므로 None을 돌려준다.
    """
    if not all(_is_number(v) for v in (bus_lat, bus_lng, data_age_sec)) or stop.speed_kmh <= 0:
        return None
    speed_mps = stop.speed_kmh / 3.6  # km/h → m/s
    age = max(0.0, data_age_sec)      # 시계가 어긋나 음수가 나와도 버스를 뒤로 보내지 않는다
    remain = distance_m(bus_lat, bus_lng, stop.lat, stop.lng) / speed_mps - age
    return max(0.0, remain)


# ---------------------------------------------------------------- 8. 횡단보도 신호
class Signal(NamedTuple):
    """실시간 신호를 한 번 받은 값."""
    t: float           # 이 값이 찍힌 시각(초). 판정에 쓸 때는 출발한 순간을 0으로 잰다 (4초 전의 값이면 −4)
    is_green: bool
    remain_sec: float  # 그 색이 끝날 때까지 남은 시간


# 한 횡단보도의 신호가 되풀이되는 모양. ((초록, 빨강), (초록, 빨강), ...) 순서대로 한 바퀴다.
# 초록·빨강이 한 쌍으로 되풀이되면 ((22, 34),)처럼 한 쌍만 쓴다.
# 한 바퀴에 초록이 두 번 켜지고 빨강의 길이가 다르면 ((22, 62), (22, 34.5))처럼 쓴다. (숭실대정문에서 실제로 그랬다)
Pattern = tuple[tuple[float, float], ...]


def _check_pattern(pattern: Pattern) -> None:
    if not pattern:
        raise ValueError("신호의 모양이 비어 있다")
    for green_sec, red_sec in pattern:
        if not (_is_number(green_sec) and _is_number(red_sec)) or green_sec <= 0 or red_sec < 0:
            raise ValueError(f"신호 시간이 맞지 않다: 초록 {green_sec}, 빨강 {red_sec}")


def _candidates(is_green: bool, remain_sec: float, pattern: Pattern) -> list[float]:
    """신호가 찍힌 순간이 한 바퀴 안의 어디일 수 있는지를 모두 찾는다. 첫 초록이 켜진 순간을 0으로 잰 시간(초)이다.

    "빨강, 20초 남음"만으로는 긴 빨강의 끝인지 짧은 빨강의 끝인지 알 수 없다. 그래서 가능한 자리를 모두 돌려준다.
    남은 시간이 그 색의 길이보다 길면 그 자리는 아니다. 다만 자료와 실제가 조금 어긋날 수 있어 SIGNAL_TOLERANCE_SEC만큼은 봐준다.
    어느 자리에도 맞지 않으면 그 색이 가장 긴 곳이 막 시작됐다고 본다.
    """
    remain = max(remain_sec, 0.0)
    spots = []
    longest_start, longest = 0.0, -1.0
    start = 0.0
    for green_sec, red_sec in pattern:
        length = green_sec if is_green else red_sec
        end = start + green_sec + (0.0 if is_green else red_sec)
        if remain <= length + SIGNAL_TOLERANCE_SEC:
            spots.append(end - min(remain, length))
        if length > longest:
            longest_start, longest = end - length, length
        start += green_sec + red_sec
    return spots or [longest_start]


def _wait_at(position: float, pattern: Pattern, need: float) -> float:
    """한 바퀴 안의 자리 position에 닿았을 때 기다릴 시간.

    초록이고 건널 시간(need)이 남아 있으면 0, 아니면 다음 초록이 켜질 때까지다.
    """
    cycle = sum(g + r for g, r in pattern)
    p = position % cycle
    start = 0.0
    for green_sec, red_sec in pattern:
        nxt = start + green_sec + red_sec
        if p < nxt:
            local = p - start
            if local < green_sec and green_sec - local >= min(need, green_sec):
                return 0.0
            return nxt - p
        start = nxt
    return 0.0  # 소수 계산의 끝자리 때문에 한 바퀴의 맨 끝에 걸린 경우: 다음 초록이 막 켜진다


def _wait_range(position: float, span: float, pattern: Pattern, need: float) -> tuple[float, float]:
    """position부터 span초 동안의 어느 순간에 닿을 때, 기다릴 시간의 (가장 짧을 때, 가장 길 때).

    양 끝만 보면 가장 나쁜 순간을 놓칠 수 있다. 그 사이에 "건널 수 있는 구간이 끝나는 순간"이 있으면
    그 직후가 가장 길고(그 빨강 + 건너는 시간), 초록이 켜지는 순간이 있으면 가장 짧을 때는 0이다.
    """
    cycle = sum(g + r for g, r in pattern)
    start = position % cycle
    at_start, at_end = _wait_at(start, pattern, need), _wait_at(start + span, pattern, need)
    low, high = min(at_start, at_end), max(at_start, at_end)
    offset = 0.0
    for green_sec, red_sec in pattern:
        close = offset + green_sec - min(need, green_sec)  # 이 초록에서 건널 수 있는 구간이 끝나는 자리
        if (close - start) % cycle < span:
            high = max(high, offset + green_sec + red_sec - close)
        if (offset - start) % cycle <= span:               # 이 초록이 켜지는 자리를 지난다
            low = 0.0
        offset += green_sec + red_sec
    return low, high


def wait_range_in_pattern(
    is_green: bool,
    remain_sec: float,
    pattern: Pattern,
    after_min_sec: float,
    after_max_sec: float,
    need_green_sec: float = 0.0,
) -> tuple[float, float]:
    """신호가 찍힌 뒤 after_min_sec ~ after_max_sec 사이에 횡단보도에 닿을 때, 기다릴 시간의 (가장 짧을 때, 가장 길 때).

    그 횡단보도의 신호가 pattern대로 되풀이된다고 본다. pattern은 횡단보도마다 다르다.

        1. 찍힌 순간이 한 바퀴 안의 어디인지 찾는다 (색과 남은 시간으로)
        2. 닿을 때까지의 시간만큼 앞으로 돌린다
        3. 닿는 순간이 초록이고 건널 시간이 남았으면 0, 아니면 다음 초록이 켜질 때까지를 기다린다

    1번에서 자리가 여러 곳일 수 있다. (예: 빨강이 62초와 34.5초로 번갈아 나오는 곳에서 "빨강, 20초 남음")
    그때는 가능한 자리마다 계산해서 가장 짧은 것과 가장 긴 것을 돌려준다.

    need_green_sec은 건너는 데 필요한 시간이다. 닿았을 때 초록이 이보다 적게 남았으면 다음 초록을 기다린다.
    """
    _check_pattern(pattern)
    if after_max_sec < after_min_sec:
        raise ValueError("닿는 때의 범위가 거꾸로다")
    need = max(need_green_sec, 0.0)
    span = after_max_sec - after_min_sec
    ranges = [_wait_range(spot + after_min_sec, span, pattern, need) for spot in _candidates(is_green, remain_sec, pattern)]
    return min(low for low, _ in ranges), max(high for _, high in ranges)


def wait_range_at_arrival(
    is_green: bool,
    remain_sec: float,
    green_sec: float,
    red_sec: float,
    after_min_sec: float,
    after_max_sec: float,
    need_green_sec: float = 0.0,
) -> tuple[float, float]:
    """wait_range_in_pattern()과 같다. 초록 green_sec초, 빨강 red_sec초가 한 쌍으로 되풀이되는 횡단보도에 쓴다."""
    return wait_range_in_pattern(is_green, remain_sec, ((green_sec, red_sec),), after_min_sec, after_max_sec,
                                 need_green_sec)


def wait_at_arrival(
    is_green: bool,
    remain_sec: float,
    green_sec: float,
    red_sec: float,
    after_sec: float,
    need_green_sec: float = 0.0,
) -> float:
    """신호가 찍힌 뒤 after_sec초에 횡단보도에 닿았을 때 기다릴 시간(초). 초록·빨강이 한 쌍으로 되풀이되는 횡단보도에 쓴다.

        찍힌 순간의 위치 = 초록이면 green_sec − remain_sec, 빨강이면 (green_sec + red_sec) − remain_sec
        닿을 때의 위치   = (찍힌 순간의 위치 + after_sec)를 한 주기로 나눈 나머지
        기다릴 시간      = 닿을 때 초록이고 건널 시간이 남았으면 0, 아니면 다음 초록이 켜질 때까지 남은 시간

    남은 시간이 그 색의 전체 시간보다 길면 그 색이 막 켜진 것으로, 음수이면 0으로 본다.
    """
    low, _ = wait_range_at_arrival(is_green, remain_sec, green_sec, red_sec, after_sec, after_sec, need_green_sec)
    return low


# ---------------------------------------------------------------- 7. 걷는 쪽
def manhattan_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """남북으로 간 거리와 동서로 간 거리를 더한 값(m). 길 찾기가 응답하지 않을 때 대신 쓴다."""
    return distance_m(lat1, lng1, lat2, lng1) + distance_m(lat2, lng1, lat2, lng2)


class Crosswalk(NamedTuple):
    at_m: float       # 출발한 곳에서 이 횡단보도까지 걷는 거리(m)
    green_sec: float  # 초록 시간. 횡단보도마다 다르다
    red_sec: float
    signal: Signal | None = None  # 실시간 신호. t는 출발한 순간을 0으로 잰 시각이다. 없으면 None
    length_m: float = 0.0         # 횡단보도의 길이(m). 건너는 데 필요한 시간을 구할 때 쓴다. 모르면 0
    pattern: Pattern | None = None  # 신호가 되풀이되는 모양을 재서 알고 있으면 넣는다. 없으면 (green_sec, red_sec) 한 쌍으로 본다


def time_to_stop(
    total_m: float,
    speed_mps: float,
    exit_sec: float = 0.0,
    crosswalks: list[Crosswalk] | tuple[Crosswalk, ...] = (),
    cross_speed_mps: float | None = None,
) -> tuple[float, float]:
    """출발해서 정류소에 닿을 때까지 걸리는 시간(초)을 (가장 짧을 때, 가장 길 때)로 돌려준다.

        걸리는 시간 = 건물 나오는 시간 + 걷는 길 ÷ 속도 + 횡단보도마다 기다리는 시간

    횡단보도에서 기다리는 시간:
        실시간 신호가 없으면   0초 ~ 빨강 시간 + 건너는 데 필요한 시간 (빨강이 여러 가지면 가장 긴 것)
                               (언제 닿을지 모르므로 범위로 둔다. 가장 길 때는 초록이
                                건너기에 조금 모자라게 남았을 때다)
        실시간 신호가 있으면   wait_range_in_pattern()으로 계산한 값

    건너는 데 필요한 시간 = 횡단보도의 길이 ÷ 건너는 속도
    건너는 속도(cross_speed_mps)는 따로 주지 않으면 뛰는 속도다. 걸어가던 사람도 초록이
    얼마 안 남았으면 뛰어서 건넌다고 본다. 전속력으로 가는 경우에는 그 속도를 쓴다.
    이 값은 "남은 초록 안에 건널 수 있나"를 볼 때만 쓴다. 걷는 길 전체의 시간은 speed_mps로 구한다.

    횡단보도마다 구한 (가장 짧을 때, 가장 길 때)를 그대로 더한다. 그래서 돌려주는 값은
    "이보다 빠를 수 없다 ~ 이보다 늦을 수 없다"이다. 실제로는 그 안쪽에 들어온다.
    """
    if not _is_number(speed_mps) or speed_mps <= 0:
        raise ValueError(f"속도는 0보다 커야 한다: {speed_mps}")
    if cross_speed_mps is None:
        cross_speed_mps = max(speed_mps, SPEEDS_MPS["run"])
    if not _is_number(cross_speed_mps) or cross_speed_mps <= 0:
        raise ValueError(f"건너는 속도는 0보다 커야 한다: {cross_speed_mps}")
    if not _is_number(total_m) or total_m < 0 or not _is_number(exit_sec) or exit_sec < 0:
        raise ValueError(f"거리와 건물 나오는 시간은 0 이상이어야 한다: {total_m}, {exit_sec}")

    waited_min = waited_max = 0.0
    for c in sorted(crosswalks, key=lambda c: c.at_m):
        if c.at_m < 0 or c.length_m < 0 or c.red_sec < 0:
            raise ValueError(f"횡단보도 값이 맞지 않다: {c}")
        walked = exit_sec + c.at_m / speed_mps  # 기다린 시간을 빼고, 이 횡단보도까지 오는 데 쓴 시간
        need = c.length_m / cross_speed_mps     # 건너는 데 필요한 시간
        pattern = c.pattern or ((c.green_sec, c.red_sec),)
        if c.signal is None:
            greens = [g for g, _ in pattern if g > 0]
            low, high = 0.0, max(r for _, r in pattern) + min(need, min(greens) if greens else 0.0)
        else:
            since = walked - c.signal.t         # 신호가 찍힌 뒤 이 횡단보도에 닿을 때까지 (기다린 시간 빼고)
            low, high = wait_range_in_pattern(
                c.signal.is_green, c.signal.remain_sec, pattern, since + waited_min, since + waited_max, need,
            )
        waited_min += low
        waited_max += high

    moving = exit_sec + total_m / speed_mps
    return moving + waited_min, moving + waited_max


# ---------------------------------------------------------------- 9·10. 판정과 알리는 말
def pick_time(time_range: tuple[float, float], policy: str | None = None) -> float:
    """time_to_stop()이 돌려준 (가장 짧을 때, 가장 길 때)에서 판정에 쓸 값 하나를 고른다.

        "worst"    가장 길 때. 신호마다 가장 오래 기다린다고 본다. 답이 조심스러운 쪽으로 나온다
        "middle"   둘의 가운데

    policy를 주지 않으면 설정값 WAIT_POLICY를 쓴다.
    """
    if policy is None:
        policy = WAIT_POLICY
    low, high = time_range
    if policy == "worst":
        return high
    if policy == "middle":
        return (low + high) / 2
    raise ValueError(f"모르는 방식: {policy}")


def times_by_speed(
    total_m: float,
    exit_sec: float = 0.0,
    crosswalks: list[Crosswalk] | tuple[Crosswalk, ...] = (),
    policy: str | None = None,
) -> dict[str, float]:
    """걷기·뛰기·전속력마다 정류소에 닿는 시간(초)을 구한다. decide()에 그대로 넣는 값이다.

    속도는 설정값 SPEEDS_MPS를, 범위에서 고르는 방식은 pick_time()을 쓴다.
    """
    return {
        name: pick_time(time_to_stop(total_m, SPEEDS_MPS[name], exit_sec, crosswalks), policy)
        for name in ORDER
    }


def decide(bus_eta_sec: float, my_sec: dict[str, float], margin_sec: float | None = None) -> str:
    """느린 속도부터 맞춰 봐서, 버스보다 먼저 닿는 첫 속도를 답으로 한다.

        탈 수 있다 = 내가 닿는 시간 <= 버스가 오는 시간 − 여유

    my_sec은 속도마다 내가 닿는 시간(초)이다. {"walk": ..., "run": ..., "sprint": ...}
    margin_sec을 주지 않으면 설정값 MARGIN_SEC을 쓴다.
    답은 "walk", "run", "sprint", "miss" 가운데 하나다.
    버스가 오는 시간을 모르면(수가 아니면) 판정할 수 없으므로 ValueError를 낸다.
    "못 탑니다"와 "모른다"는 다른 답이라서 섞지 않는다.
    """
    if margin_sec is None:
        margin_sec = MARGIN_SEC
    if not _is_number(bus_eta_sec):
        raise ValueError(f"버스가 오는 시간을 모른다: {bus_eta_sec}")
    for speed in ORDER:
        if my_sec[speed] <= bus_eta_sec - margin_sec:
            return speed
    return "miss"


def message(answer: str, next_bus_sec: float | None = None) -> str:
    """알려 줄 짧은 말을 만든다. 걸어도 되는 경우가 아니면 다음 버스까지의 시간을 붙인다.

    다음 버스를 모르면(없거나 수가 아니거나 음수이면) 답만 말한다.
    """
    text = ANSWERS[answer] + "."
    if answer == "walk" or not _is_number(next_bus_sec) or next_bus_sec < 0:
        return text
    minutes = int(next_bus_sec // 60)
    if minutes < 1:
        return f"{text} 다음 버스는 곧 옵니다."
    return f"{text} 다음 버스는 {minutes}분 뒤입니다."
