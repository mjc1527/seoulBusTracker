"""횡단보도 자료(전국횡단보도표준데이터 CSV)를 읽어서 계산에 쓸 수 있는 꼴로 바꾼다.

자료 파일은 저장소에 넣지 않는다. 공공데이터포털에서 받아 PC에 두고, 그 경로를 넘겨준다.
이 파일에는 횡단보도마다 위치, 길이(횡단보도연장), 신호등이 있는지, 초록·빨강 시간이 들어 있다.
서울은 동작구만 들어 있다. (2026-11-29에 확인)

    load_crosswalks()     파일을 읽어 횡단보도 목록을 만든다
    to_crosswalk()        runornot.time_to_stop()에 넣을 값으로 바꾼다

걷는 길 위의 횡단보도를 이 자료와 잇는 일은 walkroute.py가 한다.
"""
import csv
import math
from typing import NamedTuple

from geometry import distance_m
from runornot import Crosswalk, Signal

REQUIRED_COLUMNS = ("위도", "경도", "보행자신호등유무", "녹색신호시간", "적색신호시간")  # 이 칸들이 없으면 다른 파일이다


class CrosswalkInfo(NamedTuple):
    crosswalk_id: str        # 횡단보도관리번호
    address: str             # 소재지도로명주소 (없으면 지번주소)
    lat: float
    lng: float
    length_m: float          # 횡단보도연장. 건너는 거리다. 자료에 없으면 0
    has_signal: bool         # 보행자신호등유무가 "Y"인가
    green_sec: float | None  # 녹색신호시간. 신호등이 없거나 값이 비어 있으면 None
    red_sec: float | None    # 적색신호시간
    push_button: bool = False  # 보행자작동신호기(누름 버튼)가 있나. 전국 자료의 칸 + 서울시 OA-15545 위치 (2026-12-04)
    pole_ends: bool = False    # "보행등 없음"인데 횡단보도 면 양 끝에 보행등이 있나 (build_crosswalks.mark_pole_ends, 2026-12-04)
    axis_deg: float | None = None   # 건너는 방향 (북쪽에서 시계 방향 0~180도, 서울시 횡단보도 면). 모르면 None (build_crosswalks.mark_axes)


AXIS_TOL_DEG = 40.0   # 걷는 길이 건너는 방향과 횡단보도 면의 건너는 방향이 이보다 더 틀어지면 다른 횡단보도다


def axis_off(a: float, b: float) -> float:
    """두 방향(0~180도, 앞뒤 구분 없음) 사이의 각 (0~90도)."""
    d = abs(a - b) % 180.0
    return min(d, 180.0 - d)


def crosses_along(info: "CrosswalkInfo", bearing: float | None) -> bool:
    """bearing(건너는 방향, 도) 쪽으로 건너는 횡단보도인가. 어느 한쪽이라도 방향을 모르면 True (예전처럼 거리로만 고른다)."""
    return info.axis_deg is None or bearing is None or axis_off(info.axis_deg, bearing) <= AXIS_TOL_DEG


def place_key(crosswalk_id: str, lat: float, lng: float) -> str:
    """횡단보도 하나를 가리키는 이름: "관리번호@위도,경도"(소수 넷째 자리, 약 10 m). 관리번호만으로는 안 된다 —
    전국 자료에서 같은 번호가 200 m 넘게 떨어진 여러 곳에 있다(신호등 번호 1,796개, 2026-12-04 디버깅 세션).
    걸으며 잡은 기록(crossing_log)과 길 답의 cwKey가 이 이름을 쓴다."""
    return f"{str(crosswalk_id).strip()}@{lat:.4f},{lng:.4f}"


