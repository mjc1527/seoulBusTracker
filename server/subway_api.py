"""달릴지 말지 — 지하철. 바깥 API를 부르고 파일을 읽는 쪽. 계산은 subway.py, 자료 읽기는 subway_data.py.

    POST /api/run-or-not-subway
    보내는 것   {"lat", "lng", "exitSec", "line": "7", "board": {"id", "name", "lat", "lng"}, "alight": {...}}
    받는 것     버스의 /api/run-or-not과 같은 모양의 답 (subway.build_answer). 목적지 경로 안내에서
                지하철로 갈아탈 때와, 역으로 가는 동안 다시 물을 때 화면이 부른다.

    GET  /api/trains?line=7
    받는 것     {"trains": [{"trainNo", "lat", "lng", "bearing", "toward", "dest", "status", "express", "last", "ageSec",
                             "line", "station", "ahead", "band"}]}   지도에 놓을 열차들 (응답은 30초 동안 기억한다)
                lat·lng는 응답이 찍힌 뒤 지난 시간만큼 역 사이 시간으로 앞으로 옮긴 "지금" 자리(다음 역에서 멈추지 않고
                종착역 쪽으로 몇 역 더 따라간다), ahead는 [[지금부터 초, 위도, 경도], ...] — 다음에 다시 받을 때까지 화면이
                이 길을 따라 옮긴다, band는 [[지금부터 초, [[위도, 경도], ...]], ...] — 열차가 있을 만한 노선 위 범위(버스의 띠와 같다)

    GET  /api/subway-ride?line=7&trainNo=7352&board=숭실대입구&alight=고속터미널
    받는 것     {"stops": [{"name", "etaSec", "estimated"}], "trainAt": "남성"}   탄 열차가 내릴 역까지 지나는 역과
                역마다 닿기까지 남은 초. 열차 위치(어느 역)로 구하고, 역 사이 시간은 노선 자료(subway_data.segment_sec)

설정 (.env):
    SEOUL_SUBWAY_KEY      서울 열린데이터광장 "실시간 지하철" 인증키 (도착·위치). 없으면 지하철을 계산하지 않는다
    SUBWAY_DATA_DIR       자료 파일이 있는 폴더. 없으면 지하철을 계산하지 않는다. 안에 둘 파일 (README 참고):
                            subway_order.csv            서울교통공사_역간거리 및 소요시간
                            subway_line_info.json       서울시 지하철역 정보(SearchSTNBySubwayLineInfo)의 row
                            railway_order/*.csv         국가철도공단_<노선>_역간거리
                            stations_standard.csv       전국도시철도역사정보표준데이터 (xlsx를 CSV로)
                            subway_stations.csv         T Data 지하철 출입구 정보 (역 좌표 대신책)
                            subway_depth.csv            서울교통공사_역사심도정보
                            subway_transfer.csv         서울교통공사_환승역거리 소요시간 정보
                            subway_exits.csv            역 출구 좌표·번호 (OpenStreetMap, 없어도 된다 — 걷는 길을 역 가운데로)
    RUN_SUBWAY_DAILY_LIMIT  하루에 부르는 횟수의 자체 상한 (기본 900)

지키는 것: runornot_api와 같다. 내 위치는 계산에만 쓰고 남기지 않는다(그래서 POST다).
"""
import asyncio
import logging
import os
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

import httpx
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

import runornot
import runornot_api as ron
import usage_log
import subway
import subway_data as sd
import subway_fake
from runornot import manhattan_m
from walkroute import parse_tmap_route
from walkroute import cut_at_exit, is_detour, side_exit, side_is_better, underground_m, with_underground

log = logging.getLogger("subway")
router = APIRouter()

