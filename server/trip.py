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
import re
from statistics import median
from typing import NamedTuple

import runornot
from arrivals import Arrival, Waiting, coming_buses, off_hours, parse_arrivals, waiting_estimate
from geometry import distance_m
import subway
from subway_data import LINE_NAMES, find_depth, find_transfer, line_key_of, line_of, normalize

# ---------------------------------------------------------------- 설정값 (모두 시연해 보고 고친다)
WALK_DETOUR = 1.3             # 곧은 거리 → 걷는 거리. 길이 꺾이고 돌아가는 만큼 (LLM이 정한 임시 값)
DEFAULT_SEC_PER_STOP = 90.0   # 정류소 하나를 지나는 데 걸리는 시간을 도착 예측으로 구하지 못했을 때 쓰는 값(초)
DEFAULT_HEADWAY_SEC = 600.0   # 배차 간격을 모를 때 쓰는 값(초). 도착 예측에는 두 대까지만 나온다
MAX_CANDIDATES = 6            # 프런티어를 다시 구할 때 화면이 돌려보내는 후보의 수 상한
# 처음 찾을 때 다시 계산할 후보 고르기 (pick_candidates, 2026-12-03). 개수로 자르면 버스 번호만 다른 같은 길이 자리를 차지해
# 다른 길(예: 정보과학관 → 고속터미널의 동작14 → 남성역 → 7호선, 12번째)이 잘렸다. 같은 길은 한 자리로 세고 시간으로 자른다.
PATH_SLACK_MIN = 10.0         # 서울시 예상 시간이 가장 빠른 길보다 이만큼(분) 안인 길만 계산한다
MAX_PATHS = 8                 # 그래도 길은 이만큼까지 (길이 아주 많은 곳에서 호출이 튀지 않게)
PER_PATH = 3                  # 한 길에서 계산하는 후보(버스 번호만 다른 것) 수. 어느 버스가 먼저 오는지는 실시간 도착이 정한다
MAX_FRONTIER = 8              # 프런티어에 남기는 버스 수 상한
CATCHES = ("walk", "run", "sprint", "tight")  # 이 답이면 이번 버스를 탄다고 본다 (tight는 빠듯하지만 "타라"는 답이다)


def paced_walk(my_sec: dict, board_at: float) -> float:
    """첫 정류소(승강장)까지 실제로 갈 시간: 버스(열차)가 오기 전에 닿는 가장 느린 걸음 (걷기 → 뛰기 → 전속력).
    다 늦으면 전속력. 화면의 시간 막대가 걷기 다음 기다림을 이 값으로 나눈다 (2026-12-05 사용자: 뛰라는 답이면
    걷기 시간이 버스 오는 시간보다 길어 기다림이 사라졌다 — "14분 걷기, 열차 13분 뒤")."""
    for pace in ("walk", "run", "sprint"):
        sec = my_sec.get(pace)
        if sec is not None and sec <= board_at:
            return sec
    return my_sec.get("sprint", my_sec["walk"])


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


EXIT_NAME = re.compile(r"\d+\s*번\s*(출구|출입구)$")   # 역 출구 이름. 장소 종류는 지하철로 (아이콘 🚇)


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
    """버스나 지하철을 한 번 타는 구간."""
    route_id: str        # 버스: 노선 ID ("100100118"). 지하철: "subway:" + 노선 열쇠 ("subway:7")
    route_name: str      # 버스: 노선 번호 ("753"). 지하철: "7호선"
    board_id: str        # 버스: 정류소 ID. 지하철: 서울시가 준 역 번호 ("27400")
    board_name: str
    board_lat: float
    board_lng: float
    alight_id: str
    alight_name: str
    alight_lat: float
    alight_lng: float
    mode: str = "bus"    # "bus" 또는 "subway"
    line: str = ""       # 지하철 노선 열쇠 ("7", "수인분당"). subway_data.LINE_NAMES의 값
    hops: int = 0        # 지하철: 지나는 정거장 수 (경로 조회의 railLinkList 개수)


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
        if EXIT_NAME.search(name):   # "숭실대입구역 2번출구": 업종이 지하철역이 아니라 "기타"(🏢)로 나와 건물처럼 보였다 (2026-12-05)
            kind = "subway"
        if name and lat is not None and lng is not None and 33 <= lat <= 39 and 124 <= lng <= 132:
            out.append(Place(name, lat, lng, addr, kind))
    return out


def subway_line_key(route_name: str) -> str | None:
    """경로 조회의 지하철 노선 이름 → 노선 열쇠. "7호선" → "7", "수인분당선" → "수인분당", "공항철도" → "공항철도"."""

    return line_key_of(route_name)


def _leg(p: dict) -> Leg | None:
    if not isinstance(p, dict):
        return None
    nums = [_num(p.get(k)) for k in ("fy", "fx", "ty", "tx")]
    if any(n is None for n in nums) or not p.get("fid") or not p.get("tid"):
        return None
    rail = p.get("railLinkList")
    if rail:
        # 지하철 구간 (2026-12-02 실제 응답): routeNm "7호선", routeId null, fid/tid "27400"(역 번호), railLinkList는 지나는 정거장마다 하나
        line = subway_line_key(p.get("routeNm") or "")
        if line is None:
            return None   # 모르는 노선이다 (경전철 등). 계산할 수 없으므로 이 후보는 뺀다
        hops = len(rail) if isinstance(rail, list) else 0
        return Leg(f"subway:{line}", str(p.get("routeNm") or ""), str(p["fid"]), str(p.get("fname") or ""),
                   nums[0], nums[1], str(p["tid"]), str(p.get("tname") or ""), nums[2], nums[3], "subway", line, hops)
    if not p.get("routeId"):
        return None
    return Leg(str(p["routeId"]), str(p.get("routeNm") or p["routeId"]), str(p["fid"]), str(p.get("fname") or ""),
               nums[0], nums[1], str(p["tid"]), str(p.get("tname") or ""), nums[2], nums[3])


def parse_candidates(items: list[dict]) -> list[Candidate]:
    """경로 조회의 후보들. 버스·지하철 구간을 읽고(모르는 노선이 섞인 후보는 뺀다), 같은 노선·같은 정류소로 된 후보는 하나만 둔다.
    버스만·지하철만·섞은 조회의 결과를 이어 붙여 넣어도 된다 (겹치는 후보는 여기서 하나가 된다)."""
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


def path_shape(cand: Candidate) -> tuple:
    """후보의 "길": 구간마다 타는 곳·내리는 곳 (지하철은 노선까지). 버스 번호는 보지 않는다.
    742·752·040·6019가 모두 레지던스홀 → 숭실대입구역 → 7호선이면 같은 길이다."""
    return tuple((leg.mode, leg.line if leg.mode == "subway" else "", leg.board_id, leg.alight_id) for leg in cand.legs)


def pick_candidates(cands: list[Candidate], slack_min: float = PATH_SLACK_MIN, max_paths: int = MAX_PATHS,
                    per_path: int = PER_PATH) -> list[Candidate]:
    """다시 계산할 후보들. 같은 길은 한 자리로 세고, 서울시 예상 시간이 가장 빠른 길 + slack_min분 안인 길만,
    길은 max_paths개까지, 한 길에서는 per_path개까지 (서울시 순서대로). 예상 시간이 없는(0) 후보는 시간이 있는 후보가
    하나도 없을 때만 쓴다. 고른 후보는 서울시 예상 시간 순서로 돌려준다."""
    timed = sorted((c for c in cands if c.api_min > 0), key=lambda c: c.api_min)
    pool = timed or list(cands)
    if not pool:
        return []
    limit = pool[0].api_min + slack_min if timed else None
    groups: dict[tuple, list[Candidate]] = {}
    for c in pool:
        shape = path_shape(c)
        if shape not in groups:
            if len(groups) >= max_paths or (limit is not None and c.api_min > limit):
                continue
            groups[shape] = []
        if len(groups[shape]) < per_path:
            groups[shape].append(c)
    picked = {id(c) for g in groups.values() for c in g}
    return [c for c in pool if id(c) in picked]


