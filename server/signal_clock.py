"""신호 시간표로 계산한 지금 신호와, 실시간을 언제 불러야 하는지 (seoul-crosswalk-signal 라이브러리의 Signals).

T Data C-ITS 실시간은 하루 1,000번까지다. 그래서 시간표로 계산하고, 실시간은 확인에 쓴다 (2026-12-04).
    1. 실시간 응답을 받을 때마다(구 하나를 부르면 교차로 수십~수백 곳이 온다) 교차로마다 시간표 계산과 견준다 (learn).
    2. 최근 3시간 안의 확인에서 맞은 교차로는 실시간을 부르지 않고 시간표로 답한다 (need_live가 False).
    3. 확인하지 않았거나 틀린 교차로는 실시간을 부른다. 실시간을 못 받으면 확인하지 않은 시간표라도 쓴다 (clock_row).
라이브러리: https://github.com/seokhyeon20261691-jpg/seoul-signal-clock
검증(라이브러리 README, T Data 신호 이력 50일): 확인 없이 ±2초 안 91%, 확인에서 맞은 신호는 그 뒤 15분 98.9%·3시간 97.9%,
틀린 신호는 18% (그래서 틀린 시간표는 쓰지 않는다).

시간표는 두 가지이고, 확인에서 맞은 것 → 지난 날 기록 → 경찰청 순으로 쓴다.
    SIGNAL_HISTORY         history-combine이 T Data 신호 이력(10382) 여러 날로 만든 평일·주말 시간표 JSON
                           (기본 deploy-data/signal_history.json). 교차로 번호로 찾는다
    SIGNAL_CLOCK_PLANS     경찰청 교차로 계획 CSV (기본 deploy-data/signal_clock_plans.csv)
    SIGNAL_CLOCK_PROFILES  경찰청 시간표 위에서 신호마다 맞춰 본 결과 JSON (기본 deploy-data/signal_clock_profiles.json)
                           경찰청 것은 교차로 이름으로 찾는다
파일이 없으면 그 시간표 없이 한다. 확인 결과는 서버 프로세스의 메모리에만 있다 (다시 켜지면 처음부터 확인한다).

계산한 값은 T Data 응답 한 줄과 같은 모양(trsmUtcTime, <방향>PdsgStatNm, <방향>PdsgRmdrCs)으로 만들어 돌려준다.
그래서 실시간 값을 읽는 코드(signals.pedestrian_readings, pick_for_crossing)를 그대로 쓴다.
"""
from __future__ import annotations

import json
import logging
import os
import time

from signals import DIRECTIONS, PEDESTRIAN_REMAIN, PEDESTRIAN_STATUS

log = logging.getLogger(__name__)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PLANS = os.path.join(ROOT, "deploy-data", "signal_clock_plans.csv")
DEFAULT_PROFILES = os.path.join(ROOT, "deploy-data", "signal_clock_profiles.json")
DEFAULT_HISTORY = os.path.join(ROOT, "deploy-data", "signal_history.json")
RETRY_SEC = 300.0   # 읽지 못했으면 이만큼 뒤에 다시 읽어 본다

_clock = None
_failed_at: float | None = None
_history = None
_history_failed = False
_signals = None


def _load():
    """경찰청 시간표 시계(SignalClock)를 한 번만 만든다. 라이브러리나 파일이 없으면 None."""
    global _clock, _failed_at
    if _clock is not None:
        return _clock
    if _failed_at is not None and time.monotonic() - _failed_at < RETRY_SEC:
        return None
    plans = os.getenv("SIGNAL_CLOCK_PLANS") or DEFAULT_PLANS
    profiles = os.getenv("SIGNAL_CLOCK_PROFILES") or DEFAULT_PROFILES
    try:
        from seoul_crosswalk_signal import SignalClock
        clock = SignalClock.from_police_plans(plans)
        with open(profiles, encoding="utf-8") as f:
            clock.load_profiles(json.load(f))
    except (ImportError, OSError, ValueError, KeyError) as e:
        log.warning("signal clock unavailable error=%s", type(e).__name__)
        _failed_at = time.monotonic()
        return None
    _clock = clock
    return clock


