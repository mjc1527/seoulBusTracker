"""목적지 경로 — 브라우저가 부르는 주소.

    GET  /api/places?q=숭실대학교
    받는 것     {"places": [{"name": "숭실대학교", "lat": 37.495, "lng": 126.956, "addr": "서울 동작구 상도동", "kind": "school"}, ...]}
                kind는 장소의 종류(trip.place_kind: subway·train·bus·airport·parking·school·hospital·cafe·food·shop·
                public·home·park·hotel·other, 모르면 ""). 화면이 종류별 아이콘을 붙인다
                TMAP 장소 검색으로 찾는다(건물·학교·역·가게·주소). TMAP이 안 되면 서울시 장소 검색(정류소·역 위주)으로 찾는다

    POST /api/trip
    보내는 것   {"lat": 37.4963, "lng": 126.9575, "destLat": 37.558, "destLng": 126.972, "exitSec": 0}
    받는 것     {"candidates": [후보, ...], "frontier": {"stop": {...}, "options": [버스, ...]}}
                후보는 도착이 빠른 순서(모양은 trip.plan()). frontier는 1등 경로의 정류소에서 탈 수 있는 버스들을
                목적지에 닿는 순서로 늘어놓은 것(trip.frontier()). 맨 앞을 놓치면 다음 것을 탄다.
                frontier.missed는 그 정류소에 오고 있지만 지금 가도 못 타는 버스들(trip.missed_at())이다.

    GET  /api/ride?routeId=100100118&vehId=111033528&boardSeq=49&alightId=119000077
    받는 것     {"alightSeq": 81, "stops": [{"seq", "id", "name", "etaSec", "estimated"}, ...]}
                버스를 탄 뒤에 화면이 1분마다 묻는다. 내릴 정류소까지 지나는 정류소와 정류소마다 닿기까지 남은 초 (trip.ride_stops)
                내 위치는 받지 않는다. 노선의 도착 예측 하나만 부른다 (20초 동안 기억한다)

    POST /api/frontier
    보내는 것   {"lat", "lng", "destLat", "destLng", "exitSec", "stopId", "candidates": [{"legs": [...]}, ...]}
    받는 것     {"stop": {...}, "options": [...]}   정류소에서 기다리는 동안 화면이 30초마다 다시 묻는다.
                후보는 /api/trip이 준 것을 화면이 그대로 돌려보낸다 (경로 조회를 다시 부르지 않으려고)

하는 일:
    1. 서울시 대중교통환승경로 조회(getPathInfoByBus)로 버스 경로 후보를 받는다
    2. 후보에 나오는 노선마다 실시간 도착 예측을 받는다 (runornot_api와 같은 기억 — 20초)
    3. 후보의 첫 정류소마다 달릴지 말지를 계산한다. 걷는 길은 TMAP으로 받고, 실시간 신호는 부르지 않는다
       (후보가 여럿이라 신호까지 부르면 한도가 금방 찬다. 그 대신 재 둔 신호 모양과 횡단보도 자료로 계산한다)
    4. trip.plan()으로 후보마다 도착 시각을 구해 줄 세운다

지키는 것: runornot_api와 같다. 내 위치와 목적지는 계산에만 쓰고 기록하지 않는다(그래서 POST다).
    경로 조회에는 출발·도착 좌표가 서울시로 전달된다. 장소 검색어는 하루 동안 기억한다(위치가 아니다).

설정 (.env): SEOUL_BUS_KEY · TMAP_APP_KEY (runornot_api와 같은 것)
    BUS_PATHINFO_API_BASE      서울시 경로 조회의 주소 (기본값이 있다)
    RUN_PATH_DAILY_LIMIT · RUN_PLACE_DAILY_LIMIT · RUN_POI_DAILY_LIMIT
                               하루에 부르는 횟수의 자체 상한 (기본 300 · 300 · 300). POI는 TMAP 장소 검색
"""
import asyncio
import logging
import os
import time
import urllib.parse
from datetime import datetime

import httpx
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

import crossing_log
import runornot
import runornot_api as ron
import usage_log
from runornot import Stop, manhattan_m
import subway_api
import subway_data as sd
from trip import (JOIN_BOARD_M, JOINED_PATHS, best_alight, MAX_CANDIDATES, Candidate, is_night_route, join_bus_subway, join_night,
                  join_subway_bus, merge_joined, night_catch, night_running, pick_candidates,
                  Leg, SubwayCtx, frontier, missed_at, parse_candidates, parse_places,
                  parse_pois, plan, rank, ride_stops, seg_key, stop_order, subway_frontier, walk_sec,
                  walk_segments)
from geometry import distance_m
from walkroute import fresh_signs

# 경로 조회 세 가지: 버스만 / 지하철만 / 버스+지하철. 섞은 조회에는 "지하철만" 경로가 빠져 있고(2026-12-02 숭실대입구 → 청담),
# 버스만 조회에는 지하철이 없다. 셋을 모두 받아 합친다.
PATH_OPS = ("getPathInfoByBus", "getPathInfoBySubway", "getPathInfoByBusNSub")
MAX_SUBWAY_STATIONS = 8   # 한 번 물을 때 지하철 도착 정보를 받을 역의 수 상한
# 갈아타러 걷는 길·마지막에 걷는 길을 걷는 길(TMAP)과 횡단보도·신호로 구하는 것은 순위 위쪽 후보 몇 개만 한다.
# 나머지는 곧은 거리로 어림한다(trip.walk_sec). 정류소 → 정류소, 정류소 → 목적지 구간은 늘 같으므로 기억해 둔다.
WALKED = ("osm", "tmap")      # 진짜 걷는 길로 구한 walkSource (우리 도로망·TMAP). straight·transfer는 어림
TOP_WALK_CANDIDATES = 3
WALK_SEG_TTL_SEC = 6 * 3600   # TMAP 자료는 24시간 넘게 두지 않기로 했다 (README "데이터와 지도 출처")
SHORT_SEG_M = 10.0            # 이보다 가까우면(같은 자리) TMAP을 부르지 않고 어림한다.
                              # 처음엔 80 m였는데, 곧은 거리 30 m라도 큰길 건너편이면 횡단보도까지 돌아가 신호를 기다려야 해서
                              # 줄였다 (2026-12-03 관악우체국 정류소 → 남부순환로 건너편 목적지를 32초로 셈)

