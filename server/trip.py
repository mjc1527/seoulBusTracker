"""목적지 경로 — 경로 후보를 "지금 출발하면 언제 도착하나"로 다시 줄 세운다. (계산만)

서울시 대중교통환승경로 조회(getPathInfoByBus)는 버스로 가는 경로 후보를 준다. 후보마다 소요 시간(분)이 있지만,
그 시간은 "버스가 바로 온다"고 보고 낸 값이다. 지금 정류소에 걸어가서 실제로 탈 수 있는 버스, 환승 정류소에서
기다리는 시간은 들어 있지 않다. 이 파일은 그것을 넣어 후보마다 도착 시각을 다시 구한다.

    첫 버스     내 위치 → 탈 정류소까지 걸리는 시간(달릴지 말지 계산)과 그 정류소의 실시간 도착으로,
                지금 가면 탈 수 있는 버스를 고른다 (이번 버스 또는 다음 버스)
    타고 가기   그 버스가 내릴 정류소에 닿는 시각. 도착 예측에 그 버스가 나와 있으면 그 값을,
                없으면 그 노선의 "정류소 하나를 지나는 데 걸리는 시간"으로 늘려 잡는다
    환승        내린 정류소 → 다음에 탈 정류소를 걸어서, 그 정류소의 실시간 도착 가운데 탈 수 있는 첫 버스
    마지막      내린 정류소 → 목적지를 걸어서

시간은 모두 "지금부터 몇 초 뒤"다. 이 파일은 바깥 API를 부르지 않는다. (부르는 것은 trip_api.py)

응답의 모양 (2026-12-02에 실제 응답으로 확인):
    getPathInfoByBus의 itemList  후보마다 {"time": "37"(분), "distance": "8096"(m), "pathList": [구간...]}
    구간                          {"routeId", "routeNm", "fid", "fname", "fx", "fy", "tid", "tname", "tx", "ty", "railLinkList"}
                                  fid/tid는 탈/내릴 정류소 ID(도착 예측의 stId와 같다), fx·fy는 경도·위도
    getLocationInfo의 itemList   {"poiId", "poiNm", "gpsX"(경도), "gpsY"(위도), ...}
"""
import math
from statistics import median
from typing import NamedTuple

import runornot
from arrivals import Arrival, coming_buses, parse_arrivals
from geometry import distance_m

# ---------------------------------------------------------------- 설정값 (모두 시연해 보고 고친다)
WALK_DETOUR = 1.3             # 곧은 거리 → 걷는 거리. 길이 꺾이고 돌아가는 만큼 (LLM이 정한 임시 값)
DEFAULT_SEC_PER_STOP = 90.0   # 정류소 하나를 지나는 데 걸리는 시간을 도착 예측으로 구하지 못했을 때 쓰는 값(초)
DEFAULT_HEADWAY_SEC = 600.0   # 배차 간격을 모를 때 쓰는 값(초). 도착 예측에는 두 대까지만 나온다
MAX_CANDIDATES = 6            # 다시 줄 세우는 후보의 수 상한. 후보마다 서울시 API를 부르므로 한도를 아낀다
MAX_FRONTIER = 8              # 프런티어에 남기는 버스 수 상한
CATCHES = ("walk", "run", "sprint", "tight")  # 이 답이면 이번 버스를 탄다고 본다 (tight는 빠듯하지만 "타라"는 답이다)


class Place(NamedTuple):
    name: str
    lat: float
    lng: float
    addr: str = ""   # 주소 ("서울 동작구 상도동"). 같은 이름이 여럿일 때 고르는 데 쓴다
    kind: str = ""   # 장소의 종류 (place_kind). 화면이 종류별 아이콘을 붙인다. 모르면 ""


