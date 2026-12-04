"""신호를 알 수 없는 횡단보도 한 곳에서 기다릴 시간의 어림 (build_signal_wait.py가 만든 deploy-data/signal_wait.json).

    곁에 C-ITS 교차로가 있다   그 교차로의 그 시간(시)의 [cycle, green]으로  빨강² / (2·cycle)
                               그 시간 값이 없으면 가장 가까운 시간의 값
    없다                       횡단보도 길이 구간의 평균 기다림 (전국횡단보도표준데이터의 서울 줄)
    어림표가 없거나 길이도 모른다   runornot.UNKNOWN_SIGNAL_WAIT_SEC (30초)

환경 변수 SIGNAL_WAIT가 없으면 저장소의 deploy-data/signal_wait.json을 찾는다.
"""
from __future__ import annotations

import json
import logging
import os
import time

import runornot
from build_signal_wait import expected_wait

log = logging.getLogger(__name__)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PATH = os.path.join(ROOT, "deploy-data", "signal_wait.json")
KST = 9 * 3600

_model: dict | None = None
_failed = False


def _load() -> dict | None:
    global _model, _failed
    if _model is None and not _failed:
        try:
            with open(os.getenv("SIGNAL_WAIT") or DEFAULT_PATH, encoding="utf-8") as f:
                _model = json.load(f)
        except (OSError, ValueError) as e:
            log.warning("signal wait model unavailable error=%s", type(e).__name__)
            _failed = True
    return _model


def usable_green(green: float, length_m: float) -> float:
    """초록 가운데 "지금 닿으면 바로 건너는" 몫. 남은 초록이 건너는 시간(뛰는 속도, runornot.time_to_stop과 같다)보다
    짧으면 다음 초록을 기다린다 — 실시간 신호로 셀 때와 같은 규칙이다 (2026-12-04, 전에는 초록 전체로 셈해 덜 기다리게 나왔다).
    길이를 모르면(0) 초록 전체."""
    return max(0.0, green - max(0.0, length_m) / runornot.SPEEDS_MPS["run"])


def guess_wait(itst_id: str | None, length_m: float, at: float | None = None) -> float:
    """신호를 알 수 없는 횡단보도 한 곳에서 기다릴 시간(초)의 어림. at은 닿는 때(에포크 초, 없으면 지금)."""
    model = _load()
    if model is None:
        return runornot.UNKNOWN_SIGNAL_WAIT_SEC
    hours = model.get("cits", {}).get(str(itst_id)) if itst_id is not None else None
    if hours:
        hour = int(((at if at is not None else time.time()) + KST) % 86400 // 3600)
        for step in range(13):
            for h in {(hour - step) % 24, (hour + step) % 24}:
                if hours[h] is not None:
                    cycle, green = hours[h]
                    return expected_wait(cycle, usable_green(green, length_m))
    if length_m > 0 and model.get("lengthWaits"):
        return float(model["lengthWaits"][sum(length_m >= e for e in model["lengthEdges"])])
    return runornot.UNKNOWN_SIGNAL_WAIT_SEC