SUBWAY_URL = "http://swopenapi.seoul.go.kr/api/subway"
# 서울시 지하철 실시간 API는 키 하나에 하루 1,000번이다 (2026-12-03 23:21 ERROR-337로 다 씀: 지하철 경로를 띄워 둔 화면 하나가
# 지도 열차 위치 15초마다 + 30초마다 다시 구할 때 역 도착(이름 후보마다)·위치로 1분에 8~12번을 불렀다).
# 그래서 노선 위치 한 번을 지도·탄 열차·도착 어림이 같이 쓰고, 역 도착은 60초 기억한다. 역 도착은 원래 1분 단위로 오고
# 받은 뒤 지난 초를 빼서 쓰므로(subway.parse_arrivals, 만들어진 지 120초까지) 60초 기억해도 거의 같다.
ARRIVAL_TTL_SEC = 60.0
POSITION_TTL_SEC = 30.0
QUOTA_CODE = "ERROR-337"
QUOTA_NOTE = "오늘 받을 수 있는 실시간 열차 정보를 다 썼어요 (자정에 다시 열려요)"   # "일일 호출건수 최대 1000건을 넘을 수 없습니다"
KST = timezone(timedelta(hours=9))
_good_names: dict[tuple[str, str], str] = {}   # (노선, 역) → API가 답한 역 이름. 이름 후보를 헛부르지 않는다
_quota_until = 0.0                             # 한도가 끝났으면 다음 자정(한국 시각)까지 부르지 않는다
ron.DAILY_LIMITS.setdefault("subway", int(os.getenv("RUN_SUBWAY_DAILY_LIMIT", "900")))


class SubwayData(NamedTuple):
    net: sd.Network
    coords: sd.StationCoords
    depths: list
    transfers: list
    stations: dict          # T Data 역 좌표 (역 ID → 좌표). 표준데이터에 없는 역의 대신책
    exits: list = []        # 역 출구 (subway_data.Exit). subway_exits.csv가 없으면 빈 목록 — 걷는 길을 역 가운데로 받는다


_data: SubwayData | None = None
_data_failed_at: float | None = None


def data() -> SubwayData | None:
    """자료 파일을 한 번 읽어 둔다. 없거나 읽지 못하면 None (60초 뒤에 다시 읽어 본다)."""
    global _data, _data_failed_at
    if _data is not None:
        return _data
    if _data_failed_at is not None and time.monotonic() - _data_failed_at < ron.FILE_RETRY_SEC:
        return None
    folder = os.getenv("SUBWAY_DATA_DIR")
    try:
        if not folder:
            raise FileNotFoundError("SUBWAY_DATA_DIR")
        d = Path(folder)
        net = sd.load_network(d / "subway_order.csv", d / "subway_line_info.json", sorted((d / "railway_order").glob("*")))
        stations = sd.load_stations(d / "subway_stations.csv") if (d / "subway_stations.csv").exists() else {}
        _data = SubwayData(net, sd.load_station_coords(d / "stations_standard.csv"), sd.load_depths(d / "subway_depth.csv"),
                           sd.load_transfers(d / "subway_transfer.csv"), stations,
                           sd.load_exits(d / "subway_exits.csv") if (d / "subway_exits.csv").exists() else [])
        return _data
    except (OSError, ValueError) as e:
        _data_failed_at = time.monotonic()
        log.warning("subway data unavailable error=%s", type(e).__name__)
        return None


def quota_out(now: float | None = None) -> bool:
    """오늘 지하철 실시간 API 한도가 끝났는가 (이 서버가 ERROR-337을 받은 뒤 자정 전)."""
    return (time.time() if now is None else now) < _quota_until


