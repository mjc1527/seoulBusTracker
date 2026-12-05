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
    최근 FRESH_DAYS 안의 기록만. start·pass·서 있던 시간을 함께 쓰는 seoul_crosswalk_signal.mixed.fit_mixed로 맞춘다
    (흔들림은 보정한 값, 기본 SIGMA_SEC 3초). 쓸 수 있나: 주기 확률 0.9·위상 확신 0.97·들어맞은 기록 4개·
    위상 곁 start 2개·서로 다른 3일 — 이웃 주기가 있어도 같다 (익명 기록이라 가짜를 다 막을 수 없어 하루 이틀 몫으로는
    정하지 않는다).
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
KEY_RE = re.compile(r"^[0-9A-Za-z가-힣-]{1,24}@-?\d{1,3}\.\d{4},-?\d{1,3}\.\d{4}$")   # crosswalks.place_key
MAX_EVENTS = 20             # 한 번에 받는 기록 수
MAX_KEYS_PER_TICKET = 12    # 한 표로 기록을 남길 수 있는 횡단보도 수 (한 번 걷는 길의 횡단보도는 이보다 적다)
KEEP = 300                  # 횡단보도마다 남기는 기록 수
KEEP_DAYS = 60              # 기록 목록이 사라지는 날 수 (마지막 기록부터)
FRESH_DAYS = 42             # 배울 때 쓰는 기록의 날 수 (신호 시간표가 바뀌면 옛 위상을 버리게)
MAX_STARTS = 40             # 번호마다 배울 때 쓰는 최근 start 수 (계산 시간 O(15·n²))
REACTION_SEC = 1.5          # 초록이 켜지고 걷기 시작하기까지 (C-ITS 횡단보도의 기록으로 다시 맞출 값)
SIGMA_SEC = 3.0             # 걸음에서 잡은 순간의 흔들림
REFRESH_SEC = 600.0         # 배운 결과를 저장소에서 다시 읽는 간격
LEARN_EVERY_SEC = 3600.0    # 요청 안에서 배우는 간격
LEARN_BATCH = 30            # 한 번에 다시 맞추는 번호 수
MIN_LEN_M, MAX_LEN_M = 4.0, 80.0   # 받는 횡단보도 길이의 범위
PRIOR_NEIGHBOR_M = 300.0    # 처음 짐작으로 주기를 빌릴 C-ITS 거리 (Fable: 150 m 안 95%, 150~300 m 91%, 300~600 m 66%)
PER_SLOT = 40               # 배울 때 칸(요일 종류 × 시간대)마다 쓰는 최근 start·pass 수 (붐비는 칸이 다른 칸을 밀어내지 않게)
SIG_SLACK_SEC = 600         # 기록의 시각은 그 번호의 서명을 만든 때보다 이만큼까지 앞서도 된다
                            # (안내 중 30초마다 길을 다시 구하면 서명도 새로 나온다. 기록은 보내기 몇십 초 전의 순간이다)
CAL_NEAR_M = 40.0           # 보정: C-ITS 교차로에서 이 안의 횡단보도 기록으로
CAL_MIN_PER_KEY = 5         # 보정: 번호마다 기록이 이만큼 있어야 (어느 보행 신호인지 고를 수 있게)
CAL_MIN_EVENTS = 30         # 보정: 모두 이만큼 모여야 기본값 대신 쓴다
CAL_EVERY_SEC = 24 * 3600.0
CAL_MAX_KEYS = 150
CAL_MAX_MEDIAN_SEC = 8.0    # 보정: 고른 보행 신호와의 어긋남(가운데 값)이 이보다 크면 그 번호는 뺀다
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class CrossingEvent(BaseModel):
    key: str = Field(max_length=56)
    ageSec: float              # 그 순간이 보내기 몇 초 전이었나 (폰 시계가 틀려도 차이는 맞다)
    sig: str | None = Field(default=None, max_length=40)   # 길 답의 횡단보도 표시에 실려 온 cwSig
    lengthM: float | None = None   # 길 안내가 잰 횡단보도 길이 (자료에 길이가 없을 때 초록 길이 어림에)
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
    made = read_crossing_sig(ev.key, ev.sig, now, ev.lengthM)   # 길이도 서명에 들어 있다
    if made is None or not (-5 <= ev.ageSec <= TICKET_SEC):
        return None
    at = now - max(ev.ageSec, 0.0)
    if at < made - SIG_SLACK_SEC:
        return None
    row = {"at": round(at), "k": ev.kind}
    if ev.kind == "start" and ev.waitSec is not None and 0 <= ev.waitSec <= 300:
        row["w"] = round(ev.waitSec)
    if ev.lengthM is not None and MIN_LEN_M <= ev.lengthM <= MAX_LEN_M:
        row["L"] = round(ev.lengthM)
    return row


