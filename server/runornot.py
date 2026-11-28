"""달릴지 말지 — 정류소까지 걸어도 되는지, 뛰어야 하는지, 못 타는지를 계산한다.

계산만 하는 함수들이다. 서울시 API나 브라우저를 부르지 않는다.
값을 받아서 값을 돌려주기 때문에 pytest로 확인할 수 있다.

    버스가 오는 시간   서울시 도착 예측. 버스가 한 정거장 앞이면 eta_one_stop_away()
    내가 닿는 시간     time_to_stop() = 건물 나오는 시간 + 걷는 길 ÷ 속도 + 횡단보도 대기
    판정               decide() — 느린 속도부터 맞춰 봐서 버스보다 먼저 닿는 첫 속도

노선과 정류소를 고정하지 않고 값으로 받는다.
"""
from typing import NamedTuple

from geometry import distance_m

# ---------------------------------------------------------------- 설정값
# 모두 임시 값이다. 숭실대 일대에서 시연해 보고 고친다.
SPEEDS_MPS = {"walk": 1.2, "run": 2.2, "sprint": 3.5}  # 걷기·뛰기·전속력의 기준 속도(m/s). 조금 느리게 잡았다
MARGIN_SEC = 30.0         # 버스가 예측보다 일찍 올 때를 대비해 두는 여유(초)
MAX_DATA_AGE_SEC = 60.0   # 버스 위치가 이보다 오래됐으면 계산에 쓰지 않는다(초)
REALTIME_RED_SEC = 60.0   # 빨강이 이보다 긴 횡단보도만 실시간 신호를 받는다(초)