def _next_midnight(now: float) -> float:
    d = datetime.fromtimestamp(now, KST)
    return (d.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp()


async def _call(client: httpx.AsyncClient, path: str):
    """지하철 실시간 API 한 번. 한도가 끝났으면 부르지 않고 None. 한도가 끝났다는 답이 오면 자정까지 멈춘다."""
    global _quota_until
    key = os.getenv("SEOUL_SUBWAY_KEY")
    if not key or quota_out():
        return None
    got = await ron._json(client, "subway", "GET", f"{SUBWAY_URL}/{key}/json/{path}")
    err = (got.get("errorMessage") or got) if isinstance(got, dict) else {}
    if isinstance(err, dict) and err.get("code") == QUOTA_CODE:
        _quota_until = _next_midnight(time.time())
        log.warning("subway daily quota used up; paused until midnight")
        return None
    return got


def _api_names(line: str, name: str) -> list[str]:
    """실시간 API에 넣을 역 이름 후보. API는 "숭실대입구(살피재)"처럼 괄호까지 맞아야 답한다(2026-12-02 확인).
    표준데이터의 역사명을 먼저, 그다음 괄호를 뺀 이름."""
    d = data()
    norm = sd.normalize(name)
    raw = (d.coords.raw or {}).get((line, norm), "") if d else ""
    out = []
    for n in (raw, raw[:-1] if raw.endswith("역") and "(" not in raw else "", norm):
        if n and n not in out:
            out.append(n)
    return out


async def fetch_station_trains(client: httpx.AsyncClient, line: str, name: str, now: float | None = None) -> list:
    """그 역의 실시간 도착 (모든 노선·방향). subway.TrainArrival 목록. 20초 동안 기억한다."""
    key = os.getenv("SEOUL_SUBWAY_KEY")
    if not key:
        return []
    norm = sd.normalize(name)
    fake = subway_fake.scenario()   # 개발용 시나리오 (SUBWAY_FAKE). 켜져 있으면 실제 API를 부르지 않는다
    hit = subway_fake.arrival_response(fake, data().net if data() else None, name) if fake else ron._remembered(
        "subway-arrive", norm)
    if hit is None:
        hit = []
        names = _api_names(line, name)
        good = _good_names.get((line, norm))
        if good in names:   # 지난번에 답한 이름만 부른다
            names = [good]
        failed = False
        for api_name in names:
            got = await _call(client, f"realtimeStationArrival/0/40/{urllib.parse.quote(api_name)}")
            failed = failed or got is None
            if isinstance(got, dict) and got.get("realtimeArrivalList"):
                hit = got
                _good_names[(line, norm)] = api_name
                break
            if quota_out():
                break
        if not quota_out():   # 한도가 끝난 빈 답은 기억하지 않는다 (자정 뒤 바로 다시 받게)
            # 부르다 실패한 빈 답은 짧게만 기억한다. 한 번 끊기면 1분 내내 "열차 없음"이던 것 (2026-12-04 API 점검)
            ron._remember("subway-arrive", norm, hit, ron.FAILED_TTL_SEC if failed and not hit else ARRIVAL_TTL_SEC)
    trains = subway.parse_arrivals(hit, now=now) if hit else []
    sub_id = next((k for k, v in sd.LINE_NAMES.items() if v == line), None)
    if sub_id is not None:   # 그 노선 열차가 하나도 안 와도(시간 없는 안내뿐이어도) 위치로 어림할 수 있다
        # 번호가 위치 응답과 다를 수 있다. 지도가 같은 노선의 위치를 이미 받고 있으므로 (POSITION_TTL_SEC 기억) 호출은 거의 늘지 않는다
        positions = await fetch_positions(client, line)
        trains = subway.match_numbers(trains, positions)
        # 도착 응답은 방향마다 두 대까지라 놓친 뒤 다음 열차를 모를 때가 있다. 노선 위치로 오고 있는 열차를 어림해 더한다
        d = data()
        if d is not None:
            line_trains = [t for t in trains if t.subway_id == sub_id]
            extra = subway.arrivals_from_positions(d.net, line, name, positions, line_trains)
            trains = sorted(trains + extra, key=lambda t: (t.eta_lo, t.eta_hi))
    return trains


async def fetch_positions(client: httpx.AsyncClient, line: str) -> list:
    """노선의 열차 위치 (subway.TrainPosition 목록). POSITION_TTL_SEC(30초) 동안 기억한다."""
    key = os.getenv("SEOUL_SUBWAY_KEY")
    d = data()
    if not key or d is None:
        return []
    word = f"{line}호선" if line.isdigit() else {"공항철도": "공항철도", "수인분당": "수인분당선", "경의중앙": "경의중앙선",
                                               "신분당": "신분당선", "우이신설": "우이신설선", "경춘": "경춘선", "경강": "경강선",
                                               "서해": "서해선", "GTX-A": "GTX-A"}.get(line, line)
    fake = subway_fake.scenario()
    hit = subway_fake.position_response(fake, d.net, line) if fake else ron._remembered("subway-pos", line)
    if hit is None:
        got = await _call(client, f"realtimePosition/0/300/{urllib.parse.quote(word)}")
        hit = got if isinstance(got, dict) else {}
        if not quota_out():   # 실패한 빈 답은 짧게만 기억한다 (위와 같다)
            ron._remember("subway-pos", line, hit, POSITION_TTL_SEC if got is not None else ron.FAILED_TTL_SEC)
    return subway.parse_positions(hit, d.stations, network=d.net, coords=d.coords)


def access_ranges(line: str, name: str) -> dict[str, tuple[float, float]]:
    d = data()
    dep = sd.find_depth(d.depths, line, name) if d else None
    depth, floors = (dep.depth_m, subway.floors_of(dep.floors)) if dep else (17.0, None)
    return {m: subway.station_access(depth, m, line, name, floors) for m in ("walk", "run")}


def far_answer(name: str, station_id: str, away_m: float) -> dict:
    km = away_m / 1000
    distance = f"약 {km:.0f} km" if km >= 10 else f"약 {km:.1f} km"
    return {"mode": "subway", "answer": "far", "headline": subway.headline("far"), "detail": [f"{distance} 떨어져 있어요"],
            "message": f"{subway.headline('far')}. 역이 {distance} 떨어져 있습니다.", "toward": "",
            "busEtaSec": None, "busInLastSection": False, "nextBusSec": None, "busVehId": None, "nextBusVehId": None,
            "mySec": None, "walkM": round(away_m), "walkSource": "straight", "crosswalks": [], "crossings": [], "unknownSignals": None,
            "unknownWaitSec": 0, "stop": {"id": station_id, "seq": None, "name": name}}


async def answer_for(client: httpx.AsyncClient, leg, start: tuple[float, float], now: float, exit_sec: float = 0.0,
                     trains: list | None = None, from_line: str | None = None, from_station: str | None = None,
                     inside_sec: float = 0.0) -> dict:
    """지하철 구간(trip.Leg) 하나에 대한 달릴지 말지 답. 걷는 길(TMAP)을 받고, 재 둔 신호와 횡단보도 자료로 땅 위 시간을,
    역 깊이로 역 안 시간을 구해 그 방향의 열차와 견준다. trains를 주면 도착 정보를 다시 받지 않는다.
    inside_sec: 역에 닿은 뒤 지난 초. 승강장까지 남은 시간에서 뺀다 (땅속이라 위치로는 얼마나 들어갔는지 모른다)."""
    import trip

    if from_line and from_station and sd.normalize(from_station) == sd.normalize(leg.board_name):
        return await transfer_answer(client, leg, now, exit_sec, trains, from_line)
    if from_line and from_station:
        # 다른 역으로 걸어서 갈아탄다: 앞 역의 승강장에서 땅 위로 올라오는 시간을 더한다
        exit_sec += trip_access(from_line, from_station)
    away = manhattan_m(start[0], start[1], leg.board_lat, leg.board_lng)
    if away > runornot.MAX_WALK_M:
        return far_answer(leg.board_name, leg.board_id, away)
    if trains is None:
        trains = await fetch_station_trains(client, leg.line, leg.board_name, now)
    d = data()
    ctx = trip.SubwayCtx(d.net, d.coords, d.depths, d.transfers, {sd.normalize(leg.board_name): trains}) if d else None
    _, _, toward_trains = trip.subway_direction(ctx, leg)
    walk, gate = await station_walk(client, start, (leg.board_lat, leg.board_lng))
    target = (gate.lat, gate.lng) if gate else (leg.board_lat, leg.board_lng)
    infos = await asyncio.to_thread(ron.crosswalks_near, f"subway:{sd.normalize(leg.board_name)}", target[0], target[1])
    ground_sec, g = ron.ground_times(start, target, walk, infos, ron.signal_intersections(),
                                     ron.signal_store(), {}, now, exit_sec,
                                     guess_inside=not (from_line and from_station))   # 내 위치에서 출발할 때만 건물 안을 어림한다
    g.pop("_crosswalks", None)
    # 들어갈 출구 {"ref": "4", "lat", "lng"} (출구 자료가 없으면 None)
    g["exit"] = {"ref": gate.ref, "lat": gate.lat, "lng": gate.lng} if gate else None
    access = access_ranges(leg.line, leg.board_name)
    my = subway.platform_times(ground_sec, access)
    if inside_sec > 0:
        my = {m: max(0.0, s - inside_sec) for m, s in my.items()}
    answer = subway.build_answer(my, toward_trains, g, {"id": leg.board_id, "name": leg.board_name}, access)
    if answer.get("answer") == "unknown" and quota_out():
        answer["detail"] = [QUOTA_NOTE]   # "잠시 뒤에 다시 눌러 주세요"는 틀린 말이다. 자정까지 못 받는다
    return answer


EXITS_TRIED = 6   # 우리 도로망으로 길을 견줘 볼 출구 수 (place에 가까운 것부터)


async def best_exit_walk(place: tuple[float, float], station: tuple[float, float], exits: list, at_end: bool = True):
    """출구마다 우리 도로망(osmwalk, TMAP 아님)으로 걷는 길을 구해, 땅 위 거리 + 역 안(출구 ↔ 역 가운데 직선)이 가장 짧은
    출구와 그 길. 하나도 못 구하면 None (그때는 예전처럼 역 가운데로 받은 길을 출구에서 끊는다).
    2026-12-05 숭실대입구: 역 가운데가 상도로 건너편이라, 가운데로 받은 길이 학교를 두고 사당로로 내려가 1·2번 출구로 갔다
    (637 m, 건넘 셋). 학교를 가로질러 3번 출구로 가면 515 m에 건넘이 없다."""
    from geometry import distance_m
    near = sorted(exits, key=lambda e: distance_m(place[0], place[1], e.lat, e.lng))[:EXITS_TRIED]
    walks = []   # 차례로 (도로망을 처음 읽을 때 여러 스레드가 한꺼번에 읽지 않게)
    for e in near:
        walks.append(await (ron.osm_walk(place, (e.lat, e.lng)) if at_end else ron.osm_walk((e.lat, e.lng), place)))
    best = None
    for e, w in zip(near, walks):
        r = parse_tmap_route(w) if w else None
        if r is None:
            continue
        score = r.flat_m + underground_m(station, e)
        if best is None or score < best[0]:
            best = (score, w, e)
    return (best[1], best[2]) if best else None


async def station_walk(client: httpx.AsyncClient, place: tuple[float, float], station: tuple[float, float],
                       at_end: bool = True):
    """place에서 역으로(at_end) 또는 역에서 place로 걷는 길(TMAP 응답 또는 None)과 들어가는(나오는) 출구(Exit 또는 None).

    1. 역 가운데까지 길을 받고, 그 길이 처음(나올 때는 마지막으로) 닿는 출구에서 끊는다. TMAP 한 번.
    2. 그래도 역 앞에서 길을 건너고 건너기 전 쪽에 출구가 있으면, 그 출구로 길을 한 번 더 받아 덜 건너면 그것을 쓴다.
    출구 자료가 없으면 역 가운데까지 받은 길 그대로다.
    """
    d = data()
    exits = sd.exits_near(d.exits if d else None, station)
    if exits and ron.WALK_FIRST == "osm":
        best = await best_exit_walk(place, station, exits, at_end)
        if best is not None:
            return best
    walk = await (ron.fetch_walk(client, place, station) if at_end else ron.fetch_walk(client, station, place))
    if walk is None or not exits:
        return walk, None
    whole = walk
    walk, gate = cut_at_exit(walk, exits, at_end)
    if is_detour(whole, station, place):
        # 3. 역 가운데 기준 길이 크게 돌아가면, 가려는 곳에 가장 가까운 출구로 한 번 더 받는다(TMAP 한 번).
        #    그 출구까지 역 안에서 걷는 거리(직선)를 더해 견주고, 짧으면 그것을 쓴다 (역 안 길을 붙여서 돌려준다)
        near = sd.nearest_exit(exits, station, place)
        if near is not None and near != gate:
            spot = (near.lat, near.lng)
            other = await (ron.fetch_walk(client, place, spot) if at_end else ron.fetch_walk(client, spot, place))
            a, b = parse_tmap_route(other) if other else None, parse_tmap_route(walk)
            if a is not None and b is not None and (
                    a.flat_m + underground_m(station, near) < b.flat_m + underground_m(station, gate)):
                return with_underground(other, station, near, at_end), near
    side = side_exit(walk, exits, station, at_end)
    if side is not None and side != gate:
        spot = (side.lat, side.lng)
        other = await (ron.fetch_walk(client, place, spot) if at_end else ron.fetch_walk(client, spot, place))
        if other is not None and side_is_better(other, walk, station):
            return other, side
    return walk, gate


def trip_access(line: str, name: str) -> float:
    """역 승강장 ↔ 땅 위, 걸을 때 초 (trip.access_sec과 같다: 범위에서 subway.ACCESS_POLICY로 고른 값)."""
    return runornot.pick_time(access_ranges(line, name)["walk"], subway.ACCESS_POLICY)


async def transfer_answer(client: httpx.AsyncClient, leg, now: float, exit_sec: float, trains: list | None,
                          from_line: str) -> dict:
    """같은 역 안에서 다른 노선으로 갈아탈 때의 답. 땅 위로 나가지 않으므로 걷는 길·역 출입구 시간 대신
    서울교통공사 환승 거리로 센다(경로 계산의 trip.subway_transfer_sec과 같은 값). exit_sec은 내릴 때까지 남은 시간.
    2026-12-02 화면 점검: 고속터미널 7호선 → 3호선에서 역을 나갔다 들어오는 시간으로 세어 탈 수 있는 열차를 놓친다고 했다."""
    import trip

    if trains is None:
        trains = await fetch_station_trains(client, leg.line, leg.board_name, now)
    d = data()
    ctx = trip.SubwayCtx(d.net, d.coords, d.depths, d.transfers, {sd.normalize(leg.board_name): trains}) if d else None
    _, _, toward_trains = trip.subway_direction(ctx, leg)
    t = sd.find_transfer(d.transfers, from_line, leg.board_name, leg.line) if d else None
    walk = subway.transfer_sec(t.distance_m, "walk") if t else trip.SUBWAY_TRANSFER_SEC
    run = subway.transfer_sec(t.distance_m, "run") if t else trip.SUBWAY_TRANSFER_SEC * 0.6
    my = {"walk": exit_sec + walk, "run": exit_sec + run, "sprint": exit_sec + run}   # 역 안이라 전속력은 달림으로
    ground = {"walkM": round(t.distance_m) if t else None, "walkSource": "transfer", "crosswalks": [], "crossings": [],
              "unknownSignals": 0, "unknownWaitSec": 0}
    return subway.build_answer(my, toward_trains, ground, {"id": leg.board_id, "name": leg.board_name},
                               {"walk": (walk, walk), "run": (run, run)})


# ---------------------------------------------------------------- 주소
class StationIn(BaseModel):
    id: str = Field(pattern=r"^[0-9A-Za-z]{1,12}$")
    name: str = Field(min_length=1, max_length=40)
    lat: float = Field(ge=33.0, le=39.0)
    lng: float = Field(ge=124.0, le=132.0)


class SubwayAsk(BaseModel):
    lat: float = Field(ge=33.0, le=39.0)
    lng: float = Field(ge=124.0, le=132.0)
    exitSec: float = Field(default=0.0, ge=0.0, le=900.0)
    line: str = Field(min_length=1, max_length=10)
    board: StationIn
    alight: StationIn
    # 지하철에서 내려 갈아탈 때: 앞 구간의 노선과 내린 역. 없으면 땅 위에서 역으로 걸어온다고 본다
    fromLine: str | None = Field(default=None, min_length=1, max_length=10)
    fromStation: str | None = Field(default=None, min_length=1, max_length=40)


def _check_line(line: str) -> None:
    if line not in sd.LINE_NAMES.values():
        raise HTTPException(400, "Unknown line")


@router.post("/api/run-or-not-subway")
async def run_or_not_subway(ask: SubwayAsk) -> dict:
    import trip

    _check_line(ask.line)
    if data() is None or not os.getenv("SEOUL_SUBWAY_KEY"):
        raise HTTPException(503, "Subway data unavailable")
    leg = trip.Leg(f"subway:{ask.line}", "", ask.board.id, ask.board.name, ask.board.lat, ask.board.lng,
                   ask.alight.id, ask.alight.name, ask.alight.lat, ask.alight.lng, "subway", ask.line, 0)
    async with httpx.AsyncClient(timeout=ron.TIMEOUT_SEC, follow_redirects=False) as client:
        if ask.fromLine:
            _check_line(ask.fromLine)
        got = await answer_for(client, leg, (ask.lat, ask.lng), time.time(), ask.exitSec,
                               from_line=ask.fromLine, from_station=ask.fromStation)
    log.info("run-or-not-subway answered answer=%s walk=%s", got["answer"], got.get("walkSource"))   # 위치는 남기지 않는다
    return usage_log.stamp(got)   # 익명 기록용 표 (usage_log.py)


def line_segments(net, coords, line: str) -> list[list[list[float]]]:
    """노선 전체를 지도에 그릴 선: 이웃한 두 역마다 [[위도, 경도], [위도, 경도]] 한 토막.
    갈래길(1호선·5호선)과 2호선 고리도 이웃 역끼리 이으므로 그대로 그려진다. 좌표를 모르는 역은 건너뛴다.
    열차를 누르면 그 노선을 점선으로 보여 준다 (버스를 누를 때와 같다, 2026-12-03)."""
    graph = (net.adjacent.get(line) if net else None) or {}
    out, seen = [], set()
    for a in sorted(graph):
        for b in sorted(graph[a]):
            key = (a, b) if a < b else (b, a)
            if key in seen:
                continue
            seen.add(key)
            pa, pb = (coords.find(line, a), coords.find(line, b)) if coords else (None, None)
            if pa and pb:
                out.append([[round(pa[0], 6), round(pa[1], 6)], [round(pb[0], 6), round(pb[1], 6)]])
    return out


def approach_points(net, coords, line: str, at: str, to: str) -> list[list[float]]:
    """열차가 지금 있는 역(at)에서 탈 역(to)까지 지나는 역들의 좌표, 순서대로. 지도에 "열차가 역까지 오는 길"을
    그린다 (버스의 오는 길과 같다, 2026-12-03). 길을 모르면 빈 목록."""
    path = subway.line_path(net, line, at, to)
    pts = [coords.find(line, n) for n in path or []] if coords else []
    return [[round(p[0], 6), round(p[1], 6)] for p in pts if p]


@router.get("/api/subway-line")
async def subway_line(line: str = Query(min_length=1, max_length=10),
                      at: str | None = Query(default=None, min_length=1, max_length=40),
                      to: str | None = Query(default=None, min_length=1, max_length=40)) -> dict:
    """at·to가 없으면 노선 전체(역 사이 토막들), 있으면 at역 → to역의 길(점들)."""
    _check_line(line)
    d = data()
    if d is None:
        raise HTTPException(503, "Subway data unavailable")
    if at and to:
        return {"path": approach_points(d.net, d.coords, line, at, to)}
    return {"path": line_segments(d.net, d.coords, line)}


@router.get("/api/trains")
async def trains(line: str = Query(min_length=1, max_length=10)) -> dict:
    _check_line(line)
    async with httpx.AsyncClient(timeout=ron.TIMEOUT_SEC, follow_redirects=False) as client:
        got = await fetch_positions(client, line)
    return {"trains": [{"trainNo": p.train_no, "lat": round(p.lat, 6), "lng": round(p.lng, 6),
                        "bearing": None if p.bearing is None else round(p.bearing), "toward": p.toward, "dest": p.dest,
                        "status": p.status, "express": p.express, "last": p.is_last, "ageSec": round(p.age_sec),
                        "line": line, "station": p.station_name,
                        "ahead": [[s, round(a, 6), round(b, 6)] for s, a, b in p.ahead],
                        "band": [[s, [[round(a, 6), round(b, 6)] for a, b in pts]] for s, pts in p.band]} for p in got]}


def ride_progress(net, line: str, path: list[str] | None, train_at: str | None, status: str | None,
                  since_board: float | None = None) -> list[dict]:
    """탄 열차가 내릴 역까지: 역마다 닿기까지 남은 초. 열차가 지금 있는 역부터 역 사이 시간을 더해 간다.
    열차 위치를 모르면 시간 없이 역 이름만."""
    if not path:
        return []
    at = sd.normalize(train_at or "")
    if at not in path:
        if since_board is None:
            return [{"name": n, "etaSec": None, "estimated": True} for n in path[1:]]
        # 탄 열차를 위치 응답에서 못 찾았다 (번호가 다르거나 응답에 없다). 탄 역을 떠난 때부터 역 사이 시간을 더해 어림한다.
        # 땅속에서는 휴대폰 위치가 거의 안 바뀌어 이 시간이 안내의 기준이 된다 (2026-12-02 화면 점검)
        t, out = -since_board, []
        for x, y in zip(path, path[1:]):
            t += sd.segment_sec(net, line, x, y)
            out.append({"name": y, "etaSec": round(max(0.0, t)), "estimated": True})
        return out
    i = path.index(at)
    t = 0.0 if status in ("1", "2") else sd.segment_sec(net, line, path[i - 1], at) / 2 if i > 0 else 0.0
    out = []
    for x, y in zip(path[i:], path[i + 1:]):
        t += sd.segment_sec(net, line, x, y)
        out.append({"name": y, "etaSec": round(t), "estimated": True})
    return out


@router.get("/api/subway-ride")
async def subway_ride(line: str = Query(min_length=1, max_length=10), trainNo: str = Query(pattern=r"^[0-9A-Za-z]{1,8}$"),
                      board: str = Query(min_length=1, max_length=40), alight: str = Query(min_length=1, max_length=40),
                      sinceBoard: float | None = Query(default=None, ge=0, le=7200)) -> dict:
    _check_line(line)
    d = data()
    if d is None:
        raise HTTPException(503, "Subway data unavailable")
    path = subway.line_path(d.net, line, board, alight)
    async with httpx.AsyncClient(timeout=ron.TIMEOUT_SEC, follow_redirects=False) as client:
        positions = await fetch_positions(client, line)
    me = next((p for p in positions if p.train_no == trainNo), None)
    # 열차가 아직 탄 역에 오지 않았으면(경로 밖) 그 자리는 알리지 않는다. 화면이 띠의 앞 역으로 그려
    # 숭실대입구에서 탔는데 "신대방삼거리"가 나왔다 (2026-12-05 실제 서비스 시험: 탈 열차가 다음 열차로 밀린 뒤 탄 것으로 봄)
    at = me.station_name if me and path and sd.normalize(me.station_name) in path else None
    return {"stops": ride_progress(d.net, line, path, at, me.status if at else None, sinceBoard),
            "trainAt": at}
