"""달릴지 말지 — 정류소까지 걸어도 되는지, 뛰어야 하는지, 못 타는지를 계산한다.

계산만 하는 함수들이다. 서울시 API나 브라우저를 부르지 않는다.
값을 받아서 값을 돌려주기 때문에 pytest로 확인할 수 있다.

    버스가 오는 시간   서울시 도착 예측 (arrivals.py)
    내가 닿는 시간     times_by_speed() — 속도마다 time_to_stop()을 구해 하나씩 고른다
                       time_to_stop() = 건물 나오는 시간 + 걷는 길 ÷ 속도 + 횡단보도 대기
    판정               decide() — 느린 속도부터 맞춰 봐서 버스보다 먼저 닿는 첫 속도.
                       버스가 바로 앞 구간에 들어와 있으면 여유를 더 두고, "못 탑니다"라고 단정하지 않는다
    알리는 말          message()

노선과 정류소를 고정하지 않고 값으로 받는다.

잘못된 값을 다루는 방식:
    바깥에서 온 자료(정류소 응답, 버스 위치)가 이상하면   그 줄만 건너뛰거나 "쓸 수 없다"고 답한다
    계산할 수 없는 값(속도 0, 신호 주기 0 등)이 들어오면   ValueError를 낸다. 틀린 답을 조용히 내지 않는다
"""
import math
from contextvars import ContextVar
from typing import NamedTuple

from geometry import distance_m

# ---------------------------------------------------------------- 설정값
# 모두 임시 값이다. 숭실대 일대에서 시연해 보고 고친다.
# 판정에 쓰는 값은 여기에 있고, 그 밖의 설정값은 그 일을 하는 파일의 맨 위에 있다.
# (도착 예측 arrivals.py, 실시간 신호 signals.py, 재 둔 모양 signalstore.py, 걷는 길 walkroute.py, 서버 runornot_api.py)
SPEEDS_MPS = {"walk": 1.2, "run": 2.2, "sprint": 3.5}  # 걷기·뛰기·전속력의 기준 속도(m/s). 조금 느리게 잡았다

# ---------------------------------------------------------------- 내 속도 (2026-12-04)
# 사람마다 걸음이 다르다. 화면이 걸어가는 동안 GPS로 내 걷기·뛰기 속도를 재어(client/src/mypace.js) 요청 머리에
# "X-My-Speeds: walk=1.35,run=2.60"으로 보내면, 그 요청 동안만 기준 속도 대신 쓴다 (main.py의 미들웨어가 넣는다).
# 서버는 이 값을 저장하지 않는다. 엉뚱한 값은 MY_SPEED_RANGE로 자르고, 전속력은 내 뛰기보다 MY_SPRINT_OVER_RUN배 이상.
MY_SPEED_RANGE = {"walk": (0.7, 1.9), "run": (1.6, 4.5)}
MY_SPRINT_OVER_RUN = 1.25
_my_speeds: ContextVar[dict | None] = ContextVar("my_speeds", default=None)


def parse_my_speeds(text: str | None) -> dict | None:
    """"walk=1.35,run=2.6" → {"walk": 1.35, "run": 2.6, "sprint": ...}. 읽을 것이 없으면 None."""
    got = {}
    for part in str(text or "").split(",")[:4]:
        name, _, value = part.partition("=")
        name = name.strip()
        if name not in MY_SPEED_RANGE:
            continue
        try:
            v = float(value)
        except ValueError:
            continue
        if not math.isfinite(v):
            continue
        lo, hi = MY_SPEED_RANGE[name]
        got[name] = min(hi, max(lo, v))
    if not got:
        return None
    run = got.get("run", SPEEDS_MPS["run"])
    got["sprint"] = max(SPEEDS_MPS["sprint"], run * MY_SPRINT_OVER_RUN)
    return got


def use_my_speeds(speeds: dict | None):
    """이 요청 동안 쓸 내 속도. 돌려준 토큰으로 _my_speeds.reset 하면 되돌린다."""
    return _my_speeds.set(speeds)