def _number(text) -> float | None:
    """글자를 수로 바꾼다. 비어 있거나 수가 아니면 None."""
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _read_rows(path: str) -> list[dict]:
    """CSV를 읽는다. 공공데이터포털의 파일은 cp949로 저장돼 있고, 다시 저장한 파일은 UTF-8일 수 있어 둘 다 받는다."""
    for encoding in ("utf-8-sig", "cp949"):
        try:
            with open(path, encoding=encoding, newline="") as f:
                return list(csv.DictReader(f))
        except UnicodeDecodeError:
            continue
    raise ValueError(f"읽을 수 없는 글자 방식이다: {path}")


def load_crosswalks(
    path: str, near: tuple[float, float] | None = None, radius_m: float = 1000.0
) -> list[CrosswalkInfo]:
    """횡단보도 자료를 읽는다. near=(위도, 경도)를 주면 그곳에서 radius_m 안의 횡단보도만 남긴다.

    좌표가 없거나 범위 밖인 줄은 건너뛴다. 한 줄이 잘못됐다고 전체를 못 쓰게 되지 않게 하려는 것이다.
    하지만 필요한 칸(위도, 경도, 신호등, 초록·빨강 시간)이 아예 없는 파일은 다른 자료이므로 ValueError를 낸다.
    조용히 빈 목록을 돌려주면 "이 근처에 횡단보도가 없다"로 잘못 읽히기 때문이다.

    전국 자료는 5만 줄이고 읽는 데 0.5초쯤 걸린다. 서버에서는 켤 때 한 번만 읽어 두고 쓴다.
    쓸 곳 근처만 남겨 두면 뒤의 계산이 빨라진다.
    """
    rows = _read_rows(path)
    if rows:
        missing = [name for name in REQUIRED_COLUMNS if name not in rows[0]]
        if missing:
            raise ValueError(f"횡단보도 자료가 아닌 것 같다. 없는 칸: {', '.join(missing)}")

    result = []
    for row in rows:
        lat, lng = _number(row.get("위도")), _number(row.get("경도"))
        if lat is None or lng is None or not (-90 <= lat <= 90 and -180 <= lng <= 180):
            continue
        if near is not None and distance_m(near[0], near[1], lat, lng) > radius_m:
            continue
        has_signal = str(row.get("보행자신호등유무", "")).strip().upper() == "Y"
        length = _number(row.get("횡단보도연장"))
        result.append(CrosswalkInfo(
            crosswalk_id=str(row.get("횡단보도관리번호", "")).strip(),
            address=str(row.get("소재지도로명주소") or row.get("소재지지번주소") or "").strip(),
            lat=lat,
            lng=lng,
            length_m=length if length is not None and length > 0 else 0.0,
            has_signal=has_signal,
            green_sec=_number(row.get("녹색신호시간")) if has_signal else None,
            red_sec=_number(row.get("적색신호시간")) if has_signal else None,
            push_button=str(row.get("보행자작동신호기유무", "")).strip().upper() == "Y",
            pole_ends=str(row.get("보행등추정", "")).strip().upper() == "Y",
            axis_deg=_number(row.get("건너는방향")),
        ))
    return result


def to_crosswalk(info: CrosswalkInfo, at_m: float, signal: Signal | None = None) -> Crosswalk | None:
    """횡단보도 하나를 runornot.time_to_stop()에 넣을 값으로 바꾼다.

    at_m은 출발한 곳에서 이 횡단보도까지 걷는 거리다. signal은 받아 둔 실시간 신호다.
    신호등이 없는 횡단보도는 기다리지 않는다고 보고 None을 돌려준다.
    신호등은 있는데 초록·빨강 시간이 비어 있거나 0 이하이면 계산할 수 없으므로 None을 돌려준다.
    이때는 기다리는 시간이 빠진 채로 계산되므로, 부르는 쪽이 "신호 시간을 모른다"는 것을 따로 알려야 한다.
    """
    if not info.has_signal:
        return None
    if info.green_sec is None or info.red_sec is None or info.green_sec <= 0 or info.red_sec < 0:
        return None
    return Crosswalk(at_m=at_m, green_sec=info.green_sec, red_sec=info.red_sec, signal=signal, length_m=info.length_m)
