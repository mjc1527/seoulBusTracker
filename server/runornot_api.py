"""달릴지 말지 — 브라우저가 부르는 주소. (이슈 #14)

    POST /api/run-or-not
    보내는 것   {"routeId": "100100118", "stopId": "119000076", "lat": 37.4963, "lng": 126.9575}
                seq(정류소의 순번)와 exitSec(건물 나오는 시간, 초)은 넣어도 되고 안 넣어도 된다
    받는 것     {"answer": "run", "headline": "뛰세요", "detail": ["버스 3분 뒤", "다음 버스 17분 뒤"], ...}

    GET /api/stops/{노선 ID}
    받는 것     {"routeId": ..., "routeName": "753", "stops": [{"seq": 51, "id": "119000076", "name": "숭실대중문앞", "lat": ..., "lng": ..., ...}]}
                화면이 정류소를 고르는 목록을 만들 때 쓴다

이 파일이 하는 일은 값을 받아 오고, 이미 있는 계산 함수에 넣고, 답을 정리하는 것뿐이다.
    서울시 노선정보조회       정류소의 좌표 (하루에 한 번 받아 둔다)
    서울시 버스도착정보조회   이번 버스와 다음 버스가 오는 시간 (노선마다 20초 동안 기억한다)
    TMAP 보행자 경로 안내     걷는 길과 가는 길의 횡단보도
    서울 T Data               그 횡단보도 곁 신호 교차로의 실시간 보행 신호
계산은 runornot.py, arrivals.py, walkroute.py, crosswalks.py, signals.py, signalstore.py가 한다.

main.py에는 이 파일의 router를 붙이는 줄을 넣었고, 브라우저가 POST를 보낼 수 있게 CORS 설정 두 줄을 고쳤다.
요청 횟수 제한(rate_limit)은 main.py에서 걸어 준다.

지키는 것:
    내 위치는 계산에만 쓰고 기록하지 않는다. 주소(URL)에 넣지 않으려고 GET이 아니라 POST로 받는다.
    걷는 길을 구할 때 출발 위치가 TMAP(SK)으로 전달된다. TMAP에서 받은 길은 저장하지 않는다.
    인증키와 키가 들어간 주소는 로그에 남기지 않는다. 실패하면 오류의 종류만 남긴다.
    바깥 API가 실패하거나 이상한 모양으로 답해도 죽지 않는다.
        걷는 길이 없으면       남북 거리 + 동서 거리로 대신한다. 이때는 횡단보도에서 기다리는 시간이 빠진다
        실시간 신호가 없으면   재 둔 모양이 있으면 그 모양의 "0초 ~ 가장 긴 빨강", 없으면 횡단보도 자료의 빨강 시간으로 계산한다
        신호를 알 수 없으면    그 횡단보도 한 곳마다 30초(runornot.UNKNOWN_SIGNAL_WAIT_SEC)를 기다린다고 보고 더한다
        버스 시간을 모르면     "다음 버스를 타세요"가 아니라 "버스 정보가 없어요"라고 답한다
        정류소가 너무 멀면     (3 km 넘게. 위치가 틀렸거나 다른 곳에 있을 때) 걷는 길과 신호를 받지 않고 "정류소가 너무 멀어요"라고 답한다
        버스가 바로 앞 구간이면 여유를 더 두고, 못 닿을 것 같아도 단정하지 않는다 (runornot.decide의 tight, unlikely)
        정류소 목록이 없으면   계산할 수 없으므로 503으로 답한다

설정 (.env):
    SEOUL_BUS_KEY        공공데이터포털 키 (main.py와 같은 것)
    TMAP_APP_KEY         TMAP 앱키. 없으면 걷는 길 없이 계산한다
    TDATA_API_KEY        T Data 키. 없으면 실시간 신호 없이 계산한다
    CROSSWALK_CSV        전국횡단보도표준데이터 파일의 경로. 없으면 횡단보도 자료 없이 계산한다
    SIGNAL_INTERSECTIONS_CSV   신호 교차로 목록(itstId, itstNm, lat, lon)의 경로 (fetch_intersections.py가 만든다)
    SIGNAL_STORE         재 둔 신호 모양 파일의 경로 (기본 signal_patterns.json, measure_signals.py가 만든다)
    ALLOWED_ROUTES       쉼표로 나눈 노선 ID. 적으면 그 노선만 받는다 (main.py와 같은 뜻)
    RUN_ARRIVE_DAILY_LIMIT · RUN_STOPS_DAILY_LIMIT · RUN_TMAP_DAILY_LIMIT · RUN_TDATA_DAILY_LIMIT
                         하루에 부르는 횟수의 자체 상한 (기본 9000 · 9000 · 800 · 800. 서울시는 운영 계정 10,000회, TMAP·T Data는 1,000회)
    BUS_ARRIVE_API_BASE · BUS_PATH_API_BASE   서울시 API의 주소 (기본값이 있다)
"""
import asyncio
import logging
import csv
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from arrivals import coming_buses
from crosswalks import load_crosswalks
from geometry import distance_m
import runornot
from runornot import decide, detail_parts, find_stop, headline, manhattan_m, message, parse_stops, times_by_speed
from signals import Intersection, any_dropped, load_intersections, pedestrian_readings, pick_for_crossing
from signalstore import get_pattern, load_store
from walkroute import crosswalks_with_signals, intersections_on_route, parse_tmap_route, walk_from, walk_line