def speed(name: str) -> float:
    """걷기·뛰기·전속력의 속도(m/s). 내 속도가 왔으면 그것, 아니면 기준 속도 SPEEDS_MPS."""
    mine = _my_speeds.get()
    if mine and name in mine:
        return mine[name]
    return SPEEDS_MPS[name]
MARGIN_SEC = 30.0         # 버스가 예측보다 일찍 올 때를 대비해 두는 여유(초)
AT_STOP_M = 20.0          # 정류소에서 이만큼 안이면 이미 정류소에 있다 (뛸 일이 없다. decide()의 at_stop)
AT_STOP_HEADLINE = "정류장에서 기다리세요"
LAST_SECTION_EXTRA_SEC = 30.0  # 버스가 내 정류소의 바로 앞 구간에 있을 때 더 두는 여유(초). decide()를 볼 것
MAX_WALK_M = 3000.0      # 정류소가 이보다 멀면(남북 + 동서 거리, m) 계산하지 않고 "너무 멀어요"라고 답한다
UNKNOWN_SIGNAL_WAIT_SEC = 30.0  # 신호를 알 수 없는 횡단보도 한 곳마다 기다린다고 보는 시간(초). 0초로 두면 답이 실제보다 빠르게 나온다
WAIT_POLICY = "worst"     # 걸리는 시간이 범위일 때 판정에 쓸 값. "worst"(가장 길 때) 또는 "middle"(가운데)
SIGNAL_TOLERANCE_SEC = 2.0  # 실시간 신호의 남은 시간이 자료의 길이보다 이만큼까지 길어도 같은 구간으로 본다(초)

ORDER = ("walk", "run", "sprint")  # 느린 속도부터
# 답마다 화면에 크게 쓰는 한마디. 무엇을 하라는 말로 쓴다. 급할 때는 설명("뛰면 탑니다")보다 지시("뛰세요")가 빨리 읽힌다.
# 할 일이 같은 답은 한마디도 같다. (sprint와 tight는 둘 다 전력으로 달린다. unlikely와 miss는 둘 다 다음 버스를 탄다)
ANSWERS = {
    "walk": "걸으세요",
    "run": "뛰세요",
    "sprint": "전속력으로 달리세요",
    "tight": "전속력으로 달리세요",    # 버스가 바로 앞 구간에 있고 확실하지 않을 때. decide()를 볼 것
    "unlikely": "다음 버스를 타세요",  # 버스가 바로 앞 구간에 있을 때의 "못 탄다". 틀릴 수 있다
    "miss": "다음 버스를 타세요",
    "unknown": "버스 정보가 없어요",   # 버스가 오는 시간을 모를 때. decide()가 내는 답은 아니다
    "far": "정류소가 너무 멀어요",     # 걸어갈 거리가 아닐 때. 서버가 계산하기 전에 가려낸다 (MAX_WALK_M)
}
# 한마디만으로는 모자랄 때 그 아래에 덧붙이는 말
NOTES = {
    "tight": "놓칠 수도 있어요",
    "unlikely": "이번 버스는 어려워요",
    "unknown": "잠시 뒤에 다시 눌러 주세요",
}


def _is_number(value) -> bool:
    """셈에 쓸 수 있는 수인가. None, 글자, nan, 무한대는 아니다."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


# ---------------------------------------------------------------- 1. 정류소 목록
class Stop(NamedTuple):
    seq: int          # 노선 안의 순번 (1부터)
    stop_id: str      # 정류소 ID. 도착 예측의 stId, 버스 위치 응답의 lastStnId와 같은 종류의 값이다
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
        cross_speed_mps = max(speed_mps, speed("run"))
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

    속도는 speed()(내 속도가 왔으면 그것, 아니면 SPEEDS_MPS)를, 범위에서 고르는 방식은 pick_time()을 쓴다.
    """
    return {
        name: pick_time(time_to_stop(total_m, speed(name), exit_sec, crosswalks), policy)
        for name in ORDER
    }