# ---------------------------------------------------------------- 직접 잇기: 버스 ↔ 역 ↔ 지하철
# 서울시 경로 조회는 갈아탈 역을 자기 기준으로 하나만 고른다. 정보과학관 → 고속터미널이면 "742 → 숭실대입구역 → 7호선"은
# 주지만 "742 → 남성역 → 7호선"은 주지 않는다 (2026-12-03 확인). 그래서 앱이 직접 잇는다. 생각은 RAPTOR(타기 → 갈아타기를
# 한 바퀴씩 넓힌다)와 같고, 서울은 공개 시간표(GTFS)가 없어 바퀴를 둘(버스 한 번 + 지하철 한 번)로 줄였다.
#   버스 → 지하철  join_bus_subway  내 위치 근처 버스 노선의 정류소 목록 × 목적지 근처 역
#   지하철 → 버스  join_subway_bus  내 위치 근처 역 × 목적지 근처 버스 노선의 정류소 목록
# 근처 버스 노선은 서울시 후보에 나온 노선 + 근처 정류소를 지나는 노선(trip_api가 정류소정보조회로 찾는다)이다.
# 만든 후보는 서울시 후보와 똑같이 pick_candidates → 실시간 계산(plan)을 거친다. api_min은 아래 어림이다.
JOIN_STATION_M = 250.0     # 버스 정류소에서 이 거리(곧은 거리) 안의 역이면 그 정류소에서 역으로 갈아탈 수 있다고 본다
JOIN_DEST_M = 800.0        # 내 위치·목적지에서 이 거리 안의 역을 처음 탈 역·마지막 내릴 역으로 본다
JOIN_BOARD_M = 400.0       # 내 위치·목적지에서 이 거리 안의 버스 정류소에서 타고 내린다고 본다 (길 건너 반대 방향 정류소도)
JOIN_MAX_STOPS = 40        # 버스로 이 정류소 수까지만 본다
JOIN_ACCESS_SEC = 150.0    # 어림할 때 역 출입구 ↔ 승강장 (한 번). 실제 계산(plan)은 역 깊이로 한다
JOIN_TRAIN_WAIT_SEC = 180.0  # 어림할 때 열차 기다리는 시간
JOIN_BUS_WAIT_SEC = 300.0  # 어림할 때 갈아탄 버스 기다리는 시간 (처음 타는 버스는 서울시 예상 시간처럼 넣지 않는다)
MAX_JOINED = 6             # 방향마다 만든 후보를 이만큼까지 돌려준다


def subway_route_name(line: str) -> str:
    """노선 열쇠 → 화면에 쓰는 이름. "7" → "7호선", "수인분당" → "수인분당선", "공항철도" → 그대로."""
    if line.isdigit():
        return f"{line}호선"
    return line if line.endswith(("선", "철도")) else f"{line}선"


def stations_near(coords, lat: float, lng: float, radius_m: float, lines=None) -> list[tuple[str, str, float, float, float]]:
    """(lat, lng)에서 radius_m 안의 역들: [(노선 열쇠, 역 이름, 위도, 경도, 거리), ...] 가까운 순서. lines를 주면 그 노선만."""
    if coords is None:
        return []
    dlat, dlng = radius_m / 111000, radius_m / 88000
    out = []
    for (line, name), (y, x) in coords.by_line.items():
        if (lines is not None and line not in lines) or abs(y - lat) > dlat or abs(x - lng) > dlng:
            continue
        d = distance_m(lat, lng, y, x)
        if d <= radius_m:
            out.append((line, name, y, x, d))
    return sorted(out, key=lambda s: s[4])


class _Subway:
    """직접 잇기에서 쓰는 지하철 쪽: 역 ID, 두 역 사이 길과 시간 (한 번 구한 것은 기억)."""

    def __init__(self, net):

        self.net, self._subway, self.paths = net, subway, {}
        self.ids: dict[tuple[str, str], str] = {}   # (노선 열쇠, 역 이름) → 역 ID (숫자. 화면이 되돌려 보낼 때 검사를 지난다)
        for (sid, name), station in (net.id_of or {}).items():
            key = line_of(sid)
            if key:
                self.ids.setdefault((key, name), station)

    def ride(self, line: str, a: str, b: str) -> tuple[list[str] | None, float | None]:
        key = (line, a, b)
        if key not in self.paths:
            p = self._subway.line_path(self.net, line, a, b)
            self.paths[key] = (p, self._subway.ride_sec(self.net, line, p)[0] if p else None)
        return self.paths[key]

    def leg(self, line: str, a: tuple, b: tuple, hops: int) -> Leg:
        """a·b는 (역 이름, 위도, 경도)."""
        return Leg(f"subway:{line}", subway_route_name(line), self.ids.get((line, a[0]), "0"), a[0], a[1], a[2],
                   self.ids.get((line, b[0]), "0"), b[0], b[1], b[2], "subway", line, hops)


def _seoul_shapes(seoul: list[Candidate]) -> set:
    """서울시가 이미 준 "버스 + 지하철" 조합: (버스 노선, 버스 정류소, 호선, 역 이름). 같은 것은 만들지 않는다."""
    have = set()
    for c in seoul:
        if len(c.legs) != 2:
            continue
        a, b = c.legs
        if a.mode == "bus" and b.mode == "subway":
            have.add((a.route_id, a.alight_id, b.line, sd_norm(b.alight_name)))
        elif a.mode == "subway" and b.mode == "bus":
            have.add((b.route_id, b.board_id, a.line, sd_norm(a.alight_name)))
    return have


def _keep(best: dict, key, est: float, legs: tuple) -> None:
    if key not in best or est < best[key][0]:
        best[key] = (est, Candidate(legs, round(est / 60, 1), 0.0))


def _near(stops: list, at: tuple[float, float], also: set) -> list[int]:
    return [k for k, s in enumerate(stops) if s.stop_id in also or distance_m(at[0], at[1], s.lat, s.lng) <= JOIN_BOARD_M]


def join_bus_subway(routes: list[tuple[str, str]], stops_by_route: dict[str, list], net, coords,
                    start: tuple[float, float], dest: tuple[float, float], seoul: list[Candidate] = (),
                    rate_sec: float = DEFAULT_SEC_PER_STOP, max_joined: int = MAX_JOINED) -> list[Candidate]:
    """내 위치 근처 버스 노선들(routes: [(노선 ID, 번호), ...])로 "버스 한 번 → 역 → 지하철" 후보를 만든다.
    stops_by_route는 노선 ID → runornot.Stop 목록 (정류소 목록 조회). 서울시 후보(seoul)에 이미 있는 조합은 빼고,
    노선·호선마다 가장 빠른 것을 어림한 시간 순서로 max_joined개까지."""
    if net is None or coords is None:
        return []
    ends: dict[str, list] = {}
    for line, name, y, x, _ in stations_near(coords, dest[0], dest[1], JOIN_DEST_M, set(net.adjacent)):
        ends.setdefault(line, []).append((name, y, x))
    if not ends:
        return []
    have, sw, best = _seoul_shapes(seoul), _Subway(net), {}
    seoul_boards = {c.legs[0].board_id for c in seoul if c.legs[0].mode == "bus"}
    for route_id, route_name in routes:
        stops = stops_by_route.get(route_id) or []
        for i in _near(stops, start, seoul_boards):
            board = stops[i]
            to_board = walk_sec(start[0], start[1], board.lat, board.lng)
            for s in stops[i + 1:i + 1 + JOIN_MAX_STOPS]:
                if distance_m(s.lat, s.lng, dest[0], dest[1]) <= JOIN_BOARD_M:
                    continue   # 버스만으로 목적지에 닿는다. 서울시 버스 후보가 다룬다
                bus_sec = max(1, s.seq - board.seq) * rate_sec
                for line, x_name, xy, xx, _ in stations_near(coords, s.lat, s.lng, JOIN_STATION_M, set(ends)):
                    if distance_m(start[0], start[1], xy, xx) <= JOIN_DEST_M:
                        continue   # 걸어갈 수 있는 역이다. 버스를 탈 까닭이 없다 (지하철만 후보가 다룬다)
                    for y_name, yy, yx in ends[line]:
                        if y_name == x_name or (route_id, s.stop_id, line, y_name) in have:
                            continue
                        path, ride_s = sw.ride(line, x_name, y_name)
                        if not path:
                            continue
                        est = (to_board + bus_sec + walk_sec(s.lat, s.lng, xy, xx) + JOIN_ACCESS_SEC + JOIN_TRAIN_WAIT_SEC
                               + ride_s + JOIN_ACCESS_SEC + walk_sec(yy, yx, dest[0], dest[1]))
                        bus = Leg(route_id, route_name, board.stop_id, board.name, board.lat, board.lng,
                                  s.stop_id, s.name, s.lat, s.lng)
                        _keep(best, (route_id, line), est,
                              (bus, sw.leg(line, (x_name, xy, xx), (y_name, yy, yx), len(path) - 1)))
    return [c for _, c in sorted(best.values(), key=lambda e: e[0])][:max_joined]