log = logging.getLogger("run-or-not")
router = APIRouter()
KST = timezone(timedelta(hours=9))

# ---------------------------------------------------------------- 설정값
ARRIVE_URL = os.getenv("BUS_ARRIVE_API_BASE", "http://ws.bus.go.kr/api/rest/arrive") + "/getArrInfoByRouteAll"
STOPS_URL = os.getenv("BUS_PATH_API_BASE", "http://ws.bus.go.kr/api/rest/busRouteInfo") + "/getStaionByRoute"
TMAP_URL = "https://apis.openapi.sk.com/tmap/routes/pedestrian"
TDATA_URL = "https://t-data.seoul.go.kr/apig/apiman-gateway/tapi/v2xSignalPhaseTimingFusionCurrentInfo/1.0"

ARRIVE_TTL_SEC = 20.0        # 도착 예측을 기억해 두는 시간. 버스 위치가 약 20초에 한 번 바뀐다
STOPS_TTL_SEC = 24 * 3600.0  # 정류소 목록은 거의 바뀌지 않는다
SIGNAL_TTL_SEC = 5.0         # 실시간 신호를 기억해 두는 시간
CROSSWALK_RADIUS_M = 1500.0  # 정류소에서 이 거리 안의 횡단보도 자료만 본다
MAX_SIGNAL_INTERSECTIONS = 4  # 한 번 물을 때 실시간 신호를 받을 교차로의 수 상한. 교차로마다 많아야 두 번 부른다
SIGNAL_RETRY_WAIT_SEC = 2.5  # 받은 신호를 쓸 수 없을 때, 이만큼 기다렸다가 한 번 더 받는다
FAILED_TTL_SEC = 5.0         # 받지 못한 것을 기억해 두는 시간. 그동안은 다시 부르지 않는다
FILE_RETRY_SEC = 60.0        # 파일을 읽지 못했을 때, 이만큼 지난 뒤에 다시 읽어 본다
MAX_STOPS_REMEMBERED = 200   # 정류소 둘레의 횡단보도 자료를 기억해 두는 정류소 수
MAX_BYTES = 2_000_000        # 응답을 이만큼까지만 받고, 넘으면 받다가 그만둔다
TIMEOUT_SEC = 8.0
# 하루에 부를 수 있는 횟수의 자체 상한. 각 서비스의 한도(하루 약 1,000번)보다 조금 낮게 둔다. 0이면 상한 없음
# 횟수는 이 서버가 켜져 있는 동안만 센다. 서버를 다시 켜면 0부터 세고, measure_signals.py나
# fetch_intersections.py가 같은 키로 부른 횟수는 들어가지 않는다. 그 도구를 쓴 날은 상한을 그만큼 낮춘다.
DAILY_LIMITS = {
    "arrive": int(os.getenv("RUN_ARRIVE_DAILY_LIMIT", "9000")),   # 서울시 운영 계정 하루 10,000회
    "stops": int(os.getenv("RUN_STOPS_DAILY_LIMIT", "9000")),
    "stinfo": int(os.getenv("RUN_STINFO_DAILY_LIMIT", "9000")),   # 정류소정보조회 (근처 정류소·정류소를 지나는 노선)
    "tmap": int(os.getenv("RUN_TMAP_DAILY_LIMIT", "800")),
    "tdata": int(os.getenv("RUN_TDATA_DAILY_LIMIT", "800")),
}

_cache: dict[tuple, tuple[float, object]] = {}   # (종류, 열쇠) -> (기억이 끝나는 시각(monotonic), 값)
_calls: dict[str, int] = {}                      # 종류 -> 오늘 부른 횟수
_calls_day = None
_locks: dict[tuple, asyncio.Lock] = {}           # (종류, 열쇠) -> 같은 것을 동시에 두 번 부르지 않게 하는 자물쇠
_FAILED = object()                               # "방금 받지 못했다"를 기억해 두는 표시
_all_crosswalks: list | None = None              # 횡단보도 자료 전체. 한 번만 읽는다
_crosswalks: dict[str, list] = {}                # 정류소 ID -> 그 둘레의 횡단보도 자료
_intersections: list[Intersection] | None = None
_file_failed_at: dict[str, float] = {}           # 파일의 종류 -> 읽지 못한 시각(monotonic)