log = logging.getLogger("trip")
router = APIRouter()

PATHINFO_BASE = os.getenv("BUS_PATHINFO_API_BASE", "http://ws.bus.go.kr/api/rest/pathinfo")
PLACE_TTL_SEC = 6 * 3600.0   # 찾은 장소를 기억하는 시간. TMAP 자료는 약관상 24시간 넘게 둘 수 없어 그보다 짧게 둔다
EMPTY_PLACE_TTL_SEC = 60.0   # 아무것도 못 찾은 답은 이만큼만. TMAP·서울시가 잠깐 실패해도 빈 답이 되는데, 그걸 6시간 기억하면
                             # 그 말로는 6시간 동안 아무것도 못 찾는다 (2026-12-04 API 점검)
POI_URL = "https://apis.openapi.sk.com/tmap/pois"
MAX_PLACES = 10
NO_RESULT_CODE = "4"   # 서울시 응답의 headerCd. "결과가 없습니다"
WALK_ONLY_MAX_M = 2000   # 목적지가 이 거리(곧은 거리) 안이면 걸어서만 가는 길도 구해 버스와 견준다. 더 멀면 걷기는 30분이 넘는다
NEAR_M = 500   # 목적지가 이 거리(곧은 거리) 안이면 버스를 찾지 않고 걸어가라고 한다.
               # 아주 가까우면 서울시 경로 조회가 오류(headerCd 1 "XML Parsing Error")로 답한다 (2026-12-02 숭실대 앞→숭실대학교에서 확인)
SHORTER = (("대학교", "대"), ("대학", "대"), ("초등학교", "초"), ("중학교", "중"), ("고등학교", "고"))
ron.DAILY_LIMITS.setdefault("path", int(os.getenv("RUN_PATH_DAILY_LIMIT", "9000")))
ron.DAILY_LIMITS.setdefault("place", int(os.getenv("RUN_PLACE_DAILY_LIMIT", "9000")))
ron.DAILY_LIMITS.setdefault("poi", int(os.getenv("RUN_POI_DAILY_LIMIT", "300")))


class TripAsk(BaseModel):
    lat: float = Field(ge=33.0, le=39.0)
    lng: float = Field(ge=124.0, le=132.0)
    destLat: float = Field(ge=33.0, le=39.0)
    destLng: float = Field(ge=124.0, le=132.0)
    exitSec: float = Field(default=0.0, ge=0.0, le=900.0)   # 건물 나오는 시간 (달릴지 말지와 같다)


class StopIn(BaseModel):
    id: str = Field(pattern=r"^[0-9]{1,12}$")
    name: str = Field(max_length=60)
    lat: float = Field(ge=33.0, le=39.0)
    lng: float = Field(ge=124.0, le=132.0)


class LegIn(BaseModel):
    routeId: str = Field(pattern=r"^([0-9]{9}|subway:[^\s/]{1,10})$")   # 지하철은 "subway:7"
    routeName: str = Field(max_length=30)
    board: StopIn
    alight: StopIn
    mode: str = Field(default="bus", pattern=r"^(bus|subway)$")
    line: str = Field(default="", max_length=10)
    hops: int = Field(default=0, ge=0, le=80)


class CandidateIn(BaseModel):
    legs: list[LegIn] = Field(min_length=1, max_length=4)
    apiMinutes: float = 0.0
    distanceM: float = 0.0


class FrontierAsk(TripAsk):
    stopId: str = Field(pattern=r"^[0-9]{1,12}$")
    candidates: list[CandidateIn] = Field(min_length=1, max_length=MAX_CANDIDATES)
    # 지하철 역에 닿은 뒤 지난 초. 땅속에서는 위치가 안 바뀌어, 다시 물을 때마다 입구→승강장 시간을 처음부터 더하면
    # 탈 열차가 계속 다음 열차로 밀려 "탔다"가 되지 않았다 (2026-12-05 실제 서비스 시험, 숭실대입구). 그만큼 빼고 셈한다
    insideSec: float = Field(default=0.0, ge=0.0, le=1800.0)


def _seoul_key() -> str:
    """서울시 버스 키. 공공데이터포털의 "인코딩" 키(%2B 등)를 넣어도 httpx가 한 번 더 인코딩하지 않게 풀어 둔다 (main.SERVICE_KEY와 같다)."""
    return urllib.parse.unquote(os.getenv("SEOUL_BUS_KEY") or "")


async def _seoul(client: httpx.AsyncClient, kind: str, op: str, params: dict) -> list[dict] | None:
    key = _seoul_key()
    if not key:
        return None
    data = await ron._json(client, kind, "GET", f"{PATHINFO_BASE}/{op}",
                           params={"serviceKey": key, "resultType": "json", **params})
    if _no_result(data):
        return []   # 찾은 것이 없다는 정상 응답이다. 실패가 아니다
    return ron._seoul_items(data)


def _no_result(data) -> bool:
    """서울시가 "결과가 없습니다"(headerCd 4)라고 답했는가. (2026-12-02 "숭실대학교"를 찾을 때 확인)"""
    try:
        return str(data["msgHeader"]["headerCd"]) == NO_RESULT_CODE
    except (KeyError, TypeError):
        return False


def _shorter(word: str) -> str | None:
    """찾은 것이 없을 때 한 번 더 찾아볼 짧은 말. 서울시의 장소는 정류소·역 이름이 많아 줄임말로 적혀 있다.
    "숭실대학교" → "숭실대" (정류소 이름은 "숭실대입구역"처럼 "대"까지만 쓴다)."""
    for long, short in SHORTER:
        if word.endswith(long) and len(word) > len(long):
            return word[: -len(long)] + short
    return None


async def _tmap_places(client: httpx.AsyncClient, word: str) -> list | None:
    """TMAP 장소 검색. 건물·학교·역·가게 이름과 주소를 찾는다. 키가 없거나 실패하면 None."""
    key = os.getenv("TMAP_APP_KEY")
    if not key:
        return None
    data = await ron._json(client, "poi", "GET", POI_URL,
                           params={"version": "1", "searchKeyword": word, "count": MAX_PLACES,
                                   "resCoordType": "WGS84GEO", "reqCoordType": "WGS84GEO"},
                           headers={"appKey": key, "Accept": "application/json"})
    return None if data is None else parse_pois(data)