@router.post("/api/crossings", status_code=204)
async def take(body: CrossingEvents) -> Response:
    t = read_ticket(body.ticket)
    if t is None:
        log.info("crossings dropped events=%d reason=ticket", len(body.events))
        return Response(status_code=204)
    now = time.time()
    known = await asyncio.to_thread(_crosswalk_points)
    tid = str(t.get("id"))
    stored = 0
    reasons: dict[str, int] = {}
    for ev in body.events[:MAX_EVENTS]:
        row = clean_event(ev, now, known)
        if row is None:
            why = ("kind" if ev.kind not in KINDS else "key" if not KEY_RE.match(ev.key) or ev.key not in known
                   else "sig")
            reasons[why] = reasons.get(why, 0) + 1
            continue
        # 한 표로 이 번호·종류는 한 번, 번호는 MAX_KEYS_PER_TICKET곳까지
        got = await _redis([["SET", f"used:cw:{_hash(tid, ev.key, ev.kind)}", 1, "NX", "EX", TICKET_SEC],
                            ["SADD", f"used:cwk:{_hash(tid)}", _hash(tid, ev.key)],
                            ["EXPIRE", f"used:cwk:{_hash(tid)}", TICKET_SEC],
                            ["SCARD", f"used:cwk:{_hash(tid)}"]])
        if not got or (got[0] or {}).get("result") != "OK" or ((got[3] or {}).get("result") or 0) > MAX_KEYS_PER_TICKET:
            reasons["dup" if got else "store"] = reasons.get("dup" if got else "store", 0) + 1
            continue
        key = f"cw:{ev.key}"
        await _redis([["LPUSH", key, json.dumps(row, separators=(",", ":"))], ["LTRIM", key, 0, KEEP - 1],
                      ["EXPIRE", key, KEEP_DAYS * 86400], ["SADD", "cw:keys", ev.key], ["SADD", "cw:changed", ev.key]])
        stored += 1
    # 몇 개를 받고 왜 버렸는지만 남긴다 (번호·시각·위치는 남기지 않는다)
    log.info("crossings stored=%d dropped=%s", stored, ",".join(f"{k}:{v}" for k, v in sorted(reasons.items())) or "0")
    return Response(status_code=204)


# ---------------------------------------------------------------- 배우기
_crosswalks: dict | None = None
_neighbors: tuple | None = None


def _crosswalk_points() -> dict:
    """이름("관리번호@위도,경도", crosswalks.place_key) → (위도, 경도, 길이). 신호등 있는 줄만."""
    global _crosswalks
    if _crosswalks is None:
        from build_signal_taps import signal_crosswalks
        path = os.getenv("CROSSWALK_CSV") or os.path.join(ROOT, "deploy-data", "crosswalks.csv")
        try:
            rows = signal_crosswalks(path)
        except OSError:
            rows = []
        from crosswalks import place_key
        points: dict = {}
        for key, lat, lng, length in rows:   # 같은 이름의 줄이 여럿이면 길이가 적힌 줄을 쓴다 (4차 검토 M7)
            k = place_key(key, lat, lng)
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


def _starts(rows: list[dict], now: float) -> list[float]:
    """최근 FRESH_DAYS 안의 start 시각들(오래된 것부터), 최근 MAX_STARTS개만."""
    return sorted(float(r["at"]) for r in rows
                  if r.get("k") == "start" and now - float(r.get("at", 0)) <= FRESH_DAYS * 86400)[-MAX_STARTS:]


_cits_grid: tuple | None = None   # (교차로 자료, 칸 → [(번호, 자리)])