def join_subway_bus(routes: list[tuple[str, str]], stops_by_route: dict[str, list], net, coords,
                    start: tuple[float, float], dest: tuple[float, float], seoul: list[Candidate] = (),
                    rate_sec: float = DEFAULT_SEC_PER_STOP, max_joined: int = MAX_JOINED) -> list[Candidate]:
    """join_bus_subway의 거울: "지하철 → 역 → 버스 한 번(마지막 구간)". routes는 목적지 근처 버스 노선들이다.
    버스는 목적지 JOIN_BOARD_M 안의 정류소에서 내리고, 그 앞 JOIN_MAX_STOPS 정류소 안에서 역 가까운 정류소에서 탄다."""
    if net is None or coords is None:
        return []
    begins: dict[str, list] = {}
    for line, name, y, x, _ in stations_near(coords, start[0], start[1], JOIN_DEST_M, set(net.adjacent)):
        begins.setdefault(line, []).append((name, y, x))
    if not begins:
        return []
    have, sw, best = _seoul_shapes(seoul), _Subway(net), {}
    seoul_ends = {c.legs[-1].alight_id for c in seoul if c.legs[-1].mode == "bus"}
    for route_id, route_name in routes:
        stops = stops_by_route.get(route_id) or []
        for j in _near(stops, dest, seoul_ends):
            alight = stops[j]
            from_alight = walk_sec(alight.lat, alight.lng, dest[0], dest[1])
            for s in stops[max(0, j - JOIN_MAX_STOPS):j]:
                if distance_m(start[0], start[1], s.lat, s.lng) <= JOIN_BOARD_M:
                    continue   # 내 위치에서 바로 타는 버스다. 서울시 버스 후보가 다룬다
                bus_sec = max(1, alight.seq - s.seq) * rate_sec
                for line, y_name, yy, yx, _ in stations_near(coords, s.lat, s.lng, JOIN_STATION_M, set(begins)):
                    if distance_m(yy, yx, dest[0], dest[1]) <= JOIN_DEST_M:
                        continue   # 지하철로 이미 목적지 근처에 닿는다. 버스로 갈아탈 까닭이 없다
                    for x_name, xy, xx in begins[line]:
                        if y_name == x_name or (route_id, s.stop_id, line, y_name) in have:
                            continue
                        path, ride_s = sw.ride(line, x_name, y_name)
                        if not path:
                            continue
                        est = (walk_sec(start[0], start[1], xy, xx) + JOIN_ACCESS_SEC + JOIN_TRAIN_WAIT_SEC + ride_s
                               + JOIN_ACCESS_SEC + walk_sec(yy, yx, s.lat, s.lng) + JOIN_BUS_WAIT_SEC + bus_sec + from_alight)
                        bus = Leg(route_id, route_name, s.stop_id, s.name, s.lat, s.lng,
                                  alight.stop_id, alight.name, alight.lat, alight.lng)
                        _keep(best, (route_id, line), est,
                              (sw.leg(line, (x_name, xy, xx), (y_name, yy, yx), len(path) - 1), bus))
    return [c for _, c in sorted(best.values(), key=lambda e: e[0])][:max_joined]


JOINED_PATHS = 3   # 직접 이은 후보에 따로 주는 길 자리


def merge_joined(seoul_picked: list[Candidate], joined: list[Candidate], slack_min: float = PATH_SLACK_MIN,
                 max_paths: int = JOINED_PATHS) -> list[Candidate]:
    """pick_candidates로 고른 서울시 후보에 직접 이은 후보를 더한다. 직접 이은 후보는 자기들끼리 같은 길로 묶어
    max_paths개 길까지, 그리고 (서울시·직접 이은 것 가운데) 가장 빠른 예상 시간 + slack_min분 안만. 예상 시간 순서로 돌려준다."""
    timed = [c.api_min for c in seoul_picked + joined if c.api_min > 0]
    if not joined or not timed:
        return list(seoul_picked)
    limit = min(timed) + slack_min
    extra = pick_candidates([c for c in joined if c.api_min <= limit], slack_min=slack_min, max_paths=max_paths)
    return sorted(list(seoul_picked) + extra, key=lambda c: c.api_min if c.api_min > 0 else 9999)


# ---------------------------------------------------------------- 심야버스 (2026-12-04)
# 서울시 경로 조회는 시간을 보지 않고 낮 버스로만 길을 준다. 새벽 1시에 숭실대 → 서울역을 물어도 N버스는 하나도 없었다.
# 그래서 N버스는 직접 잇는다: 내 위치 근처 N버스로 한 번에 가거나, 목적지 근처 N버스로 한 번 갈아탄다.
# 노선마다 첫차·막차 시각(노선정보 getRouteInfo)으로 지금 다니는 노선만 쓴다. 시각은 기점에서 떠나는 시각이라,
# 막차가 떠난 뒤에도 그 차가 노선을 다 도는 동안은 다닌다고 본다(NIGHT_TAIL_MIN). 실제로 탈 차가 있는지는 실시간 도착이 정한다.
NIGHT_TAIL_MIN = 150         # 막차가 기점을 떠난 뒤 이만큼(분)까지 다닌다고 본다. N64(왕복 70 km)가 03:15 막차 → 약 05:45
NIGHT_TRANSFER_M = 300.0     # N버스끼리 갈아탈 때 걸어갈 수 있는 정류소 사이 거리(곧은 거리)
NIGHT_BUS_WAIT_SEC = 900.0   # 그 정류소에 오는 N버스가 도착 예측에 하나도 없을 때만 쓰는 기다림. N버스는 배차가 20~40분이다
NIGHT_PREFIXES = ("N", "심야")   # 이 이름으로 시작하면 심야버스로 본다 (N64, 심야A21)


def is_night_route(name: str) -> bool:
    return str(name or "").startswith(NIGHT_PREFIXES)


def _hhmm(tm) -> int | None:
    """서울시 시각 글자("20261204234000") → 하루 안의 분(23*60+40). 시각이 없거나 이상하면 None."""
    s = str(tm or "").strip()
    if len(s) < 12 or not s[:12].isdigit():
        return None
    h, m = int(s[8:10]), int(s[10:12])
    return h * 60 + m if h < 24 and m < 60 else None


def night_running(first_tm, last_tm, now_min: int, tail_min: float = NIGHT_TAIL_MIN) -> bool:
    """첫차가 떠난 뒤부터 막차 + tail_min까지인가. 자정을 넘는 시간(23:40 ~ 03:15)도 다룬다. 시각을 모르면 False."""
    first, last = _hhmm(first_tm), _hhmm(last_tm)
    if first is None or last is None:
        return False
    end = last + tail_min
    while end < first:
        end += 1440
    return any(first <= t <= end for t in (now_min, now_min + 1440))


def night_catch(arrivals_by_route: dict[str, list[dict] | None], now: float):
    """join_night의 catch: (노선 ID, 정류소, ready_sec) → 그 정류소에 ready_sec 뒤 서 있으면 탈 버스가 오기까지 남은 초.
    실시간 도착으로 고른다(catch_after — 두 대를 다 놓치면 둘 사이 간격으로 다음 차를 늘려 잡는다).
    그 정류소에 오는 차가 예측에 하나도 없으면 NIGHT_BUS_WAIT_SEC를 기다린다고 본다 (2026-12-04 "왜 어림해?" → 실시간으로)."""
    def catch(route_id: str, stop, ready_sec: float) -> float:
        items = arrivals_by_route.get(route_id)
        coming = coming_buses(items, stop.stop_id, stop.seq, now) if items else []
        if not coming:
            return ready_sec + NIGHT_BUS_WAIT_SEC
        return catch_after(coming, ready_sec)[0]
    return catch


def _night_wait(route_id: str, stop, ready_sec: float) -> float:
    return ready_sec + NIGHT_BUS_WAIT_SEC