class Ask(BaseModel):
    routeId: str = Field(pattern=r"^[0-9]{9}$")
    stopId: str = Field(pattern=r"^[0-9]{1,12}$")
    seq: int | None = Field(default=None, ge=1, le=500)
    lat: float = Field(ge=33.0, le=39.0)        # 한국 안의 좌표만 받는다
    lng: float = Field(ge=124.0, le=132.0)
    exitSec: float = Field(default=0.0, ge=0.0, le=900.0)


# ---------------------------------------------------------------- 바깥 API 부르기
def _take(kind: str) -> bool:
    """오늘 이 종류를 한 번 더 불러도 되는가. 되면 횟수를 올린다."""
    global _calls_day
    today = datetime.now(KST).date()
    if _calls_day != today:
        _calls_day = today
        _calls.clear()
    limit = DAILY_LIMITS.get(kind, 0)
    if limit and _calls.get(kind, 0) >= limit:
        log.warning("daily limit reached kind=%s", kind)
        return False
    _calls[kind] = _calls.get(kind, 0) + 1
    return True


async def _json(client: httpx.AsyncClient, kind: str, method: str, url: str, **kwargs):
    """바깥 API를 한 번 부른다. 실패하면 None. 주소에 키가 들어갈 수 있으므로 오류의 종류만 로그에 남긴다.

    응답은 MAX_BYTES까지만 받는다. 넘으면 받다가 그만두고 실패로 본다.
    """
    if not _take(kind):
        return None
    try:
        async with client.stream(method, url, **kwargs) as r:
            r.raise_for_status()
            body = bytearray()
            async for chunk in r.aiter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    raise ValueError("too large")
        return json.loads(body)
    except (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError, httpx.CookieConflict, ValueError) as e:
        log.warning("upstream failed kind=%s error=%s", kind, type(e).__name__)
        return None


def _remembered(kind: str, key):
    hit = _cache.get((kind, key))
    return hit[1] if hit and hit[0] > time.monotonic() else None


def _remember(kind: str, key, value, ttl: float) -> None:
    now = time.monotonic()
    if len(_cache) > 500:  # 너무 커지지 않게, 기억이 끝난 것을 치운다
        for k in [k for k, (until, _) in _cache.items() if until <= now]:
            del _cache[k]
    _cache[(kind, key)] = (now + ttl, value)


def _seoul_items(data) -> list[dict] | None:
    """서울시 버스 API의 응답에서 항목들을 꺼낸다. 정상(headerCd 0)이 아니면 None."""
    try:
        if str(data["msgHeader"]["headerCd"]) != "0":
            return None
        items = (data.get("msgBody") or {}).get("itemList") or []
    except (KeyError, TypeError, AttributeError):
        return None
    return [items] if isinstance(items, dict) else items if isinstance(items, list) else None


async def _seoul_once(client: httpx.AsyncClient, kind: str, url: str, route_id: str, ttl: float) -> list[dict] | None:
    """서울시 버스 API의 노선 하나를 받아 ttl초 동안 기억한다.

    여러 사람이 같은 노선을 동시에 물어도 한 번만 부른다. 먼저 온 물음이 받는 동안 나머지는 기다렸다가 그 값을 쓴다.
    받지 못했으면 FAILED_TTL_SEC 동안은 다시 부르지 않는다. 서울시 쪽이 멈췄을 때 물음마다 불러 한도를 쓰지 않게 하려는 것이다.
    """
    lock = _locks.setdefault((kind, route_id), asyncio.Lock())
    async with lock:
        hit = _remembered(kind, route_id)
        if hit is _FAILED:
            return None
        if hit is not None:
            return hit
        key = os.getenv("SEOUL_BUS_KEY")
        data = await _json(client, kind, "GET", url,
                           params={"serviceKey": key, "busRouteId": route_id, "resultType": "json"}) if key else None
        items = _seoul_items(data)
        if items:
            _remember(kind, route_id, items, ttl)
            return items
        _remember(kind, route_id, _FAILED, FAILED_TTL_SEC)
        return None


async def fetch_stops(client: httpx.AsyncClient, route_id: str) -> list[dict] | None:
    """노선의 정류소 목록. 하루 동안 기억한다."""
    return await _seoul_once(client, "stops", STOPS_URL, route_id, STOPS_TTL_SEC)


async def fetch_arrivals(client: httpx.AsyncClient, route_id: str) -> list[dict] | None:
    """노선의 모든 정류소의 도착 예측. 20초 동안 기억해서, 여러 사람이 물어도 한 번만 부른다."""
    return await _seoul_once(client, "arrive", ARRIVE_URL, route_id, ARRIVE_TTL_SEC)


WALK_KEEP_SEC = 600.0   # 받은 걷는 길을 다시 쓰는 시간 (안내 중 30초마다 다시 구할 때)
WALK_KEEP_PER_END = 3   # 도착점마다 기억하는 길의 수
_walks: dict[tuple, list[tuple[float, dict]]] = {}   # 도착점 -> [(기억이 끝나는 시각, 응답), ...] 서버 메모리에만, 로그에 남기지 않는다