def decide(
    bus_eta_sec: float, my_sec: dict[str, float], margin_sec: float | None = None, in_last_section: bool = False,
    at_stop: bool = False,
) -> str:
    """느린 속도부터 맞춰 봐서, 버스보다 먼저 닿는 첫 속도를 답으로 한다.

        탈 수 있다 = 내가 닿는 시간 <= 버스가 오는 시간 − 여유

    my_sec은 속도마다 내가 닿는 시간(초)이다. {"walk": ..., "run": ..., "sprint": ...}
    margin_sec을 주지 않으면 설정값 MARGIN_SEC을 쓴다.
    답은 "walk", "run", "sprint", "miss" 가운데 하나다.
    버스가 오는 시간을 모르면(수가 아니면) 판정할 수 없으므로 ValueError를 낸다.
    "못 탑니다"와 "모른다"는 다른 답이라서 섞지 않는다.

    in_last_section은 버스가 내 정류소의 바로 앞 구간에 들어와 있는가다. (arrivals.Arrival.in_last_section)
    그때는 도착 예측을 덜 믿고, 답을 이렇게 바꾼다.

        내가 닿는 시간 <= 버스 − 여유 − LAST_SECTION_EXTRA_SEC   → 그 속도 ("walk", "run", "sprint")
        전속력으로 닿는 시간 <= 버스 (여유 없이)                 → "tight"     전속력으로 달리세요 · 놓칠 수도 있어요
        그보다도 느리다                                         → "unlikely"  다음 버스를 타세요 · 이번 버스는 어려워요

    이렇게 하는 까닭 (2026-11-29(일) 16시에 753번을 16분 동안 20초마다 받아, 실제 도착 84번과 견줬다. 바로 앞 구간의 437줄):
        바로 앞 구간에서는 안내가 거의 "곧 도착"(339줄)이고, 버스가 "예측 − 여유 30초"보다 먼저 온 것이 88줄(20%)이었다.
        그래서 "탈 수 있다"는 여유를 더 두고 말한다. 여유를 30초 더 두면 틀린 "탈 수 있다"가 7%에서 1%로 준다.
        반대로 버스는 예측보다 늦게도 온다. 정류소나 신호에 오래 서면 열 번에 한 번은 79초 넘게 늦었다.
        그래서 못 닿을 것 같아도 "못 탑니다"라고 단정하지 않는다. 이 답은 넷에 한 번(27%) 틀렸다.
        두 실수는 방향이 반대라서, 그 사이를 "tight"로 따로 둔다. 그 가운데 73%는 실제로 탈 수 있었다.
        (내가 닿는 시간을 10~120초로 고루 넣어 본 비율이다. 하루치, 한 노선, 한 시간대의 기록이다)

    버스 위치로 남은 시간을 직접 계산하는 방법(버스에서 정류소까지의 거리 ÷ 구간 속도, 이슈의 3번)은 만들어서 견줘 본 뒤 뺐다.
        서울시가 주는 구간 속도(sectSpd)는 버스가 실제로 달린 속도의 2.3배였다. (35 대 13.9 km/h. 서는 시간이 들어 있지 않다)
        그 계산은 실제보다 가운데값으로 38초 일렀고, 607 m 구간을 43초로 셈한 곳도 있었다. (실제로는 2분 넘게 걸렸다)
        도착 예측과 견줘 이른 쪽을 쓰게 해도, 위의 "여유를 30초 더 둔다"와 결과가 같았다.
    """
    if margin_sec is None:
        margin_sec = MARGIN_SEC
    if not _is_number(bus_eta_sec):
        raise ValueError(f"버스가 오는 시간을 모른다: {bus_eta_sec}")
    # 이미 정류소에 있다(AT_STOP_M 안): 버스가 와서 선다. 여유·걷는 시간과 견주면 곧 오는 버스에 "뛰세요"가 나왔다
    # (2026-12-04 상도역 정류장 바로 옆에서 "뛰세요 · 버스 1분 뒤")
    if at_stop:
        return "walk"
    extra = LAST_SECTION_EXTRA_SEC if in_last_section else 0.0
    for speed in ORDER:
        if my_sec[speed] <= bus_eta_sec - margin_sec - extra:
            return speed
    if in_last_section:
        return "tight" if my_sec["sprint"] <= bus_eta_sec else "unlikely"
    return "miss"