def join_night(starts: list[tuple[str, str]], ends: list[tuple[str, str]], stops_by_route: dict[str, list],
               start: tuple[float, float], dest: tuple[float, float], rate_sec: float = DEFAULT_SEC_PER_STOP,
               max_joined: int = MAX_JOINED, catch=_night_wait) -> list[Candidate]:
    """심야버스로 "한 번에" 또는 "한 번 갈아타서" 가는 후보. starts는 내 위치 근처, ends는 목적지 근처의 지금 다니는 N버스.
    타고 내리는 정류소는 내 위치·목적지에서 JOIN_BOARD_M 안. 갈아타는 곳은 두 정류소가 NIGHT_TRANSFER_M 안.
    탈 버스가 오는 시각은 catch(노선 ID, 정류소, 그 정류소에 서 있는 초)로 구한다 — 처음 탈 때와 갈아탈 때 모두.
    trip_api는 실시간 도착으로 만든 night_catch를 넘긴다. 타고 가는 시간은 정류소 수 × rate_sec로 어림한다.
    노선마다(갈아타면 노선 둘마다) 목적지에 가장 빨리 닿는 것을 그 시간 순서로 max_joined개까지."""
    best: dict = {}

    def bus_leg(route_id, route_name, a, b) -> Leg:
        return Leg(route_id, route_name, a.stop_id, a.name, a.lat, a.lng, b.stop_id, b.name, b.lat, b.lng)

    # 도착 쪽 노선마다: 정류소 j에서 타면 목적지까지 가장 빨리 닿는 내릴 곳과 그 시간 (뒤에서부터 가장 작은 값)
    tails: dict[str, list] = {}
    for route_id, _ in ends:
        stops = stops_by_route.get(route_id) or []
        out, low = [None] * len(stops), None
        for k in range(len(stops) - 1, -1, -1):
            if low is not None:
                out[k] = (low[0] - stops[k].seq * rate_sec, low[1])
            s = stops[k]
            if distance_m(s.lat, s.lng, dest[0], dest[1]) <= JOIN_BOARD_M:
                cost = s.seq * rate_sec + walk_sec(s.lat, s.lng, dest[0], dest[1])
                if low is None or cost < low[0]:
                    low = (cost, k)
        tails[route_id] = out

    for route_id, route_name in starts:
        stops = stops_by_route.get(route_id) or []
        # 정류소마다 내 위치에서 그 정류소까지 버스로 가는 가장 빠른 시간과 탄 정류소
        reach: dict[int, tuple[float, int]] = {}
        for i in _near(stops, start, set()):
            board_at = catch(route_id, stops[i], walk_sec(start[0], start[1], stops[i].lat, stops[i].lng))
            for k in range(i + 1, len(stops)):
                t = board_at + (stops[k].seq - stops[i].seq) * rate_sec
                if k not in reach or t < reach[k][0]:
                    reach[k] = (t, i)
        for k, (t, i) in reach.items():
            s = stops[k]
            if distance_m(s.lat, s.lng, dest[0], dest[1]) <= JOIN_BOARD_M:
                _keep(best, (route_id,), t + walk_sec(s.lat, s.lng, dest[0], dest[1]),
                      (bus_leg(route_id, route_name, stops[i], s),))
            for route2, name2 in ends:
                if route2 == route_id:
                    continue
                stops2 = stops_by_route.get(route2) or []
                for j, u in enumerate(stops2):
                    tail = tails[route2][j]
                    if tail is None or distance_m(s.lat, s.lng, u.lat, u.lng) > NIGHT_TRANSFER_M:
                        continue
                    est = catch(route2, u, t + walk_sec(s.lat, s.lng, u.lat, u.lng)) + tail[0]
                    _keep(best, (route_id, route2), est,
                          (bus_leg(route_id, route_name, stops[i], s), bus_leg(route2, name2, u, stops2[tail[1]])))
    return [c for _, c in sorted(best.values(), key=lambda e: e[0])][:max_joined]


def sd_norm(name: str) -> str:

    return normalize(name)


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


class StopPace(NamedTuple):
    """정류소 구간마다 지금 걸리는 시간. seg[k] = k번 → k+1번 정류소(초). 자료가 없는 구간은 rate(노선 전체의 가운데 값)."""
    rate: float
    seg: dict[int, float]

    def travel(self, from_seq: int, to_seq: int) -> float:
        return sum(self.seg.get(k, self.rate) for k in range(from_seq, to_seq))


def stop_pace(etas: dict[str, list[tuple[int, float]]], skip: str | None = None) -> StopPace:
    """구간마다 지금 걸리는 시간을 그 구간을 지나는 차들의 도착 예측으로 구한다 (2026-12-03).

    정류소마다 다음 두 대의 도착 예측이 나오므로, 같은 차가 31번에 180초·32번에 270초로 나오면 31→32는 지금 90초다.
    한 차가 31번 다음에 34번에 나오면(사이 정류소에서는 셋째 이후라 안 나옴) 그 차이를 세 구간에 고르게 나눈다.
    구간마다 여러 차의 값이 있으면 가운데 값. skip은 계산에서 뺄 차량 (정확도를 잴 때 그 차 자신의 값을 쓰지 않게).
    """
    per: dict[int, list[float]] = {}
    for veh, pts in etas.items():
        if veh == skip:
            continue
        for (s1, e1), (s2, e2) in zip(pts, pts[1:]):
            if s2 > s1 and e2 >= e1:
                for k in range(s1, s2):
                    per.setdefault(k, []).append((e2 - e1) / (s2 - s1))
    rates = [v for vs in per.values() for v in vs]
    rate = median(rates) if rates else DEFAULT_SEC_PER_STOP
    return StopPace(rate, {k: median(vs) for k, vs in per.items()})


def _travel(rate: "float | StopPace", from_seq: int, to_seq: int) -> float:
    """from_seq번에서 to_seq번 정류소까지 가는 시간. rate가 숫자면 정류소 수 × rate (예전 방식)."""
    if isinstance(rate, StopPace):
        return rate.travel(from_seq, to_seq)
    return max(0, to_seq - from_seq) * rate


def reach_sec(etas: dict, veh_id: str | None, seq: int, known_seq: int, known_sec: float, rate: float) -> tuple[float, bool]:
    """버스가 seq번 정류소에 닿기까지 남은 초와, 늘려 잡은 값인지.

    도착 예측에 그 버스가 seq번 정류소로 나와 있으면 그 값이다. 없으면 그 버스가 나온 가장 뒤 정류소(seq보다 앞)에서,
    없으면 탈 정류소(known_seq, known_sec)에서 늘려 잡는다. rate가 StopPace면 구간마다 지금 걸리는 시간을, 숫자면 정류소 수 × rate.
    """
    base_seq, base_sec = known_seq, known_sec
    for s, e in etas.get(veh_id, []) if veh_id else []:
        if s == seq:
            return e, False
        if base_seq < s < seq:
            base_seq, base_sec = s, e
    return base_sec + _travel(rate, base_seq, seq), True


def buses_behind(etas: dict[str, list[tuple[int, float]]], board_seq: int, rate: float,
                 known: set[str]) -> list[Arrival]:
    """내 정류소의 도착 예측(두 대)에는 아직 안 나온 셋째·넷째 … 버스들. 가까운 순서.

    정류소마다 다음 두 대가 나오므로, 내 정류소보다 앞 정류소들의 예측에는 그 뒤에 오는 버스들이 들어 있다.
    그 버스가 나온 가장 뒤(내 정류소에 가장 가까운) 정류소에서 내 정류소까지 이어 잡는다 (rate: StopPace면 구간마다, 숫자면 정류소 수 ×).
    내 정류소나 그 뒤에 나온 버스(이미 두 대 안에 있거나 지나간 버스)는 뺀다.
    """
    out = []
    for veh, pts in etas.items():
        if veh in known or any(s >= board_seq for s, _ in pts):
            continue
        before = [(s, e) for s, e in pts if s < board_seq]
        if before:
            s, e = max(before)
            out.append(Arrival(veh, e + _travel(rate, s, board_seq), None, "", False))
    return sorted(out, key=lambda a: a.eta_sec)


def catch_after(arrivals: list[Arrival], ready_sec: float, behind: list[Arrival] = ()) -> tuple[float, str | None, bool]:
    """ready_sec 뒤에 정류소에 서 있을 때 탈 수 있는 첫 버스: (오기까지 남은 초, 차량 ID, 늘려 잡은 값인지).

    버스가 예측보다 일찍 올 수 있으므로 runornot.MARGIN_SEC만큼 먼저 가 있어야 탄다고 본다.
    도착 예측에는 두 대까지만 나온다. 둘 다 놓치면 앞 정류소에 나온 셋째 이후 버스(behind, buses_behind)를 보고,
    그것도 없거나 다 놓치면 배차 간격으로 다음 버스를 늘려 잡는다. behind의 버스는 실제 차량이지만 시간은 이어 잡은 값이라 어림이다.
    """
    need = ready_sec + runornot.MARGIN_SEC
    for a in arrivals:
        if a.eta_sec >= need:
            return a.eta_sec, a.veh_id, False
    for a in behind:
        if a.eta_sec >= need:
            return a.eta_sec, a.veh_id, True
    arrivals = sorted([*arrivals, *behind], key=lambda a: a.eta_sec)
    if not arrivals:
        return need + DEFAULT_HEADWAY_SEC / 2, None, True   # 아무것도 모른다. 배차 간격의 절반을 기다린다고 본다
    headway = arrivals[1].eta_sec - arrivals[0].eta_sec if len(arrivals) > 1 else DEFAULT_HEADWAY_SEC
    headway = headway if headway > 60 else DEFAULT_HEADWAY_SEC
    t = arrivals[-1].eta_sec
    while t < need:
        t += headway
    return t, None, True


def catch_waiting(wait: Waiting, ready_sec: float) -> float:
    """오고 있는 버스가 없고 "출발대기"뿐일 때(waiting_estimate), ready_sec 뒤에 정류소에 서서 탈 버스가 오기까지 남은 초.
    어림한 다음 버스보다 늦게 닿으면 그 뒤로 배차 간격의 절반을 기다린다고 본다."""
    need = ready_sec + runornot.MARGIN_SEC
    return wait.eta_sec if wait.eta_sec >= need else need + wait.headway_sec / 2