# 장소의 종류. TMAP 업종 이름(upperBizName > middleBizName > lowerBizName > detailBizName)에
# 이 낱말이 들어 있으면 그 종류로 본다. 위에서부터 먼저 맞는 것을 쓴다 (카페를 음식점보다 먼저 본다).
# 2026-12-02 실제 응답에서 본 이름: "교통편의 > 교통시설 > 지하철역 > 1호선", "교통편의 > 자동차시설 > 주차장 > 공영주차장",
# "공공편의 > 교육기관 > 대학교 > 대학교", "생활편의 > 음식점 > 한식 > 갈비/고깃집"
PLACE_KINDS = (
    ("subway", ("지하철역", "전철역")),
    ("train", ("기차역",)),
    ("bus", ("버스", "정류장", "터미널")),
    ("airport", ("공항",)),
    ("parking", ("주차장",)),
    ("school", ("교육기관", "학교", "학원")),
    ("hospital", ("의료", "병원", "의원", "약국", "보건")),
    ("cafe", ("카페", "커피", "제과", "베이커리")),
    ("food", ("음식점", "주점", "패스트푸드")),
    ("shop", ("쇼핑", "마트", "백화점", "편의점", "시장", "상점")),
    ("public", ("관공서", "공공기관", "행정", "경찰", "우체국", "주민센터")),
    ("home", ("아파트", "주거", "주택", "오피스텔")),
    ("park", ("공원", "관광", "명소", "문화")),
    ("hotel", ("숙박", "호텔", "모텔")),
)


def place_kind(*biz_names) -> str:
    """TMAP 업종 이름들로 장소의 종류를 정한다. 업종이 없으면 "", 있는데 맞는 종류가 없으면 "other"."""
    text = " ".join(str(b or "") for b in biz_names)
    if not text.strip():
        return ""
    for kind, words in PLACE_KINDS:
        if any(w in text for w in words):
            return kind
    return "other"


class Leg(NamedTuple):
    """버스 한 번 타는 구간."""
    route_id: str
    route_name: str
    board_id: str
    board_name: str
    board_lat: float
    board_lng: float
    alight_id: str
    alight_name: str
    alight_lat: float
    alight_lng: float


class Candidate(NamedTuple):
    legs: tuple[Leg, ...]
    api_min: float      # 서울시가 준 소요 시간(분)
    distance_m: float   # 서울시가 준 거리(m)


def _num(value) -> float | None:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


# ---------------------------------------------------------------- 응답 읽기
def parse_places(items: list[dict]) -> list[Place]:
    """장소 검색(getLocationInfo)의 항목들. 좌표가 없거나 이상한 줄은 뺀다."""
    places = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        lat, lng, name = _num(it.get("gpsY")), _num(it.get("gpsX")), str(it.get("poiNm") or "").strip()
        if name and lat is not None and lng is not None and 33 <= lat <= 39 and 124 <= lng <= 132:
            places.append(Place(name, lat, lng))
    return places


def parse_pois(data) -> list[Place]:
    """TMAP 장소 검색(/tmap/pois)의 응답. 2026-12-02에 실제 응답으로 확인한 모양:
        {"searchPoiInfo": {"pois": {"poi": [{"name", "frontLat", "frontLon", "noorLat", "noorLon",
                                              "upperAddrName", "middleAddrName", "lowerAddrName", ...}]}}}
    좌표는 frontLat·frontLon(들어가는 곳, 길에서 닿는 자리)을 쓰고, 없으면 noorLat·noorLon(건물의 가운데)을 쓴다.
    """
    try:
        pois = data["searchPoiInfo"]["pois"]["poi"]
    except (KeyError, TypeError):
        return []
    pois = [pois] if isinstance(pois, dict) else pois if isinstance(pois, list) else []
    out = []
    for p in pois:
        if not isinstance(p, dict):
            continue
        name = str(p.get("name") or "").strip()
        lat = _num(p.get("frontLat")) or _num(p.get("noorLat"))
        lng = _num(p.get("frontLon")) or _num(p.get("noorLon"))
        addr = " ".join(str(p.get(k) or "").strip() for k in ("upperAddrName", "middleAddrName", "lowerAddrName")).strip()
        kind = place_kind(*(p.get(k) for k in ("upperBizName", "middleBizName", "lowerBizName", "detailBizName")))
        if name and lat is not None and lng is not None and 33 <= lat <= 39 and 124 <= lng <= 132:
            out.append(Place(name, lat, lng, addr, kind))
    return out


def _leg(p: dict) -> Leg | None:
    if not isinstance(p, dict) or p.get("railLinkList") or not p.get("routeId"):
        return None   # 지하철 구간이다. 이 서비스는 버스만 다룬다
    nums = [_num(p.get(k)) for k in ("fy", "fx", "ty", "tx")]
    if any(n is None for n in nums) or not p.get("fid") or not p.get("tid"):
        return None
    return Leg(str(p["routeId"]), str(p.get("routeNm") or p["routeId"]), str(p["fid"]), str(p.get("fname") or ""),
               nums[0], nums[1], str(p["tid"]), str(p.get("tname") or ""), nums[2], nums[3])