async def _seoul_places(client: httpx.AsyncClient, word: str) -> list | None:
    """서울시 장소 검색. 정류소·역 이름 위주라, 찾은 것이 없으면 줄임말로 한 번 더 찾는다. 실패하면 None."""
    items = await _seoul(client, "place", "getLocationInfo", {"stSrch": word})
    if items == [] and _shorter(word):
        items = await _seoul(client, "place", "getLocationInfo", {"stSrch": _shorter(word)})
    return None if items is None else parse_places(items)


@router.get("/api/places")
async def places(q: str = Query(min_length=1, max_length=40)) -> dict:
    """장소 이름이나 주소로 찾는다. TMAP으로 찾고, TMAP이 실패하거나 아무것도 못 찾으면 서울시로 찾는다.
    같은 말은 PLACE_TTL_SEC 동안 기억해서 다시 묻지 않는다. (검색어만 기억한다. 내 위치는 받지 않는다)"""
    word = q.strip()
    if not word:
        raise HTTPException(400, "Empty query")
    hit = ron._remembered("place", word)
    if hit is None:
        async with httpx.AsyncClient(timeout=ron.TIMEOUT_SEC, follow_redirects=False) as client:
            found = await _tmap_places(client, word)
            if not found:
                seoul = await _seoul_places(client, word)
                found = seoul if seoul is not None else found
        if found is None:
            raise HTTPException(503, "Place search unavailable")
        hit = [p._asdict() for p in found][:MAX_PLACES]
        ron._remember("place", word, hit, PLACE_TTL_SEC if hit else EMPTY_PLACE_TTL_SEC)
    return {"places": hit}


def _first_stop(leg, items: list[dict] | None) -> Stop | None:
    """첫 구간의 탈 정류소를 runornot.Stop으로. 순번은 도착 예측에서 찾는다."""
    seq = stop_order(items or [], leg.board_id)
    if seq is None:
        return None
    return Stop(seq, leg.board_id, "", leg.board_name, leg.board_lat, leg.board_lng, "", 0.0, 0.0)


def _subway_ok() -> bool:
    return subway_api.data() is not None and bool(os.getenv("SEOUL_SUBWAY_KEY"))


async def _subway_ctx(client: httpx.AsyncClient, cands: list[Candidate], now: float) -> SubwayCtx | None:
    """후보들의 지하철 구간에서 타는 역마다 실시간 도착을 받아 계산할 것을 묶는다. 지하철을 쓸 수 없으면 None."""
    if not _subway_ok():
        return None
    d = subway_api.data()
    boards: dict[str, Leg] = {}
    for c in cands:
        for leg in c.legs:
            if leg.mode == "subway":
                boards.setdefault(sd.normalize(leg.board_name), leg)
    names = list(boards)[:MAX_SUBWAY_STATIONS]
    got = await asyncio.gather(*(subway_api.fetch_station_trains(client, boards[n].line, boards[n].board_name, now)
                                 for n in names))
    return SubwayCtx(d.net, d.coords, d.depths, d.transfers, dict(zip(names, got)),
                     subway_off_hours(now) and not subway_api.quota_out(now))


# 지하철이 끊기는 시각(한국 시간, 분). 막차는 역마다 00시~01시 사이, 첫차는 05시 반쯤이다. 이 안에서 실시간 도착에
# 열차가 없으면 운행하지 않는다고 본다 (trip.SubwayCtx.off_hours_check). 밖에서는 열차가 없어도 배차 간격으로 어림한다
SUBWAY_OFF_HOURS = (0, 5 * 60 + 30)


def subway_off_hours(now: float) -> bool:
    at = datetime.fromtimestamp(now, ron.KST)
    return SUBWAY_OFF_HOURS[0] <= at.hour * 60 + at.minute < SUBWAY_OFF_HOURS[1]


MAX_JOIN_ROUTES = 12   # 직접 잇기에 쓰는 버스 노선 수 상한 (출발 쪽·도착 쪽 따로). 노선마다 정류소 목록을 하루 한 번 받는다
STINFO_BASE = os.getenv("BUS_STATION_API_BASE", "http://ws.bus.go.kr/api/rest/stationinfo")
STINFO_TTL_SEC = 24 * 3600.0   # 근처 정류소·정류소를 지나는 노선은 거의 바뀌지 않는다
MAX_NEAR_STOPS = 8             # 근처 정류소는 가까운 것부터 이만큼만 노선을 묻는다


async def _stinfo(client: httpx.AsyncClient, op: str, params: dict, key: tuple) -> list[dict] | None:
    """서울시 정류소정보조회 한 번. 받은 것은 STINFO_TTL_SEC 동안 기억한다. 못 받으면 None.

    runornot_api._seoul_once처럼: 같은 것을 동시에 물으면 한 번만 부르고(출발·도착 쪽이 같은 정류소를 함께 묻는다),
    못 받았으면 FAILED_TTL_SEC 동안은 다시 부르지 않는다. "결과 없음"(근처에 정류소가 없다)은 실패가 아니라 빈 목록이다."""
    async with ron._locks.setdefault(("stinfo", key), asyncio.Lock()):
        hit = ron._remembered("stinfo", key)
        if hit is ron._FAILED:
            return None
        if hit is not None:
            return hit
        service_key = _seoul_key()
        data = await ron._json(client, "stinfo", "GET", f"{STINFO_BASE}/{op}",
                               params={"serviceKey": service_key, **params, "resultType": "json"}) if service_key else None
        items = [] if _no_result(data) else ron._seoul_items(data)
        if items is None:
            ron._remember("stinfo", key, ron._FAILED, ron.FAILED_TTL_SEC)
        else:
            ron._remember("stinfo", key, items, STINFO_TTL_SEC)
        return items


def _dist(stop: dict) -> float:
    """정류소의 거리(m). 이상한 값이면 맨 뒤로 (한 줄 때문에 근처 노선 찾기가 통째로 터지지 않게, 2026-12-04)."""
    try:
        d = float(stop.get("dist"))
    except (TypeError, ValueError):
        return 9999.0
    return d if d == d else 9999.0   # NaN