async def fetch_walk(client: httpx.AsyncClient, start: tuple[float, float], end: tuple[float, float]) -> dict | None:
    """TMAP의 걷는 길. 같은 도착점으로 받은 길을 WALK_KEEP_SEC 동안 서버 메모리에 두고, 지금 위치가 그 길 위
    (walkroute.WALK_REUSE_M 안)면 TMAP을 부르지 않고 그 길을 지금 위치부터 잘라 쓴다 (walkroute.walk_from).
    걷는 길에는 출발 위치가 들어 있어서 파일·로그에는 남기지 않고, 10분 뒤에 지운다."""
    key = os.getenv("TMAP_APP_KEY")
    if not key:
        return None
    end_key = (round(end[0], 5), round(end[1], 5))
    now = time.monotonic()
    kept = [(until, d) for until, d in _walks.get(end_key, []) if until > now]
    for _, d in reversed(kept):   # 최근 것부터
        reused = walk_from(d, start)
        if reused is not None:
            return reused
    body = {"startX": start[1], "startY": start[0], "endX": end[1], "endY": end[0], "startName": "start",
            "endName": "end", "reqCoordType": "WGS84GEO", "resCoordType": "WGS84GEO", "searchOption": "0"}
    data = await _json(client, "tmap", "POST", TMAP_URL, params={"version": "1"},
                       headers={"appKey": key, "Accept": "application/json"}, json=body)
    if not isinstance(data, dict):
        return None
    if len(_walks) > 300:   # 너무 커지지 않게, 기억이 끝난 도착점을 치운다
        for k in [k for k, v in _walks.items() if all(until <= now for until, _ in v)]:
            del _walks[k]
    _walks[end_key] = (kept + [(now + WALK_KEEP_SEC, data)])[-WALK_KEEP_PER_END:]
    return data


async def fetch_signal(client: httpx.AsyncClient, itst_id: str, fresh: bool = False) -> tuple[float, dict] | None:
    """신호 교차로의 실시간 신호 한 번. (받은 시각, 응답의 한 줄). 5초 동안 기억한다. fresh를 켜면 기억한 것을 쓰지 않는다."""
    hit = None if fresh else _remembered("tdata", itst_id)
    if hit is not None:
        return hit
    key = os.getenv("TDATA_API_KEY")
    if not key:
        return None
    got = time.time()
    data = await _json(client, "tdata", "GET", TDATA_URL,
                       params={"apikey": key, "itstId": itst_id, "type": "json", "pageNo": 1, "numOfRows": 10})
    rows = data if isinstance(data, list) else next((v for v in data.values() if isinstance(v, list)), []) \
        if isinstance(data, dict) else []
    if not rows or not isinstance(rows[0], dict):
        if data is not None:  # 응답은 왔는데 줄이 없다. (실패했을 때는 _json이 이미 로그를 남겼다)
            log.warning("signal response had no rows itst=%s", itst_id)
        return None
    _remember("tdata", itst_id, (got, rows[0]), SIGNAL_TTL_SEC)
    return got, rows[0]


async def usable_signal(client: httpx.AsyncClient, itst_id: str) -> tuple[float, dict] | None:
    """실시간 신호를 받되, 쓸 수 없는 값이 섞여 있으면 잠깐 기다렸다가 한 번 더 받는다.

    신호의 색이 바뀌는 순간에는 값을 믿을 수 없어서 버린다(signals.pedestrian_readings). 숭실대정문의 기록으로 보면
    스무 번에 한 번쯤(4.9%)이 그런 값이었다. 2.5초 뒤에는 색이 바뀐 뒤의 값이 오므로 한 번 더 받는다.

    방향이 여러 개인 교차로에서는 한 방향의 값만 버려질 수 있다. 그것이 내가 건널 방향일 수 있으므로,
    하나라도 버려졌으면 다시 받는다. 받지 못했을 때도 한 번 더 해 본다.
    다시 받은 것도 쓸 수 없으면 그대로 돌려준다. 그 횡단보도는 실시간 신호 없이 계산된다.
    """
    got_row = await fetch_signal(client, itst_id)
    if got_row is not None and pedestrian_readings(got_row[1], got_row[0]) and not any_dropped(got_row[1], got_row[0]):
        return got_row
    log.info("signal unusable, retrying itst=%s got=%s", itst_id, got_row is not None)
    await asyncio.sleep(SIGNAL_RETRY_WAIT_SEC)
    again = await fetch_signal(client, itst_id, fresh=True)
    return again if again is not None else got_row


# ---------------------------------------------------------------- 파일에서 읽는 것
def _may_read(kind: str) -> bool:
    """이 파일을 읽어 봐도 되는가. 방금 읽지 못했으면 FILE_RETRY_SEC 동안은 다시 읽지 않는다."""
    failed = _file_failed_at.get(kind)
    return failed is None or time.monotonic() - failed > FILE_RETRY_SEC


