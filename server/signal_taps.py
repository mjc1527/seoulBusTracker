"""직접 재서 배운 신호(실시간 신호가 없는 신호등)로 지금 신호를 계산한다 (2026-12-04).

C-ITS 밖의 신호등(단일로 횡단보도 등)은 실시간도 지난 날 기록도 없다. 그 자리에서 초록이 켜지고 꺼지는 순간을
재면(client/public/tap.html → build_signal_taps.py) seoul-crosswalk-signal의 TapLearner가 주기·위상·초록 길이를 고른다.
그 결과 파일을 읽어 걷는 시간 계산(walkroute.crosswalks_with_signals)과 지도 팝업(/api/signal-learned)에 쓴다.

    SIGNAL_TAPS   build_signal_taps.py가 만든 JSON (기본 deploy-data/signal_taps.json). 없으면 배운 신호 없이 한다

배운 신호는 실시간이 아니라 계산이다. 검증에서 다른 날 초록 켜짐이 ±4초 안에 든 것이 95%였다(라이브러리 taps.py).
그래서 기다림을 계산할 때는 초록을 앞뒤로 MARGIN_SEC씩 좁혀 본다: 실제가 4초 일찍·늦게 바뀌어도
"건널 수 있다"고 잘못 말하지 않는다. 화면에 보여 주는 남은 시간은 좁히지 않은 값이다.
"""
from __future__ import annotations

import json
import logging
import os

from geometry import distance_m
from runornot import Signal

log = logging.getLogger(__name__)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_TAPS = os.path.join(ROOT, "deploy-data", "signal_taps.json")
MATCH_M = 40.0      # 횡단보도 가운데에서 이 안의 배운 신호등을 쓴다 (build_signal_taps.py의 MATCH_M과 같다)
MARGIN_SEC = 4.0    # 기다림 계산에서 초록을 앞뒤로 좁히는 몫

_loaded: tuple | None = None   # (TapClock, {번호: (위도, 경도, 길이)}) 또는 배운 것이 없으면 (None, {})
_file: tuple | None = None     # 파일에서 읽은 (fits, where) — 개발자가 그 자리에서 지켜본 것
_store: tuple = ({}, {})       # 저장소에서 읽은 (fits, where) — 사용자들이 걸으며 잡은 것 (crossing_log.refresh)


def _where(raw: dict) -> dict:
    return {k: (float(v[0]), float(v[1]), float(v[2] or 0)) for k, v in raw.items()}


def _read_file() -> tuple:
    global _file
    if _file is None:
        path = os.getenv("SIGNAL_TAPS") or DEFAULT_TAPS
        try:
            with open(path, encoding="utf-8") as f:
                got = json.load(f)
            _file = (dict(got.get("fits", {})), _where(got.get("where", {})))
        except FileNotFoundError:
            _file = ({}, {})
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as e:
            log.warning("signal taps unavailable error=%s", type(e).__name__)
            _file = ({}, {})
    return _file


def _load() -> tuple:
    """파일과 저장소의 배운 것을 합친 (TapClock, where). 같은 신호등이면 파일(그 자리에서 지켜본 것)을 쓴다."""
    global _loaded
    if _loaded is None:
        (file_fits, file_where), (store_fits, store_where) = _read_file(), _store
        fits = {**store_fits, **file_fits}
        where = {**store_where, **file_where}
        try:
            from seoul_crosswalk_signal import TapClock
        except ImportError:
            fits = {}
        _loaded = (TapClock(fits), where) if fits else (None, {})
    return _loaded


def _usable(kinds: dict) -> bool:
    return any(f.get("usable") for bands in (kinds or {}).values() for f in (bands or {}).values())


def set_store(fits: dict, where: dict) -> None:
    """저장소에서 배운 것을 넣는다 (crossing_log). 쓸 수 있는 칸이 하나라도 있는 번호만. 모양이 틀리면 넣지 않는다."""
    global _store, _loaded
    try:
        keep = {k: v for k, v in fits.items() if _usable(v) and k in where}
        _store = (keep, _where({k: where[k] for k in keep}))
    except (ValueError, TypeError, IndexError, AttributeError):
        return
    _loaded = None