def parse_candidates(items: list[dict]) -> list[Candidate]:
    """경로 조회의 후보들. 버스만으로 된 후보만 남기고, 같은 노선·같은 정류소로 된 후보는 하나만 둔다."""
    seen, out = set(), []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        raw = it.get("pathList")
        raw = [raw] if isinstance(raw, dict) else raw if isinstance(raw, list) else []
        legs = [_leg(p) for p in raw]
        if not legs or any(leg is None for leg in legs):
            continue
        key = tuple((leg.route_id, leg.board_id, leg.alight_id) for leg in legs)
        if key in seen:
            continue
        seen.add(key)
        out.append(Candidate(tuple(legs), _num(it.get("time")) or 0.0, _num(it.get("distance")) or 0.0))
    return out


# ---------------------------------------------------------------- 도착 예측에서 읽기
def stop_order(items: list[dict], stop_id: str, after: int | None = None) -> int | None:
    """노선 안에서 정류소의 순번(staOrd). after를 주면 그보다 뒤에서 처음 나오는 것. 없으면 None.

    노선이 같은 정류소를 두 번 지나기도 한다(회차하는 노선). 내릴 정류소는 탈 정류소보다 뒤여야 한다.
    """
    best = None
    for it in items or []:
        if not isinstance(it, dict) or str(it.get("stId")) != str(stop_id):
            continue
        seq = _num(it.get("staOrd"))
        if seq is None or (after is not None and seq <= after):
            continue
        if best is None or seq < best:
            best = int(seq)
    return best


def vehicle_etas(items: list[dict], now: float) -> dict[str, list[tuple[int, float]]]:
    """차량마다 [(정류소 순번, 그 정류소에 닿기까지 남은 초), ...]를 순번 순서로."""
    out: dict[str, list[tuple[int, float]]] = {}
    for it in items or []:
        seq = _num(it.get("staOrd")) if isinstance(it, dict) else None
        if seq is None:
            continue
        for a in parse_arrivals(it, now):
            out.setdefault(a.veh_id, []).append((int(seq), a.eta_sec))
    for pts in out.values():
        pts.sort()
    return out


def sec_per_stop(etas: dict[str, list[tuple[int, float]]]) -> float:
    """이 노선에서 지금 정류소 하나를 지나는 데 걸리는 시간(초). 같은 버스가 여러 정류소의 예측에 나오면 그 차이로 구한다."""
    rates = []
    for pts in etas.values():
        for (s1, e1), (s2, e2) in zip(pts, pts[1:]):
            if s2 > s1 and e2 > e1:
                rates.append((e2 - e1) / (s2 - s1))
    return median(rates) if rates else DEFAULT_SEC_PER_STOP


def reach_sec(etas: dict, veh_id: str | None, seq: int, known_seq: int, known_sec: float, rate: float) -> tuple[float, bool]:
    """버스가 seq번 정류소에 닿기까지 남은 초와, 늘려 잡은 값인지.

    도착 예측에 그 버스가 seq번 정류소로 나와 있으면 그 값이다. 없으면 그 버스가 나온 가장 뒤 정류소(seq보다 앞)에서,
    없으면 탈 정류소(known_seq, known_sec)에서 정류소 수 × rate로 늘려 잡는다.
    """
    base_seq, base_sec = known_seq, known_sec
    for s, e in etas.get(veh_id, []) if veh_id else []:
        if s == seq:
            return e, False
        if base_seq < s < seq:
            base_seq, base_sec = s, e
    return base_sec + max(0, seq - base_seq) * rate, True


