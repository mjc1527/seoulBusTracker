"""달릴지 말지 — 지하철. "지금 출발하면 승강장에서 이 열차를 탈 수 있나"를 계산한다. (계산만 한다. API를 부르지 않는다)

    station_access()    역 안 시간: 출입구 → 승강장. 걸음·달림마다 (가장 빠를 때, 가장 늦을 때) 초
    platform_times()    지상 시간(출구까지) + 역 안 시간 → 걷기·뛰기·전속력마다 승강장에 닿는 시간
    parse_arrivals()    서울시 지하철 실시간 도착정보(realtimeStationArrival)를 읽는다
    decide()            열차가 문을 닫기 전에 닿는 가장 느린 속도. 답은 "walk"·"run"·"sprint"·"miss"
    message()           알리는 말 ("뛰세요. 열차는 3분 뒤에 와요.")
    transfer_sec()      환승 시간: 환승 거리 ÷ 속도
    parse_positions()   서울시 지하철 실시간 열차 위치정보(realtimePosition)를 읽어 지도에 놓을 자리와 방향을 붙인다

    지상: 지금 위치 → 출입구        걷기 1.2 · 뛰기 2.2 · 전속력 3.5 m/s (runornot.SPEEDS_MPS, 횡단보도 신호 포함)
    역 안: 출입구 → 승강장          걸음 · 달림 두 가지만. 역 안(계단·에스컬레이터·개찰구·사람)에서는 전속력을 내지 않는다
    열차: 도착 예측 ± 30초, 도착한 뒤 문이 열려 있는 20초 동안 타면 된다

역 안 시간은 아직 잰 값이 없어서 역 깊이로 어림한다. 근거는 아래 설정값의 주석에 있다.
숭실대입구역(7호선, 지하 6층, 승강장 깊이 44.5 m)으로 해 보면 걸음 약 5분 56초~8분 33초, 달림 약 3분 2초~6분 19초다.
방향은 "○○행"(종착역)이 아니라 승강장 안내처럼 "○○ 방면"(다음 역)으로 말한다(toward_of).
판정은 버스와 같이 범위의 가장 늦은 끝(runornot.WAIT_POLICY = "worst")을 쓴다.
한 역이라도 직접 재면 STATION_ACCESS_SEC에 넣는다. 그 역은 어림 대신 잰 값을 쓴다.
"""
import math
from datetime import datetime
from typing import NamedTuple

import runornot
from arrivals import KST
from subway_data import DWELL_SEC, normalize

# ---------------------------------------------------------------- 설정값 (근거, 시연·실측으로 고칠 것)
# 에스컬레이터: 서울교통공사가 5~8호선 에스컬레이터를 분당 25 m에서 법정 최대치인 분당 30 m(0.5 m/s)로 올렸다
#   (서울시 교통 누리집, 2013). 경사는 흔히 쓰는 30도로 둔다(법 조항은 아직 확인하지 않았다).
#   그러면 위아래로는 0.5 × sin30° = 0.25 m/s, 깊이 44.5 m면 경사면 89 m · 178초다.
ESCALATOR_MPS = 0.5
ESCALATOR_ANGLE_DEG = 30.0
# 달릴 때 에스컬레이터 위에서 걸어 내려가며 더하는 속도(m/s). 가정값이다.
#   계단을 내려가는 속도는 0.49~1.3 m/s, 18~29세 평균 0.52 m/s다(NIST Technical Note 1624).
#   다만 사람이 서 있으면 걸어 내려갈 수 없으므로, 달림의 가장 늦은 끝은 서 있을 때(더하는 속도 0)로 둔다.
ESCALATOR_WALK_EXTRA_MPS = (0.5, 0.7)
# 평지 속도(m/s). 걸음 1.2는 서울교통공사 환승 소요시간 자료가 쓰는 보행속도와 같다. 달림은 버스 쪽 뛰기와 같다.
FLAT_MPS = {"walk": 1.2, "run": runornot.SPEEDS_MPS["run"]}
# 출입구에서 승강장까지 평지로 걷는 거리(m). 이 거리를 역마다 준 자료는 찾지 못했다.
#   그래서 같은 회사(서울교통공사) 역 안의 통로 길이인 "환승거리"(환승역 145곳) 분포를 대신 쓴다.
#   10% 46 m · 25% 78 m · 가운데 110 m · 75% 187 m · 90% 264 m · 가장 긴 곳 355 m (2026-08-31 자료로 셈)
#   역이 깊을수록 대합실과 통로가 많다(숭실대입구역은 대합실이 지하 1·2·5층). 깊이에 따라 분포의 다른 칸을 쓴다.
#   역 깊이 분포(역사심도정보 252역): 가운데 17 m, 90% 27 m, 숭실대입구 44.5 m는 셋째로 깊다.
#   (이 깊이 미만, (짧을 때, 길 때) m)
ACCESS_BANDS = (
    (15.0, (46.0, 110.0)),        # 얕은 역: 환승거리 10% ~ 가운데
    (30.0, (78.0, 187.0)),        # 보통 역: 25% ~ 75%
    (math.inf, (187.0, 355.0)),   # 깊은 역(전체의 10% 남짓): 75% ~ 가장 긴 곳
)
# 개찰구와 층을 옮길 때(에스컬레이터 갈아타기) 드는 시간(초) = 기본 + 층마다. 근거를 찾지 못한 가정값이다.
#   개찰구를 지나는 시간에 대한 수치는 찾지 못했다(유출계수 연구만 있다). 층수는 역사심도정보의 "층수"(B6 → 6층).
TRANSITION_SEC = {"base": (5.0, 10.0), "per_floor": (3.0, 5.0)}
# 층수를 모를 때 한 층의 깊이(m). 역사심도정보에서 숭실대입구 B6 44.5 m, 가운데 역 B2~B3 17 m → 한 층 약 7.5 m
FLOOR_HEIGHT_M = 7.5
# 직접 잰 역 안 시간. (호선, 역 이름) → {"walk": (가장 빠를 때, 가장 늦을 때), "run": (...)}. 있으면 어림 대신 쓴다.
STATION_ACCESS_SEC: dict[tuple[str, str], dict[str, tuple[float, float]]] = {}