def _load_history():
    """지난 날 기록 시간표(HistoryClock)를 한 번만 읽는다. 없으면 None."""
    global _history, _history_failed
    if _history is None and not _history_failed:
        try:
            from seoul_crosswalk_signal import HistoryClock
            _history = HistoryClock.load(os.getenv("SIGNAL_HISTORY") or DEFAULT_HISTORY)
        except (ImportError, OSError, ValueError, KeyError) as e:
            log.warning("signal history unavailable error=%s", type(e).__name__)
            _history_failed = True
    return _history


def reset() -> None:
    """테스트용: 읽어 둔 시계와 확인 결과를 잊는다."""
    global _clock, _failed_at, _history, _history_failed, _signals
    _clock, _failed_at, _history, _history_failed, _signals = None, None, None, False, None


def signals():
    """두 시간표를 묶은 Signals. 둘 다 없으면 None. 경찰청 시계가 나중에 읽히면 그때 붙인다."""
    global _signals
    police, history = _load(), _load_history()
    if police is None and history is None:
        return None
    try:
        from seoul_crosswalk_signal import Signals
    except ImportError:
        return None
    if _signals is None:
        _signals = Signals(history=history, police=police)
    elif _signals.police is None and police is not None:
        _signals.police = police
    return _signals


def _with_name(name: str | None, itst_id: str | None):
    s = signals()
    if s is not None and itst_id is not None and name:
        s.names[str(itst_id)] = name   # 경찰청 시간표는 이름으로 찾는다
    return s


def learn(itst_id: str, row: dict, name: str | None = None) -> None:
    """받은 실시간 응답 한 줄로 그 교차로의 시간표 계산을 확인한다. 호출은 늘지 않는다."""
    s = _with_name(name, itst_id)
    if s is None or not isinstance(row, dict):
        return
    try:
        s.learn(str(itst_id), row)
    except (TypeError, ValueError, KeyError) as e:   # 응답 모양이 이상해도 답은 계속한다
        log.info("signal check skipped itst=%s error=%s", itst_id, type(e).__name__)


def need_live(name: str, itst_id: str | None, now: float) -> bool:
    """이 교차로의 실시간을 불러야 하나. 최근 확인에서 보행 신호가 모두 맞았으면 False."""
    if itst_id is None:
        return True
    s = _with_name(name, itst_id)
    return s is None or s.need_live(str(itst_id), now)


def clock_row(name: str, now: float, itst_id: str | None = None, checked_only: bool = False) -> dict | None:
    """그 교차로의 보행 신호를 시간표로 계산해 T Data 응답 한 줄 모양으로. 계산할 수 있는 신호가 없으면 None.
    checked_only면 최근 확인에서 맞은 시간표만 쓴다. itst_id를 모르면 경찰청 시간표(이름)로만 계산한다."""
    if itst_id is None:
        clock = _load()
        if clock is None:
            return None
        states = {sig: clock.state(name, sig, now) for sig in clock.signals(name)}
    else:
        s = _with_name(name, itst_id)
        if s is None:
            return None
        states = {sig: s.state(str(itst_id), sig, now, checked_only=checked_only) for sig in s.signals(str(itst_id))}
    row: dict = {"trsmUtcTime": now * 1000}
    sources = set()
    for signal, state in states.items():
        code = signal[: -len("Pdsg")]
        if state is None or not signal.endswith("Pdsg") or code not in DIRECTIONS:
            continue
        row[code + PEDESTRIAN_STATUS] = "protected-Movement-Allowed" if state.green else "stop-And-Remain"
        row[code + PEDESTRIAN_REMAIN] = round(state.remain_sec * 10)
        sources.add(state.source)
    if len(row) == 1:
        return None
    row["source"] = "history" if sources == {"history"} else "clock"
    return row