async def near_routes(client: httpx.AsyncClient, lat: float, lng: float, night: bool = False) -> list[tuple[str, str]]:
    """(lat, lng) 근처 정류소들을 지나는 버스 노선들 [(노선 ID, 번호), ...]. 가까운 정류소의 노선부터.
    심야버스(N으로 시작)와 폐지 노선은 뺀다. night이면 거꾸로 심야버스만 준다 (_night).
    자리는 약 100 m 단위로 묶어 기억한다 (위치를 그대로 남기지 않는다)."""
    stops = await _stinfo(client, "getStationByPos", {"tmX": f"{lng:.6f}", "tmY": f"{lat:.6f}",
                                                       "radius": str(int(JOIN_BOARD_M))},
                          ("pos", round(lat, 3), round(lng, 3))) or []
    stops = sorted((s for s in stops if isinstance(s, dict) and s.get("arsId")),
                   key=_dist)[:MAX_NEAR_STOPS]
    got = await asyncio.gather(*(_stinfo(client, "getRouteByStation", {"arsId": str(s["arsId"])},
                                         ("routes", str(s["arsId"]))) for s in stops))
    out, seen = [], set()
    for routes in got:
        for r in routes or []:
            rid, name = str(r.get("busRouteId") or ""), str(r.get("busRouteNm") or "")
            if rid.isdigit() and len(rid) == 9 and rid not in seen and is_night_route(name) == night and str(r.get("busRouteType")) != "9":
                seen.add(rid)
                out.append((rid, name))
    return out


async def _joined(client: httpx.AsyncClient, parsed: list[Candidate], start: tuple[float, float],
                  dest: tuple[float, float]) -> list[Candidate]:
    """서울시가 고르지 않은 갈아탈 역으로 후보를 더 만든다 (trip.join_bus_subway · join_subway_bus).
    출발 쪽 버스 노선 = 서울시 후보의 첫 버스 노선 + 내 위치 근처 정류소의 노선, 도착 쪽은 마지막 버스 노선 + 목적지 근처.
    지하철을 쓸 수 없으면 없다. 정류소 목록을 못 받은 노선은 건너뛴다."""
    if not _subway_ok():
        return []

    def seoul_routes(pos: int) -> list[tuple[str, str]]:
        out = []
        for c in parsed:
            leg = c.legs[pos]
            if leg.mode == "bus" and (leg.route_id, leg.route_name) not in out:
                out.append((leg.route_id, leg.route_name))
        return out

    near_start, near_dest = await asyncio.gather(near_routes(client, *start), near_routes(client, *dest))

    def merge(a, b):
        ids = {r for r, _ in a}
        return (a + [x for x in b if x[0] not in ids])[:MAX_JOIN_ROUTES]

    starts, ends = merge(seoul_routes(0), near_start), merge(seoul_routes(-1), near_dest)
    want = list(dict.fromkeys(r for r, _ in starts + ends))
    got = await asyncio.gather(*(ron.fetch_stops(client, r) for r in want))
    stops = {r: runornot.parse_stops(items) for r, items in zip(want, got) if items}
    d = subway_api.data()
    return (join_bus_subway(starts, stops, d.net, d.coords, start, dest, parsed)
            + join_subway_bus(ends, stops, d.net, d.coords, start, dest, parsed))


# 심야버스를 찾아보는 시각(한국 시간). 이 밖에서는 노선 정보를 부르지 않는다. 노선마다 실제로 다니는지는 첫차·막차 시각이 정한다
NIGHT_HOURS = (22, 23, 0, 1, 2, 3, 4, 5, 6)


async def _night(client: httpx.AsyncClient, start: tuple[float, float], dest: tuple[float, float],
                 now: float) -> list[Candidate]:
    """지금 다니는 심야버스로 가는 후보 (trip.join_night). 서울시 경로 조회가 심야버스를 주지 않아서 직접 잇는다 (2026-12-04)."""
    at = datetime.fromtimestamp(now, ron.KST)
    if at.hour not in NIGHT_HOURS:
        return []
    near_start, near_dest = await asyncio.gather(near_routes(client, *start, night=True),
                                                 near_routes(client, *dest, night=True))
    want = list(dict.fromkeys(r for r, _ in near_start + near_dest))
    if not want or not near_start:
        return []
    infos = await asyncio.gather(*(ron.fetch_route_info(client, r) for r in want))
    now_min = at.hour * 60 + at.minute
    running = {r for r, info in zip(want, infos)
               if info and night_running(info[0].get("firstBusTm"), info[0].get("lastBusTm"), now_min)}
    starts = [x for x in near_start if x[0] in running][:MAX_JOIN_ROUTES]
    ends = [x for x in near_dest if x[0] in running][:MAX_JOIN_ROUTES]
    if not starts:
        return []
    use = list(dict.fromkeys(r for r, _ in starts + ends))
    # 정류소 목록(하루 기억)과 실시간 도착(20초 기억)을 같이 받는다. 도착은 뒤에서 후보를 계산할 때(trip) 기억한 것을 다시 쓰므로
    # 호출이 늘지 않는다. 이것으로 처음 탈 때·갈아탈 때 기다리는 시간을 어림하지 않고 고른다
    got = await asyncio.gather(*(ron.fetch_stops(client, r) for r in use), *(ron.fetch_arrivals(client, r) for r in use))
    stops = {r: runornot.parse_stops(items) for r, items in zip(use, got[:len(use)]) if items}
    arrivals = dict(zip(use, got[len(use):]))
    return join_night(starts, ends, stops, start, dest, catch=night_catch(arrivals, now))