def crosswalks_near(stop_id: str, lat: float, lng: float) -> list:
    """정류소 둘레의 횡단보도 자료.

    파일 전체는 처음 물을 때 한 번만 읽어 둔다. (5만 줄, 0.5초쯤) 정류소 둘레만 추린 것도 정류소마다 기억해 둔다.
    파일이 없으면 빈 목록이다. 읽지 못했으면 빈 목록을 돌려주고, FILE_RETRY_SEC 뒤에 다시 읽어 본다.
    """
    global _all_crosswalks
    if stop_id in _crosswalks:
        return _crosswalks[stop_id]
    if _all_crosswalks is None:
        path = os.getenv("CROSSWALK_CSV")
        if not path:
            return []
        if not _may_read("crosswalks"):
            return []
        try:
            _all_crosswalks = load_crosswalks(path)
        except (OSError, ValueError, csv.Error) as e:
            log.warning("crosswalk data unavailable error=%s", type(e).__name__)
            _file_failed_at["crosswalks"] = time.monotonic()
            return []
    near = [c for c in _all_crosswalks if distance_m(lat, lng, c.lat, c.lng) <= CROSSWALK_RADIUS_M]
    if len(_crosswalks) >= MAX_STOPS_REMEMBERED:
        _crosswalks.pop(next(iter(_crosswalks)))  # 가장 먼저 기억한 정류소부터 잊는다
    _crosswalks[stop_id] = near
    return near


def signal_intersections() -> list[Intersection]:
    """신호 교차로의 목록. 한 번만 읽는다. 파일이 없으면 빈 목록이고, 읽지 못했으면 FILE_RETRY_SEC 뒤에 다시 읽어 본다."""
    global _intersections
    if _intersections is None:
        path = os.getenv("SIGNAL_INTERSECTIONS_CSV")
        if not path or not _may_read("intersections"):
            return []
        try:
            _intersections = load_intersections(path)
        except (OSError, ValueError, csv.Error) as e:
            log.warning("intersection list unavailable error=%s", type(e).__name__)
            _file_failed_at["intersections"] = time.monotonic()
            return []
    return _intersections


def signal_store() -> dict:
    """재 둔 신호 모양. 재는 도구가 파일을 바꿀 수 있으므로 물을 때마다 읽는다. (작은 파일이다)"""
    try:
        return load_store(os.getenv("SIGNAL_STORE", "signal_patterns.json"))
    except (OSError, ValueError) as e:
        log.warning("signal store unavailable error=%s", type(e).__name__)
        return {}


# ---------------------------------------------------------------- 답 만들기 (계산만)
# 건물 안 어림 (2026-12-03). 화면은 위치 오차가 클 때(20 m 넘게)만 건물 안으로 봤는데, 건물 안에서도 오차가 작게 잡히는 폰이 있다
# (12-03 화면: 오차 원이 작은데 건물 안이라 "걸으세요 버스 2분 뒤"). 그런 때도 걷는 길(TMAP)은 내 자리에서 가장 가까운 길에서
# 시작하므로, 내 위치와 걷는 길 첫 점 사이가 멀면 아직 길에 나서지 못한 것(건물 안)으로 본다.
# 30 m 안은 길 위로 친다: 받아 둔 길을 다시 쓸 때(walk_from) 길에서 30 m까지 떨어진 자리도 같은 길로 보기 때문이다.
INSIDE_GAP_M = 35.0
INSIDE_GUESS_SEC = 120.0   # 아직 잰 적 없는 건물의 나오는 시간 (화면의 INSIDE_GUESS_SEC과 같다)