def _hhmm(second: float) -> str:
    second = int(round(second))
    return f"{second // 3600:02d}:{second % 3600 // 60:02d}"


def explain(itst_id: str | None, code: str, now: float) -> dict:
    """시간표로 계산한 그 보행 신호(code, 예: "sw")가 어느 시간표 칸이고 실시간으로 확인됐는지 — 화면의 "19:30–21:00 시간표" 줄.
    {"slot": {"from", "to"} 또는 None, "check": {"how", "at"} 또는 None}. 모르면 둘 다 None."""
    s = signals() if itst_id is not None else None
    got = None
    if s is not None:
        try:
            got = s.explain(str(itst_id), code + "Pdsg", now)
        except (AttributeError, TypeError, ValueError, KeyError):   # 옛 라이브러리(explain 없음)이거나 시간표 모양이 이상하다
            got = None
    if not got:
        return {"slot": None, "check": None}
    span, check = got.get("span"), got.get("check")
    return {"slot": {"from": _hhmm(span[0]), "to": _hhmm(span[1])} if span else None,
            "check": {"how": getattr(check, "how", "time"), "at": round(check.at)} if check is not None else None}


CROSS_MPS = 1.2   # 횡단보도를 건너는 걷는 속도 (osmwalk.WALK_MPS와 같다)


def crossing_wait(intersections, need_sec: float = 0.0):
    """osmwalk 길 고르기에 넣을 기다림 함수 wait(lat, lng, path, at) → 초 (모르면 None).

    횡단보도 가운데(lat, lng)에서 40 m 안의 신호 교차로를 찾고, 건너는 방향(path)으로 그 교차로의 보행 신호를 고른 뒤
    at(에포크 초)의 신호를 시간표로 계산한다 (확인에서 틀린 시간표는 쓰지 않는다).
    초록이고 건너는 데(need_sec) 충분히 남았으면 0, 아니면 다음 초록까지.
    """
    from geometry import distance_m
    from signals import names_for_crossing, nearest_intersection

    # 자리마다 기억하는 것은 가까운 교차로와 그 보행 신호 이름들뿐이다. 건너는 방향(path)에 따른 이름 고르기는
    # 부를 때마다 한다 — 같은 자리를 반대 방향으로 건널 때 처음 고른 이름을 쓰면 안 된다 (2026-12-04 버그 점검)
    found: dict[tuple, tuple | None] = {}

    def wait(lat: float, lng: float, path, at: float) -> float | None:
        if signals() is None:
            return None
        key = (round(lat, 5), round(lng, 5))
        if key not in found:
            item = nearest_intersection(lat, lng, intersections, 40.0)
            s = _with_name(item.name, item.itst_id) if item else None
            codes = [x[: -len("Pdsg")] for x in s.signals(str(item.itst_id)) if x.endswith("Pdsg")] if s else []
            found[key] = (item, codes) if codes else None
        if found[key] is None:
            return None
        item, codes = found[key]
        s, itst = signals(), str(item.itst_id)
        names = names_for_crossing(codes, item.lat, item.lng, path)
        states = [s.state(itst, n + "Pdsg", at) for n in names]
        if not states or any(x is None for x in states) or len({x.green for x in states}) > 1:
            return None   # 갈래를 모르는 횡단보도에서 두 신호가 다르면 고르지 않는다 (실시간 쪽 pick_for_crossing과 같게)
        signal, state = names[0] + "Pdsg", states[0]
        if not state.green:
            return state.remain_sec
        # 초록이 건너는 데 걸리는 시간보다 짧게 남았으면 다음 초록을 기다린다 (남은 0.3초에 닿아도 0초로 세던 것)
        length = sum(distance_m(a[0], a[1], b[0], b[1]) for a, b in zip(path, path[1:])) if path else 0.0
        if state.remain_sec >= max(need_sec, length / CROSS_MPS):
            return 0.0
        after = s.state(itst, signal, at + state.remain_sec + 0.5)
        return None if after is None or after.green else state.remain_sec + 0.5 + after.remain_sec

    return wait
