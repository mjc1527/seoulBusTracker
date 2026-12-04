"""걸으며 잡은 횡단보도 기록을 모아 실시간이 없는 신호등을 배운다 (3단계, 2026-12-04).

사용자에게 묻지 않는다. 안내 중인 화면(client/src/crossingWatch.js)이 위치만 보고 횡단보도마다 하나씩 잡는다.
    start   횡단보도 앞에 서 있다가 걷기 시작한 순간. 초록이 켜진 순간에서 사람이 반응하는 만큼(REACTION_SEC) 뒤다
    pass    서지 않고 그냥 건넌 순간. "그때는 초록이었다"는 기록 (지금은 모으기만 하고 배우는 데는 쓰지 않는다)
    waitSec start 앞에 서 있던 시간. "빨강이 적어도 이만큼"이라는 기록 (모으기만)

받기: POST /api/crossings {"ticket": 달릴지 말지 답의 표, "events": [{"key": 관리번호, "sig": 그 번호의 서명, "ageSec": 몇 초 전,
    "kind", "waitSec"}]}
    - 시각은 폰 시계를 믿지 않는다: 화면은 "몇 초 전"(ageSec)을 보내고 서버가 받은 시각에서 뺀다.
    - 표(usage_log.read_ticket)가 없거나 틀리면 버린다.
    - 서버가 길 안내에 넣어 준 횡단보도만 받는다: 횡단보도 표시에 실린 서명(cwSig, usage_log.sign_crossing)이 맞아야 하고,
      기록의 시각은 그 서명을 만든 때보다 SIG_SLACK_SEC 넘게 앞설 수 없다. (표는 안내 중 30초마다 새로 나와서
      표가 나온 시각으로 거르면 진짜 기록의 절반쯤이 버려졌다 — 2차 검토)
    - 횡단보도 자료에 있는 신호등 횡단보도 번호만. 한 표로 횡단보도 MAX_KEYS_PER_TICKET곳·곳마다 종류별 한 번까지.
    - 관리번호와 1초 단위 시각만 남긴다. 좌표·기기·IP·사용자 구분값은 받지도 남기지도 않는다.
      (중복 막는 키는 표 번호와 관리번호를 해시해 둔다 — 한 사람이 지난 횡단보도의 순서가 저장소에 남지 않게)
저장(Upstash Redis): "cw:<관리번호>" 목록(새것이 앞, KEEP개, KEEP_DAYS 뒤 사라짐), "cw:keys" 집합,
    새 기록이 온 번호를 모으는 "cw:changed" 집합.
배우기(learn): 바뀐 번호를 LEARN_BATCH개씩 꺼내 다시 맞추고 "cwfit"에 합쳐 둔다(번호마다 결과).
    최근 FRESH_DAYS 안의 start만, 번호마다 최근 MAX_STARTS개만. 걸음에서 잡은 기록이라 흔들림 SIGMA_SEC(3초),
    서로 다른 날 3일 이상, 들어맞는 기록 3개 이상(이웃 주기가 있어도 3개 — 사람이 그 자리에서 지켜본 기록이 아니고,
    익명 기록이라 가짜를 다 막을 수 없어 하루 이틀 몫으로는 정하지 않는다).
    150 m 안 C-ITS 교차로의 주기는 시간대 칸마다 그 칸의 시각으로 구해 사전 확률로 쓴다.
    저장소를 하나라도 못 읽으면 결과를 쓰지 않고 그만둔다(배운 것을 빈 것으로 덮지 않는다).
쓰기: 요청마다 refresh()가 "cwfit"을 읽어(REFRESH_SEC마다 한 번) signal_taps에 넣는다. 바뀐 번호가 있고 배운 지
    LEARN_EVERY_SEC가 지났으면 그 요청에서 한 번 배운다(잠금으로 한 서버만, 계산은 스레드에서).
    관리자는 POST /api/crossings/learn으로 바로 배운다 (Vercel cron으로 부르게 하면 요청 안에서 배우지 않아도 된다).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time

from fastapi import APIRouter, Header, HTTPException, Response
from pydantic import BaseModel, Field

import signal_taps
from usage_log import TICKET_SEC, _redis, read_crossing_sig, read_ticket

log = logging.getLogger(__name__)
router = APIRouter()

KINDS = ("start", "pass")
KEY_RE = re.compile(r"^[0-9A-Za-z-]{4,24}$")
MAX_EVENTS = 20             # 한 번에 받는 기록 수
MAX_KEYS_PER_TICKET = 12    # 한 표로 기록을 남길 수 있는 횡단보도 수 (한 번 걷는 길의 횡단보도는 이보다 적다)
KEEP = 300                  # 횡단보도마다 남기는 기록 수
KEEP_DAYS = 60              # 기록 목록이 사라지는 날 수 (마지막 기록부터)
FRESH_DAYS = 42             # 배울 때 쓰는 기록의 날 수 (신호 시간표가 바뀌면 옛 위상을 버리게)
MAX_STARTS = 40             # 번호마다 배울 때 쓰는 최근 start 수 (계산 시간 O(15·n²))
REACTION_SEC = 1.5          # 초록이 켜지고 걷기 시작하기까지 (C-ITS 횡단보도의 기록으로 다시 맞출 값)
SIGMA_SEC = 3.0             # 걸음에서 잡은 순간의 흔들림
MIN_TAPS = 3                # 걸음 기록은 이웃 주기가 있어도 3개 이상
MIN_DAYS = 3                # 그것이 서로 다른 3일 이상에서 (익명 기록이라 가짜를 다 막을 수 없다 — 하루 이틀 몫으로는 정하지 않게)
REFRESH_SEC = 600.0         # 배운 결과를 저장소에서 다시 읽는 간격
LEARN_EVERY_SEC = 3600.0    # 요청 안에서 배우는 간격
LEARN_BATCH = 30            # 한 번에 다시 맞추는 번호 수
SIG_SLACK_SEC = 600         # 기록의 시각은 그 번호의 서명을 만든 때보다 이만큼까지 앞서도 된다
                            # (안내 중 30초마다 길을 다시 구하면 서명도 새로 나온다. 기록은 보내기 몇십 초 전의 순간이다)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class CrossingEvent(BaseModel):
    key: str = Field(max_length=24)
    ageSec: float              # 그 순간이 보내기 몇 초 전이었나 (폰 시계가 틀려도 차이는 맞다)
    sig: str | None = Field(default=None, max_length=40)   # 길 답의 횡단보도 표시에 실려 온 cwSig
    kind: str = Field(max_length=8)
    waitSec: float | None = None


class CrossingEvents(BaseModel):
    ticket: str | None = Field(default=None, max_length=600)
    events: list[CrossingEvent] = Field(default_factory=list, max_length=MAX_EVENTS)


def _hash(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:20]


def clean_event(ev: CrossingEvent, now: float, known: dict) -> dict | None:
    """받을 수 있는 기록이면 저장할 모양으로. 아니면 None. known: 신호등 횡단보도 번호들 (_crosswalk_points).
    서버가 길 안내에 넣어 준 번호(cwSig 서명이 맞는 것)만, 그 서명을 만든 때 무렵의 시각만 받는다."""
    if ev.kind not in KINDS or not KEY_RE.match(ev.key) or ev.key not in known:
        return None
    made = read_crossing_sig(ev.key, ev.sig, now)
    if made is None or not (-5 <= ev.ageSec <= TICKET_SEC):
        return None
    at = now - max(ev.ageSec, 0.0)
    if at < made - SIG_SLACK_SEC:
        return None
    row = {"at": round(at), "k": ev.kind}
    if ev.kind == "start" and ev.waitSec is not None and 0 <= ev.waitSec <= 300:
        row["w"] = round(ev.waitSec)
    return row


@router.post("/api/crossings", status_code=204)
async def take(body: CrossingEvents) -> Response:
    t = read_ticket(body.ticket)
    if t is None:
        return Response(status_code=204)
    now = time.time()
    known = await asyncio.to_thread(_crosswalk_points)
    tid = str(t.get("id"))
    for ev in body.events[:MAX_EVENTS]:
        row = clean_event(ev, now, known)
        if row is None:
            continue
        # 한 표로 이 번호·종류는 한 번, 번호는 MAX_KEYS_PER_TICKET곳까지
        got = await _redis([["SET", f"used:cw:{_hash(tid, ev.key, ev.kind)}", 1, "NX", "EX", TICKET_SEC],
                            ["SADD", f"used:cwk:{_hash(tid)}", _hash(tid, ev.key)],
                            ["EXPIRE", f"used:cwk:{_hash(tid)}", TICKET_SEC],
                            ["SCARD", f"used:cwk:{_hash(tid)}"]])
        if not got or (got[0] or {}).get("result") != "OK" or ((got[3] or {}).get("result") or 0) > MAX_KEYS_PER_TICKET:
            continue
        key = f"cw:{ev.key}"
        await _redis([["LPUSH", key, json.dumps(row, separators=(",", ":"))], ["LTRIM", key, 0, KEEP - 1],
                      ["EXPIRE", key, KEEP_DAYS * 86400], ["SADD", "cw:keys", ev.key], ["SADD", "cw:changed", ev.key]])
    return Response(status_code=204)


# ---------------------------------------------------------------- 배우기
_crosswalks: dict | None = None
_neighbors: tuple | None = None


def _crosswalk_points() -> dict:
    """관리번호("서울" 뗀 것) → (위도, 경도, 길이). 신호등 있는 줄만."""
    global _crosswalks
    if _crosswalks is None:
        from build_signal_taps import signal_crosswalks
        path = os.getenv("CROSSWALK_CSV") or os.path.join(ROOT, "deploy-data", "crosswalks.csv")
        try:
            rows = signal_crosswalks(path)
        except OSError:
            rows = []
        points: dict = {}
        for key, lat, lng, length in rows:
            k = key.removeprefix("서울")
            if k not in points or (length and not points[k][2]):
                points[k] = (lat, lng, length)
        _crosswalks = points
    return _crosswalks


def _neighbor_data() -> tuple:
    """(C-ITS 교차로 위치, 지난 날 기록 시간표). 없으면 빈 것."""
    global _neighbors
    if _neighbors is None:
        import csv
        intersections, schedules = {}, {}
        try:
            with open(os.path.join(ROOT, "deploy-data", "cits_intersections.csv"), encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f):
                    intersections[r["itstId"]] = (float(r["lat"]), float(r["lon"]))
            with open(os.getenv("SIGNAL_HISTORY") or os.path.join(ROOT, "deploy-data", "signal_history.json"),
                      encoding="utf-8") as f:
                schedules = json.load(f).get("schedules", {})
        except (OSError, ValueError, KeyError) as e:
            log.warning("crossing learn neighbors unavailable error=%s", type(e).__name__)
        _neighbors = (intersections, schedules)
    return _neighbors


def fit_rows(rows_by_key: dict[str, list[dict]], now: float | None = None) -> dict:
    """{관리번호: [저장한 기록]} → {관리번호: {"where": [위도, 경도, 길이], "fits": {요일 종류: {칸: Fit}}}}.
    자료에 없는 번호·start가 없는 번호는 빠진다."""
    from seoul_signal_clock.taps import TapLearner
    from build_signal_taps import neighbor_cycle
    now = time.time() if now is None else now
    points = _crosswalk_points()
    intersections, schedules = _neighbor_data()
    out: dict = {}
    for key, rows in rows_by_key.items():
        if key not in points:
            continue
        starts = sorted(float(r["at"]) for r in rows
                        if r.get("k") == "start" and now - float(r.get("at", 0)) <= FRESH_DAYS * 86400)[-MAX_STARTS:]
        if not starts:
            continue
        lat, lng, length = points[key]
        learner = TapLearner(sigma=SIGMA_SEC, min_taps=MIN_TAPS, min_taps_neighbor=MIN_TAPS, min_days=MIN_DAYS)
        for t in starts:
            learner.add(key, t - REACTION_SEC)
        fits: dict = {}
        for (_, kind, band), slot in learner.starts.items():
            # 이웃 주기는 그 칸의 시각(가운데 기록)으로 구한다 — 칸마다 주기가 다르다
            mid = sorted(day + sec for sec, day in slot)[len(slot) // 2]
            prior = neighbor_cycle((lat, lng), mid, intersections, schedules) if intersections else None
            f = learner.fit_one(slot, (), prior, length or None)
            if f is not None:
                fits.setdefault(kind, {})[str(band)] = f.to_dict()
        if fits:
            out[key] = {"where": [lat, lng, length], "fits": fits, "last": starts[-1]}
    return out


async def learn(batch: int = LEARN_BATCH) -> dict | None:
    """바뀐 번호를 batch개 꺼내 다시 맞추고 "cwfit"에 합친다. 저장소를 못 읽으면 아무것도 쓰지 않고 None."""
    got = await _redis([["SRANDMEMBER", "cw:changed", batch], ["GET", "cwfit"]])
    if got is None:
        return None
    keys = [k for k in (got[0] or {}).get("result") or [] if KEY_RE.match(str(k))]
    try:
        old = json.loads((got[1] or {}).get("result") or "null") or {}
    except ValueError:
        old = {}
    by_key = dict(old.get("byKey") or {})
    if keys:
        lists = await _redis([["LRANGE", f"cw:{k}", 0, KEEP - 1] for k in keys])
        if lists is None or len(lists) != len(keys) or any(r is None or "error" in r for r in lists):
            log.warning("crossing learn read failed keys=%d", len(keys))
            return None
        rows_by_key: dict[str, list[dict]] = {}
        for k, res in zip(keys, lists):
            rows = []
            for text in res.get("result") or []:
                try:
                    rows.append(json.loads(text))
                except ValueError:
                    continue
            rows_by_key[k] = rows
        fitted = await asyncio.to_thread(fit_rows, rows_by_key)
        for k in keys:
            if k in fitted:
                by_key[k] = fitted[k]
            else:
                by_key.pop(k, None)
    # 새 기록이 FRESH_DAYS 동안 오지 않은 번호는 뺀다 (신호 시간표가 바뀌었을 수 있다)
    by_key = {k: v for k, v in by_key.items() if _fresh(v)}
    out = {"built": time.time(), "byKey": by_key}
    saved = await _redis([["SET", "cwfit", json.dumps(out, ensure_ascii=False, separators=(",", ":"))]]
                         + ([["SREM", "cw:changed", *keys]] if keys else []))
    if saved is None:
        return None
    usable = sum(1 for v in by_key.values() for bands in v["fits"].values() for f in bands.values() if f["usable"])
    log.info("crossing learn refit=%d keys=%d usable_slots=%d", len(keys), len(by_key), usable)
    return out


def _fresh(entry: dict, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    return now - float(entry.get("last") or 0) <= FRESH_DAYS * 86400


def _apply(fit: dict) -> None:
    by_key = {k: v for k, v in (fit.get("byKey") or {}).items() if _fresh(v)}
    signal_taps.set_store({k: v["fits"] for k, v in by_key.items()}, {k: v["where"] for k, v in by_key.items()})


_last_refresh = 0.0


async def refresh(now: float | None = None) -> None:
    """배운 결과를 REFRESH_SEC마다 저장소에서 읽어 signal_taps에 넣는다. 배울 때가 됐으면 한 번 배운다.
    저장소가 없거나 실패하면 아무것도 하지 않는다(파일로 배운 것만 쓴다)."""
    global _last_refresh
    now = time.time() if now is None else now
    if now - _last_refresh < REFRESH_SEC:
        return
    _last_refresh = now
    got = await _redis([["GET", "cwfit"], ["SCARD", "cw:changed"]])
    if not got:
        return
    try:
        fit = json.loads((got[0] or {}).get("result") or "null")
    except ValueError:
        fit = None
    changed = ((got[1] or {}).get("result") or 0) > 0
    stale = not isinstance(fit, dict) or now - float(fit.get("built", 0)) >= LEARN_EVERY_SEC
    if changed and stale:
        lock = await _redis([["SET", "cwlearn:lock", 1, "NX", "EX", 120]])
        if lock and (lock[0] or {}).get("result") == "OK":
            try:
                fit = await learn() or fit
            except Exception as e:   # 배우다 실패해도 답은 계속한다
                log.warning("crossing learn failed error=%s", type(e).__name__)
    if isinstance(fit, dict):
        _apply(fit)


@router.post("/api/crossings/learn")
async def learn_now(x_admin_key: str | None = Header(default=None)) -> dict:
    """관리자: 지금 바로 배운다. 머리 "X-Admin-Key: <COLLECT_ADMIN_KEY>"가 없거나 틀리면 404."""
    import hmac
    secret = os.getenv("COLLECT_ADMIN_KEY")
    if not secret or not x_admin_key or not hmac.compare_digest(secret.encode(), x_admin_key.encode()):
        raise HTTPException(404, "Not Found")
    lock = await _redis([["SET", "cwlearn:lock", 1, "NX", "EX", 120]])
    if lock is None:
        raise HTTPException(503, "Store unavailable")
    if (lock[0] or {}).get("result") != "OK":
        raise HTTPException(409, "Learning already running")
    try:
        out = await learn(batch=200)
    finally:
        await _redis([["DEL", "cwlearn:lock"]])
    if out is None:
        raise HTTPException(503, "Store unavailable")
    _apply(out)
    usable = sorted(k for k, v in out["byKey"].items()
                    if any(f["usable"] for bands in v["fits"].values() for f in bands.values()))
    return {"keys": len(out["byKey"]), "usable": usable}