def catch_after(arrivals: list[Arrival], ready_sec: float) -> tuple[float, str | None, bool]:
    """ready_sec 뒤에 정류소에 서 있을 때 탈 수 있는 첫 버스: (오기까지 남은 초, 차량 ID, 늘려 잡은 값인지).

    버스가 예측보다 일찍 올 수 있으므로 runornot.MARGIN_SEC만큼 먼저 가 있어야 탄다고 본다.
    도착 예측에는 두 대까지만 나온다. 둘 다 놓치면 배차 간격으로 다음 버스를 늘려 잡는다.
    """
    need = ready_sec + runornot.MARGIN_SEC
    for a in arrivals:
        if a.eta_sec >= need:
            return a.eta_sec, a.veh_id, False
    if not arrivals:
        return need + DEFAULT_HEADWAY_SEC / 2, None, True   # 아무것도 모른다. 배차 간격의 절반을 기다린다고 본다
    headway = arrivals[1].eta_sec - arrivals[0].eta_sec if len(arrivals) > 1 else DEFAULT_HEADWAY_SEC
    headway = headway if headway > 60 else DEFAULT_HEADWAY_SEC
    t = arrivals[-1].eta_sec
    while t < need:
        t += headway
    return t, None, True


def walk_sec(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """걸어서 걸리는 시간(초). 곧은 거리 × WALK_DETOUR를 걷기 속도로 나눈다."""
    return distance_m(lat1, lng1, lat2, lng2) * WALK_DETOUR / runornot.SPEEDS_MPS["walk"]


# ---------------------------------------------------------------- 후보 하나의 도착 시각
def plan(cand: Candidate, first: dict | None, arrivals_by_route: dict[str, list[dict] | None],
         dest: tuple[float, float], now: float, first_bus: Arrival | None = None) -> dict:
    """후보 하나를 "지금 출발하면"으로 계산한다.

    first는 첫 구간의 탈 정류소에 대한 달릴지 말지 답(runornot_api.build_answer의 결과)이다.
    답에 따라 이번 버스(걸으세요·뛰세요·전속력·빠듯)나 다음 버스(놓침·어려움)를 탄다고 본다.
    first_bus를 주면 답과 상관없이 첫 구간은 그 버스를 탄다고 본다 (frontier가 버스마다 계산할 때).
    계산할 수 없으면(도착 예측이 없다) totalSec이 None이다.
    """
    legs_out, estimated = [], False
    t = None            # 지금 계산 중인 시각(지금부터 몇 초 뒤). 버스에서 내린 시각이다
    for i, leg in enumerate(cand.legs):
        items = arrivals_by_route.get(leg.route_id) or []
        board_seq = stop_order(items, leg.board_id)
        alight_seq = stop_order(items, leg.alight_id, after=board_seq) if board_seq is not None else None
        out = {"routeId": leg.route_id, "routeName": leg.route_name,
               "board": {"id": leg.board_id, "name": leg.board_name, "lat": leg.board_lat, "lng": leg.board_lng, "seq": board_seq},
               "alight": {"id": leg.alight_id, "name": leg.alight_name, "lat": leg.alight_lat, "lng": leg.alight_lng,
                          "seq": alight_seq},
               "boardInSec": None, "alightInSec": None, "walkToSec": None, "waitSec": None, "estimated": False}
        legs_out.append(out)
        if board_seq is None or alight_seq is None:
            return _result(cand, first, legs_out, None, True)

        coming = coming_buses(items, leg.board_id, board_seq, now)
        if i == 0:
            if first is None or first.get("answer") in (None, "unknown", "far") or not coming:
                return _result(cand, first, legs_out, None, True)
            walk_to = first["mySec"]["walk"]
            if first_bus is not None:
                board_at, veh, guess = first_bus.eta_sec, first_bus.veh_id, False
            elif first["answer"] in CATCHES:
                board_at, veh, guess = coming[0].eta_sec, coming[0].veh_id, False
            else:
                # 이번 버스는 놓친다. 걸어가서 탈 수 있는 다음 버스. (놓친다는 답이면 이번 버스는 여기서 걸러진다)
                board_at, veh, guess = catch_after(coming, walk_to)
            out["walkToSec"] = round(walk_to)
        else:
            if not coming:
                # 갈아탈 노선에 지금 오고 있는 버스가 없다. 새벽 버스처럼 지금은 다니지 않는 노선일 수 있다.
                # 배차 간격으로 어림하면 다니지도 않는 버스를 기다리는 경로가 맨 위에 올 수 있어서, 계산하지 않는다.
                return _result(cand, first, legs_out, None, True, problem=f"갈아탈 {leg.route_name}번 버스 정보가 없어요")
            prev = cand.legs[i - 1]
            walk_to = 0.0 if prev.alight_id == leg.board_id else walk_sec(prev.alight_lat, prev.alight_lng,
                                                                         leg.board_lat, leg.board_lng)
            board_at, veh, guess = catch_after(coming, t + walk_to)
            out["walkToSec"] = round(walk_to)
            out["waitSec"] = round(max(0.0, board_at - (t + walk_to)))

        etas = vehicle_etas(items, now)
        alight_at, guess2 = reach_sec(etas, veh, alight_seq, board_seq, board_at, sec_per_stop(etas))
        out["boardInSec"], out["alightInSec"] = round(board_at), round(alight_at)
        out["estimated"] = guess or guess2
        estimated = estimated or out["estimated"]
        t = alight_at

    last = cand.legs[-1]
    end_walk = walk_sec(last.alight_lat, last.alight_lng, dest[0], dest[1])
    return _result(cand, first, legs_out, t + end_walk, estimated, end_walk)


def _result(cand: Candidate, first: dict | None, legs: list, total: float | None, estimated: bool,
            end_walk: float | None = None, problem: str | None = None) -> dict:
    return {
        "problem": problem,            # 계산하지 못한 까닭 (화면에 그대로 쓴다). 없으면 None
        "totalSec": None if total is None else round(total),     # 지금부터 목적지에 닿기까지(초). 모르면 None
        "estimated": estimated,        # 늘려 잡은 값이 들어 있는가 (도착 예측에 그 버스가 없었다)
        "apiMinutes": cand.api_min,    # 서울시가 준 소요 시간(분). 버스가 바로 온다고 보고 낸 값이다
        "distanceM": round(cand.distance_m),
        "endWalkSec": None if end_walk is None else round(end_walk),
        "first": first,                # 첫 버스에 대한 달릴지 말지 답 (headline, detail, ...)
        "legs": legs,
    }


def rank(plans: list[dict]) -> list[dict]:
    """도착이 빠른 순서로. 계산하지 못한 후보는 뒤에, 서울시의 소요 시간 순서로 둔다.

    타는 노선 번호가 같은 후보(내리는 정류소만 다르거나, 같은 번호의 다른 노선 ID)는 가장 빠른 하나만 남긴다.
    화면에서 똑같아 보이기 때문이다.
    """
    ordered = sorted(plans, key=lambda p: (p["totalSec"] is None, p["totalSec"] if p["totalSec"] is not None
                                           else p["apiMinutes"] * 60))
    seen, out = set(), []
    for p in ordered:
        key = tuple(leg["routeName"] for leg in p["legs"])   # 노선 ID가 달라도 번호가 같으면 같아 보인다
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


# ---------------------------------------------------------------- 같은 정류소의 프런티어
def frontier(cands: list[Candidate], stop_id: str, first: dict | None,
             arrivals_by_route: dict[str, list[dict] | None], dest: tuple[float, float], now: float) -> list[dict]:
    """한 정류소에서 탈 수 있는 버스들을 "목적지에 닿는 시각" 순서로 줄 세운다.

    1등 경로만 안내하면 그 버스를 놓쳤을 때 할 것이 없다. 그래서 1등 경로의 정류소에서 타는 후보들의
    "지금 오고 있는 버스 한 대 한 대"를 모두 늘어놓는다. 맨 앞이 지금 탈 버스이고, 그것을 놓치면 다음 것이 맨 앞으로 올라온다.
        예) 숭실대입구역   750B 4분 뒤(12:00 도착) → 506 6분 뒤(12:04) → 750B 10분 뒤(12:07) → 501 8분 뒤(12:08) …
    같은 노선의 이번 버스와 다음 버스가 따로 들어간다. 정류소는 한 곳뿐이라 걷는 시간(first["mySec"])은 모두 같다.

    지금 걸어가서 닿을 수 없는 버스(전속력으로도 놓친다)는 넣지 않는다. 버스마다 runornot.decide()로 가린다.
    같은 버스(차량 ID)가 내리는 곳만 다른 여러 후보에 나오면 가장 빨리 닿는 것 하나만 둔다.
    """
    my = (first or {}).get("mySec")
    if not my:
        return []
    out, seen = [], set()
    for cand in cands:
        leg = cand.legs[0]
        if leg.board_id != stop_id:
            continue
        items = arrivals_by_route.get(leg.route_id) or []
        seq = stop_order(items, stop_id)
        if seq is None:
            continue
        for bus in coming_buses(items, stop_id, seq, now):
            answer = runornot.decide(bus.eta_sec, my, in_last_section=bus.in_last_section)
            if answer not in CATCHES:
                continue
            p = plan(cand, first, arrivals_by_route, dest, now, first_bus=bus)
            if p["totalSec"] is None:
                continue
            out.append({**p, "answer": answer, "headline": runornot.headline(answer), "busEtaSec": round(bus.eta_sec),
                        "vehId": bus.veh_id, "routeName": leg.route_name})
    out.sort(key=lambda e: e["totalSec"])
    kept = []
    for e in out:
        if e["vehId"] not in seen:
            seen.add(e["vehId"])
            kept.append(e)
    return kept[:MAX_FRONTIER]


def missed_at(cands: list[Candidate], stop_id: str, first: dict | None,
              arrivals_by_route: dict[str, list[dict] | None], now: float) -> list[dict]:
    """정류소에 오고 있지만 지금 가도 못 타는 버스들 (전속력으로도 늦는다). 버스가 오는 순서.

    frontier()가 빼는 버스들이다. 화면이 "못 타요"로 알리고 지도에서 흐리게 그린다.
    """
    my = (first or {}).get("mySec")
    if not my:
        return []
    out, seen = [], set()
    for cand in cands:
        leg = cand.legs[0]
        if leg.board_id != stop_id:
            continue
        items = arrivals_by_route.get(leg.route_id) or []
        seq = stop_order(items, stop_id)
        if seq is None:
            continue
        for bus in coming_buses(items, stop_id, seq, now):
            if bus.veh_id in seen:
                continue
            answer = runornot.decide(bus.eta_sec, my, in_last_section=bus.in_last_section)
            if answer not in CATCHES:
                seen.add(bus.veh_id)
                out.append({"vehId": bus.veh_id, "routeId": leg.route_id, "routeName": leg.route_name,
                            "busEtaSec": round(bus.eta_sec)})
    return sorted(out, key=lambda m: m["busEtaSec"])


# ---------------------------------------------------------------- 타고 가는 동안: 경유 정류소마다 닿는 시각
def ride_stops(items: list[dict], veh_id: str, board_seq: int, alight_id: str, now: float) -> dict:
    """탄 버스(veh_id)가 내릴 정류소까지 지나는 정류소들과, 정류소마다 닿기까지 남은 초.

    도착 예측에는 정류소마다 다음 두 대만 나온다. 내가 탄 버스는 앞의 정류소들에서는 나와 있고,
    앞서가는 버스 두 대를 넘어선 정류소부터는 안 나온다. 그 뒤는 그 버스가 나온 가장 먼 정류소에서
    "정류소 하나 지나는 시간"(sec_per_stop)으로 늘려 잡고 estimated를 켠다.
    버스가 이미 지난 정류소는 뺀다(그 버스가 나온 가장 가까운 정류소보다 앞인 것).
    그 버스가 어디에도 안 나오면(자료가 끊겼다) 시간 없이 정류소만 돌려준다.

    돌려주는 것 {"alightSeq": 20, "stops": [{"seq", "id", "name", "etaSec", "estimated"}, ...]}
    """
    alight_seq = stop_order(items, alight_id, after=board_seq)
    if alight_seq is None:
        return {"alightSeq": None, "stops": []}
    rows = {}
    for it in items or []:
        seq = _num(it.get("staOrd")) if isinstance(it, dict) else None
        if seq is not None and board_seq < seq <= alight_seq:
            rows[int(seq)] = it
    etas = vehicle_etas(items, now)
    mine = etas.get(str(veh_id), [])
    rate = sec_per_stop(etas)
    first_seen = mine[0][0] if mine else None
    stops = []
    for seq in sorted(rows):
        if first_seen is not None and seq < first_seen:
            continue   # 이미 지났다
        it = rows[seq]
        eta, guess = None, False
        if mine:
            known = [e for s, e in mine if s == seq]
            if known:
                eta = known[0]
            else:
                before = [(s, e) for s, e in mine if s < seq]
                base_seq, base_sec = before[-1] if before else mine[0]
                eta, guess = base_sec + max(0, seq - base_seq) * rate, True
        stops.append({"seq": seq, "id": str(it.get("stId") or ""), "name": str(it.get("stNm") or ""),
                      "etaSec": None if eta is None else round(eta), "estimated": guess})
    return {"alightSeq": alight_seq, "stops": stops}