ORDER = ("walk", "run", "sprint")  # 느린 속도부터
ANSWERS = {
    "walk": "걸어도 됩니다",
    "run": "뛰면 탑니다",
    "sprint": "전속력으로 뛰어야 합니다",
    "miss": "못 탑니다",
}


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
    """
    stops = [
        Stop(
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
        for item in items
    ]
    return sorted(stops, key=lambda s: s.seq)


def find_stop(stops: list[Stop], stop_id: str) -> Stop | None:
    """정류소 ID로 정류소를 찾는다. 없으면 None."""
    for stop in stops:
        if stop.stop_id == str(stop_id):
            return stop
    return None


# ---------------------------------------------------------------- 3·4. 버스 쪽
def exclude_reason(bus: dict, max_age_sec: float = MAX_DATA_AGE_SEC) -> str | None:
    """이 버스를 계산에서 빼야 하면 이유를, 써도 되면 None을 돌려준다.

    bus는 우리 서버(GET /api/buses/{route_id})가 주는 버스 하나다.
    기점에서 출발을 기다리는 버스는 아직 가려내지 못한다. (도착 API의 응답을 확인한 뒤에 넣는다)
    """
    if not bus.get("isRunning"):
        return "운행 중이 아니다"
    age = bus.get("dataAgeSec")
    if age is None or age > max_age_sec:
        return "위치가 오래됐다"
    return None


def eta_one_stop_away(bus_lat: float, bus_lng: float, stop: Stop, data_age_sec: float) -> float | None:
    """버스가 내 정류소의 바로 앞 구간에 있을 때, 도착까지 남은 시간(초)을 계산한다.

        남은 시간 = 버스에서 정류소까지의 거리 ÷ 구간 속도 − 위치가 찍힌 뒤 지난 시간

    거리는 직선 거리다. 실제 길보다 짧으므로 버스가 조금 일찍 오는 쪽으로 계산된다.
    구간 속도가 0이면(기점 등) 계산할 수 없으므로 None을 돌려준다.
    """
    if stop.speed_kmh <= 0:
        return None
    speed_mps = stop.speed_kmh / 3.6  # km/h → m/s
    remain = distance_m(bus_lat, bus_lng, stop.lat, stop.lng) / speed_mps - data_age_sec
    return max(0.0, remain)


# ---------------------------------------------------------------- 7·8. 걷는 쪽
def manhattan_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """남북으로 간 거리와 동서로 간 거리를 더한 값(m). 길 찾기가 응답하지 않을 때 대신 쓴다."""
    return distance_m(lat1, lng1, lat2, lng1) + distance_m(lat2, lng1, lat2, lng2)


def wait_at_arrival(
    is_green: bool, remain_sec: float, green_sec: float, red_sec: float, after_sec: float
) -> float:
    """출발할 때 본 신호로, after_sec초 뒤 횡단보도에 닿았을 때 기다릴 시간(초)을 계산한다.

    신호가 초록 green_sec초, 빨강 red_sec초를 되풀이한다고 본다.

        출발할 때의 위치 = 초록이면 green_sec − remain_sec, 빨강이면 (green_sec + red_sec) − remain_sec
        닿을 때의 위치   = (출발할 때의 위치 + after_sec)를 한 주기로 나눈 나머지
        기다릴 시간      = 닿을 때 초록이면 0, 빨강이면 한 주기가 끝날 때까지 남은 시간

    is_green과 remain_sec은 출발할 때의 신호 색과 그 색이 끝날 때까지 남은 시간이다.
    위치는 초록이 켜진 순간을 0으로 잰 시간이다.
    """
    cycle = green_sec + red_sec
    now = green_sec - remain_sec if is_green else cycle - remain_sec
    arrive = (now + after_sec) % cycle
    return 0.0 if arrive < green_sec else cycle - arrive


class Crosswalk(NamedTuple):
    at_m: float       # 출발한 곳에서 이 횡단보도까지 걷는 거리(m)
    green_sec: float
    red_sec: float
    signal: tuple[bool, float] | None = None  # 출발할 때 받은 실시간 신호 (초록인가, 남은 시간). 없으면 None


def time_to_stop(
    total_m: float, speed_mps: float, exit_sec: float = 0.0, crosswalks: list[Crosswalk] | tuple = ()
) -> tuple[float, float]:
    """출발해서 정류소에 닿을 때까지 걸리는 시간(초)을 (가장 짧을 때, 가장 길 때)로 돌려준다.

        걸리는 시간 = 건물 나오는 시간 + 걷는 길 ÷ 속도 + 횡단보도마다 기다리는 시간

    횡단보도에서 기다리는 시간:
        실시간 신호가 없으면   0초 ~ 빨강 시간 (언제 닿을지 모르므로 범위로 둔다)
        실시간 신호가 있으면   wait_at_arrival()로 계산한 값

    앞의 횡단보도에서 기다린 시간이 범위이면 뒤의 횡단보도에 닿는 시각도 범위가 된다.
    이때는 범위의 양 끝에서만 계산한다. 그 사이의 경우는 따지지 않는다.
    """
    waited_min = waited_max = 0.0
    for c in sorted(crosswalks, key=lambda c: c.at_m):
        walked = exit_sec + c.at_m / speed_mps  # 기다린 시간을 빼고, 이 횡단보도까지 오는 데 쓴 시간
        if c.signal is None:
            low, high = 0.0, c.red_sec
        else:
            is_green, remain_sec = c.signal
            a = wait_at_arrival(is_green, remain_sec, c.green_sec, c.red_sec, walked + waited_min)
            b = wait_at_arrival(is_green, remain_sec, c.green_sec, c.red_sec, walked + waited_max)
            low, high = min(a, b), max(a, b)
        waited_min += low
        waited_max += high

    moving = exit_sec + total_m / speed_mps
    return moving + waited_min, moving + waited_max


# ---------------------------------------------------------------- 9·10. 판정과 알리는 말
def decide(bus_eta_sec: float, my_sec: dict[str, float], margin_sec: float = MARGIN_SEC) -> str:
    """느린 속도부터 맞춰 봐서, 버스보다 먼저 닿는 첫 속도를 답으로 한다.

        탈 수 있다 = 내가 닿는 시간 <= 버스가 오는 시간 − 여유

    my_sec은 속도마다 내가 닿는 시간(초)이다. {"walk": ..., "run": ..., "sprint": ...}
    답은 "walk", "run", "sprint", "miss" 가운데 하나다.
    """
    for speed in ORDER:
        if my_sec[speed] <= bus_eta_sec - margin_sec:
            return speed
    return "miss"


def message(answer: str, next_bus_sec: float | None = None) -> str:
    """알려 줄 짧은 말을 만든다. 걸어도 되는 경우가 아니면 다음 버스까지의 시간을 붙인다."""
    text = ANSWERS[answer] + "."
    if answer == "walk" or next_bus_sec is None:
        return text
    minutes = int(next_bus_sec // 60)
    if minutes < 1:
        return f"{text} 다음 버스는 곧 옵니다."
    return f"{text} 다음 버스는 {minutes}분 뒤입니다."