async def _walk_segment(client: httpx.AsyncClient, seg: tuple, now: float, intersections, store,
                        ends: tuple[bool, bool] = (False, False)) -> tuple:
    """구간 하나(정류소 → 정류소, 정류소 → 목적지)를 걷는 길과 횡단보도·신호로. (seg_key, {"sec", "crossings"} 또는 None)
    받은 것은 WALK_SEG_TTL_SEC 동안 기억한다. 내 위치는 들어 있지 않다(출발 위치 → 첫 정류소는 여기서 다루지 않는다)."""
    key = seg_key(*seg)
    hit = ron._remembered("walkseg", key)
    if hit is not None:
        return key, {**hit, "crossings": fresh_signs(hit.get("crossings"))}   # 서명은 내보낼 때 새로
    a, b = (seg[0], seg[1]), (seg[2], seg[3])
    if distance_m(*seg) < SHORT_SEG_M:
        return key, None
    # 끝이 지하철역이면 역 가운데 대신 출구로 걷는다 (ends: (앞 끝이 역인가, 뒤 끝이 역인가)). 두 끝이 다 역이면 역 가운데끼리
    if ends[1] and not ends[0]:
        walk_json, gate = await subway_api.station_walk(client, a, b)
        b = (gate.lat, gate.lng) if gate else b
    elif ends[0] and not ends[1]:
        walk_json, gate = await subway_api.station_walk(client, b, a, at_end=False)
        a = (gate.lat, gate.lng) if gate else a
    else:
        walk_json = await ron.fetch_walk(client, a, b)
    if walk_json is None:
        return key, None
    infos = await asyncio.to_thread(ron.crosswalks_near, f"seg:{a[0]:.4f},{a[1]:.4f}", a[0], a[1])
    # 여러 사람이 같이 쓰는 기억(walkseg)이라 기준 속도로 센다. 요청에 온 내 속도(X-My-Speeds)가 들어가면
    # 그 사람의 속도가 6시간 동안 다른 사람의 갈아타는 걷기 시간이 된다 (2026-12-04 커밋 전 점검)
    token = runornot.use_my_speeds(None)
    try:
        my, g = ron.ground_times(a, b, walk_json, infos, intersections, store, {}, now, 0.0)
    finally:
        runornot._my_speeds.reset(token)
    if g["walkSource"] not in WALKED:
        return key, None
    value = {"sec": my["walk"], "crossings": g["crossings"], "path": g["walkPath"]}
    ron._remember("walkseg", key, value, WALK_SEG_TTL_SEC)
    return key, {**value, "crossings": fresh_signs(value.get("crossings"))}


def _station_ends(cand: Candidate, seg: tuple, dest: tuple[float, float]) -> tuple[bool, bool]:
    """걷는 구간(walk_segments의 하나)의 두 끝이 지하철역인가. 앞 끝은 내린 구간, 뒤 끝은 탈 구간으로 본다."""
    for prev, leg in zip(cand.legs, cand.legs[1:]):
        if (prev.alight_lat, prev.alight_lng, leg.board_lat, leg.board_lng) == seg:
            return prev.mode == "subway", leg.mode == "subway"
    last = cand.legs[-1]
    if (last.alight_lat, last.alight_lng, dest[0], dest[1]) == seg:
        return last.mode == "subway", False
    return False, False


async def _walks_for(client: httpx.AsyncClient, cands: list[Candidate], dest: tuple[float, float], now: float) -> dict:
    """후보들의 갈아타러 걷는 길·마지막에 걷는 길을 한꺼번에 구한다. trip.plan의 walks로 넘긴다."""
    segs: dict[tuple, tuple[bool, bool]] = {}   # 구간 → (앞 끝이 지하철역인가, 뒤 끝이 지하철역인가)
    for c in cands:
        for s in walk_segments(c, dest):
            segs.setdefault(s, _station_ends(c, s, dest))
    intersections, store = ron.signal_intersections(), ron.signal_store()
    got = await asyncio.gather(*(_walk_segment(client, s, now, intersections, store, e) for s, e in segs.items()))
    return {k: v for k, v in got if v is not None}


async def _walk_only(start: tuple[float, float], dest: tuple[float, float], now: float, exit_sec: float) -> dict | None:
    """버스·지하철 없이 걸어서만 가는 길 (2026-12-04). 실제 걷는 길(TMAP, 못 받으면 OSM 도로망)과 그 길의 횡단보도 신호 대기를
    더한 시간이다. 첫 정류소까지 걷는 길과 같은 계산(ground_times)이고, 속도는 이 요청의 내 속도(X-My-Speeds)를 쓴다.
    돌려주는 것: {"totalSec", "walkM", "waitSec", "crosswalkCount", "unknownSignals", "source", "path", "crossings",
    "exitSec", "insideGuess", "ticket"}. 길을 전혀 못 받으면 곧은 거리로 어림하고 source가 "straight"다.
    ticket: 걸으며 건넌 횡단보도 기록(POST /api/crossings)에 붙일 표. 버스 답의 표와 달리 판정이 없어 said는 "walkonly"다."""
    # 횡단보도 자료는 길 가운데에서 CROSSWALK_RADIUS_M(1.5 km) 안을 본다. WALK_ONLY_MAX_M(곧은 거리 2 km) 안의 길은 다 들어온다.
    # 기억 열쇠는 가운데를 소수 셋째 자리(약 100 m)로 묶는다 — 내 위치를 그대로 열쇠로 쓰지 않는다 (osm_walk와 같다)
    mid = ((start[0] + dest[0]) / 2, (start[1] + dest[1]) / 2)
    intersections = ron.signal_intersections()
    received: dict = {}
    async with httpx.AsyncClient(timeout=ron.TIMEOUT_SEC, follow_redirects=False) as client:
        walk_json = await ron.fetch_walk(client, start, dest)
        await crossing_log.refresh()   # 사용자들이 걸으며 잡은 기록으로 배운 신호 (10분마다 읽는다)
        infos = await asyncio.to_thread(ron.crosswalks_near, f"walk:{mid[0]:.3f},{mid[1]:.3f}", mid[0], mid[1])
        # 버스 답(run_or_not)처럼 걷는 길 위 신호 교차로의 지금 신호를 받는다 (2026-12-05).
        # 전에는 빈 값을 넘겨 C-ITS 교차로 곁 횡단보도도 "모름"으로 어림했다 (대표 길 790개에서 신호등 횡단보도의 41%)
        route = ron.parse_tmap_route(walk_json) if walk_json else None
        asked = (ron.intersections_on_route(route, intersections, infos=infos)[:ron.MAX_SIGNAL_INTERSECTIONS]
                 if route is not None else [])
        await ron._gather_signals(client, asked, received, now)
    my, g = ron.ground_times(start, dest, walk_json, infos, intersections, ron.signal_store(), received, now,
                             exit_sec, guess_inside=True)
    total = my["walk"]
    # 신호 대기 = 전체 − (기다림 없이 걷는 시간 + 건물 나오는 시간). 걷는 길의 평지 거리로 센다
    route = ron.parse_tmap_route(walk_json) if g["walkSource"] in WALKED else None
    plain = runornot.times_by_speed(route.flat_m if route else g["walkM"], g["exitSec"])["walk"]
    return {
        "totalSec": round(total),
        "walkM": g["walkM"],
        "waitSec": round(max(0.0, total - plain)),
        # 지도에 그리는 건넘(신호등·신호등 없음·신호 모름) 모두를 센다. 신호를 아는 것(crosswalks)만 세면
        # 신호 모름 둘을 건너며 대기 약 2분을 더하고도 "건너는 횡단보도 없음"이라고 했다 (2026-12-05 숭실대 → 스타벅스 숭실대입구역점)
        # 지도에 회색 점선으로 그리는 건넘(kind "road" 차도 건넘, "free" 신호등 없는 건넘)은 세지 않는다 (2026-12-05 사용자:
        # "점선은 횡단보도로 치지 마". 숭실대 → 정보과학관에서 사당로 북쪽 17 m 점선까지 세어 "횡단보도 2곳"이라 했다)
        "crosswalkCount": max(sum(1 for c in g["crossings"] or () if c.get("kind") not in ("road", "free")),
                              len(g["crosswalks"])),
        "unknownSignals": g["unknownSignals"],
        "source": g["walkSource"],
        "path": g["walkPath"],
        "crossings": g["crossings"],
        "exitSec": g["exitSec"],
        "insideGuess": g["insideGuess"],
        # 걸어서만 가는 동안에도 횡단보도를 건넌 기록을 모은다 (2026-12-04). 저장소가 없으면 None
        "ticket": usage_log.make_ticket("walkonly", None, "walk"),
    }