def cits_near(key: str) -> str | None:
    """그 횡단보도 자료 점에서 CAL_NEAR_M 안의 가장 가까운 C-ITS 교차로 번호. 없으면 None.
    교차로를 0.001도(약 100 m) 칸에 나눠 두고 둘레 9칸만 본다 (전부 훑으면 번호당 5 ms였다 — 4차 검토 M2)."""
    global _cits_grid
    from geometry import distance_m
    p = _crosswalk_points().get(key)
    intersections, _ = _neighbor_data()
    if p is None or not intersections:
        return None
    if _cits_grid is None or _cits_grid[0] is not intersections:   # 교차로 자료가 바뀌면 다시 나눈다
        grid: dict = {}
        for i, q in intersections.items():
            grid.setdefault((round(q[0], 3), round(q[1], 3)), []).append((i, q))
        _cits_grid = (intersections, grid)
    cy, cx = round(p[0], 3), round(p[1], 3)
    best = (CAL_NEAR_M + 1, None)
    for dy in (-0.001, 0.0, 0.001):
        for dx in (-0.001, 0.0, 0.001):
            for i, q in _cits_grid[1].get((round(cy + dy, 3), round(cx + dx, 3)), ()):
                d = distance_m(p[0], p[1], q[0], q[1])
                if d < best[0]:
                    best = (d, i)
    return best[1] if best[0] <= CAL_NEAR_M else None


def calibrate_rows(rows_by_key: dict[str, list[dict]], now: float | None = None) -> dict | None:
    """C-ITS 교차로 곁 횡단보도의 기록으로 반응 시간·흔들림·그냥 건넘이 초록이었던 비율을 잰다. 모자라면 None.
    계산은 seoul_crosswalk_signal.walkers.calibrate (횡단보도마다 묶고, 그 교차로의 보행 신호 가운데 가장 잘 맞는 것과 견준다)."""
    from seoul_crosswalk_signal.walkers import calibrate
    now = time.time() if now is None else now
    _, schedules = _neighbor_data()
    fresh = lambda r: now - float(r.get("at", 0)) <= FRESH_DAYS * 86400
    starts = {k: _starts(rows, now) for k, rows in rows_by_key.items()}
    passes = {k: [float(r["at"]) for r in rows if r.get("k") == "pass" and fresh(r)] for k, rows in rows_by_key.items()}
    got = calibrate(starts, schedules, passes, min_per_key=CAL_MIN_PER_KEY, min_events=CAL_MIN_EVENTS,
                    max_median_sec=CAL_MAX_MEDIAN_SEC, itst_of=cits_near)
    if got is None:
        return None
    return {"built": now, "keys": got.keys, "n": got.n, "reaction": got.reaction, "sigma": got.sigma,
            "outliers": got.outliers, "passes": got.passes, "passGreen": got.pass_green}


def _calibrated(cal: dict | None) -> tuple[float, float]:
    """쓸 반응 시간과 흔들림. 보정 결과가 없거나 이상하면 기본값."""
    if not isinstance(cal, dict) or (cal.get("n") or 0) < CAL_MIN_EVENTS:
        return REACTION_SEC, SIGMA_SEC
    return (min(max(float(cal.get("reaction", REACTION_SEC)), 0.0), 5.0),
            min(max(float(cal.get("sigma", SIGMA_SEC)), 1.5), 6.0))


_bus: dict | None = None


def _bus_entry(key: str, at: float) -> dict | None:
    global _bus
    if _bus is None:
        try:
            with open(os.getenv("BUS_CYCLES") or os.path.join(ROOT, "deploy-data", "bus_cycles.json"), encoding="utf-8") as f:
                _bus = json.load(f).get("cycles") or {}
        except (OSError, ValueError):
            _bus = {}
    from seoul_crosswalk_signal.history import day_type, kst_midnight
    from seoul_crosswalk_signal.taps import band_of
    midnight = kst_midnight(at)
    return (_bus.get(key) or {}).get(day_type(midnight), {}).get(str(band_of(at - midnight)))


BUS_GREEN_SD = 20.0   # 버스로 어림한 초록 가운데의 흔들림 (검토: 오차 중앙 15초, 20초 안 63~72%)


def bus_green_hint(key: str, at: float) -> tuple[float, float, float] | None:
    """버스가 안 지나가는 구간으로 어림한 보행 초록 가운데 → (주기, 가운데, 흔들림). 없으면 None (fit_mixed green_hint)."""
    got = _bus_entry(key, at)
    if not got or got.get("greenCenter") is None or got["cycle"] > 200:
        return None
    return float(got["cycle"]), float(got["greenCenter"]), BUS_GREEN_SD


def bus_cycle(key: str, at: float) -> float | None:
    """버스 위치로 어림한 그 횡단보도·그 시각 칸의 주기 (BUS_CYCLES, 기본 deploy-data/bus_cycles.json). 없으면 None."""
    got = _bus_entry(key, at)
    # 걸으며 배우는 학습기의 주기 후보는 200초까지라, 그보다 긴 버스 주기를 주면 엉뚱하게 200초에 무게가 실린다
    return float(got["cycle"]) if got and got["cycle"] <= 200 else None