def ground_times(start: tuple[float, float], target: tuple[float, float], walk_json: dict | None, infos: list,
                 intersections: list, store: dict, received: dict, now: float, exit_sec: float = 0.0,
                 guess_inside: bool = False) -> tuple[dict, dict]:
    """지금 위치 → target(정류소, 또는 지하철역)까지 땅 위로 걸리는 시간. 걷기·뛰기·전속력마다(신호 대기 포함).
    버스(build_answer)와 지하철(subway_api)이 같이 쓴다.
    돌려주는 것: (my_sec, {"walkM", "walkSource", "crosswalks", "crossings", "unknownSignals", "unknownWaitSec", "_crosswalks"})
    crossings는 걷는 길의 횡단보도마다 지도에 띄울 표시다 (walkroute.crossing_mark). 걷는 길을 못 받았으면 빈 목록이다.
    guess_inside: start가 내 위치일 때 True. 건물 나오는 시간(exit_sec)이 0인데 걷는 길 첫 점이 INSIDE_GAP_M보다 멀면
    건물 안으로 보고 INSIDE_GUESS_SEC을 더한다. 더한 값은 "exitSec"에, 어림했는지는 "insideGuess"에 담는다."""
    route = parse_tmap_route(walk_json) if walk_json else None
    marks: list = []
    if route is not None:
        crosswalks, unknown = crosswalks_with_signals(route, infos, intersections, store, received, now, marks=marks)
        walk_m, flat_m, source = route.total_m, route.flat_m, "tmap"
    else:
        # 걷는 길을 못 받았다. 남북 거리 + 동서 거리로 대신한다. 어느 횡단보도를 건너는지 알 수 없어서
        # 횡단보도에서 기다리는 시간이 빠진다. 답이 실제보다 빠르게 나올 수 있다.
        crosswalks, unknown = [], None
        walk_m = flat_m = manhattan_m(start[0], start[1], target[0], target[1])
        source = "straight"

    line = walk_line(walk_json) if route is not None else []
    inside_guess = (guess_inside and exit_sec <= 0 and bool(line)
                    and distance_m(start[0], start[1], line[0][0], line[0][1]) > INSIDE_GAP_M)
    if inside_guess:
        exit_sec = INSIDE_GUESS_SEC
    my_sec = times_by_speed(flat_m, exit_sec, crosswalks)
    # 신호를 알 수 없는 횡단보도는 위 계산에 없다. 한 곳마다 정해 둔 시간을 기다린다고 보고 더한다.
    unknown_wait = (unknown or 0) * runornot.UNKNOWN_SIGNAL_WAIT_SEC
    my_sec = {name: sec + unknown_wait for name, sec in my_sec.items()}
    return my_sec, {
        "walkM": round(walk_m), "walkSource": source,
        "crosswalks": [{"atM": round(c.at_m), "lengthM": round(c.length_m),
                        "signal": "live" if c.signal is not None else "range"} for c in crosswalks],
        "crossings": marks,
        # 걷는 길 전체 [[위도, 경도], ...]. 지도가 회색 선으로 그린다. 걷는 길을 못 받았으면 빈 목록
        "walkPath": line,
        # 계산에 넣은 건물 나오는 시간(초)과, 그것이 걷는 길로 어림한 값인가 (화면이 건물 아이콘을 띄운다)
        "exitSec": round(exit_sec), "insideGuess": inside_guess,
        "unknownSignals": unknown, "unknownWaitSec": round(unknown_wait), "_crosswalks": crosswalks,
    }


def build_answer(
    stop,
    start: tuple[float, float],
    arrival_items: list[dict] | None,
    walk_json: dict | None,
    infos: list,
    intersections: list[Intersection],
    store: dict,
    received: dict[str, tuple[float, dict]],
    now: float,
    exit_sec: float = 0.0,
) -> dict:
    """받아 온 값들로 답을 만든다. 바깥을 부르지 않으므로 테스트할 수 있다.

    stop은 runornot.Stop, start는 내 위치 (위도, 경도), now는 출발한 시각(에포크 초)이다.
    received는 {교차로 번호: (받은 시각, T Data 응답의 한 줄)}이다.
    """
    coming = coming_buses(arrival_items or [], stop.stop_id, stop.seq, now)
    this_bus = coming[0].eta_sec if coming else None
    next_bus = coming[1].eta_sec if len(coming) > 1 else None
    last_section = bool(coming) and coming[0].in_last_section   # 이번 버스가 내 정류소의 바로 앞 구간에 들어와 있는가

    my_sec, g = ground_times(start, (stop.lat, stop.lng), walk_json, infos, intersections, store, received, now, exit_sec,
                             guess_inside=True)
    walk_m, source, crosswalks, unknown, unknown_wait = (g["walkM"], g["walkSource"], g["_crosswalks"],
                                                         g["unknownSignals"], g["unknownWaitSec"])
    # 버스 시간을 모르면 "다음 버스를 타세요"가 아니라 "모른다"고 답한다.
    answer = "unknown" if this_bus is None else decide(this_bus, my_sec, in_last_section=last_section)
    return {
        "answer": answer,                 # walk, run, sprint, tight(빠듯하다), unlikely(타기 어렵다), miss, unknown
        "headline": headline(answer),                         # 화면에 크게 쓰는 한마디. "뛰세요"
        "detail": detail_parts(answer, next_bus, this_bus),   # 그 아래에 쓰는 말들. ["버스 3분 뒤", "다음 버스 9분 뒤"]
        "message": message(answer, next_bus, this_bus),       # 소리와 알림으로 알릴 말. 위 둘을 이은 것
        "busEtaSec": None if this_bus is None else round(this_bus),
        # 이번 버스가 바로 앞 구간에 들어와 있는가. 그때는 여유를 더 두고, miss 대신 tight나 unlikely로 답한다
        "busInLastSection": last_section,
        "nextBusSec": None if next_bus is None else round(next_bus),
        # 이번 버스·다음 버스의 차량 ID. 버스 위치 응답의 vehId와 같아서, 화면이 지도에서 탈 버스를 눈에 띄게 한다
        "busVehId": coming[0].veh_id if coming else None,
        "nextBusVehId": coming[1].veh_id if len(coming) > 1 else None,
        "mySec": {name: round(sec) for name, sec in my_sec.items()},
        "walkM": round(walk_m),
        "walkSource": source,             # tmap: 걷는 길, straight: 남북 + 동서 거리로 대신함 (횡단보도 대기 없음)
        "crosswalks": [{"atM": round(c.at_m), "lengthM": round(c.length_m),
                        "signal": "live" if c.signal is not None else "range"} for c in crosswalks],
        # 지도에 띄울 걷는 길의 횡단보도 표시 (위치·길이·신호를 어디서 얻었나). walkroute.crossing_mark
        "crossings": g["crossings"],
        "walkPath": g["walkPath"],        # 정류소까지 걷는 길 [[위도, 경도], ...] (지도의 회색 선)
        "exitSec": g["exitSec"],          # 계산에 넣은 건물 나오는 시간(초)
        "insideGuess": g["insideGuess"],  # 걷는 길이 내 자리에서 멀리 시작해 건물 안으로 어림했다 (exitSec = INSIDE_GUESS_SEC)
        # 신호를 알 수 없는 횡단보도의 수. 한 곳마다 UNKNOWN_SIGNAL_WAIT_SEC을 더해 mySec에 이미 넣었다.
        # 걷는 길을 못 받았으면 None이다. 그때는 횡단보도가 몇 곳인지도 몰라서 더한 것이 없고, 답이 실제보다 빠르게 나올 수 있다.
        "unknownSignals": unknown,
        "unknownWaitSec": round(unknown_wait),
        "stop": {"id": stop.stop_id, "seq": stop.seq, "name": stop.name},
    }