async def _walk_or_none(start, dest, now: float, exit_sec: float) -> dict | None:
    """걷는 길 계산이 잘못돼도 버스 경로는 준다."""
    try:
        return await _walk_only(start, dest, now, exit_sec)
    except Exception as e:
        log.warning("walk-only failed error=%s", type(e).__name__)   # 좌표가 들어갈 수 있어 메시지는 남기지 않는다
        return None


@router.post("/api/trip")
async def trip(ask: TripAsk) -> dict:
    """경로 후보들 + 걸어서만 가는 길("walk"). 목적지가 NEAR_M 안이면 버스·지하철은 찾지 않고 걷는 길만,
    WALK_ONLY_MAX_M 안이면 둘 다 구해 화면이 견준다(걷는 게 더 빠르면 걸어서를 추천). 그보다 멀면 "walk"는 None."""
    now = time.time()
    start, dest = (ask.lat, ask.lng), (ask.destLat, ask.destLng)
    away = distance_m(ask.lat, ask.lng, ask.destLat, ask.destLng)
    # 걷는 길은 버스 경로 조회와 함께 구한다 (기다리는 시간이 늘지 않게). 태스크는 이 요청의 내 속도를 물려받는다
    walking = asyncio.create_task(_walk_or_none(start, dest, now, ask.exitSec)) if away <= WALK_ONLY_MAX_M else None
    try:
        out = {"candidates": []} if away < NEAR_M else await _trip_by_transit(ask, now, start, dest)
    except HTTPException:
        # 서울시 경로 조회가 안 돼도 걸어서 갈 길이 있으면 그것을 준다
        out = {"candidates": []}
        if walking is None or await walking is None:
            raise
    except BaseException:
        if walking is not None:
            walking.cancel()
        raise
    out["walk"] = await walking if walking is not None else None
    if away < NEAR_M:
        # 예전 화면이 쓰던 값. 걷는 길로 구했으면 그 시간을 준다
        out["walkSec"] = out["walk"]["totalSec"] if out["walk"] else round(walk_sec(*start, *dest))
    return out


