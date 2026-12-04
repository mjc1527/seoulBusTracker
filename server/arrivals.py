"""서울시의 도착 예측(버스도착정보조회)을 읽어서, 내 정류소에 오는 버스가 몇 초 뒤에 오는지를 얻는다.

    find_stop_item()    응답에서 내 정류소의 줄을 찾는다
    parse_arrivals()    그 줄에서 이번 버스와 다음 버스의 도착 예측을 읽는다
    coming_buses()      위 둘을 이어, 내 정류소에 오고 있는 버스들을 가까운 순서로 돌려준다
    bus_times()         그 가운데 시간만. (이번 버스가 오는 시간, 다음 버스가 오는 시간)

이 파일은 계산만 한다. 서울시 API를 부르는 코드는 여기에 없다.

응답의 모양 (2026-11-29에 753번의 실제 응답으로 확인했다. getArrInfoByRouteAll):
    정류소마다 한 줄이 온다. 그 정류소에 오는 버스 두 대의 값이 이름 끝의 1과 2로 나뉘어 있다.
    stId · arsId · staOrd    정류소 ID · 정류소 번호 · 노선 안의 순번
    arrmsg1                  사람이 읽는 안내. "7분50초후[3번째 전]", "곧 도착", "출발대기", "회차대기"
    traTime1                 도착까지 남은 시간(초). 위 안내의 시간과 거의 같다 (83줄에서 가장 큰 차이 47초)
    exps1 · kals1 · neus1    다른 방식으로 구한 남은 시간(초). 서로 수십 초에서 2분쯤 다르다
    vehId1                   그 버스의 차량 ID. 버스 위치 응답의 vehId와 같은 값이다. 버스가 없으면 "0"
    isLast1                  막차이면 "1"
    mkTm                     이 값이 만들어진 시각. "2026-11-29 13:22:07.0" (한국 시각)
"""
import math
import re
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

KST = timezone(timedelta(hours=9))

# ---------------------------------------------------------------- 설정값
WAITING_WORDS = ("출발대기", "회차대기", "운행종료")  # 안내에 이 말이 있으면 아직 오고 있는 버스가 아니다
MAX_ARRIVAL_AGE_SEC = 120.0  # 만들어진 지 이보다 오래된 예측은 쓰지 않는다

_STOPS_AWAY = re.compile(r"\[(\d+)번째 전\]")


class Arrival(NamedTuple):
    veh_id: str             # 차량 ID
    eta_sec: float          # 지금부터 도착까지 남은 시간(초). 만들어진 뒤 지난 시간을 뺀 값이다
    stops_away: int | None  # 몇 정거장 앞에 있는가. 안내에 없으면 None
    message: str            # 서울시가 준 안내 그대로
    is_last: bool           # 막차인가

    @property
    def in_last_section(self) -> bool:
        """버스가 내 정류소의 바로 앞 구간(앞 정류소와 내 정류소 사이)에 들어와 있는가.

        안내가 "곧 도착"이거나 "[0번째 전]"이면 그렇다고 본다.
        753번의 기록(2026-11-29, 4,438줄)에서 버스 위치 응답의 구간 번호(sectOrd == 내 순번 − 1)와 견줬다.
            둘 다 그렇다 543 · 안내만 그렇다 22 · 위치만 그렇다 4 · 둘 다 아니다 3,869
        안내만 그런 22줄에는 버스가 이미 정류소에 닿은 경우가 들어 있다.
        응답의 sectOrd1은 이 일에 쓰지 않는다. 버스 위치 응답의 sectOrd보다 1이 큰 값이라 헷갈린다.
        """
        return self.stops_away == 0 or self.message.startswith("곧 도착")