def _when(seconds) -> str | None:
    """남은 시간을 "곧 도착" 또는 "N분 뒤"로 말한다. 모르면(없거나 수가 아니거나 음수이면) None."""
    if not _is_number(seconds) or seconds < 0:
        return None
    minutes = int(seconds // 60)
    return "곧 도착" if minutes < 1 else f"{minutes}분 뒤"


def headline(answer: str, at_stop: bool = False) -> str:
    """답을 화면에 크게 쓰는 한마디. "뛰세요". 정류소에 있으면(at_stop) "정류장에서 기다리세요"."""
    return AT_STOP_HEADLINE if at_stop and answer == "walk" else ANSWERS[answer]


def detail_parts(answer: str, next_bus_sec: float | None = None, bus_eta_sec: float | None = None) -> list[str]:
    """한마디 아래에 쓰는 짧은 말들을 순서대로 돌려준다. ["버스 3분 뒤", "다음 버스 9분 뒤"]

        이번 버스가 언제 오는지   탈 수 있거나 아슬아슬할 때. (walk, run, sprint, tight, unlikely)
                                  "다음 버스를 타세요"만 들으면 이번 버스가 얼마나 가까운지 알 수 없어서 unlikely에도 넣는다
        덧붙이는 말               NOTES에 있는 답만
        다음 버스가 언제 오는지   걸어도 될 때만 뺀다. 뛸지, 다음 버스를 기다릴지를 고를 수 있게 하려는 것이다
    시간을 모르면 그 말은 뺀다.
    """
    parts = []
    if answer in ("walk", "run", "sprint", "tight", "unlikely"):
        when = _when(bus_eta_sec)
        if when is not None:
            parts.append(f"버스 {when}")
    if answer in NOTES:
        parts.append(NOTES[answer])
    if answer not in ("walk", "unknown"):
        when = _when(next_bus_sec)
        if when is not None:
            parts.append(f"다음 버스 {when}")
    return parts


# 소리로 알릴 때 쓰는 문장. 화면의 짧은 말("버스 3분 뒤")과 달리 끝까지 말하는 문장이다 (합니다체).
SPOKEN_NOTES = {
    "tight": "놓칠 수도 있습니다.",
    "unlikely": "이번 버스는 어렵습니다.",
    "unknown": "잠시 뒤에 다시 눌러 주세요.",
}


def arrives(seconds, subject: str = "버스는") -> str | None:
    """남은 시간을 문장으로. "버스는 3분 뒤 도착합니다." / 1분이 안 되면 "버스가 곧 도착합니다." 모르면 None.

    subject는 "버스는" 또는 "다음 버스는"처럼 말의 첫머리다. 곧 도착할 때는 "는"을 "가"로 바꾼다.
    """
    when = _when(seconds)
    if when is None:
        return None
    if when == "곧 도착":
        return f"{subject[:-1]}가 곧 도착합니다."
    return f"{subject} {when} 도착합니다."


def message(answer: str, next_bus_sec: float | None = None, bus_eta_sec: float | None = None, at_stop: bool = False) -> str:
    """소리와 알림으로 알릴 말. 화면에 쓰는 것과 같은 내용을 문장으로 말한다.
        "뛰세요. 버스는 3분 뒤 도착합니다. 다음 버스는 9분 뒤 도착합니다."
    어떤 말을 넣는지는 detail_parts()와 같다 (이번 버스, 덧붙이는 말, 다음 버스).
    """
    parts = [headline(answer, at_stop) + "."]
    if answer in ("walk", "run", "sprint", "tight", "unlikely"):
        said = arrives(bus_eta_sec, "버스는")
        if said:
            parts.append(said)
    if answer in SPOKEN_NOTES:
        parts.append(SPOKEN_NOTES[answer])
    if answer not in ("walk", "unknown"):
        said = arrives(next_bus_sec, "다음 버스는")
        if said:
            parts.append(said)
    return " ".join(parts)