ETA_SPREAD_SEC = 30.0       # 도착 예측(barvlDt)이 1분 단위로 뭉개져 오므로 ± 이만큼을 범위로 본다
# 열차가 도착한 뒤 내가 타도 되는 시간(초). 서울시 지하철 시간표(SearchSTNTimeTableByIDService)의 도착·출발 시각으로
#   정차 시간을 셈하면 대부분 30초다(2026-12-02: 숭실대입구 398회 모두 30~40초, 강남·잠실·서울역·종로3가 가운데 30초,
#   이수 환승역 40초). 문이 열리기까지와 닫힘 안내가 나온 뒤의 약 10초는 타기 어렵다고 보고 30 − 10 = 20초로 둔다.
DOOR_OPEN_SEC = 20.0
SUBWAY_MARGIN_SEC = 10.0    # 열차를 탈 때 두는 여유(초). 버스(30초)보다 작다: 도착 범위에 이미 ±30초를 두었다
MAX_ARRIVAL_AGE_SEC = 120.0  # 만들어진 지 이보다 오래된 도착 예측은 쓰지 않는다
MAX_POSITION_AGE_SEC = 600.0  # 열차 위치가 이보다 오래되었으면 지도에 놓지 않는다(종점에서 오래 쉬는 열차가 있다)

# 남은 초(barvlDt)가 0일 때, 안내 코드(arvlCd)로 정하는 도착 범위(초). 가정값이다.
# 0 진입, 1 도착(이미 와 있다), 2 출발(떠났다 → 쓰지 않는다), 3 전역 출발, 4 전역 진입, 5 전역 도착, 99 운행 중
CODE_ETA_SEC = {"0": (0.0, 30.0), "1": (0.0, 0.0), "3": (60.0, 150.0), "4": (90.0, 180.0), "5": (60.0, 150.0)}
DEPARTED_CODES = ("2",)
TRUST_CODE_FIRST = ("0", "1")  # 이 안내 코드면 남은 초보다 안내를 믿는다

# 역 안 시간의 범위에서 판정에 쓰는 값. 버스의 신호 대기(WAIT_POLICY "worst")와 달리 가운데를 쓴다.
# 늦은 끝은 "에스컬레이터에 사람이 꽉 서 있어 걸어 내려가지 못한다"는 가정이라, 거기에 열차의 이른 끝까지 겹치면
# 숭실대입구(깊이 약 42 m)에서 669 m 떨어져 12분 뒤 열차도 못 탄다고 했다 (2026-12-03 실제 화면)
ACCESS_POLICY = "middle"

ORDER = ("walk", "run", "sprint")
ACCESS_MODE = {"walk": "walk", "run": "run", "sprint": "run"}  # 지상 속도 → 역 안에서 쓰는 속도. 역 안에서는 달림이 최대


# ---------------------------------------------------------------- 역 안 시간
def _band(depth_m: float) -> tuple[float, float]:
    for limit, horizontal in ACCESS_BANDS:
        if depth_m < limit:
            return horizontal
    return ACCESS_BANDS[-1][1]


def floors_of(text) -> int | None:
    """역사심도정보의 층수 → 내려가는 층 수. "B6" → 6, "지상" → 0, 모르면 None."""
    text = str(text or "").strip().upper()
    if text.startswith("B") and text[1:].isdigit():
        return int(text[1:])
    return 0 if text == "지상" else None


def _flat(mode: str) -> float:
    """역 안 평지 속도. 내 속도가 왔으면(runornot.speed) 그것을 쓴다."""
    return runornot.speed(mode) if mode in FLAT_MPS else FLAT_MPS[mode]


def station_access(depth_m: float, mode: str, line: str | None = None, name: str | None = None,
                   floors: int | None = None) -> tuple[float, float]:
    """출입구 → 승강장 (가장 빠를 때, 가장 늦을 때) 초. mode는 "walk"(걸음) 또는 "run"(달림).

        경사면 길이 = 깊이 ÷ sin(경사)
        걸음 = 경사면 ÷ 에스컬레이터 속도            + 평지 거리 ÷ 1.2 + 개찰구·층 옮기기
        달림 = 경사면 ÷ (에스컬레이터 + 걸어 내려가기) + 평지 거리 ÷ 2.2 + 개찰구·층 옮기기
               (가장 늦은 끝은 에스컬레이터에 사람이 서 있어 걸어 내려가지 못할 때)
    floors(층 수)를 모르면 깊이 FLOOR_HEIGHT_M마다 한 층으로 어림한다.
    """
    if mode not in FLAT_MPS:
        raise ValueError(f"역 안 속도는 walk 또는 run이다: {mode}")
    measured = STATION_ACCESS_SEC.get((str(line), normalize(name or ""))) if line and name else None
    if measured and mode in measured:
        return measured[mode]
    if not (isinstance(depth_m, (int, float)) and math.isfinite(depth_m) and depth_m >= 0):
        raise ValueError(f"역 깊이를 알 수 없다: {depth_m}")
    slope_m = depth_m / math.sin(math.radians(ESCALATOR_ANGLE_DEG))
    h_lo, h_hi = _band(depth_m)
    n = floors if floors is not None else max(1, round(depth_m / FLOOR_HEIGHT_M))
    t_lo = TRANSITION_SEC["base"][0] + TRANSITION_SEC["per_floor"][0] * n
    t_hi = TRANSITION_SEC["base"][1] + TRANSITION_SEC["per_floor"][1] * n
    standing = slope_m / ESCALATOR_MPS
    if mode == "walk":
        esc_lo = esc_hi = standing
    else:
        esc_lo = slope_m / (ESCALATOR_MPS + ESCALATOR_WALK_EXTRA_MPS[1])
        esc_hi = standing
    v = _flat(mode)
    return esc_lo + h_lo / v + t_lo, esc_hi + h_hi / v + t_hi


def platform_times(ground_sec: dict[str, float], access: dict[str, tuple[float, float]],
                   policy: str | None = None) -> dict[str, float]:
    """걷기·뛰기·전속력마다 승강장에 닿는 시간(초).

    ground_sec: 지금 위치 → 출입구, 속도마다 (runornot.times_by_speed와 같은 꼴. 신호 대기까지 들어 있다)
    access:     출입구 → 승강장, {"walk": (빠를 때, 늦을 때), "run": (...)} (station_access)
    전속력도 역 안에서는 달림으로 셈한다. 범위에서 고르는 값은 ACCESS_POLICY(가운데)다.
    """
    policy = ACCESS_POLICY if policy is None else policy
    return {s: ground_sec[s] + runornot.pick_time(access[ACCESS_MODE[s]], policy) for s in ORDER}


def transfer_sec(distance_m: float, mode: str) -> float:
    """환승 걸리는 시간 = 환승 거리 ÷ 속도. 역 안이라 전속력은 달림으로 셈한다."""
    return distance_m / _flat(ACCESS_MODE.get(mode, mode))