def far_answer(stop, away_m: float) -> dict:
    """정류소가 걸어갈 거리가 아닐 때의 답. 다른 답과 같은 모양으로 돌려준다.

    내 위치가 크게 틀렸거나(노트북의 위치는 수백 km 틀리기도 한다) 정말 먼 곳에 있을 때다.
    계산해 봐야 뜻이 없고, 걷는 길(TMAP)과 신호를 부르면 한도만 쓴다. 그래서 그 전에 가려낸다.
    """
    km = away_m / 1000
    distance = f"약 {km:.0f} km" if km >= 10 else f"약 {km:.1f} km"
    detail = [f"{distance} 떨어져 있어요"]
    return {
        "answer": "far", "headline": headline("far"), "detail": detail,
        "message": f"{headline('far')}. 정류소가 {distance} 떨어져 있습니다.",
        "busEtaSec": None, "busInLastSection": False, "nextBusSec": None, "busVehId": None, "nextBusVehId": None,
        "mySec": None,
        "walkM": round(away_m), "walkSource": "straight", "crosswalks": [], "crossings": [], "unknownSignals": None, "unknownWaitSec": 0,
        "stop": {"id": stop.stop_id, "seq": stop.seq, "name": stop.name},
    }


# ---------------------------------------------------------------- 주소
def _check_route(route_id: str) -> None:
    """받아도 되는 노선인지 본다. main.py의 /api/buses와 같은 기준이다."""
    if not re.fullmatch(r"[0-9]{9}", route_id):
        raise HTTPException(400, "Invalid route id")
    allowed = {x.strip() for x in os.getenv("ALLOWED_ROUTES", "").split(",") if x.strip()}
    if allowed and route_id not in allowed:
        raise HTTPException(403, "Route not allowed")


@router.get("/api/stops/{route_id}")
async def stops_of_route(route_id: str) -> dict:
    """노선의 정류소 목록. 화면이 정류소를 고르는 목록을 만들 때 쓴다. 서울시에는 하루에 한 번만 묻는다."""
    _check_route(route_id)
    async with httpx.AsyncClient(timeout=TIMEOUT_SEC, follow_redirects=False) as client:
        items = await fetch_stops(client, route_id)
    if items is None:
        raise HTTPException(503, "Stop list unavailable")
    # 사람들이 쓰는 노선 번호("753"). 9자리 노선 ID는 화면에 보여 줄 이름이 아니다. 응답의 줄마다 같은 값이 들어 있다.
    name = next((str(i["busRouteNm"]) for i in items if isinstance(i, dict) and i.get("busRouteNm")), None)
    return {"routeId": route_id, "routeName": name,
            "stops": [{"seq": s.seq, "id": s.stop_id, "arsId": s.ars_id, "name": s.name, "lat": s.lat, "lng": s.lng,
                       "direction": s.direction} for s in parse_stops(items)]}