def fit_rows(rows_by_key: dict[str, list[dict]], now: float | None = None,
             reaction: float = REACTION_SEC, sigma: float = SIGMA_SEC) -> dict:
    """{이름: [저장한 기록]} → {이름: {"where": [위도, 경도, 길이], "fits": {요일 종류: {칸: Fit}}, "last": 마지막 start}}.
    자료에 없는 이름·start가 없는 이름은 빠진다. reaction·sigma는 보정(calibrate_rows)한 값을 넘긴다.

    seoul_crosswalk_signal.mixed.fit_walks로 start·pass·서 있던 시간을 함께 쓴다 (Fable 흉내: start만 쓸 때 기록 4~6개에서
    틀린 확신 7~10% → 5% 안팎). 평일·주말 × 시간대 칸마다 따로(칸마다 최근 PER_SLOT개), 이웃 C-ITS 주기는 그 칸의 시각으로.
    쓸 수 있나: 주기 확률 0.9·위상 확신 0.97·들어맞은 기록 4개·위상 곁 start 2개가 2일 이상·서로 다른 3일,
    길이(자료 또는 길 안내가 잰 값)나 pass가 있을 것 (fit_mixed 기본값)."""
    from seoul_crosswalk_signal.mixed import fit_walks
    from build_signal_taps import neighbor_cycle
    now = time.time() if now is None else now
    points = _crosswalk_points()
    intersections, schedules = _neighbor_data()
    walks, where, last = {}, {}, {}
    for key, rows in rows_by_key.items():
        if key not in points:
            continue
        fresh = sorted((r for r in rows if r.get("k") in KINDS and now - float(r.get("at", 0)) <= FRESH_DAYS * 86400),
                       key=lambda r: float(r["at"]))
        starts = [r for r in fresh if r["k"] == "start"]
        if not starts:
            continue
        lat, lng, length = points[key]
        if not length:   # 자료에 길이가 없으면 길 안내가 잰 길이들의 가운데 값 (없으면 pass로만 초록 길이를 배운다)
            got_len = sorted(float(r["L"]) for r in fresh if r.get("L"))
            length = got_len[len(got_len) // 2] if got_len else 0.0
        walks[key] = {"starts": [float(r["at"]) for r in starts], "waits": [r.get("w") for r in starts],
                      "passes": [float(r["at"]) for r in fresh if r["k"] == "pass"], "lengthM": length or None}
        where[key], last[key] = [lat, lng, length], float(starts[-1]["at"])

    def prior(key, at):
        # 곁(150 m) C-ITS 교차로의 주기가 먼저, 없으면 버스 위치로 어림한 주기 (build_bus_cycles.py — 곁 C-ITS가 있으면
        # 버스를 섞는 것이 오히려 나빴다: Fable 검토 95% → 85%)
        c = (neighbor_cycle(tuple(where[key][:2]), at, intersections, schedules, max_m=PRIOR_NEIGHBOR_M)
             if intersections else None)
        return c if c is not None else bus_cycle(key, at)
    fits = fit_walks(walks, prior=prior, reaction=reaction, sigma=sigma, per_slot=PER_SLOT,
                     hint=lambda key, at: bus_green_hint(key, at) if prior(key, at) == bus_cycle(key, at) else None,
                     # 곁 C-ITS(또는 버스) 주기와 같고 어긋난 기록이 없으면 3개·2일로, 곁 주기와 다르면 쓰지 않는다
                     # (Fable 흉내: 기록 3개 확신 0% → 17%·틀린 확신 3.9%, 곁 주기와 다른 것은 틀린 확신 약 12%)
                     min_events_neighbor=3, min_days_neighbor=2, reject_off_prior=True)
    return {k: {"where": where[k], "fits": f, "last": last[k]} for k, f in fits.items()}


async def learn(batch: int = LEARN_BATCH) -> dict | None:
    """바뀐 번호를 batch개 꺼내 다시 맞추고 "cwfit"에 합친다. 저장소를 못 읽으면 아무것도 쓰지 않고 None."""
    got = await _redis([["SRANDMEMBER", "cw:changed", batch], ["GET", "cwfit"], ["GET", "cwcal"]])
    if got is None:
        return None
    try:
        cal = json.loads((got[2] or {}).get("result") or "null")
    except ValueError:
        cal = None
    if not isinstance(cal, dict) or time.time() - float(cal.get("built", 0)) >= CAL_EVERY_SEC:
        cal = await calibrate() or cal
    reaction, sigma = _calibrated(cal)
    keys = [k for k in (got[0] or {}).get("result") or [] if KEY_RE.match(str(k))]
    # 읽기 전에 "바뀜" 표시를 지운다: 맞추는 사이 같은 번호에 새 기록이 오면 다시 표시되어 다음에 또 배운다
    # (맞춘 뒤에 지우면 그 사이 온 기록의 표시까지 지워졌다 — 디버깅 세션). 실패하면 표시를 되돌린다
    if keys and await _redis([["SREM", "cw:changed", *keys]]) is None:
        return None

    async def give_back():
        if keys:
            await _redis([["SADD", "cw:changed", *keys]])
    try:
        old = json.loads((got[1] or {}).get("result") or "null") or {}
    except ValueError:
        old = {}
    by_key = dict(old.get("byKey") or {})
    if keys:
        lists = await _redis([["LRANGE", f"cw:{k}", 0, KEEP - 1] for k in keys])
        if lists is None or len(lists) != len(keys) or any(r is None or "error" in r for r in lists):
            log.warning("crossing learn read failed keys=%d", len(keys))
            await give_back()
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
        try:
            fitted = await asyncio.to_thread(fit_rows, rows_by_key, None, reaction, sigma)
        except Exception:
            await give_back()
            raise
        for k in keys:
            if k in fitted:
                by_key[k] = fitted[k]
            else:
                by_key.pop(k, None)
    # 새 기록이 FRESH_DAYS 동안 오지 않은 번호는 뺀다 (신호 시간표가 바뀌었을 수 있다)
    by_key = {k: v for k, v in by_key.items() if _fresh(v)}
    out = {"built": time.time(), "byKey": by_key}
    saved = await _redis([["SET", "cwfit", json.dumps(out, ensure_ascii=False, separators=(",", ":"))]])
    if saved is None:
        await give_back()
        return None
    usable = sum(1 for v in by_key.values() for bands in v["fits"].values() for f in bands.values() if f["usable"])
    log.info("crossing learn refit=%d keys=%d usable_slots=%d", len(keys), len(by_key), usable)
    return out


async def _read_lists(keys: list[str]) -> dict[str, list[dict]] | None:
    """번호마다 저장한 기록. 하나라도 못 읽으면 None."""
    lists = await _redis([["LRANGE", f"cw:{k}", 0, KEEP - 1] for k in keys]) if keys else []
    if lists is None or len(lists) != len(keys) or any(r is None or "error" in r for r in lists):
        return None
    out: dict[str, list[dict]] = {}
    for k, res in zip(keys, lists):
        rows = []
        for text in res.get("result") or []:
            try:
                rows.append(json.loads(text))
            except ValueError:
                continue
        out[k] = rows
    return out


async def calibrate() -> dict | None:
    """C-ITS 곁 횡단보도의 기록으로 반응 시간·흔들림을 재 "cwcal"에 둔다. 모자라거나 못 읽으면 None(전 값을 그대로 둔다)."""
    got = await _redis([["SMEMBERS", "cw:keys"]])
    if got is None:
        return None
    keys = [k for k in (got[0] or {}).get("result") or [] if KEY_RE.match(str(k))]
    def pick():
        found = []
        for k in keys:
            if cits_near(k) is not None:
                found.append(k)
                if len(found) >= CAL_MAX_KEYS:
                    break
        return found
    near = await asyncio.to_thread(pick)
    rows = await _read_lists(near)
    if rows is None:   # 못 읽었다: 다음에 다시
        return None
    cal = await asyncio.to_thread(calibrate_rows, rows) if rows else None
    if cal is None:   # 아직 모자라다: 해 본 것만 남겨 CAL_EVERY_SEC 동안 다시 하지 않는다 (기본값을 쓴다)
        cal = {"built": time.time(), "n": 0}
        await _redis([["SET", "cwcal", json.dumps(cal)]])
        return cal
    await _redis([["SET", "cwcal", json.dumps(cal, separators=(",", ":"))]])
    log.info("crossing calibrate keys=%d n=%d reaction=%.1f sigma=%.1f outliers=%.2f",
             cal["keys"], cal["n"], cal["reaction"], cal["sigma"], cal["outliers"])
    return cal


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
            finally:
                await _redis([["DEL", "cwlearn:lock"]])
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
    got = await _redis([["GET", "cwcal"]]) or [{}]
    try:
        cal = json.loads((got[0] or {}).get("result") or "null")
    except ValueError:
        cal = None
    return {"keys": len(out["byKey"]), "usable": usable, "calibration": cal}   # 반응 시간·흔들림·그냥 건넘이 초록이었던 비율