async def _trip_by_transit(ask: TripAsk, now: float, start: tuple[float, float], dest: tuple[float, float]) -> dict:
    """버스·지하철 경로 후보들과 1등 경로 정류소의 프런티어."""
    async with httpx.AsyncClient(timeout=ron.TIMEOUT_SEC, follow_redirects=False) as client:
        where = {"startX": ask.lng, "startY": ask.lat, "endX": ask.destLng, "endY": ask.destLat}
        ops = PATH_OPS if _subway_ok() else PATH_OPS[:1]   # 지하철을 계산할 수 없으면 버스만 조회한다
        found = await asyncio.gather(*(_seoul(client, "path", op, where) for op in ops))
        if all(f is None for f in found):
            raise HTTPException(503, "Route search unavailable")
        # 서울시의 소요 시간 순서로 섞어 놓은 뒤, 같은 길은 한 자리로 세어 가장 빠른 길 + 10분 안의 길만 (pick_candidates)
        items = sorted((it for f in found if f for it in f), key=lambda it: float(it.get("time") or 9999)
                       if isinstance(it, dict) and str(it.get("time") or "").replace(".", "", 1).isdigit() else 9999)
        parsed = parse_candidates(items)
        # 서울시가 고르지 않은 갈아탈 역: 근처 버스 노선의 정류소 목록으로 버스 ↔ 지하철을 직접 잇는다.
        # 서울시 후보의 길이 자리(MAX_PATHS)를 다 채워도 밀려나지 않게, 직접 이은 후보는 따로 JOINED_PATHS개 길을 둔다.
        cands = merge_joined(pick_candidates(parsed), await _joined(client, parsed, start, dest))
        # 심야버스: 서울시 예상 시간과 견주지 않고 따로 길 자리를 둔다. 낮 버스는 이 시간에 운행종료라 계산에서 빠진다
        cands += pick_candidates(await _night(client, start, dest, now), max_paths=JOINED_PATHS)
        if not cands:
            return {"candidates": []}

        routes = sorted({leg.route_id for c in cands for leg in c.legs if leg.mode == "bus"})
        got = await asyncio.gather(*(ron.fetch_arrivals(client, r) for r in routes))
        arrivals = dict(zip(routes, got))
        ctx = await _subway_ctx(client, cands, now)
        # 마지막 지하철 구간은 서울시가 고른 역 대신 목적지에 가장 빨리 닿는 역에서 내린다 (trip.best_alight).
        # 그러다 같은 길이 된 후보는 하나만 남긴다
        seen, picked = set(), []
        for c in (best_alight(c, ctx, dest) for c in cands):
            shape = tuple((l.route_id, l.board_id, l.board_name, l.alight_name) for l in c.legs)
            if shape not in seen:
                seen.add(shape)
                picked.append(c)
        cands = picked

        # 첫 구간이 지하철인 후보: 역마다 달릴지 말지 답을 한 번씩 (걷는 길·역 안 시간·열차)
        subway_firsts: dict[str, dict] = {}
        for c in cands:
            leg = c.legs[0]
            key = sd.normalize(leg.board_name) + ":" + leg.line
            if leg.mode == "subway" and ctx is not None and key not in subway_firsts:
                subway_firsts[key] = await subway_api.answer_for(
                    client, leg, start, now, ask.exitSec, ctx.trains.get(sd.normalize(leg.board_name), []))

        # 첫 정류소. 순번은 노선마다 다르므로 (노선, 정류소)마다 따로 둔다.
        firsts: dict[tuple[str, str], Stop | None] = {}
        for c in cands:
            leg = c.legs[0]
            if leg.mode == "bus" and (leg.route_id, leg.board_id) not in firsts:
                firsts[(leg.route_id, leg.board_id)] = _first_stop(leg, arrivals.get(leg.route_id))
        # 걷는 길은 정류소마다 한 번만 받는다. (여러 후보가 같은 정류소에서 탄다)
        near: dict[str, Stop] = {}
        for s in firsts.values():
            if s is not None and manhattan_m(start[0], start[1], s.lat, s.lng) <= runornot.MAX_WALK_M:
                near.setdefault(s.stop_id, s)
        walks = dict(zip(near, await asyncio.gather(
            *(ron.fetch_walk(client, start, (s.lat, s.lng)) for s in near.values()))))

    intersections, store = ron.signal_intersections(), ron.signal_store()
    plans, cand_firsts = [], []
    for c in cands:
        leg = c.legs[0]
        if leg.mode == "subway":
            first = subway_firsts.get(sd.normalize(leg.board_name) + ":" + leg.line)
            cand_firsts.append(first)
            plans.append(plan(c, first, arrivals, dest, now, subway=ctx))
            continue
        stop = firsts.get((leg.route_id, leg.board_id))
        first = None
        if stop is not None and leg.board_id in near:
            infos = await asyncio.to_thread(ron.crosswalks_near, stop.stop_id, stop.lat, stop.lng)
            first = ron.build_answer(stop, start, arrivals.get(leg.route_id), walks.get(leg.board_id),
                                     infos, intersections, store, {}, now, ask.exitSec)
        elif stop is not None:
            first = ron.far_answer(stop, manhattan_m(start[0], start[1], stop.lat, stop.lng))
        cand_firsts.append(first)
        plans.append(plan(c, first, arrivals, dest, now, subway=ctx))

    # 순위 위쪽 후보 몇 개만 갈아타러 걷는 길·마지막에 걷는 길을 걷는 길과 신호로 다시 구해 순위를 다시 매긴다.
    # 프런티어는 1등 경로의 정류소에서 타는 후보들로 만드니 그 후보들도 넣는다.
    order = sorted((i for i, p in enumerate(plans) if p["totalSec"] is not None), key=lambda i: plans[i]["totalSec"])
    top = order[:TOP_WALK_CANDIDATES]
    if top:
        board = cands[top[0]].legs[0].board_id
        top += [i for i in order if cands[i].legs[0].board_id == board and i not in top][:TOP_WALK_CANDIDATES]
    seg_walks: dict = {}
    if top:
        async with httpx.AsyncClient(timeout=ron.TIMEOUT_SEC, follow_redirects=False) as client:
            seg_walks = await _walks_for(client, [cands[i] for i in top], dest, now)
        for i in top:
            plans[i] = plan(cands[i], cand_firsts[i], arrivals, dest, now, subway=ctx, walks=seg_walks)

    ranked = rank(plans)
    # 1등 경로의 정류소(역)에서 탈 수 있는 버스(열차)들. 1등이 없으면(모두 계산하지 못했다) 프런티어도 없다.
    best = next((p for p in ranked if p["totalSec"] is not None), None)
    front = None
    if best is not None:
        stop_id = best["legs"][0]["board"]["id"]
        if best["legs"][0]["mode"] == "subway":
            options, missed = subway_frontier(cands, stop_id, best["first"], ctx, arrivals, dest, now, walks=seg_walks)
            front = {"stop": best["legs"][0]["board"], "mode": "subway", "options": options, "missed": missed}
        else:
            front = {"stop": best["legs"][0]["board"], "mode": "bus",
                     "options": frontier(cands, stop_id, best["first"], arrivals, dest, now, subway=ctx,
                                         walks=seg_walks),
                     "missed": missed_at(cands, stop_id, best["first"], arrivals, now)}
    log.info("trip answered candidates=%d ranked=%d routes=%d frontier=%s", len(cands),
             sum(p["totalSec"] is not None for p in ranked), len(routes),
             None if front is None else len(front["options"]))   # 위치·목적지는 남기지 않는다
    return {"candidates": ranked, "frontier": usage_log.stamp_front(front)}   # 버스마다 익명 기록용 표


# 정류소에서 이만큼 가까우면 걷는 길(TMAP)을 받지 않고 남북 + 동서 거리로 계산한다 (곧 정류소다).
# 150 m였을 때는 정류소 앞에서 회색 길과 횡단보도가 사라졌다 — 길 건너 정류소면 건너야 할 횡단보도가 바로 거기 있는데
# (2026-12-04 상도역). 30초마다 다시 물어도 fetch_walk가 받아 둔 길을 지금 위치부터 잘라 쓰므로 TMAP을 거의 다시 부르지 않는다.
NEAR_STOP_M = 40.0