@router.post("/api/run-or-not")
async def run_or_not(ask: Ask) -> dict:
    _check_route(ask.routeId)

    now = time.time()
    start = (ask.lat, ask.lng)
    async with httpx.AsyncClient(timeout=TIMEOUT_SEC, follow_redirects=False) as client:
        stop_items = await fetch_stops(client, ask.routeId)
        if stop_items is None:
            raise HTTPException(503, "Stop list unavailable")
        stops = parse_stops(stop_items)
        stop = find_stop(stops, ask.stopId) if ask.seq is None else next(
            (s for s in stops if s.stop_id == ask.stopId and s.seq == ask.seq), None)
        if stop is None:
            raise HTTPException(404, "Stop not found on this route")

        away_m = manhattan_m(start[0], start[1], stop.lat, stop.lng)
        if away_m > runornot.MAX_WALK_M:
            log.info("answered answer=far")   # 위치와 거리는 남기지 않는다
            return far_answer(stop, away_m)

        arrival_items = await fetch_arrivals(client, ask.routeId)
        walk_json = await fetch_walk(client, start, (stop.lat, stop.lng))

        intersections = signal_intersections()
        received: dict[str, tuple[float, dict]] = {}
        route = parse_tmap_route(walk_json) if walk_json else None
        asked = intersections_on_route(route, intersections)[:MAX_SIGNAL_INTERSECTIONS] if route is not None else []
        if asked:
            for item in asked:
                got_row = await usable_signal(client, item.itst_id)
                if got_row is not None:
                    received[item.itst_id] = got_row

    infos = await asyncio.to_thread(crosswalks_near, stop.stop_id, stop.lat, stop.lng)  # 처음에는 큰 파일을 읽는다
    answer = build_answer(stop, start, arrival_items, walk_json, infos, intersections, signal_store(), received,
                          now, ask.exitSec)
    # 무엇으로 계산했는지를 남긴다. 위치와 정류소는 남기지 않는다.
    usable = sum(1 for got, row in received.values() if pedestrian_readings(row, got))
    log.info("answered answer=%s last_section=%s walk=%s crosswalks=%s unknown=%s signals_asked=%d signals_got=%d signals_usable=%d",
             answer["answer"], answer["busInLastSection"], answer["walkSource"], [c["signal"] for c in answer["crosswalks"]],
             answer["unknownSignals"], len(asked), len(received), usable)
    return answer


# ---------------------------------------------------------------- 지도에서 누른 횡단보도의 지금 신호
def light_now(row: dict, got: float, center: tuple[float, float], ends: tuple, now: float) -> dict | None:
    """T Data 응답 한 줄에서 그 횡단보도의 지금 보행 신호. {"green", "remainSec", "code"}. 고를 수 없으면 None.

    응답의 남은 시간은 값이 찍힌 때의 것이라, 지금까지 지난 만큼 뺀다. 0보다 작으면(그새 바뀌었다) 0으로 두고
    화면이 잠깐 뒤에 다시 묻는다. 바뀐 뒤의 색을 어림하지 않는다 (한 바퀴에 빨강 길이가 둘인 곳이 있다).
    """
    picked = pick_for_crossing(row, got, center[0], center[1], ends)
    if picked is None:
        return None
    code, signal = picked
    remain = signal.remain_sec - (now - signal.t)
    return {"green": signal.is_green, "remainSec": round(max(0.0, remain), 1), "code": code}


@router.get("/api/signal")
async def signal_now(itst: str = Query(pattern=r"^[0-9]{1,10}$"),
                     aLat: float = Query(ge=33.0, le=39.0), aLng: float = Query(ge=124.0, le=132.0),
                     bLat: float = Query(ge=33.0, le=39.0), bLng: float = Query(ge=124.0, le=132.0)) -> dict:
    """지도에서 누른 신호등 횡단보도의 지금 신호. 화면이 팝업을 열 때 한 번, 남은 시간이 0이 되면 다시 묻는다.

    받는 것   itst(교차로 번호), 건너는 길의 처음(a)과 끝(b). 지도의 횡단보도 표시(walkroute.crossing_mark)에 있는 값이다
    돌려주는 것 {"live": true, "green": false, "remainSec": 18.0, "pattern": [[22, 62], ...] 또는 null}
                못 받았으면 {"live": false, "reason": "fetch"}, 받았는데 남은 시간이 없거나(36001처럼 값 없음) 이 횡단보도의
                값을 고를 수 없으면 {"live": false, "reason": "no-countdown"} (2026-12-03 숭실대입구역 교차로가 그랬다)
    내 위치는 받지 않는다. 같은 교차로는 5초 동안 기억한다(fetch_signal). T Data 하루 상한을 같이 쓴다.
    """
    item = next((i for i in signal_intersections() if i.itst_id == itst), None)
    if item is None:
        raise HTTPException(404, "Unknown intersection")
    async with httpx.AsyncClient(timeout=TIMEOUT_SEC, follow_redirects=False) as client:
        got_row = await usable_signal(client, itst)
    if got_row is None:
        return {"live": False, "reason": "fetch"}
    now = time.time()
    light = light_now(got_row[1], got_row[0], (item.lat, item.lng), ((aLat, aLng), (bLat, bLng)), now)
    if light is None:
        return {"live": False, "reason": "no-countdown"}
    pattern = get_pattern(signal_store(), itst, light["code"], now)
    return {"live": True, "green": light["green"], "remainSec": light["remainSec"],
            "pattern": [[g, r] for g, r in pattern] if pattern else None}