def lookup(cw_key: str | None, lat: float | None, lng: float | None, max_m: float = MATCH_M) -> str | None:
    """이 횡단보도의 배운 신호등 번호. 없으면 None.

    사용자들이 걸으며 잡은 것(저장소)은 그 횡단보도의 관리번호(cw_key)로만 찾는다 — 같은 교차로의 직각 횡단보도는
    위상이 거의 반대라 가까운 번호를 빌려 쓰면 안 된다. 개발자가 그 자리에서 잰 것(파일)은 위치로 찾는다
    (재는 페이지가 위치로 번호를 골랐기 때문이다)."""
    _load()
    if cw_key and cw_key in _store[0]:
        return cw_key
    if lat is None or lng is None:
        return None
    file_where = _read_file()[1]
    best = min(((distance_m(lat, lng, p[0], p[1]), key) for key, p in file_where.items()), default=None)
    return best[1] if best is not None and best[0] <= max_m else None


def reset() -> None:
    """테스트용: 읽어 둔 파일과 저장소의 것을 잊는다."""
    global _loaded, _file, _store
    _loaded, _file, _store = None, None, ({}, {})


def known(key: str) -> bool:
    """배운 신호등 번호인가."""
    return key in _load()[1]


def nearest(lat: float, lng: float, max_m: float = MATCH_M) -> str | None:
    """(lat, lng)에서 max_m 안의 가장 가까운 배운 신호등 번호(횡단보도관리번호). 없으면 None."""
    clock, where = _load()
    if clock is None:
        return None
    best = min(((distance_m(lat, lng, p[0], p[1]), key) for key, p in where.items()), default=None)
    return best[1] if best is not None and best[0] <= max_m else None


def fit_at(key: str, at: float) -> dict | None:
    """그 시각(요일 종류·시간대 칸)에 쓸 수 있는 배운 결과 {"cycle", "phase", "green", ...}. 없으면 None."""
    clock, _ = _load()
    return None if clock is None else clock.fit_at(key, at)


def light(key: str, at: float) -> dict | None:
    """화면에 보여 줄 지금 신호 {"green": bool, "remainSec": 초}. 배운 결과가 없으면 None."""
    clock, _ = _load()
    state = None if clock is None else clock.state(key, at)
    if state is None:
        return None
    return {"green": state.green, "remainSec": round(state.remain_sec, 1)}


def slot(key: str, at: float) -> dict | None:
    """그 시각에 쓰는 배운 결과의 시간대 칸 {"from": "13:00", "to": "17:00"}. 없으면 None."""
    clock, _ = _load()
    span = clock.span(key, at) if clock is not None and hasattr(clock, "span") else None
    if span is None:
        return None
    hm = lambda x: f"{int(x) // 3600:02d}:{int(x) % 3600 // 60:02d}"
    return {"from": hm(span[0]), "to": hm(span[1])}


def for_walk(key: str, departed_at: float, arrive_by: float) -> tuple[Signal, float, float] | None:
    """걷는 시간 계산에 넣을 (출발한 순간의 신호(t=0), 초록, 빨강). 초록은 앞뒤로 MARGIN_SEC씩 좁힌 값이다.

    출발부터 arrive_by(에포크 초, 늦어도 이때까지는 닿는다)까지 같은 배운 결과가 이어져야 쓴다.
    시간대 칸이 바뀌면(주기가 바뀌는 때) 계산이 이어지지 않으므로 None.
    """
    first, last = fit_at(key, departed_at), fit_at(key, arrive_by)
    if first is None or first != last:
        return None
    cycle, green = float(first["cycle"]), float(first["green"]) - 2 * MARGIN_SEC
    if green <= 0:
        return None
    from seoul_crosswalk_signal.history import kst_midnight
    pos = (departed_at - kst_midnight(departed_at) - first["phase"] - MARGIN_SEC) % cycle
    is_green = pos < green
    remain = (green if is_green else cycle) - pos
    return Signal(0.0, is_green, remain), green, cycle - green