# ---------------------------------------------------------------- 도착 예측
class TrainArrival(NamedTuple):
    train_no: str        # 열차 번호 (위치 응답의 trainNo와 같다)
    subway_id: str       # 노선 ID ("1007")
    updn: str            # "상행"·"하행"·"내선"·"외선"
    heading: str         # 행선지와 방면 ("장암행 - 남성방면")
    dest: str            # 종착역 ("장암")
    eta_lo: float        # 지금부터 도착까지 (가장 이를 때) 초. 이미 와 있으면 0 또는 음수
    eta_hi: float        # (가장 늦을 때) 초
    code: str            # 안내 코드 (arvlCd)
    message: str         # 서울시가 준 안내 그대로 ("전역 출발", "3분 후 (신대방삼거리)")
    is_last: bool        # 막차
    express: bool        # 급행
    prev_id: str         # 이 역의 앞 역 ID (statnFid). 열차가 오는 쪽
    next_id: str         # 이 역의 다음 역 ID (statnTid). 열차가 가는 쪽
    toward: str = ""     # 승강장 안내처럼 "다음 역 방면" ("남성 방면"). 화면과 말에 이걸 쓴다 (toward_of)
    at_name: str = ""    # 열차가 지금 있는 역 (arvlMsg3). 위치 응답의 열차와 짝 지을 때 쓴다 (match_numbers)

    def leaves_by(self) -> float:
        """이 열차가 늦어도 떠나기 전, 내가 닿아야 하는 시각(지금부터 초). 가장 이른 도착 + 문 열린 시간."""
        return self.eta_lo + DOOR_OPEN_SEC


def toward_of(heading: str, next_name: str | None = None) -> str:
    """방향은 "○○행"(종착역)이 아니라 승강장 안내처럼 "○○ 방면"(다음 역)으로 말한다.
    종착역만으로는 어느 쪽 승강장인지 헷갈리기 쉽다(2026-12-02 사용자 요청).
    서울시 응답의 trainLineNm이 "장암행 - 남성방면"처럼 다음 역을 준다 → "남성 방면".
    없으면 다음 역 이름(next_name)으로 만든다."""
    import re

    # 급행은 "구로행 - 역곡방면 (급행)"처럼 끝에 괄호가 붙어 온다 (2026-12-02 소사역 실제 응답)
    part = re.sub(r"\s*\((급행|특급|직통|ITX)\)\s*$", "", str(heading or "").split(" - ")[-1].strip())
    if part.endswith("방면") and part != heading:
        return f"{part[:-2].strip()} 방면"
    return f"{next_name} 방면" if next_name else ""


