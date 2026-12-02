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

import httpx
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

import runornot
import runornot_api as ron
from runornot import Stop, manhattan_m
import subway_api
import subway_data as sd
from trip import (MAX_CANDIDATES, Candidate, Leg, SubwayCtx, frontier, missed_at, parse_candidates, parse_places,
                  parse_pois, plan, rank, ride_stops, stop_order, subway_frontier, walk_sec)
from geometry import distance_m

# 경로 조회 세 가지: 버스만 / 지하철만 / 버스+지하철. 섞은 조회에는 "지하철만" 경로가 빠져 있고(2026-12-02 숭실대입구 → 청담),
# 버스만 조회에는 지하철이 없다. 셋을 모두 받아 합친다.
PATH_OPS = ("getPathInfoByBus", "getPathInfoBySubway", "getPathInfoByBusNSub")
MAX_SUBWAY_STATIONS = 8   # 한 번 물을 때 지하철 도착 정보를 받을 역의 수 상한

log = logging.getLogger("trip")
router = APIRouter()

PATHINFO_BASE = os.getenv("BUS_PATHINFO_API_BASE", "http://ws.bus.go.kr/api/rest/pathinfo")
PLACE_TTL_SEC = 6 * 3600.0   # 찾은 장소를 기억하는 시간. TMAP 자료는 약관상 24시간 넘게 둘 수 없어 그보다 짧게 둔다
POI_URL = "https://apis.openapi.sk.com/tmap/pois"
MAX_PLACES = 10
NO_RESULT_CODE = "4"   # 서울시 응답의 headerCd. "결과가 없습니다"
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


async def _seoul(client: httpx.AsyncClient, kind: str, op: str, params: dict) -> list[dict] | None:
    key = os.getenv("SEOUL_BUS_KEY")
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
        ron._remember("place", word, hit, PLACE_TTL_SEC)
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
    return SubwayCtx(d.net, d.coords, d.depths, d.transfers, dict(zip(names, got)))


@router.post("/api/trip")
async def trip(ask: TripAsk) -> dict:
    now = time.time()
    start, dest = (ask.lat, ask.lng), (ask.destLat, ask.destLng)
    if distance_m(ask.lat, ask.lng, ask.destLat, ask.destLng) < NEAR_M:
        return {"candidates": [], "walkSec": round(walk_sec(ask.lat, ask.lng, ask.destLat, ask.destLng))}
    async with httpx.AsyncClient(timeout=ron.TIMEOUT_SEC, follow_redirects=False) as client:
        where = {"startX": ask.lng, "startY": ask.lat, "endX": ask.destLng, "endY": ask.destLat}
        ops = PATH_OPS if _subway_ok() else PATH_OPS[:1]   # 지하철을 계산할 수 없으면 버스만 조회한다
        found = await asyncio.gather(*(_seoul(client, "path", op, where) for op in ops))
        if all(f is None for f in found):
            raise HTTPException(503, "Route search unavailable")
        # 서울시의 소요 시간 순서로 섞어 놓은 뒤 앞에서부터 MAX_CANDIDATES개 (세 조회가 한쪽으로 치우치지 않게)
        items = sorted((it for f in found if f for it in f), key=lambda it: float(it.get("time") or 9999)
                       if isinstance(it, dict) and str(it.get("time") or "").replace(".", "", 1).isdigit() else 9999)
        cands = parse_candidates(items)[:MAX_CANDIDATES]
        if not cands:
            return {"candidates": []}

        routes = sorted({leg.route_id for c in cands for leg in c.legs if leg.mode == "bus"})
        got = await asyncio.gather(*(ron.fetch_arrivals(client, r) for r in routes))
        arrivals = dict(zip(routes, got))
        ctx = await _subway_ctx(client, cands, now)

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
    plans = []
    for c in cands:
        leg = c.legs[0]
        if leg.mode == "subway":
            first = subway_firsts.get(sd.normalize(leg.board_name) + ":" + leg.line)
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
        plans.append(plan(c, first, arrivals, dest, now, subway=ctx))

    ranked = rank(plans)
    # 1등 경로의 정류소(역)에서 탈 수 있는 버스(열차)들. 1등이 없으면(모두 계산하지 못했다) 프런티어도 없다.
    best = next((p for p in ranked if p["totalSec"] is not None), None)
    front = None
    if best is not None:
        stop_id = best["legs"][0]["board"]["id"]
        if best["legs"][0]["mode"] == "subway":
            options, missed = subway_frontier(cands, stop_id, best["first"], ctx, arrivals, dest, now)
            front = {"stop": best["legs"][0]["board"], "mode": "subway", "options": options, "missed": missed}
        else:
            front = {"stop": best["legs"][0]["board"], "mode": "bus",
                     "options": frontier(cands, stop_id, best["first"], arrivals, dest, now, subway=ctx),
                     "missed": missed_at(cands, stop_id, best["first"], arrivals, now)}
    log.info("trip answered candidates=%d ranked=%d routes=%d frontier=%s", len(cands),
             sum(p["totalSec"] is not None for p in ranked), len(routes),
             None if front is None else len(front["options"]))   # 위치·목적지는 남기지 않는다
    return {"candidates": ranked, "frontier": front}


# 정류소에서 이만큼 가까우면 걷는 길(TMAP)을 받지 않고 남북 + 동서 거리로 계산한다.
# 30초마다 다시 묻는데, 정류소 곁에서는 길이 거의 바뀌지 않으므로 TMAP 한도를 아낀다.
NEAR_STOP_M = 150.0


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
    infos = await asyncio.to_thread(ron.crosswalks_near, stop.stop_id, stop.lat, stop.lng)
    first = ron.build_answer(stop, start, arrivals.get(leg.route_id), walk, infos, ron.signal_intersections(),
                             ron.signal_store(), {}, now, ask.exitSec)
    ctx = None
    if any(l.mode == "subway" for c in cands for l in c.legs):   # 버스에서 내려 지하철로 갈아타는 후보
        async with httpx.AsyncClient(timeout=ron.TIMEOUT_SEC, follow_redirects=False) as client:
            ctx = await _subway_ctx(client, cands, now)
    options = frontier(cands, ask.stopId, first, arrivals, dest, now, subway=ctx)
    log.info("frontier answered options=%d walk=%s", len(options), first["walkSource"])
    return {"stop": {"id": leg.board_id, "name": leg.board_name, "lat": leg.board_lat, "lng": leg.board_lng},
            "mode": "bus", "options": options, "missed": missed_at(cands, ask.stopId, first, arrivals, now)}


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
                                            ctx.trains.get(sd.normalize(leg.board_name), []) if ctx else [])
    options, missed = subway_frontier(cands, ask.stopId, first, ctx, arrivals, dest, now)
    log.info("subway frontier answered options=%d", len(options))
    return {"stop": {"id": leg.board_id, "name": leg.board_name, "lat": leg.board_lat, "lng": leg.board_lng},
            "mode": "subway", "options": options, "missed": missed}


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