def _number(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _made_at(text) -> float | None:
    """mkTm("2026-11-29 13:22:07.0", 한국 시각)을 에포크 초로 바꾼다. 읽을 수 없으면 None."""
    try:
        return datetime.strptime(str(text)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST).timestamp()
    except ValueError:
        return None


def find_stop_item(items: list[dict], stop_id: str, seq: int | None = None) -> dict | None:
    """응답의 줄들에서 내 정류소의 줄을 찾는다. 없으면 None.

    stop_id는 정류소 ID(stId)다. 노선이 같은 정류소를 두 번 지나는 경우를 가리려면 순번(seq)도 준다.
    """
    for item in items:
        if not isinstance(item, dict) or str(item.get("stId")) != str(stop_id):
            continue
        if seq is None or _number(item.get("staOrd")) == seq:
            return item
    return None


# 예측 시간이 이만큼 넘게 지났으면 지나간 버스로 보고 뺀다. 그 안이면 정류소에 서 있는 중일 수 있어 0초로 둔다
PASSED_GRACE_SEC = 15.0


def parse_arrivals(item: dict, now: float | None = None, max_age_sec: float | None = None) -> list[Arrival]:
    """내 정류소의 줄에서, 지금 오고 있는 버스의 도착 예측을 가까운 순서로 읽는다. 0대, 1대 또는 2대다.

    남은 시간은 traTime을 쓴다. 서울시가 안내("7분50초후")에 쓰는 값과 가장 가깝기 때문이다.
    now(에포크 초)를 주면 값이 만들어진 뒤 지난 시간을 뺀다. 20초 전에 만들어진 "470초"는 지금 450초다.

    빼는 버스:
        안내가 출발대기·회차대기·운행종료다   아직 출발하지 않았거나 운행이 끝났다. 남은 시간이 와도 믿을 수 없다
        차량 ID가 없거나 "0"이다             버스가 없다
        남은 시간이 수가 아니다
    now를 줬는데 값이 MAX_ARRIVAL_AGE_SEC보다 오래됐으면 전부 버린다. 멈춘 자료다.
    만들어진 시각(mkTm)이 없거나 읽을 수 없으면 얼마나 묵었는지 알 수 없다. 그때는 빼지 않고 그대로 쓴다.
    """
    if max_age_sec is None:
        max_age_sec = MAX_ARRIVAL_AGE_SEC
    if not isinstance(item, dict):
        return []
    age = 0.0
    if now is not None:
        made = _made_at(item.get("mkTm"))
        if made is not None:
            age = max(0.0, now - made)
            if age > max_age_sec:
                return []

    arrivals = []
    for n in ("1", "2"):
        message = str(item.get("arrmsg" + n) or "")
        veh_id = str(item.get("vehId" + n) or "")
        if veh_id in ("", "0") or any(word in message for word in WAITING_WORDS):
            continue
        eta = _number(item.get("traTime" + n))
        if eta is None or eta < 0:
            continue
        if eta - age < -PASSED_GRACE_SEC:
            # 예측이 만들어진 뒤 남은 시간보다 오래 지났다 → 이미 지나간 버스. 0초로 남기면 "놓침"이 되고
            # 걸어서 탈 수 있는 두 번째 버스가 이번 버스로 올라오지 못한다 (2026-12-04 버그 점검)
            continue
        away = _STOPS_AWAY.search(message)
        arrivals.append(Arrival(
            veh_id=veh_id,
            eta_sec=max(0.0, eta - age),
            stops_away=int(away.group(1)) if away else None,
            message=message,
            is_last=str(item.get("isLast" + n)) == "1",
        ))
    return sorted(arrivals, key=lambda a: a.eta_sec)


def coming_buses(items: list[dict], stop_id: str, seq: int | None = None, now: float | None = None) -> list[Arrival]:
    """내 정류소에 오고 있는 버스들을 가까운 순서로 돌려준다. 0대, 1대 또는 2대다."""
    item = find_stop_item(items, stop_id, seq)
    return parse_arrivals(item, now) if item is not None else []


class Waiting(NamedTuple):
    eta_sec: float      # 다음 버스가 내 정류소에 닿기까지 어림한 초 (배차 간격의 가운데로 잡은 값)
    headway_sec: float  # 배차 간격(초)


START_WORDS = ("출발대기", "회차대기")  # 다음 버스가 아직 기점(회차 지점)에 있다. 곧 떠난다
TURN_WAIT_SEC = 300.0  # 노선 가운데 회차 지점에서 쉬는 버스가 다시 떠나기까지 (배차 간격의 절반이 이보다 길면 이것)


def _clock(text) -> float | None:
    """firstTm·lastTm("20261203231300", 한국 시각)을 에포크 초로. 자리가 모자라면("2026120300") None."""
    text = str(text or "")
    if len(text) < 14 or not text[:14].isdigit():
        return None
    try:
        return datetime.strptime(text[:14], "%Y%m%d%H%M%S").replace(tzinfo=KST).timestamp()
    except ValueError:
        return None


def waiting_estimate(items: list[dict], stop_id: str, seq: int | None, now: float, sec_per_stop: float,
                     default_headway_sec: float = 600.0) -> Waiting | None:
    """도착 예측에 오고 있는 버스가 없고 안내가 "출발대기"·"회차대기"일 때, 다음 버스가 언제 올지 어림한다. 못 하면 None.

    마을버스처럼 버스가 적은 노선은 내 정류소에 "출발대기"만 나오는 때가 많다. 2026-12-03 동작14·동작A01에서 봤다.
    그래도 응답에는 배차 간격(term, 분)과 정류소마다 첫차·막차 시각(firstTm·lastTm)이 있다.
        첫차 전이다     첫차 시각까지
        막차가 지났다   None (운행이 끝났다)
        그 밖          기점에서 내 정류소까지 (정류소 수 × sec_per_stop) + 기점에서 떠나기까지 (배차 간격의 절반)
    """
    item = find_stop_item(items, stop_id, seq)
    if item is None or not any(word in str(item.get("arrmsg1") or "") for word in START_WORDS):
        return None
    last = _clock(item.get("lastTm"))
    if last is not None and now > last:
        return None
    term = _number(item.get("term"))
    headway = term * 60 if term is not None and term > 0 else default_headway_sec
    first = _clock(item.get("firstTm"))
    # 첫차와 막차가 같은 시각이면 믿지 않는다 (2026-12-03 동작14 2번째 정류소: 둘 다 17:24라 6시간 기다린다고 잡혔다)
    if first is not None and now < first and first != last:
        return Waiting(first - now, headway)
    # 버스가 기다리는 곳: 내 정류소부터 거꾸로 "출발대기"·"회차대기"가 이어지는 첫 정류소. 노선 가운데의 회차 지점일 수 있다
    # (2026-12-03 6019: 32~38번째가 "회차대기"인데 1번째부터 오는 시간으로 잡아 2시간 넘게 기다린다고 했다)
    rows = sorted(((o, it) for it in items if isinstance(it, dict) and (o := _number(it.get("staOrd"))) is not None),
                  key=lambda r: r[0])
    here = _number(item.get("staOrd"))
    if here is None or not rows:
        return Waiting(headway / 2, headway)
    start = here
    for o, it in reversed([r for r in rows if r[0] <= here]):
        if not any(word in str(it.get("arrmsg1") or "") for word in START_WORDS):
            break
        start = o
    travel = max(0.0, here - start) * sec_per_stop
    leave = headway / 2 if start <= rows[0][0] else min(headway / 2, TURN_WAIT_SEC)
    return Waiting(travel + leave, headway)


def off_hours(items: list[dict], stop_id: str, seq: int | None) -> bool:
    """내 정류소의 안내가 "운행종료"인가. 막차가 지났거나 아직 첫차 전이라 지금은 이 노선을 탈 수 없다.
    (새벽 버스는 낮에 모든 정류소가 "운행종료"다. 출발대기·회차대기는 여기에 들지 않는다 — waiting_estimate가 다룬다)"""
    item = find_stop_item(items, stop_id, seq)
    return item is not None and "운행종료" in str(item.get("arrmsg1") or "")


def bus_times(
    items: list[dict], stop_id: str, seq: int | None = None, now: float | None = None
) -> tuple[float | None, float | None]:
    """(이번 버스가 오는 시간, 다음 버스가 오는 시간)을 초로 돌려준다. 없는 것은 None이다.

    앞의 값은 runornot.decide()의 bus_eta_sec에, 뒤의 값은 runornot.message()의 next_bus_sec에 넣는다.
    이번 버스가 None이면 판정할 수 없다. "못 탑니다"가 아니라 "지금은 알 수 없다"고 알려야 한다.
    """
    arrivals = coming_buses(items, stop_id, seq, now)
    first = arrivals[0].eta_sec if arrivals else None
    second = arrivals[1].eta_sec if len(arrivals) > 1 else None
    return first, second