def _made_at(text) -> float | None:
    try:
        return datetime.strptime(str(text).strip()[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST).timestamp()
    except ValueError:
        return None


def _int(text) -> int | None:
    try:
        return int(float(str(text).strip()))
    except (TypeError, ValueError):
        return None


def parse_arrivals(data, now: float | None = None, subway_id: str | None = None,
                   max_age_sec: float | None = None) -> list[TrainArrival]:
    """realtimeStationArrival 응답 → 아직 탈 수 있는 열차들, 이른 순서.

    응답의 모양 (2026-12-02 숭실대입구(살피재)역의 실제 응답으로 확인했다):
        realtimeArrivalList: [{subwayId, updnLine("상행"), trainLineNm("장암행 - 남성방면"), statnFid, statnTid,
                               btrainNo("7352"), bstatnNm("장암"), barvlDt("120"), arvlMsg2("전역 출발"),
                               arvlCd("3"), recptnDt("2026-12-02 20:58:28"), lstcarAt("0"), btrainSttus("일반")}]
        남은 초(barvlDt)는 60·120·300·420처럼 1분 단위로 온다. 그래서 ± ETA_SPREAD_SEC를 범위로 본다.
        환승역은 여러 노선이 섞여 온다. subway_id를 주면 그 노선만.
    """
    now = datetime.now(KST).timestamp() if now is None else now
    max_age = MAX_ARRIVAL_AGE_SEC if max_age_sec is None else max_age_sec
    rows = (data or {}).get("realtimeArrivalList") if isinstance(data, dict) else None
    out = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        if subway_id and str(r.get("subwayId")) != str(subway_id):
            continue
        code = str(r.get("arvlCd", "")).strip()
        if code in DEPARTED_CODES:
            continue
        made = _made_at(r.get("recptnDt"))
        if made is None or now - made > max_age:
            continue
        age = max(0.0, now - made)
        left = _int(r.get("barvlDt"))
        if code in TRUST_CODE_FIRST:
            # 진입·도착이면 남은 초(barvlDt)보다 안내를 믿는다. 도착해 있는데 남은 초가 60으로 온 적이 있다(2026-12-02)
            lo, hi = CODE_ETA_SEC[code]
        elif left and left > 0:
            lo, hi = left - ETA_SPREAD_SEC, left + ETA_SPREAD_SEC
        elif code in CODE_ETA_SEC:
            lo, hi = CODE_ETA_SEC[code]
        else:
            continue  # 언제 올지 알 수 없다
        lo, hi = lo - age, hi - age
        if hi + DOOR_OPEN_SEC < 0:
            continue  # 이미 떠났다
        out.append(TrainArrival(
            train_no=str(r.get("btrainNo") or ""), subway_id=str(r.get("subwayId") or ""),
            updn=str(r.get("updnLine") or ""), heading=str(r.get("trainLineNm") or ""),
            dest=str(r.get("bstatnNm") or ""), eta_lo=max(lo, -DOOR_OPEN_SEC), eta_hi=hi, code=code,
            message=str(r.get("arvlMsg2") or ""), is_last=str(r.get("lstcarAt")) == "1",
            express="급행" in str(r.get("btrainSttus") or ""),
            prev_id=str(r.get("statnFid") or ""), next_id=str(r.get("statnTid") or ""),
            toward=toward_of(r.get("trainLineNm")),
            at_name=str(r.get("arvlMsg3") or ""),
        ))
    return sorted(out, key=lambda a: (a.eta_lo, a.eta_hi))


def for_direction(arrivals: list[TrainArrival], updn: str | None = None, next_id: str | None = None) -> list[TrainArrival]:
    """한 방향의 열차들. updn("상행" 등)이나 다음 역 ID(statnTid) 가운데 준 것으로 고른다."""
    return [a for a in arrivals if (updn is None or a.updn == updn) and (next_id is None or a.next_id == next_id)]


# ---------------------------------------------------------------- 판정
def decide(my_sec: dict[str, float], trains: list[TrainArrival],
           margin_sec: float | None = None) -> tuple[str, TrainArrival | None, TrainArrival | None]:
    """이번 열차(가장 먼저 오는 열차)를 탈 수 있는 가장 느린 속도.

        탈 수 있다 = 승강장에 닿는 시간 <= 열차가 가장 일찍 왔을 때 + 문 열린 시간 − 여유

    돌려주는 것: (답, 이번 열차, 다음 열차). 답은 "walk"·"run"·"sprint"·"miss".
    열차 정보가 없으면 판정할 수 없으므로 ValueError를 낸다("못 탄다"와 "모른다"를 섞지 않는다. 버스와 같다).
    """
    if not trains:
        raise ValueError("오는 열차를 모른다")
    margin = SUBWAY_MARGIN_SEC if margin_sec is None else margin_sec
    this, nxt = trains[0], (trains[1] if len(trains) > 1 else None)
    for speed in ORDER:
        if my_sec[speed] <= this.leaves_by() - margin:
            return speed, this, nxt
    return "miss", this, nxt


HEADLINES = {
    "walk": "걸으세요", "run": "뛰세요", "sprint": "전속력으로 달리세요", "miss": "다음 열차를 타세요",
    "unknown": "열차 정보가 없어요", "far": "역이 너무 멀어요",
}


def headline(answer: str) -> str:
    return HEADLINES[answer]


def _when(seconds) -> str | None:
    if seconds is None or not math.isfinite(seconds):
        return None
    m = int(max(0.0, seconds) // 60)
    return "곧 도착" if m < 1 else f"{m}분 뒤"


def build_answer(my_sec: dict[str, float], trains: list[TrainArrival], ground: dict, station: dict,
                 access: dict[str, tuple[float, float]]) -> dict:
    """첫 구간이 지하철일 때의 달릴지 말지 답. 버스의 runornot_api.build_answer와 같은 모양이다
    (화면이 같은 자리에 그린다). 다른 것: mode "subway", toward("남성 방면"), accessSec(역 안 시간),
    busVehId·nextBusVehId는 열차 번호.

    my_sec:  승강장까지(지상 + 역 안), 걷기·뛰기·전속력
    trains:  그 방향으로 오는 열차들 (이른 순서)
    ground:  지상 계산에서 나온 것 {"walkM", "walkSource", "crosswalks", "unknownSignals", "unknownWaitSec"}
    station: {"id", "name"}
    """
    if trains:
        answer, this, nxt = decide(my_sec, trains)
        if answer == "miss":
            # 놓쳤을 때 "다음 열차"는 그냥 두 번째 열차가 아니라 실제로 탈 수 있는 첫 열차다. 두 번째도 놓칠 수 있다
            # (2026-12-02 화면 시험: 1분·3분 뒤 열차를 다 놓치는데 "다음 열차는 3분 뒤"라고 했다). 걸어서 → 안 되면 달려서
            later = trains[1:]
            nxt = next((t for speed in ORDER for t in later
                        if my_sec[speed] <= t.leaves_by() - SUBWAY_MARGIN_SEC), None)
    else:
        answer, this, nxt = "unknown", None, None
    mid = (lambda t: None if t is None else (t.eta_lo + t.eta_hi) / 2)
    this_sec, next_sec = mid(this), mid(nxt)
    side = this.toward if this and this.toward else ""
    detail = []
    if answer in ("walk", "run", "sprint") and _when(this_sec):
        detail.append(f"열차 {_when(this_sec)}")
    if answer == "unknown":
        detail.append("잠시 뒤에 다시 눌러 주세요")
    if answer not in ("walk", "unknown") and _when(next_sec):
        detail.append(f"다음 열차 {_when(next_sec)}")
    spoken = [headline(answer) + "."]
    # 들어갈 출구 (subway_api.station_walk가 고른 것. ground["exit"] = {"ref": "3", ...} 또는 None)
    gate = (ground.get("exit") or {}).get("ref")
    if gate and answer != "unknown":
        detail.insert(0, f"{gate}번 출구로")
        spoken.append(f"{gate}번 출구로 들어가세요.")
    if answer in ("walk", "run", "sprint") and _when(this_sec):
        w = _when(this_sec)
        spoken.append(f"{side + ' ' if side else ''}열차가 곧 도착합니다." if w == "곧 도착"
                      else f"{side + ' ' if side else ''}열차는 {w} 도착합니다.")
    if answer not in ("walk", "unknown") and _when(next_sec):
        w = _when(next_sec)
        spoken.append("다음 열차가 곧 도착합니다." if w == "곧 도착" else f"다음 열차는 {w} 도착합니다.")
    return {
        "mode": "subway",
        "answer": answer, "headline": headline(answer), "detail": detail, "message": " ".join(spoken),
        "toward": side,
        "busEtaSec": None if this_sec is None else round(this_sec), "busInLastSection": False,
        "nextBusSec": None if next_sec is None else round(next_sec),
        "busVehId": this.train_no if this else None, "nextBusVehId": nxt.train_no if nxt else None,
        "mySec": {k: round(v) for k, v in my_sec.items()},
        "accessSec": {k: [round(v[0]), round(v[1])] for k, v in access.items()},
        **ground,
        "stop": {"id": station.get("id"), "seq": None, "name": station.get("name")},
    }


def _minutes(seconds: float) -> str:
    m = max(0, round(seconds / 60))
    return "곧" if m == 0 else f"{m}분 뒤에"


def _side(train: TrainArrival) -> str:
    return f"{train.toward} " if train.toward else ""


def message(answer: str, this: TrainArrival | None, nxt: TrainArrival | None) -> str:
    """알리는 말. 버스와 같은 꼴: 탈 수 있으면 탈 열차, 놓치면 다음 열차의 시간을 말한다."""
    head = {"walk": "걸어도 돼요.", "run": "뛰세요.", "sprint": "전속력으로 달리세요.", "miss": "이번 열차는 못 타요."}[answer]
    # 열차가 오는 시간은 범위의 가운데로 말한다 (판정은 가장 이른 끝으로 했다). 방향은 "○○ 방면"으로
    if answer != "miss" and this is not None:
        return f"{head} {_side(this)}열차는 {_minutes((this.eta_lo + this.eta_hi) / 2)} 와요."
    if nxt is not None:
        return f"{head} 다음 {_side(nxt)}열차는 {_minutes((nxt.eta_lo + nxt.eta_hi) / 2)} 와요."
    return f"{head} 다음 열차 정보가 없어요."


# ---------------------------------------------------------------- 열차 위치 (지도 마커)
UPDN_CODE = {"상행": "0", "내선": "0", "하행": "1", "외선": "1"}


def match_numbers(trains: list[TrainArrival], positions: list) -> list[TrainArrival]:
    """도착 응답의 열차 번호를 위치 응답의 번호로 맞춘다.

    두 응답이 같은 열차에 다른 번호를 줄 때가 있다 (2026-12-02 21:47 7호선: 도착 7110·7108 = 위치 7366·7364).
    그러면 "탈 열차"를 지도에서 찾지 못한다. 위치 응답에 없는 번호는 방향·종착역·지금 있는 역이 같은 열차 하나와 짝 짓는다.
    짝이 없거나 둘 이상이면 그대로 둔다.
    """
    from subway_data import normalize

    known = {p.train_no for p in positions}
    used = set(known) & {t.train_no for t in trains}
    out = []
    for t in trains:
        if t.train_no in known or not t.at_name:
            out.append(t)
            continue
        hits = [p for p in positions
                if p.subway_id == t.subway_id and p.updn == UPDN_CODE.get(t.updn)
                and normalize(p.dest) == normalize(t.dest) and normalize(p.station_name) == normalize(t.at_name)
                and p.train_no not in used]
        if len(hits) == 1:
            used.add(hits[0].train_no)
            t = t._replace(train_no=hits[0].train_no)
        out.append(t)
    return out


POS_CODE = "pos"           # 위치로 어림한 도착 (arrivals_from_positions). 서울시 안내 코드가 아니다
POS_MAX_SEC = 30 * 60      # 이보다 먼 열차는 어림하지 않는다
POS_PER_SIDE = 3           # 방향마다 어림하는 열차 수
POS_SAME_SEC = 90          # 도착 응답의 열차와 이만큼 가까우면 같은 열차로 본다 (번호가 달라도)
# 위치 상태마다 "지금 있는 역"을 떠나기까지 남은 몫 (역 사이 시간에 곱한다). STATUS_PLACE와 같은 자리 어림
POS_STATUS_LEFT = {"0": 0.2, "1": 0.1, "2": -0.15, "3": 0.75}


def arrivals_from_positions(net, line: str, board: str, positions: list, arrivals: list[TrainArrival]) -> list[TrainArrival]:
    """도착 응답에 없는 열차를 노선 위치로 어림해 더한다.

    서울시 도착 응답은 역마다 한 방향에 열차를 두 대까지만 준다 (2026-12-02 숭실대입구 남성 방면은 한 대뿐이었다).
    그러면 놓친 뒤 다음 열차를 알 수 없다. 노선 위치 응답에는 노선의 모든 열차가 있으므로, 이 역으로 오고 있는 열차마다
        남은 시간 = (지금 있는 역을 떠나기까지) + 그 역부터 이 역까지 역 사이 시간의 합(서 있는 시간 포함) − 위치가 만들어진 뒤 지난 초
    로 어림한다. 어림이라 범위를 넓게(± 15%, 적어도 60초) 잡는다. 급행은 이 역에 서는지 몰라 빼고, 이 역이 종착인 열차도 뺀다.
    """
    from subway_data import segment_sec

    graph = (net.adjacent.get(line) if net else None) or {}
    b = _graph_name(graph, board)
    if b is None:
        return []
    have = {t.train_no for t in arrivals}
    found: dict[str, list[TrainArrival]] = {}
    for p in positions:
        if p.train_no in have or p.express:
            continue
        at = _graph_name(graph, p.station_name)
        step = _graph_name(graph, p.next_name) if p.next_name else None
        if at is None or step is None or at == b:
            continue
        path = line_path(net, line, at, b)
        if not path or len(path) < 2 or path[1] != step:
            continue   # 이 역에서 멀어지고 있다
        if passes_station(net, line, at, b, p.dest) is False:
            continue   # 이 역 앞에서 끝나거나 다른 갈래로 가는 열차 (2026-12-04 버그 점검: 강동행이 길동에 온다고 넣었다)
        after, _ = next_and_prev(net, p.subway_id, b, p.dest, p.updn)
        if not after:
            continue   # 이 역에서 끝나는 열차
        first = segment_sec(net, line, path[0], path[1])
        eta = POS_STATUS_LEFT.get(p.status, 0.0) * first + sum(
            segment_sec(net, line, x, y) for x, y in zip(path, path[1:])) - p.age_sec
        if eta <= 0 or eta > POS_MAX_SEC:
            continue
        toward = f"{after} 방면"
        # 도착 응답은 "상도(중앙대앞) 방면"처럼 괄호를 붙여 준다. 이름만 견준다
        if any(normalize(t.toward.replace(" 방면", "")) == normalize(after) and abs((t.eta_lo + t.eta_hi) / 2 - eta)
               < POS_SAME_SEC for t in arrivals):
            continue   # 도착 응답에 이미 있는 열차 (번호만 다르다)
        spread = max(60.0, 0.15 * eta)
        found.setdefault(toward, []).append(TrainArrival(
            train_no=p.train_no, subway_id=p.subway_id, updn={"0": "상행", "1": "하행"}.get(p.updn, ""),
            heading=f"{p.dest}행 - {after}방면", dest=p.dest, eta_lo=eta - spread, eta_hi=eta + spread, code=POS_CODE,
            message=f"{p.station_name}에서 오는 중 (위치로 어림)", is_last=p.is_last, express=False, prev_id="", next_id="",
            toward=toward, at_name=p.station_name))
    return [t for side in found.values() for t in sorted(side, key=lambda t: t.eta_lo)[:POS_PER_SIDE]]


class TrainPosition(NamedTuple):
    train_no: str
    subway_id: str
    station_id: str      # 지금 있는(또는 다가가는) 역
    station_name: str
    updn: str            # "0" 상행·내선, "1" 하행·외선
    status: str          # "0" 진입, "1" 도착, "2" 출발, "3" 전역 출발
    dest: str            # 종착역 이름
    express: bool
    is_last: bool
    age_sec: float       # 만들어진 뒤 지난 초
    lat: float
    lng: float
    bearing: float | None  # 북쪽 0도, 시계 방향. 알 수 없으면 None
    next_name: str = ""  # 다음 역 이름. 모르면 ""
    toward: str = ""     # "남성 방면". 모르면 "장암행"(종착역)으로 대신한다
    ahead: tuple = ()    # 앞으로 있을 자리 ((지금부터 초, 위도, 경도), ...). 화면이 다음 응답까지 이 길을 따라 옮긴다
    band: tuple = ()     # 예측 구간 ((지금부터 초, ((위도, 경도), ...)), ...) — 열차가 있을 만한 노선 위 범위 (BAND_SEC마다)


# 상태마다 앞 역 → 이 역 → 다음 역 사이의 어디에 놓을지. ("앞→이", 비율) 또는 ("이→다음", 비율)
# 응답이 만들어진 그 순간(지난 초 0)의 자리다. 그 뒤로는 _plan이 역 사이 시간으로 앞으로 옮긴다.
STATUS_PLACE = {"0": ("prev", 0.8), "1": ("here", 0.0), "2": ("next", 0.15), "3": ("prev", 0.25)}
# 역에 서 있는 초(DWELL_SEC)는 subway_data의 값(30초, 시간표의 도착·출발 차이)을 그대로 쓴다. 역 사이 시간(segment_sec)에
# 더한 값과 여기서 빼는 값이 같아야 달리는 시간이 맞는다 (전에는 25초를 빼서 5초씩 어긋났다, 2026-12-04)
MIN_RUN_SEC = 20.0     # 역 사이를 달리는 시간의 하한 (자료가 이상해도 순간이동하지 않게)
AHEAD_SEC = (10, 20, 30, 40)  # 화면에 넘겨 줄 앞날의 자리. 지도는 30초마다 다시 받으니 그보다 조금 길게


def _run_sec(seg_sec: float) -> float:
    return max(MIN_RUN_SEC, seg_sec - DWELL_SEC)


# 서울시 열차 위치는 받을 때 이미 1~2분 묵은 경우가 많다(2026-12-05 화면: 123초 전). 그래서 다음 역에서 멈추지 않고
# 종착역 쪽으로 몇 역 더 따라가며 앞당긴다. 역마다 DWELL_SEC 서고, 역 사이는 달리는 시간(_run_sec)만큼 걸린다고 본다.
FOLLOW_STATIONS = 8    # 지금 역 너머로 따라갈 역 수 (MAX_POSITION_AGE_SEC 600초를 넉넉히 덮는다)

# 예측 구간(띠): 열차가 있을 만한 노선 위 범위. 버스(predict.band_m)처럼 좌표가 오래될수록 길다.
# 열차가 어림보다 늦는 쪽(정차가 길다·앞차를 기다린다)이 이른 쪽보다 흔하다고 보고 뒤를 더 길게 잡는다.
# 기록으로 잰 값이 아니라 어림이다 — 열차 위치 기록을 모으면 버스처럼 5%~95%로 다시 정한다.
BAND_SEC = (0, 10, 20, 30)       # 띠를 이 초마다 다시 정해 준다 (지도는 30초마다 다시 받는다)
BAND_BASE_SEC = 10.0             # 막 찍힌 좌표에도 주는 폭(초)
BAND_BACK_RATE, BAND_FRONT_RATE = 0.3, 0.15   # 좌표 나이 1초마다 늘어나는 뒤·앞 폭(초)
BAND_BACK_MAX, BAND_FRONT_MAX = 120.0, 60.0


def _dist_m(a, b) -> float:
    dy = (b[0] - a[0]) * 111_320.0
    dx = (b[1] - a[1]) * 111_320.0 * math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot(dx, dy)


class _Plan(NamedTuple):
    """열차가 지나갈 역들(pts, 위도·경도)과 그 위를 잰 미터(cum), 응답이 만들어진 뒤의 움직임(legs).
    legs: ((t0, t1, m0, m1), ...) — t0~t1초 동안 m0 → m1 (같으면 역에 서 있다)."""
    pts: tuple
    cum: tuple
    legs: tuple

    def measure(self, t: float) -> float:
        if t <= self.legs[0][0]:
            return self.legs[0][2]
        for t0, t1, m0, m1 in self.legs:
            if t <= t1:
                return m0 if t1 <= t0 else m0 + (m1 - m0) * (t - t0) / (t1 - t0)
        return self.legs[-1][3]

    def point(self, m: float) -> tuple[float, float]:
        for i in range(1, len(self.pts)):
            if m <= self.cum[i] or i == len(self.pts) - 1:
                seg = self.cum[i] - self.cum[i - 1]
                f = 0.0 if seg <= 0 else min(1.0, max(0.0, (m - self.cum[i - 1]) / seg))
                return _between(self.pts[i - 1], self.pts[i], f)
        return self.pts[0]

    def bearing(self, m: float) -> float | None:
        a, b = self.point(m - 5), self.point(m + 5)
        if _dist_m(a, b) < 1:
            return None
        return _bearing(a[0], a[1], b[0], b[1])

    def path(self, m0: float, m1: float) -> list[tuple[float, float]]:
        """m0 ~ m1 구간의 점들 (사이의 역 자리 포함)."""
        inner = [p for p, c in zip(self.pts, self.cum) if m0 < c < m1]
        return [self.point(m0), *inner, self.point(m1)]


def _plan(status: str, prev, chain: list, run_in: float, runs: list) -> _Plan:
    """상태가 찍힌 순간의 자리(STATUS_PLACE)에서 시작해 chain(지금 역, 다음 역, 그다음 …)을 따라가는 움직임.

    run_in: 앞 역 → 지금 역 달리는 초, runs[i]: chain[i] → chain[i+1] 달리는 초. 역마다 DWELL_SEC 선다.
    도착(1)은 지금 역에 DWELL_SEC 서 있다가 떠난다. 앞 역·다음 역을 모르면 아는 데까지만 가고 거기 선다."""
    where, start = STATUS_PLACE.get(status, ("here", 0.0))
    use_prev = where == "prev" and prev is not None
    pts = ([prev] if use_prev else []) + list(chain)
    cum = [0.0]
    for a, b in zip(pts, pts[1:]):
        cum.append(cum[-1] + _dist_m(a, b))
    legs, t, k = [], 0.0, 0
    if use_prev:
        legs.append((0.0, (1 - start) * run_in, start * cum[1], cum[1]))
        t, k = legs[-1][1], 1
    elif where == "next" and len(chain) > 1:
        legs.append((0.0, (1 - start) * runs[0], start * cum[1], cum[1]))
        t, k = legs[-1][1], 1
    off = 1 if use_prev else 0   # pts의 k번 역 = chain의 k − off번 역
    while True:
        legs.append((t, t + DWELL_SEC, cum[k], cum[k]))
        t += DWELL_SEC
        if k + 1 >= len(pts):
            break
        run = runs[k - off]
        legs.append((t, t + run, cum[k], cum[k + 1]))
        t, k = t + run, k + 1
    return _Plan(tuple(pts), tuple(cum), tuple(legs))


def band_sec(elapsed: float) -> tuple[float, float]:
    """(뒤 초, 앞 초). 응답이 만들어진 뒤 elapsed초 지났을 때 열차가 어림보다 늦거나 이를 수 있는 폭."""
    e = max(0.0, elapsed)
    return (min(BAND_BACK_MAX, BAND_BASE_SEC + BAND_BACK_RATE * e),
            min(BAND_FRONT_MAX, BAND_BASE_SEC + BAND_FRONT_RATE * e))


def _graph_name(graph: dict, raw: str) -> str | None:
    """실시간 API의 역 이름을 노선 연결의 이름으로. "총신대입구(이수)"는 7호선 파일에서 "이수"라서 괄호 안도 본다."""
    import re

    candidates = [normalize(raw)] + [normalize(x) for x in re.findall(r"\((.*?)\)", str(raw or ""))]
    # 서울시는 2호선 종착역을 "성수지선"·"성수종착"·"신도림지선"처럼 붙여 준다(2026-12-02 실제 응답). 역 이름만 남긴다
    candidates += [re.sub(r"(지선|종착)$", "", c) for c in candidates]
    return next((c for c in candidates if c in graph), None)


def _first_step(graph: dict[str, set[str]], start: str, goal: str) -> str | None:
    """start에서 goal로 가는 가장 짧은 길의 첫 역 (너비 우선 탐색)."""
    from collections import deque

    came = {start: None}
    queue = deque([start])
    while queue:
        node = queue.popleft()
        if node == goal:
            while came[node] != start:
                node = came[node]
            return node
        for nb in sorted(graph.get(node, ())):
            if nb not in came:
                came[nb] = node
                queue.append(nb)
    return None


def _loop_of(net, line: str) -> list[str] | None:
    from subway_data import LOOP_LINES

    start = LOOP_LINES.get(line)
    seq = net.order.get(line, [])
    if not start or seq.count(start) < 2:
        return None
    i = seq.index(start)
    return seq[i:seq.index(start, i + 1)]


def next_and_prev(net, subway_id: str, station: str, terminal: str, updn: str) -> tuple[str | None, str | None]:
    """노선 연결로 (다음 역, 앞 역) 이름을 정한다. 모르면 None.

        고리(2호선 본선): 외선순환("1")은 파일 순서대로, 내선순환("0")은 거꾸로 돈다.
        그 밖: 지금 역에서 종착역으로 가는 가장 짧은 길의 첫 역이 다음 역이다. 갈래길(성수지선·신정지선·마천)도
               종착역으로 가는 쪽을 고르므로 맞게 나온다. 앞 역은 이웃 가운데 다음 역이 아닌 하나(둘 이상이면 모른다).
    """
    from subway_data import line_of

    line = line_of(subway_id)
    graph = net.adjacent.get(line or "") if net else None
    if not graph:
        return None, None
    cur = _graph_name(graph, station)
    if cur is None:
        return None, None
    loop = _loop_of(net, line)
    term = _graph_name(graph, terminal)
    # 고리 위에 있고 종착역도 고리 위(또는 모름)일 때만 고리 방향을 따른다.
    # 성수처럼 고리와 지선이 만나는 역에서 종착역이 지선(신설동)이면 지선 쪽으로 간다.
    if loop and cur in loop and (term is None or term in loop):
        i, step = loop.index(cur), (1 if str(updn) == "1" else -1)
        return loop[(i + step) % len(loop)], loop[(i - step) % len(loop)]
    nxt = _first_step(graph, cur, term) if term and term != cur else None
    others = sorted(graph[cur] - {nxt}) if nxt else []
    prev = others[0] if len(others) == 1 else None
    return nxt, prev


def passes_station(net, line: str | None, at: str, station: str, terminal: str) -> bool | None:
    """at에 있는 열차가 종착역(terminal)으로 가며 station을 지나는가(station이 종착역이어도 지난다고 본다). 모르면 None.

    갈래길(5호선 마천·하남, 1호선 인천·신창)과 중간 종착(광운대행)에서는 "다음 역"이 같아도 내 역에 안 가는 열차가 있다.
    2호선 고리 위에서 종착역도 고리 위면 어느 쪽으로든 도니 따지지 않는다(None)."""
    graph = (net.adjacent.get(line or "") if net else None) or {}
    term, st = _graph_name(graph, terminal) if terminal else None, _graph_name(graph, station)
    cur = _graph_name(graph, at)
    if term is None or st is None or cur is None:
        return None
    loop = _loop_of(net, line)
    if loop and cur in loop and term in loop:
        return None
    path = line_path(net, line, cur, term)
    return None if not path else st in path


def line_path(net, line: str | None, board: str, alight: str) -> list[str] | None:
    """한 노선에서 board역부터 alight역까지 지나는 역 이름들(양 끝 포함, 가장 짧은 길). 모르면 None.
    2호선 고리처럼 두 방향이 다 되는 곳은 짧은 쪽이다."""
    from collections import deque

    graph = (net.adjacent.get(line or "") if net else None) or {}
    a, b = _graph_name(graph, board), _graph_name(graph, alight)
    if a is None or b is None:
        return None
    came, queue = {a: None}, deque([a])
    while queue:
        node = queue.popleft()
        if node == b:
            path = [node]
            while came[path[-1]] is not None:
                path.append(came[path[-1]])
            return path[::-1]
        for nb in sorted(graph.get(node, ())):
            if nb not in came:
                came[nb] = node
                queue.append(nb)
    return None


def ride_sec(net, line: str | None, path: list[str] | None, hops: int = 0) -> tuple[float, bool]:
    """열차를 타고 path를 따라가는 초와, 어림했는지. path를 모르면 정거장 수(hops) × 기본 시간."""
    from subway_data import DEFAULT_SEGMENT_SEC, segment_sec

    if not path or len(path) < 2:
        return max(1, hops) * DEFAULT_SEGMENT_SEC, True
    total, guess = 0.0, False
    for x, y in zip(path, path[1:]):
        sec = segment_sec(net, line or "", x, y)
        guess = guess or (net.seconds or {}).get((line, x, y)) is None
        total += sec
    return total, guess


def neighbor_id(station_id: str, updn: str, ahead: bool) -> str | None:
    """노선 연결을 모를 때만 쓰는 대신책: 역 ID의 끝 세 자리가 노선 순서라고 보고 앞·다음 역 ID를 만든다.
    (7호선에서 확인: 상행 738의 다음 역은 737) 상행·내선("0")은 번호가 줄고, 하행·외선("1")은 는다.
    갈래길이 있으면 번호가 이어지지 않아 틀린다 — 그래서 1~8호선은 next_and_prev()를 먼저 쓴다."""
    if len(station_id) < 4 or not station_id[-3:].isdigit():
        return None
    step = -1 if str(updn) == "0" else 1
    step = step if ahead else -step
    return f"{station_id[:-3]}{int(station_id[-3:]) + step:03d}"


def _bearing(lat1, lng1, lat2, lng2) -> float | None:
    if (lat1, lng1) == (lat2, lng2):
        return None
    y = math.sin(math.radians(lng2 - lng1)) * math.cos(math.radians(lat2))
    x = (math.cos(math.radians(lat1)) * math.sin(math.radians(lat2))
         - math.sin(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.cos(math.radians(lng2 - lng1)))
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def _between(a, b, t):
    return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t


def parse_positions(data, stations: dict[str, tuple[float, float]], now: float | None = None,
                    max_age_sec: float | None = None, network=None, coords=None) -> list[TrainPosition]:
    """realtimePosition 응답 → 지도에 놓을 열차들. 좌표를 모르는 역의 열차는 뺀다.

    응답의 모양 (2026-12-02 7호선 실제 응답으로 확인했다):
        realtimePositionList: [{subwayId, statnId("1007000710"), statnNm("도봉산"), statnTnm("장암"),
                                updnLine("0"), trainSttus("2"), trainNo("7332"), recptnDt, directAt, lstcarAt}]
        위치는 "어느 역에 있다"만 온다. 그래서 역 좌표와 상태로 앞뒤 역 사이의 자리를 정한다.
    network(subway_data.load_network)를 주면 노선 연결로 다음·앞 역을 정한다(갈래길도 맞다).
    없거나 그 노선의 연결을 모르면 역 ID의 번호 순서로 대신한다(neighbor_id).
    coords(subway_data.load_station_coords, 표준데이터)를 주면 역 좌표를 먼저 거기서 찾는다(역 자체의 자리라 더 정확하고,
    T Data 파일에 없는 역도 있다). 없으면 stations(역 ID → 좌표, T Data)에서 찾는다.
    """
    from subway_data import DEFAULT_SEGMENT_SEC, line_of, segment_sec

    def place(sub: str, name: str | None, station_id: str | None):
        hit = coords.find(line_of(sub), name) if coords and name else None
        return hit or stations.get(station_id or "")

    now = datetime.now(KST).timestamp() if now is None else now
    max_age = MAX_POSITION_AGE_SEC if max_age_sec is None else max_age_sec
    rows = (data or {}).get("realtimePositionList") if isinstance(data, dict) else None
    rows = [r for r in rows or [] if isinstance(r, dict)]
    # 역 이름 → 역 ID. 역 번호 규칙을 모르는 노선(수인분당선 "K…" 등)은 이번 응답에 나온 열차들의 (역 이름, 역 ID)로 채운다
    seen = {(str(r.get("subwayId") or ""), normalize(r.get("statnNm"))): str(r.get("statnId") or "") for r in rows}

    def id_of(sub: str, name: str | None) -> str:
        if not name:
            return ""
        return (network.id_of.get((sub, name)) if network else None) or seen.get((sub, name), "")

    out = []
    for r in rows:
        sid = str(r.get("statnId") or "")
        sub, dest = str(r.get("subwayId") or ""), str(r.get("statnTnm") or "")
        here = place(sub, normalize(r.get("statnNm")), sid)
        made = _made_at(r.get("recptnDt"))
        if here is None or made is None or now - made > max_age:
            continue
        updn, status = str(r.get("updnLine", "")), str(r.get("trainSttus", ""))
        next_name, prev_name = next_and_prev(network, sub, str(r.get("statnNm") or ""), dest, updn)
        by_id = not next_name
        if next_name:
            nxt = place(sub, next_name, id_of(sub, next_name))
            prev = place(sub, prev_name, id_of(sub, prev_name))
        else:
            prev_id, next_id = neighbor_id(sid, updn, ahead=False), neighbor_id(sid, updn, ahead=True)
            next_name = network.name_of.get(next_id or "", "") if network else ""
            prev_name = network.name_of.get(prev_id or "", "") if network else ""
            prev, nxt = place(sub, prev_name, prev_id), place(sub, next_name, next_id)
            if not nxt:
                next_name = ""
        # 응답이 만들어진 뒤 지난 시간만큼 역 사이 시간으로 앞으로 옮긴다. 역 사이 시간을 모르면 DEFAULT_SEGMENT_SEC.
        line = line_of(sub)
        graph = (network.adjacent.get(line or "") if network else None) or {}
        here_name = _graph_name(graph, str(r.get("statnNm") or "")) if graph else None

        def seg(a, b):
            return segment_sec(network, line or "", a, b) if network and a and b else DEFAULT_SEGMENT_SEC

        # 지금 역 → 다음 역 → 그다음 … 종착역 쪽으로 FOLLOW_STATIONS개까지 (모르는 역에서 멈춘다)
        names, chain = [here_name or normalize(r.get("statnNm"))], [here]
        # by_id: 노선 연결로 다음 역을 못 정해 역 번호 순서(neighbor_id)로 정했다 → 그 뒤도 번호 순서로
        name, pos = next_name, nxt
        cid = neighbor_id(sid, updn, ahead=True) if by_id else None
        term = _graph_name(graph, dest) if graph else normalize(dest)
        visited = {here_name or sid}
        while pos and len(chain) <= FOLLOW_STATIONS and (name or cid) not in visited:
            visited.add(name or cid)
            names.append(name)
            chain.append(pos)
            if name and name == term:
                break
            if by_id:
                cid = neighbor_id(cid, updn, ahead=True) if cid else None
                name = network.name_of.get(cid or "", "") if network else ""
                pos = place(sub, name, cid) if cid else None
            else:
                name = next_and_prev(network, sub, name, dest, updn)[0]
                pos = place(sub, name, id_of(sub, name)) if name else None
        run_in = _run_sec(seg(prev_name, here_name))
        runs = [_run_sec(seg(x, y)) for x, y in zip(names, names[1:])]
        plan = _plan(status, prev, chain, run_in, runs)
        age = max(0.0, now - made)
        m_now = plan.measure(age)
        lat, lng = plan.point(m_now)
        bearing = plan.bearing(m_now)
        if bearing is None and len(plan.pts) > 1:   # 끝 역에 서 있으면 들어온 방향
            bearing = _bearing(*plan.pts[-2], *plan.pts[-1])
        if bearing is None and prev:   # 다음 역을 모르면 앞 역에서 온 방향
            bearing = _bearing(prev[0], prev[1], here[0], here[1])
        ahead = tuple((s, *plan.point(plan.measure(age + s))) for s in AHEAD_SEC)
        band = []
        for s in BAND_SEC:
            back, front = band_sec(age + s)
            lo, hi = plan.measure(age + s - back), plan.measure(age + s + front)
            if hi - lo >= 1:
                band.append((s, tuple(plan.path(lo, hi))))
        out.append(TrainPosition(
            train_no=str(r.get("trainNo") or ""), subway_id=str(r.get("subwayId") or ""), station_id=sid,
            station_name=str(r.get("statnNm") or ""), updn=updn, status=status, dest=dest,
            express=str(r.get("directAt")) == "1", is_last=str(r.get("lstcarAt")) == "1",
            age_sec=age, lat=lat, lng=lng, bearing=bearing,
            next_name=next_name or "", toward=f"{next_name} 방면" if next_name else (f"{dest}행" if dest else ""),
            ahead=ahead, band=tuple(band),
        ))
    return out