def walk_sec(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """걸어서 걸리는 시간(초). 곧은 거리 × WALK_DETOUR를 걷기 속도로 나눈다."""
    return distance_m(lat1, lng1, lat2, lng2) * WALK_DETOUR / runornot.speed("walk")


# ---------------------------------------------------------------- 갈아타러 걷는 길·마지막에 걷는 길
# 버스에서 내려 다음 정류소(역)로, 마지막 정류소에서 목적지로 걷는 시간. 서버(trip_api)가 순위 위쪽 후보만
# 걷는 길(TMAP)과 횡단보도·신호로 미리 구해 walks로 넘긴다. walks에 없는 구간은 곧은 거리로 어림한다(walk_sec).
#   walks = {seg_key(...): {"sec": 걷는 시간(초, 신호 대기 포함), "crossings": 지도에 띄울 횡단보도 표시들}}
def seg_key(a_lat: float, a_lng: float, b_lat: float, b_lng: float) -> tuple:
    return round(a_lat, 5), round(a_lng, 5), round(b_lat, 5), round(b_lng, 5)


def seg_walk(walks: dict | None, a_lat: float, a_lng: float, b_lat: float, b_lng: float) -> tuple[float, list | None]:
    """(걷는 시간, 횡단보도 표시들 또는 None). 미리 구한 것이 없으면 곧은 거리로 어림하고 표시는 None이다."""
    hit = walks.get(seg_key(a_lat, a_lng, b_lat, b_lng)) if walks else None
    if hit is not None:
        return hit["sec"], hit["crossings"]
    return walk_sec(a_lat, a_lng, b_lat, b_lng), None


def seg_path(walks: dict | None, a_lat: float, a_lng: float, b_lat: float, b_lng: float) -> list | None:
    """미리 구한 걷는 길의 선 [[위도, 경도], ...] (지도의 회색 선). 없으면 None."""
    hit = walks.get(seg_key(a_lat, a_lng, b_lat, b_lng)) if walks else None
    return (hit or {}).get("path") or None


def walk_segments(cand: "Candidate", dest: tuple[float, float]) -> list[tuple[float, float, float, float]]:
    """후보 하나에서 땅 위로 걷는 구간들 (첫 정류소까지는 빼고): 갈아타러 걷는 길, 마지막 정류소 → 목적지.
    같은 정류소에서 갈아타거나 지하철끼리 역 안에서 갈아타면 땅 위로 걷지 않으므로 넣지 않는다."""
    out = []
    for prev, leg in zip(cand.legs, cand.legs[1:]):
        if prev.alight_id == leg.board_id or (prev.mode == "subway" and leg.mode == "subway"):
            continue
        out.append((prev.alight_lat, prev.alight_lng, leg.board_lat, leg.board_lng))
    last = cand.legs[-1]
    out.append((last.alight_lat, last.alight_lng, dest[0], dest[1]))
    return out


# ---------------------------------------------------------------- 지하철 구간
SUBWAY_HEADWAY_SEC = 300.0     # 지하철 배차 간격을 모를 때 (도착 예측에는 방향마다 두 대까지만 나온다)
SUBWAY_TRANSFER_SEC = 180.0    # 같은 역에서 다른 노선으로 갈아타는 시간을 모를 때 (환승거리 자료의 가운데 110 m를 1.2 m/s로 + 여유)
DEFAULT_DEPTH_M = 17.0         # 역 깊이를 모를 때 (역사심도정보 252역의 가운데값)


class SubwayCtx(NamedTuple):
    """지하철 계산에 쓰는 것들 (trip_api가 만들어 넘긴다). 이 파일은 바깥을 부르지 않는다."""
    net: object                 # subway_data.Network
    coords: object              # subway_data.StationCoords
    depths: list                # subway_data.Depth 목록
    transfers: list             # subway_data.Transfer 목록
    trains: dict                # 역 이름(normalize) → subway.TrainArrival 목록 (그 역의 실시간 도착, 모든 방향)
    # 지금이 지하철이 끊기는 시간대(trip_api.SUBWAY_OFF_HOURS)이고 실시간 한도가 남아 있는가. 그러면 받은 역에 그 방향 열차가
    # 하나도 없을 때 "운행하지 않는다"로 본다. 아니면(낮) 배차 간격으로 어림한다 (2026-12-06 새벽 1시에 7호선 경로가 1등이던 것)
    off_hours_check: bool = False


class Catch(NamedTuple):
    eta_sec: float              # 열차가 오기까지 (범위의 가운데)
    veh_id: str | None          # 열차 번호


def access_sec(ctx: SubwayCtx | None, line: str, name: str, mode: str = "walk") -> float:
    """역 출입구 ↔ 승강장 초. 범위에서 subway.ACCESS_POLICY(가운데)로 고른다 — 달릴지 말지 판정(subway.platform_times)과 같은 값.
    2026-12-03까지는 가장 늦은 끝을 탈 역·내릴 역에서 두 번 더해 지하철 경로가 버스 경로보다 늘 불리했다. 깊이를 모르면 가운데 깊이로."""

    d = find_depth(ctx.depths, line, name) if ctx else None
    depth, floors = (d.depth_m, subway.floors_of(d.floors)) if d else (DEFAULT_DEPTH_M, None)
    return runornot.pick_time(subway.station_access(depth, mode, line, name, floors), subway.ACCESS_POLICY)


# ---------------------------------------------------------------- 마지막 지하철 구간의 내릴 역
ALIGHT_SEARCH_M = 2000.0   # 목적지에서 곧은 거리로 이 안의 역만 내릴 역 후보로 본다 (걸어갈 만한 거리)


def best_alight(cand: Candidate, ctx: SubwayCtx | None, dest: tuple[float, float]) -> Candidate:
    """마지막 구간이 지하철이면, 같은 노선·같은 방향으로 지나는 역 가운데 목적지에 가장 빨리 닿는 역에서 내리게 바꾼다.

    서울시 경로 조회는 내릴 역을 하나만 준다 (2026-12-03 숭실대 → 서울고속버스터미널: 숭실대입구에서 타면 반포,
    남성에서 타면 고속터미널). 그래서 목적지에서 ALIGHT_SEARCH_M 안의 역마다
        열차 타는 시간(ride_sec) + 역 안 시간(access_sec) + 역 → 목적지 걷는 시간(곧은 거리로 어림, walk_sec)
    을 견줘 가장 작은 역을 고른다. 바깥을 부르지 않는다 — 고른 역의 걷는 길(TMAP)은 trip_api가 순위 위쪽 후보에만 받는다.
    노선 연결을 모르거나 더 나은 역이 없으면 그대로 돌려준다."""

    last = cand.legs[-1] if cand.legs else None
    if last is None or last.mode != "subway" or ctx is None or not ctx.net:
        return cand
    graph = ctx.net.adjacent.get(last.line) or {}
    path = subway.line_path(ctx.net, last.line, last.board_name, last.alight_name)
    if not path or len(path) < 2:
        return cand

    def cost(p: list[str], at: tuple[float, float]) -> float:
        ride, _ = subway.ride_sec(ctx.net, last.line, p)
        return ride + access_sec(ctx, last.line, p[-1]) + walk_sec(at[0], at[1], dest[0], dest[1])

    best, best_cost = None, cost(path, ctx.coords.find(last.line, path[-1]) or (last.alight_lat, last.alight_lng))
    for name in graph:
        if name in (path[0], path[-1]):
            continue
        at = ctx.coords.find(last.line, name)
        if at is None or distance_m(at[0], at[1], dest[0], dest[1]) > ALIGHT_SEARCH_M:
            continue
        p = subway.line_path(ctx.net, last.line, path[0], name)
        if not p or len(p) < 2 or p[1] != path[1]:   # 반대 방향(또는 다른 갈래로 먼저 갈라지는 역)
            continue
        c = cost(p, at)
        if c < best_cost:
            best, best_cost = (name, at, p), c
    if best is None:
        return cand
    name, at, p = best
    station_id = next((st for (sid, n), st in (ctx.net.id_of or {}).items() if n == name and line_of(sid) == last.line), "0")
    leg = last._replace(alight_id=station_id, alight_name=name, alight_lat=at[0], alight_lng=at[1], hops=len(p) - 1)
    return cand._replace(legs=cand.legs[:-1] + (leg,))


def subway_direction(ctx: SubwayCtx | None, leg: Leg) -> tuple[list[str] | None, str | None, list]:
    """이 구간의 (지나는 역들, 다음 역 이름, 그 방향으로 오는 열차들). 열차는 가장 먼저 오는 순서."""

    path = subway.line_path(ctx.net, leg.line, leg.board_name, leg.alight_name) if ctx else None
    nxt = path[1] if path and len(path) > 1 else None
    trains = []
    if ctx and nxt:
        sub_id = next((k for k, v in LINE_NAMES.items() if v == leg.line), None)
        for t in ctx.trains.get(normalize(leg.board_name), []):
            side = normalize(t.toward.replace(" 방면", "")) if t.toward else ""
            if (sub_id is None or t.subway_id == sub_id) and side and (side == nxt or nxt.startswith(side) or side.startswith(nxt)):
                # 방면이 같아도 종착역이 내릴 역 앞이거나 다른 갈래면 뺀다 (천호 → 둔촌동에 하남검단산행)
                if subway.passes_station(ctx.net, leg.line, leg.board_name, leg.alight_name, t.dest) is False:
                    continue
                trains.append(t)
    return path, nxt, sorted(trains, key=lambda t: (t.eta_lo, t.eta_hi))


def catch_train(trains: list, ready_sec: float) -> tuple[float, str | None, bool]:
    """ready_sec 뒤에 승강장에 서 있을 때 탈 수 있는 첫 열차: (오기까지, 열차 번호, 어림했는지).
    열차가 일찍 와서 문을 닫기 전(가장 이른 도착 + 문 열린 시간 − 여유)에 닿아야 탄다. 둘 다 놓치면 배차 간격으로 늘려 잡는다."""

    for tr in trains:
        if tr.leaves_by() - subway.SUBWAY_MARGIN_SEC >= ready_sec:
            return (tr.eta_lo + tr.eta_hi) / 2, tr.train_no, tr.code == subway.POS_CODE   # 위치로 어림한 열차면 어림
    if not trains:
        return ready_sec + SUBWAY_HEADWAY_SEC / 2, None, True
    gap = trains[1].eta_lo - trains[0].eta_lo if len(trains) > 1 else SUBWAY_HEADWAY_SEC
    gap = gap if gap > 60 else SUBWAY_HEADWAY_SEC
    t = (trains[-1].eta_lo + trains[-1].eta_hi) / 2
    while t + subway.DOOR_OPEN_SEC - subway.SUBWAY_MARGIN_SEC < ready_sec:
        t += gap
    return t, None, True


def subway_transfer_sec(ctx: SubwayCtx | None, prev: Leg, leg: Leg) -> float:
    """지하철에서 내려 다음 지하철 승강장까지. 같은 역이면 환승거리 자료로, 다른 역이면 나가서 걷고 다시 내려간다."""

    if normalize(prev.alight_name) == normalize(leg.board_name):
        t = find_transfer(ctx.transfers, prev.line, prev.alight_name, leg.line) if ctx else None
        return subway.transfer_sec(t.distance_m, "walk") if t else SUBWAY_TRANSFER_SEC
    return (access_sec(ctx, prev.line, prev.alight_name) + walk_sec(prev.alight_lat, prev.alight_lng, leg.board_lat,
                                                                     leg.board_lng) + access_sec(ctx, leg.line, leg.board_name))


def _path_points(ctx: SubwayCtx | None, line: str, path: list[str] | None, leg: Leg) -> list[list[float]]:
    """지도에 그릴 지하철 노선 선: 지나는 역들의 좌표. 모르는 역은 건너뛴다. 하나도 모르면 탈 역 → 내릴 역."""
    pts = []
    for name in path or []:
        p = ctx.coords.find(line, name) if ctx and ctx.coords else None
        if p:
            pts.append([round(p[0], 6), round(p[1], 6)])
    return pts if len(pts) >= 2 else [[leg.board_lat, leg.board_lng], [leg.alight_lat, leg.alight_lng]]


# ---------------------------------------------------------------- 후보 하나의 도착 시각
def plan(cand: Candidate, first: dict | None, arrivals_by_route: dict[str, list[dict] | None],
         dest: tuple[float, float], now: float, first_bus: Arrival | None = None,
         subway: SubwayCtx | None = None, walks: dict | None = None) -> dict:
    """후보 하나를 "지금 출발하면"으로 계산한다.

    first는 첫 구간의 탈 정류소에 대한 달릴지 말지 답(runornot_api.build_answer의 결과)이다.
    답에 따라 이번 버스(걸으세요·뛰세요·전속력·빠듯)나 다음 버스(놓침·어려움)를 탄다고 본다.
    first_bus를 주면 답과 상관없이 첫 구간은 그 버스를 탄다고 본다 (frontier가 버스마다 계산할 때).
    계산할 수 없으면(도착 예측이 없다) totalSec이 None이다.
    walks는 갈아타러 걷는 길·마지막에 걷는 길을 미리 구한 것이다 (seg_walk). 없으면 곧은 거리로 어림한다.
    """
    legs_out, estimated = [], False
    t = None            # 지금 계산 중인 시각(지금부터 몇 초 뒤). 버스에서 내린 시각이다
    for i, leg in enumerate(cand.legs):
        if leg.mode == "subway":
            out, t, guess, problem = _plan_subway_leg(cand, i, leg, first, first_bus, t, subway, walks)
            legs_out.append(out)
            if t is None:
                return _result(cand, first, legs_out, None, True, problem=problem,
                               off_hours=bool(problem and problem.endswith("지금 운행하지 않아요")))
            estimated = estimated or guess
            continue
        items = arrivals_by_route.get(leg.route_id) or []
        board_seq = stop_order(items, leg.board_id)
        alight_seq = stop_order(items, leg.alight_id, after=board_seq) if board_seq is not None else None
        out = {"mode": "bus", "routeId": leg.route_id, "routeName": leg.route_name,
               "board": {"id": leg.board_id, "name": leg.board_name, "lat": leg.board_lat, "lng": leg.board_lng, "seq": board_seq},
               "alight": {"id": leg.alight_id, "name": leg.alight_name, "lat": leg.alight_lat, "lng": leg.alight_lng,
                          "seq": alight_seq},
               "boardInSec": None, "alightInSec": None, "walkToSec": None, "waitSec": None, "estimated": False,
               "busSource": None,       # 탈 버스가 어디서 나왔나: live·behind(실제 차량) / headway·waiting(실제 차가 아님)
               "walkCrossings": None,   # 갈아타러 걷는 길의 횡단보도 표시 (미리 구했을 때만)
               "walkPath": None}        # 갈아타러 걷는 길의 선 (미리 구했을 때만)
        legs_out.append(out)
        if board_seq is None or alight_seq is None:
            return _result(cand, first, legs_out, None, True)

        coming = coming_buses(items, leg.board_id, board_seq, now)
        etas = vehicle_etas(items, now)
        # 내 정류소의 두 대를 놓칠 때 탈 셋째 이후 버스 (앞 정류소들의 예측에서)
        # 구간마다 지금 걸리는 시간 (노선 전체 가운데 값 하나보다 정확하다: 2026-12-03 13개 노선 188건, 오차 가운데 188초 → 42초)
        pace = stop_pace(etas)
        behind = buses_behind(etas, board_seq, pace, {a.veh_id for a in coming})
        # 오고 있는 버스가 없을 때: 안내가 "출발대기"면 배차 간격으로 어림한다 (마을버스). 아니면 None
        wait = None if coming else waiting_estimate(items, leg.board_id, board_seq, now, sec_per_stop(etas),
                                                    DEFAULT_HEADWAY_SEC)
        if not coming and wait is None and off_hours(items, leg.board_id, board_seq):
            # 운행 시간이 아니다 (2026-12-03 새벽A504: 낮에는 모든 정류소가 "운행종료"). 이 경로는 탈 수 없다
            return _result(cand, first, legs_out, None, True, problem=f"{leg.route_name}번은 지금 운행하지 않아요",
                           off_hours=True)
        if i == 0:
            if first is None or first.get("answer") in (None, "far") or not first.get("mySec"):
                return _result(cand, first, legs_out, None, True)
            walk_to = first["mySec"]["walk"]
            if not coming:
                if wait is None or first_bus is not None:
                    return _result(cand, first, legs_out, None, True)
                board_at, veh, guess = catch_waiting(wait, walk_to), None, True
                out["busSource"] = "waiting"
            elif first_bus is not None:
                # frontier가 버스마다 계산할 때. first의 답은 다른 노선(cands[0]) 것일 수 있어 "unknown"이어도 이 버스로 센다
                board_at, veh, guess = first_bus.eta_sec, first_bus.veh_id, False
            elif first.get("answer") == "unknown":
                return _result(cand, first, legs_out, None, True)
            elif first["answer"] in CATCHES:
                board_at, veh, guess = coming[0].eta_sec, coming[0].veh_id, False
            else:
                # 이번 버스는 놓친다. 걸어가서 탈 수 있는 다음 버스. (놓친다는 답이면 이번 버스는 여기서 걸러진다)
                board_at, veh, guess = catch_after(coming, walk_to, behind)
            out["walkToSec"] = round(paced_walk(first["mySec"], board_at))
        else:
            if not coming and wait is None:
                # 갈아탈 노선에 지금 오고 있는 버스가 없고 "출발대기"도 아니다. 새벽처럼 지금은 다니지 않는 노선일 수 있다.
                # 배차 간격으로 어림하면 다니지도 않는 버스를 기다리는 경로가 맨 위에 올 수 있어서, 계산하지 않는다.
                return _result(cand, first, legs_out, None, True, problem=f"갈아탈 {leg.route_name}번 버스 정보가 없어요")
            prev = cand.legs[i - 1]
            walk_to, marks = (0.0, None) if prev.alight_id == leg.board_id else seg_walk(
                walks, prev.alight_lat, prev.alight_lng, leg.board_lat, leg.board_lng)
            out["walkCrossings"] = marks
            out["walkPath"] = seg_path(walks, prev.alight_lat, prev.alight_lng, leg.board_lat, leg.board_lng)
            if prev.mode == "subway":   # 지하철에서 내려 땅 위로 올라오는 시간
                walk_to += access_sec(subway, prev.line, prev.alight_name)
            if coming:
                board_at, veh, guess = catch_after(coming, t + walk_to, behind)
            else:
                board_at, veh, guess = catch_waiting(wait, t + walk_to), None, True
                out["busSource"] = "waiting"
            out["walkToSec"] = round(walk_to)
            out["waitSec"] = round(max(0.0, board_at - (t + walk_to)))

        if out["busSource"] is None:
            # live: 내 정류소 도착 예측의 차, behind: 앞 정류소에 보이는 실제 차(시간은 이어 잡음), headway: 보이는 차가 없어 배차 간격으로 친 차
            out["busSource"] = "headway" if veh is None else ("behind" if guess else "live")
        alight_at, guess2 = reach_sec(etas, veh, alight_seq, board_seq, board_at, pace)
        out["boardInSec"], out["alightInSec"] = round(board_at), round(alight_at)
        out["estimated"] = guess or guess2
        estimated = estimated or out["estimated"]
        t = alight_at

    last = cand.legs[-1]
    end_walk, end_marks = seg_walk(walks, last.alight_lat, last.alight_lng, dest[0], dest[1])
    if last.mode == "subway":
        end_walk += access_sec(subway, last.line, last.alight_name)
    return _result(cand, first, legs_out, t + end_walk, estimated, end_walk, end_crossings=end_marks,
                   end_path=seg_path(walks, last.alight_lat, last.alight_lng, dest[0], dest[1]))


def _plan_subway_leg(cand: Candidate, i: int, leg: Leg, first: dict | None, first_bus, t: float | None,
                     ctx: SubwayCtx | None, walks: dict | None = None) -> tuple[dict, float | None, bool, str | None]:
    """지하철 구간 하나: (화면에 줄 구간, 내린 시각 또는 None, 어림했는지, 못 한 까닭)."""

    path, nxt, trains = subway_direction(ctx, leg)
    toward = f"{nxt} 방면" if nxt else ""
    out = {"mode": "subway", "routeId": leg.route_id, "routeName": leg.route_name, "line": leg.line, "toward": toward,
           "board": {"id": leg.board_id, "name": leg.board_name, "lat": leg.board_lat, "lng": leg.board_lng, "seq": None},
           "alight": {"id": leg.alight_id, "name": leg.alight_name, "lat": leg.alight_lat, "lng": leg.alight_lng, "seq": None},
           "stations": path or [], "path": _path_points(ctx, leg.line, path, leg), "hops": leg.hops,
           "boardInSec": None, "alightInSec": None, "walkToSec": None, "waitSec": None, "estimated": False, "trainNo": None,
           # 내린 역의 승강장에서 땅 위로 나오는 시간. 지하철에서 내려 버스로 갈아탈 때 화면이 "건물 나오는 시간"에 더한다
           "exitSec": round(access_sec(ctx, leg.line, leg.alight_name)) if ctx else None,
           "walkCrossings": None, "walkPath": None}
    if ctx is None:
        return out, None, True, "지하철 정보를 쓸 수 없어요"
    if ctx.off_hours_check and not trains and normalize(leg.board_name) in ctx.trains:
        # 새벽: 이 역에서 이 방향으로 오는 열차가 없다 = 막차가 지났다. 배차 간격으로 어림하면 다니지 않는 열차를 타는 경로가 1등이 된다
        return out, None, True, f"{subway_route_name(leg.line)}은 지금 운행하지 않아요"
    if i == 0:
        if first is None or first.get("answer") in (None, "unknown", "far"):
            return out, None, True, None
        walk_to = first["mySec"]["walk"]          # 승강장까지 (역 안 포함)
        if first_bus is not None:
            board_at, train, guess = first_bus.eta_sec, first_bus.veh_id, False
        elif first["answer"] in CATCHES and trains:
            board_at, train, guess = ((trains[0].eta_lo + trains[0].eta_hi) / 2, trains[0].train_no,
                                      trains[0].code == subway.POS_CODE)
        else:
            board_at, train, guess = catch_train(trains, walk_to)
        out["walkToSec"] = round(paced_walk(first["mySec"], board_at))
    else:
        prev = cand.legs[i - 1]
        if prev.mode == "subway":
            walk_to = subway_transfer_sec(ctx, prev, leg)
        else:
            ground, marks = seg_walk(walks, prev.alight_lat, prev.alight_lng, leg.board_lat, leg.board_lng)
            walk_to = ground + access_sec(ctx, leg.line, leg.board_name)
            out["walkCrossings"] = marks
            out["walkPath"] = seg_path(walks, prev.alight_lat, prev.alight_lng, leg.board_lat, leg.board_lng)
        board_at, train, guess = catch_train(trains, t + walk_to)
        out["walkToSec"] = round(walk_to)
        out["waitSec"] = round(max(0.0, board_at - (t + walk_to)))
    ride, guess2 = subway.ride_sec(ctx.net, leg.line, path, leg.hops)
    alight_at = board_at + ride
    out.update(boardInSec=round(board_at), alightInSec=round(alight_at), estimated=guess or guess2, trainNo=train)
    return out, alight_at, guess or guess2, None


def _static_leg(leg: Leg) -> dict:
    """시간을 계산하지 못한 구간: 노선·탈 곳·내릴 곳만 (계산한 구간과 같은 모양, 시간은 모두 None)."""
    out = {"mode": leg.mode, "routeId": leg.route_id, "routeName": leg.route_name,
           "board": {"id": leg.board_id, "name": leg.board_name, "lat": leg.board_lat, "lng": leg.board_lng, "seq": None},
           "alight": {"id": leg.alight_id, "name": leg.alight_name, "lat": leg.alight_lat, "lng": leg.alight_lng, "seq": None},
           "boardInSec": None, "alightInSec": None, "walkToSec": None, "waitSec": None, "estimated": True,
           "walkCrossings": None, "walkPath": None}
    if leg.mode == "subway":
        out.update(line=leg.line, toward="", stations=[], path=_path_points(None, leg.line, None, leg), hops=leg.hops,
                   trainNo=None, exitSec=None)
    else:
        out["busSource"] = None
    return out


def _result(cand: Candidate, first: dict | None, legs: list, total: float | None, estimated: bool,
            end_walk: float | None = None, problem: str | None = None, end_crossings: list | None = None,
            end_path: list | None = None, off_hours: bool = False) -> dict:
    # 중간에 계산을 멈춘 후보도 뒤 구간을 다 보여 준다. 안 그러면 "742 → 360"이 "742"만으로 보이고(갈아타기 없음),
    # 그 후보로 안내하면 갈아탈 곳에서 끝나며, rank가 742 직행과 하나로 합친다 (2026-12-04 버그 점검)
    legs = list(legs) + [_static_leg(l) for l in cand.legs[len(legs):]]
    return {
        "problem": problem,            # 계산하지 못한 까닭 (화면에 그대로 쓴다). 없으면 None
        "offHours": off_hours,         # 탈 버스가 지금 운행 시간이 아니다 (도착 안내가 "운행종료"). rank가 뺀다
        "totalSec": None if total is None else round(total),     # 지금부터 목적지에 닿기까지(초). 모르면 None
        "estimated": estimated,        # 늘려 잡은 값이 들어 있는가 (도착 예측에 그 버스가 없었다)
        "apiMinutes": cand.api_min,    # 서울시가 준 소요 시간(분). 버스가 바로 온다고 보고 낸 값이다
        "distanceM": round(cand.distance_m),
        "endWalkSec": None if end_walk is None else round(end_walk),
        "endCrossings": end_crossings,
        "endPath": end_path,            # 마지막에 걷는 길의 선 (미리 구했을 때만)  # 마지막에 걷는 길의 횡단보도 표시 (미리 구했을 때만)
        "first": first,                # 첫 버스에 대한 달릴지 말지 답 (headline, detail, ...)
        "legs": legs,
        # 실제 차가 아닌 버스(배차 간격·출발대기)를 타는 구간 번호들. 그 시각에 차가 안 올 수 있다 → rank가 미루고 화면이 알린다
        "unsureLegs": [k for k, leg in enumerate(legs) if leg.get("busSource") in ("headway", "waiting")],
    }


def rank(plans: list[dict]) -> list[dict]:
    """도착이 빠른 순서로. 계산하지 못한 후보는 뒤에, 서울시의 소요 시간 순서로 둔다.
    실제 차가 아닌 버스를 타는 후보(unsureLegs)는 실제 차만 타는 후보들 뒤에 둔다 (2026-12-03 "실제로 버스가 와야 의미가 있다").
    노선의 도착 예측에는 지금 다니는 차가 모두 나온다(위치 자료와 대 봄). 그래서 보이는 차로 못 타면 그 버스는 아직 차고지에 있고,
    언제 나올지 아는 자료가 없다. 몇 분을 더해 견주지 않는다.

    타는 노선 번호가 같은 후보(내리는 정류소만 다르거나, 같은 번호의 다른 노선 ID)는 가장 빠른 하나만 남긴다.
    화면에서 똑같아 보이기 때문이다.
    """
    ordered = sorted(plans, key=lambda p: (p["totalSec"] is None, bool(p.get("unsureLegs")),
                                           p["totalSec"] if p["totalSec"] is not None else p["apiMinutes"] * 60))
    # 지금 운행하지 않는 버스를 타는 경로는 뺀다. 다 그렇다면 왜 없는지 보이게 남긴다
    running = [p for p in ordered if not p.get("offHours")]
    ordered = running or ordered
    seen, out = set(), []
    for p in ordered:
        key = tuple(leg["routeName"] for leg in p["legs"])   # 노선 ID가 달라도 번호가 같으면 같아 보인다
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


# ---------------------------------------------------------------- 같은 정류소의 프런티어
def frontier(cands: list[Candidate], stop_id: str, first: dict | None,
             arrivals_by_route: dict[str, list[dict] | None], dest: tuple[float, float], now: float,
             subway: SubwayCtx | None = None, walks: dict | None = None) -> list[dict]:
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
    at_stop = bool((first or {}).get("atStop"))   # 이미 정류소에 있다 (runornot_api.build_answer)
    out, seen = [], set()
    for cand in cands:
        leg = cand.legs[0]
        if leg.board_id != stop_id or leg.mode != "bus":
            continue
        items = arrivals_by_route.get(leg.route_id) or []
        seq = stop_order(items, stop_id)
        if seq is None:
            continue
        for bus in coming_buses(items, stop_id, seq, now):
            answer = runornot.decide(bus.eta_sec, my, in_last_section=bus.in_last_section, at_stop=at_stop)
            if answer not in CATCHES:
                continue
            p = plan(cand, first, arrivals_by_route, dest, now, first_bus=bus, subway=subway, walks=walks)
            if p["totalSec"] is None:
                continue
            out.append({**p, "answer": answer, "headline": runornot.headline(answer, at_stop), "busEtaSec": round(bus.eta_sec),
                        "vehId": bus.veh_id, "routeName": leg.route_name})
    out.sort(key=lambda e: (bool(e.get("unsureLegs")), e["totalSec"]))   # rank와 같이: 실제 오는 차만 타는 경로 먼저
    kept = []
    for e in out:
        if e["vehId"] not in seen:
            seen.add(e["vehId"])
            kept.append(e)
    return kept[:MAX_FRONTIER]


def subway_frontier(cands: list[Candidate], stop_id: str, first: dict | None, ctx: SubwayCtx | None,
                    arrivals_by_route: dict, dest: tuple[float, float], now: float,
                    walks: dict | None = None) -> tuple[list[dict], list[dict]]:
    """첫 구간이 지하철일 때의 프런티어와 놓친 열차들. frontier()·missed_at()과 같은 모양이다 (vehId는 열차 번호).

    그 역에서 타는 후보마다, 그 방향으로 오는 열차 한 대 한 대를 "목적지에 닿는 시각"으로 줄 세운다.
    지금 가도 못 타는 열차(전속력으로도 문이 닫힌다)는 놓친 열차로 따로 돌려준다.
    """

    my = (first or {}).get("mySec")
    if not my or ctx is None:
        return [], []
    out, missed, seen = [], [], set()
    for cand in cands:
        leg = cand.legs[0]
        if leg.mode != "subway" or leg.board_id != stop_id:
            continue
        _, nxt, trains = subway_direction(ctx, leg)
        for tr in trains:
            answer = subway.decide(my, [tr])[0]
            if answer == "miss":
                if tr.train_no not in seen:
                    seen.add(tr.train_no)
                    missed.append({"vehId": tr.train_no, "routeId": leg.route_id, "routeName": leg.route_name,
                                   "mode": "subway", "toward": tr.toward, "busEtaSec": round((tr.eta_lo + tr.eta_hi) / 2)})
                continue
            p = plan(cand, first, arrivals_by_route, dest, now, first_bus=Catch((tr.eta_lo + tr.eta_hi) / 2, tr.train_no),
                     subway=ctx, walks=walks)
            if p["totalSec"] is None:
                continue
            out.append({**p, "answer": answer, "headline": subway.headline(answer),
                        "busEtaSec": round((tr.eta_lo + tr.eta_hi) / 2), "vehId": tr.train_no,
                        "routeName": leg.route_name, "mode": "subway", "toward": tr.toward})
    out.sort(key=lambda e: (bool(e.get("unsureLegs")), e["totalSec"]))   # rank와 같이: 실제 오는 차만 타는 경로 먼저
    kept, seen_train = [], set()
    for e in out:
        if e["vehId"] not in seen_train:
            seen_train.add(e["vehId"])
            kept.append(e)
    return kept[:MAX_FRONTIER], sorted(missed, key=lambda m: m["busEtaSec"])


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
            answer = runornot.decide(bus.eta_sec, my, in_last_section=bus.in_last_section,
                                     at_stop=bool((first or {}).get("atStop")))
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
    지금 구간마다 걸리는 시간(stop_pace, 모르는 구간은 정류소 수 × sec_per_stop)으로 늘려 잡고 estimated를 켠다.
    버스가 이미 지난 정류소는 뺀다(그 버스가 나온 가장 가까운 정류소보다 앞인 것).
    그 버스가 어디에도 안 나오면(자료가 끊겼다) 시간 없이 정류소만 돌려준다.

    돌려주는 것 {"alightSeq": 20, "stops": [{"seq", "id", "name", "etaSec", "estimated"}, ...], "prev": {"seq", "id", "name"}}
    prev: 버스가 마지막으로 지난 정류소(탄 정류소일 수도 있다). 화면이 "지금 prev와 stops[0] 사이"를 띄운다 (2026-12-05).
    버스가 어디에도 안 나오면 None.
    """
    alight_seq = stop_order(items, alight_id, after=board_seq)
    if alight_seq is None:
        return {"alightSeq": None, "stops": []}
    rows = {}
    for it in items or []:
        seq = _num(it.get("staOrd")) if isinstance(it, dict) else None
        if seq is not None and board_seq <= seq <= alight_seq:
            rows[int(seq)] = it
    etas = vehicle_etas(items, now)
    mine = etas.get(str(veh_id), [])
    pace = stop_pace(etas)
    first_seen = mine[0][0] if mine else None
    stops, prev = [], None
    for seq in sorted(rows):
        if seq == board_seq or (first_seen is not None and seq < first_seen):
            if first_seen is not None and seq < first_seen:
                it = rows[seq]   # 이미 지났다. 가장 늦게 지난 것만 기억한다
                prev = {"seq": seq, "id": str(it.get("stId") or ""), "name": str(it.get("stNm") or "")}
            continue
        it = rows[seq]
        eta, guess = None, False
        if mine:
            known = [e for s, e in mine if s == seq]
            if known:
                eta = known[0]
            else:
                before = [(s, e) for s, e in mine if s < seq]
                base_seq, base_sec = before[-1] if before else mine[0]
                eta, guess = base_sec + _travel(pace, base_seq, seq), True
        stops.append({"seq": seq, "id": str(it.get("stId") or ""), "name": str(it.get("stNm") or ""),
                      "etaSec": None if eta is None else round(eta), "estimated": guess})
    return {"alightSeq": alight_seq, "stops": stops, "prev": prev}