def _candidate(c: CandidateIn) -> Candidate:
    legs = tuple(Leg(l.routeId, l.routeName, l.board.id, l.board.name, l.board.lat, l.board.lng,
                     l.alight.id, l.alight.name, l.alight.lat, l.alight.lng, l.mode, l.line, l.hops) for l in c.legs)
    return Candidate(legs, c.apiMinutes, c.distanceM)


@router.post("/api/frontier")
async def frontier_again(ask: FrontierAsk) -> dict:
    """정류소에서 기다리는 동안 프런티어를 다시 구한다. 지나간 버스는 빠지고, 다음 버스가 맨 앞으로 올라온다."""
    now = time.time()
    start, dest = (ask.lat, ask.lng), (ask.destLat, ask.destLng)
    cands = [_candidate(c) for c in ask.candidates if c.legs[0].board.id == ask.stopId]
    if not cands:
        raise HTTPException(400, "No candidate boards at this stop")
    if cands[0].legs[0].mode == "subway":
        return await _subway_frontier_again(cands, ask, start, dest, now)
    async with httpx.AsyncClient(timeout=ron.TIMEOUT_SEC, follow_redirects=False) as client:
        routes = sorted({leg.route_id for c in cands for leg in c.legs if leg.mode == "bus"})
        got = await asyncio.gather(*(ron.fetch_arrivals(client, r) for r in routes))
        arrivals = dict(zip(routes, got))
        leg = cands[0].legs[0]
        stop = next((s for s in (_first_stop(c.legs[0], arrivals.get(c.legs[0].route_id)) for c in cands) if s), None)
        if stop is None:
            return {"stop": None, "options": []}
        away = manhattan_m(start[0], start[1], stop.lat, stop.lng)
        if away > runornot.MAX_WALK_M:
            return {"stop": None, "options": []}
        walk = None if away <= NEAR_STOP_M else await ron.fetch_walk(client, start, (stop.lat, stop.lng))
        seg_walks = await _walks_for(client, cands, dest, now)   # 기억해 둔 것이 있으면 TMAP을 부르지 않는다
    infos = await asyncio.to_thread(ron.crosswalks_near, stop.stop_id, stop.lat, stop.lng)
    inters, store = ron.signal_intersections(), ron.signal_store()
    first = ron.build_answer(stop, start, arrivals.get(leg.route_id), walk, infos, inters, store, {}, now, ask.exitSec)
    # 초록불을 타는 길 (runornot_api.greener). 이미 "걸으세요"면 찾지 않는다
    green = await ron.green_walk(start, (stop.lat, stop.lng), walk) if first["answer"] != "walk" else None
    if green is not None:
        first = ron.pick_green(first, ron.build_answer(stop, start, arrivals.get(leg.route_id), green, infos, inters,
                                                       store, {}, now, ask.exitSec))
    plain = await ron.plain_walk(start, (stop.lat, stop.lng), walk)   # 우리 도로망 길: 신호 덕을 봤는지 (ron.mark_green)
    if plain is not None:
        first = ron.mark_green(first, ron.build_answer(stop, start, arrivals.get(leg.route_id), plain, infos, inters,
                                                       store, {}, now, ask.exitSec))
    ctx = None
    if any(l.mode == "subway" for c in cands for l in c.legs):   # 버스에서 내려 지하철로 갈아타는 후보
        async with httpx.AsyncClient(timeout=ron.TIMEOUT_SEC, follow_redirects=False) as client:
            ctx = await _subway_ctx(client, cands, now)
    options = frontier(cands, ask.stopId, first, arrivals, dest, now, subway=ctx, walks=seg_walks)
    log.info("frontier answered options=%d walk=%s", len(options), first["walkSource"])
    return usage_log.stamp_front({"stop": {"id": leg.board_id, "name": leg.board_name, "lat": leg.board_lat, "lng": leg.board_lng},
            "mode": "bus", "options": options, "missed": missed_at(cands, ask.stopId, first, arrivals, now)})


async def _subway_frontier_again(cands: list[Candidate], ask, start, dest, now: float) -> dict:
    """첫 구간이 지하철인 프런티어를 다시 구한다 (역으로 가는 동안 30초마다)."""
    leg = cands[0].legs[0]
    if not _subway_ok():
        return {"stop": None, "mode": "subway", "options": []}
    async with httpx.AsyncClient(timeout=ron.TIMEOUT_SEC, follow_redirects=False) as client:
        routes = sorted({l.route_id for c in cands for l in c.legs if l.mode == "bus"})
        got = await asyncio.gather(*(ron.fetch_arrivals(client, r) for r in routes))
        arrivals = dict(zip(routes, got))
        ctx = await _subway_ctx(client, cands, now)
        first = await subway_api.answer_for(client, leg, start, now, ask.exitSec,
                                            ctx.trains.get(sd.normalize(leg.board_name), []) if ctx else [],
                                            inside_sec=ask.insideSec)
        seg_walks = await _walks_for(client, cands, dest, now)
    options, missed = subway_frontier(cands, ask.stopId, first, ctx, arrivals, dest, now, walks=seg_walks)
    log.info("subway frontier answered options=%d", len(options))
    return usage_log.stamp_front({"stop": {"id": leg.board_id, "name": leg.board_name, "lat": leg.board_lat, "lng": leg.board_lng},
            "mode": "subway", "options": options, "missed": missed})


@router.get("/api/ride")
async def ride(routeId: str = Query(pattern=r"^[0-9]{9}$"), vehId: str = Query(pattern=r"^[0-9]{1,12}$"),
               boardSeq: int = Query(ge=1, le=500), alightId: str = Query(pattern=r"^[0-9]{1,12}$")) -> dict:
    """탄 버스가 내릴 정류소까지 지나는 정류소와 정류소마다 닿는 시간."""
    ron._check_route(routeId)
    async with httpx.AsyncClient(timeout=ron.TIMEOUT_SEC, follow_redirects=False) as client:
        items = await ron.fetch_arrivals(client, routeId)
    if items is None:
        raise HTTPException(503, "Arrival data unavailable")
    return ride_stops(items, vehId, boardSeq, alightId, time.time())
