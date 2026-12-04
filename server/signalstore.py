"""횡단보도 신호의 "되풀이되는 모양"을 재서 파일에 두고 꺼내 쓴다.

왜 재 두어야 하나 (2026-11-28~29에 서울의 교차로에서 확인했다):
    횡단보도 자료의 초록·빨강 시간은 믿을 수 없다. 빨강이 62초와 34.5초로 번갈아 나오는 곳에 "빨강 34초"만 적혀 있었다.
    모양은 시간대에 따라 바뀐다. 토요일 밤 11시와 일요일 낮 12시 반에 다섯 곳을 쟀더니, 다섯 곳 모두
    초록은 그대로이고 빨강이 10초씩 길었다. 밤에 잰 모양으로 낮의 신호를 맞히면 절반도 못 맞혔다.

그래서 모양을 (교차로, 방향 이름, 시간대)마다 따로 둔다. 다른 시간대의 모양은 꺼내 주지 않는다.
틀린 모양으로 계산하는 것보다 "모른다"로 두고 범위로 계산하는 편이 안전하기 때문이다.

    time_band()        어떤 시각이 어느 시간대인가
    patterns_at()      그 교차로에 대해, 그 시각의 시간대에 재 둔 모양 전부
    put_pattern()      잰 모양을 넣는다
    get_pattern()      그 시각의 시간대에 잰 모양을 꺼낸다. 없으면 None
    contradicts()      지금 받은 신호가 그 모양과 어긋나는가
    load_store() / save_store()   파일에서 읽고 쓴다

파일은 저장소에 넣지 않는다. T Data의 이용 조건을 아직 확인하지 않았고, 재는 때마다 바뀌는 값이기 때문이다.
"""
import json
import math
import os
from datetime import datetime, timedelta, timezone

from runornot import SIGNAL_TOLERANCE_SEC, Pattern, Signal

KST = timezone(timedelta(hours=9))

try:   # 한국 공휴일 목록 (seoul-signal-clock). 라이브러리가 없으면 공휴일을 가리지 않는다
    from seoul_crosswalk_signal.holidays_kr import is_holiday as _is_holiday
except ImportError:
    def _is_holiday(day) -> bool:
        return False

# ---------------------------------------------------------------- 설정값
# 하루를 나누는 시간대. (시작 시, 끝 시, 이름). 경계는 임시로 정한 것이다.
# 신호가 실제로 몇 시에 바뀌는지는 확인하지 못했다. 밤 11시와 낮 12시 반이 다르다는 것만 안다.
HOUR_BANDS = ((0, 7, "새벽"), (7, 10, "아침"), (10, 17, "낮"), (17, 20, "저녁"), (20, 24, "밤"))
MAX_PATTERN_AGE_DAYS = 30.0  # 잰 지 이보다 오래된 모양은 쓰지 않는다. 신호 계획이 바뀌었을 수 있다


def time_band(at: float) -> str:
    """에포크 초 at이 어느 시간대인지를 "평일 낮", "주말 밤"처럼 돌려준다. 한국 시각으로 본다. 공휴일은 주말로 센다."""
    moment = datetime.fromtimestamp(at, KST)
    day = "주말" if moment.weekday() >= 5 or _is_holiday(moment.date()) else "평일"
    for start, end, name in HOUR_BANDS:
        if start <= moment.hour < end:
            return f"{day} {name}"
    return f"{day} 밤"


def put_pattern(store: dict, itst_id: str, code: str, pattern: Pattern, measured_at: float) -> None:
    """잰 모양을 넣는다. 같은 (교차로, 방향 이름, 시간대)에 이미 있으면 새 것으로 바꾼다.

    store는 {교차로 번호: {시간대: {방향 이름: {"pattern": [[초록, 빨강], ...], "measured_at": 에포크 초}}}} 꼴이다.
    """
    band = store.setdefault(str(itst_id), {}).setdefault(time_band(measured_at), {})
    band[code] = {"pattern": [[float(g), float(r)] for g, r in pattern], "measured_at": float(measured_at)}


def _read_entry(entry, at: float) -> Pattern | None:
    """파일의 한 칸을 모양으로 읽는다. 값이 이상하거나 너무 오래됐으면 None."""
    if not isinstance(entry, dict):
        return None
    try:
        measured_at = float(entry["measured_at"])
        pattern = tuple((float(g), float(r)) for g, r in entry["pattern"])
    except (KeyError, TypeError, ValueError):
        return None
    numbers = [measured_at] + [x for pair in pattern for x in pair]
    if not pattern or not all(math.isfinite(x) for x in numbers) or any(g <= 0 or r < 0 for g, r in pattern):
        return None
    if at - measured_at > MAX_PATTERN_AGE_DAYS * 86400:
        return None
    return pattern


def patterns_at(store: dict, itst_id: str, at: float) -> dict[str, Pattern]:
    """그 교차로에 대해, 시각 at과 같은 시간대에 재 둔 모양을 방향 이름마다 돌려준다. 없으면 빈 것.

    다른 시간대에 잰 모양은 돌려주지 않는다. 잰 지 MAX_PATTERN_AGE_DAYS 넘은 것도 돌려주지 않는다.
    파일의 값이 이상하면(수가 아니거나, 초록이 0 이하이거나, 모양이 다르면) 없는 것으로 본다.
    """
    by_band = store.get(str(itst_id)) if isinstance(store, dict) else None
    by_code = by_band.get(time_band(at)) if isinstance(by_band, dict) else None
    if not isinstance(by_code, dict):
        return {}
    result = {}
    for code, entry in by_code.items():
        pattern = _read_entry(entry, at)
        if pattern is not None:
            result[code] = pattern
    return result


def get_pattern(store: dict, itst_id: str, code: str, at: float) -> Pattern | None:
    """그 교차로의 그 방향 이름에 대해, 시각 at과 같은 시간대에 잰 모양을 꺼낸다. 없으면 None. (patterns_at의 설명)"""
    return patterns_at(store, itst_id, at).get(code)


def contradicts(signal: Signal, pattern: Pattern) -> bool:
    """지금 받은 신호가 그 모양으로는 있을 수 없는 값인가.

    남은 시간이 그 색의 어느 구간보다도 길면 모양이 바뀐 것이다. (빨강이 95초까지인 모양인데 "빨강, 103초 남음")
    SIGNAL_TOLERANCE_SEC만큼은 봐준다. 어긋나면 그 모양을 쓰지 않는다. 서버는 그때 경고를 로그에 남기고
    횡단보도 자료로 계산한다. 다시 재는 것은 사람이 measure_signals.py로 한다.
    어긋나지 않는다고 모양이 맞다는 뜻은 아니다. 대부분의 값은 모양이 조금 바뀌어도 어긋나 보이지 않는다.
    """
    longest = max(g if signal.is_green else r for g, r in pattern)
    return signal.remain_sec > longest + SIGNAL_TOLERANCE_SEC


def load_store(path: str) -> dict:
    """파일에서 읽는다. 파일이 없으면 빈 것을 돌려준다. 내용이 JSON이 아니면 ValueError를 낸다."""
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        try:
            data = json.load(f)
        except json.JSONDecodeError as e:
            raise ValueError(f"신호 모양 파일을 읽을 수 없다: {path}") from e
    if not isinstance(data, dict):
        raise ValueError(f"신호 모양 파일의 모양이 다르다: {path}")
    return data


def save_store(path: str, store: dict) -> None:
    """파일에 쓴다. 쓰다가 멈춰도 원래 파일이 망가지지 않게, 옆에 쓴 뒤 바꿔 놓는다."""
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(store, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(temp, path)
