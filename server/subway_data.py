"""지하철 계산에 쓰는 파일 자료를 읽는다. (달릴지 말지 — 지하철)

    load_depths()      역 깊이        서울교통공사_역사심도정보 (1~8호선, 승강장 깊이 m)
    load_transfers()   환승 거리      서울교통공사_환승역거리 소요시간 정보 (환승역 145곳)
    load_stations()    역 좌표        T Data "지하철 출입구 정보 및 주변정류장 정보"(tnSubwayEntrc.csv)
    find_depth()       역 이름으로 깊이를 찾는다 (API의 "숭실대입구(살피재)"와 파일의 "숭실대"를 잇는다)
    line_of()          실시간 API의 노선 ID(subwayId, 예 "1007")를 파일의 호선("7")으로
    load_network()     노선 연결(갈래길 포함)과 역 이름 ↔ 역 ID. 열차의 다음 역·방면을 정하는 데 쓴다
                         서울교통공사_역간거리 및 소요시간(1~8호선, 노선 순서) + 서울시 지하철역 정보(역 번호 FR_CODE)

이 파일은 읽기만 한다. 파일은 저장소에 넣지 않는다(공공데이터포털·T Data에서 받는다. README 참고).
파일 두 개(깊이·환승)는 cp949, 역 좌표 파일은 UTF-8(BOM, 칸마다 BOM이 섞여 있다)로 온다. 둘 다 받아 준다.
"""
import csv
import math
import re
from pathlib import Path
from typing import NamedTuple

# 실시간 API의 노선 ID → 호선 이름 (서울 열린데이터광장 지하철 실시간 API의 subwayId)
LINE_NAMES = {
    "1001": "1", "1002": "2", "1003": "3", "1004": "4", "1005": "5", "1006": "6", "1007": "7", "1008": "8",
    "1009": "9", "1063": "경의중앙", "1065": "공항철도", "1067": "경춘", "1075": "수인분당", "1077": "신분당",
    "1092": "우이신설", "1093": "서해", "1081": "경강", "1032": "GTX-A",
}


class Depth(NamedTuple):
    line: str        # 호선 ("7")
    name: str        # 파일의 역 이름 ("숭실대")
    floors: str      # 승강장 층 ("B6")
    depth_m: float   # 승강장 깊이(m). 땅에서 승강장 바닥까지


class Transfer(NamedTuple):
    line: str        # 환승 시작 호선 ("1")
    name: str        # 환승역 ("서울역")
    to_line: str     # 갈아탈 노선 ("4호선")
    distance_m: float
    official_sec: float  # 파일의 환승 소요시간(초). 1.2 m/s로 나눈 값이다


def line_of(subway_id: str) -> str | None:
    return LINE_NAMES.get(str(subway_id).strip())


def normalize(name: str) -> str:
    """역 이름을 견주기 좋게: 괄호 부분과 끝의 "역", 띄어쓰기를 뺀다. "숭실대입구(살피재)" → "숭실대입구" """
    text = re.sub(r"\(.*?\)|\[.*?\]", "", str(name or ""))
    text = re.sub(r"\s+", "", text)
    return text[:-1] if text.endswith("역") and len(text) > 1 else text


def _read_rows(path) -> list[dict]:
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "cp949"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError(f"읽을 수 없는 글자 코드: {path}")
    rows = list(csv.DictReader(text.splitlines()))
    # 칸 이름과 값에 BOM(﻿)이 섞여 오는 파일이 있다
    return [{k.replace("﻿", "").strip(): (v or "").replace("﻿", "").strip() for k, v in r.items() if k} for r in rows]


def _num(text) -> float | None:
    try:
        value = float(str(text).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _need(rows: list[dict], columns: tuple[str, ...], path) -> None:
    if rows and not all(c in rows[0] for c in columns):
        raise ValueError(f"{path}에 필요한 칸이 없다: {columns}")


def load_depths(path) -> list[Depth]:
    rows = _read_rows(path)
    _need(rows, ("호선", "역명", "정거장깊이"), path)
    out = []
    for r in rows:
        depth = _num(r.get("정거장깊이"))
        if depth is None or depth < 0:
            continue
        out.append(Depth(r["호선"], r["역명"], r.get("층수", ""), depth))
    return out


def find_depth(depths: list[Depth], line: str | None, name: str) -> Depth | None:
    """그 호선에서 이름이 같은 역. 없으면 파일의 이름이 앞부분에 들어맞는 역이 하나뿐일 때 그 역.
    (파일은 "숭실대", API는 "숭실대입구(살피재)"처럼 줄여 쓴 이름이 있다)"""
    if line is None:
        return None
    want = normalize(name)
    same_line = [d for d in depths if d.line == line]
    exact = [d for d in same_line if normalize(d.name) == want]
    if exact:
        return exact[0]
    prefix = [d for d in same_line if normalize(d.name) and want.startswith(normalize(d.name))]
    return prefix[0] if len(prefix) == 1 else None


def load_transfers(path) -> list[Transfer]:
    rows = _read_rows(path)
    _need(rows, ("호선", "환승역명", "환승노선", "환승거리", "환승소요시간"), path)
    out = []
    for r in rows:
        dist = _num(r.get("환승거리"))
        mm, _, ss = (r.get("환승소요시간") or "").partition(":")
        sec = (_num(mm) or 0) * 60 + (_num(ss) or 0) if ss else None
        if dist is None:
            continue
        out.append(Transfer(r["호선"], r["환승역명"], r["환승노선"], dist, sec if sec is not None else dist / 1.2))
    return out


def find_transfer(transfers: list[Transfer], line: str, name: str, to_line: str) -> Transfer | None:
    """line호선의 name역에서 to_line으로 갈아타는 줄. to_line은 "4" 또는 "4호선" 어느 쪽이든 된다."""
    want, goal = normalize(name), str(to_line).replace("호선", "").strip()
    for t in transfers:
        if t.line == line and normalize(t.name) == want and t.to_line.replace("호선", "").strip() == goal:
            return t
    return None


# ---------------------------------------------------------------- 역 좌표
# tnSubwayEntrc.csv의 "지하철역X좌표·Y좌표"는 평면 좌표(TM)다. 원점 북위 38°·동경 127°, 가짜 동·북 200,000·500,000 m.
# GRS80 타원체로 위경도로 바꾼다(EPSG:5181과 같은 정의).
# 주의: 이 칸은 이름과 달리 같은 역 안에서도 줄마다 값이 다르다(출구 근처 정류장 쪽 자리로 보인다).
# 그래서 역마다 평균을 낸다. 숭실대입구역은 TMAP의 역 좌표에서 약 100 m 떨어졌다(2026-12-02 확인).
# 노선 지도의 열차 마커에는 충분하지만, 걷는 거리 계산에는 쓰지 않는다(그건 TMAP의 출구 좌표로).
def tm_to_wgs84(x: float, y: float) -> tuple[float, float]:
    a, f = 6378137.0, 1 / 298.257222101
    lat0, lon0, k0, fe, fn = math.radians(38.0), math.radians(127.0), 1.0, 200000.0, 500000.0
    e2 = f * (2 - f)
    ep2 = e2 / (1 - e2)

    def arc(phi):
        return a * ((1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256) * phi
                    - (3 * e2 / 8 + 3 * e2**2 / 32 + 45 * e2**3 / 1024) * math.sin(2 * phi)
                    + (15 * e2**2 / 256 + 45 * e2**3 / 1024) * math.sin(4 * phi)
                    - (35 * e2**3 / 3072) * math.sin(6 * phi))

    mu = (arc(lat0) + (y - fn) / k0) / (a * (1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256))
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    p1 = (mu + (3 * e1 / 2 - 27 * e1**3 / 32) * math.sin(2 * mu) + (21 * e1**2 / 16 - 55 * e1**4 / 32) * math.sin(4 * mu)
          + (151 * e1**3 / 96) * math.sin(6 * mu) + (1097 * e1**4 / 512) * math.sin(8 * mu))
    c1, t1 = ep2 * math.cos(p1) ** 2, math.tan(p1) ** 2
    n1 = a / math.sqrt(1 - e2 * math.sin(p1) ** 2)
    r1 = a * (1 - e2) / (1 - e2 * math.sin(p1) ** 2) ** 1.5
    d = (x - fe) / (n1 * k0)
    lat = p1 - (n1 * math.tan(p1) / r1) * (d**2 / 2 - (5 + 3 * t1 + 10 * c1 - 4 * c1**2 - 9 * ep2) * d**4 / 24
                                           + (61 + 90 * t1 + 298 * c1 + 45 * t1**2 - 252 * ep2 - 3 * c1**2) * d**6 / 720)
    lon = lon0 + (d - (1 + 2 * t1 + c1) * d**3 / 6
                  + (5 - 2 * c1 + 28 * t1 - 3 * c1**2 + 8 * ep2 + 24 * t1**2) * d**5 / 120) / math.cos(p1)
    return math.degrees(lat), math.degrees(lon)


# ---------------------------------------------------------------- 노선 연결
# 서울시 지하철역 정보(SearchSTNBySubwayLineInfo)의 호선 이름 → 실시간 API의 노선 ID
LINE_IDS = {
    "01호선": "1001", "02호선": "1002", "03호선": "1003", "04호선": "1004", "05호선": "1005", "06호선": "1006",
    "07호선": "1007", "08호선": "1008", "09호선": "1009", "경의선": "1063", "공항철도": "1065", "경춘선": "1067",
    "수인분당선": "1075", "신분당선": "1077", "우이신설경전철": "1092", "서해선": "1093", "경강선": "1081", "GTX-A": "1032",
}
# 역간거리 파일은 노선 순서대로 역을 적고, 갈래(지선)는 본선 뒤에 이어 적는다. 갈래의 첫 역은 바로 앞 줄이 아니라
# 이 역에서 갈라진다 (파일의 2호선·5호선을 보고 정했다. 2026-12-02)
BRANCH_STARTS = {
    ("2", "용답"): "성수",     # 성수지선: 성수 – 용답 – 신답 – 용두 – 신설동
    ("2", "도림천"): "신도림",  # 신정지선: 신도림 – 도림천 – 양천구청 – 신정네거리 – 까치산
    ("5", "둔촌동"): "강동",    # 마천 갈래: 강동 – 둔촌동 – … – 마천 (본선은 강동 – 길동 – … – 하남검단산)
}
# 2호선 본선은 고리다(시청 → … → 충정로 → 시청). 파일 순서가 외선순환(시계 방향)과 같다.
LOOP_LINES = {"2": "시청"}


def station_id(subway_id: str, fr_code: str) -> str | None:
    """역 번호(FR_CODE)로 실시간 API의 역 ID를 만든다. 2026-12-02 역 좌표 파일의 ID와 견줘 확인한 규칙:
        "738"   → 1007000738      "211-1" → 1002002111 (지선)      "P549" → 1005080549 (P로 시작하는 번호)
    다른 글자(K·A·D·S·X)로 시작하는 번호는 규칙을 몰라 None."""
    m = re.fullmatch(r"([A-Z]?)(\d+)(?:-(\d+))?", str(fr_code).strip())
    if not m or not subway_id:
        return None
    letter, num, sub = m.groups()
    body = num + (sub or "")
    if letter == "P":
        return f"{subway_id}08{body.zfill(4)}"
    if letter:
        return None
    return f"{subway_id}{body.zfill(6)}"


class Network(NamedTuple):
    adjacent: dict[str, dict[str, set[str]]]   # 호선("2") → 역 이름 → 이웃 역 이름들 (이름은 normalize한 것)
    order: dict[str, list[str]]                # 호선 → 파일의 역 순서 (고리 방향을 정할 때)
    id_of: dict[tuple[str, str], str]          # (노선 ID "1007", 역 이름) → 역 ID
    name_of: dict[str, str]                    # 역 ID → 역 이름
    seconds: dict | None = None                # (호선, 역, 이웃 역) → 열차가 그 사이를 가는 초 (segment_sec)


# 열차가 역 사이를 가는 시간. 서울교통공사 파일은 "소요시간"(다음 역 도착까지 표준 운행시간, 정차 시간 빠짐)을 주고,
# 국가철도공단 파일은 거리(km)만 준다. 거리만 있으면 이 속도로 나눈다(서울 지하철 표정속도 약 33 km/h, 정차 포함).
TRAIN_KMH = 33.0
DWELL_SEC = 30.0          # 역마다 서는 시간. 시간표의 도착·출발 차이 (subway.DOOR_OPEN_SEC의 근거와 같다)
DEFAULT_SEGMENT_SEC = 120.0  # 두 역 사이 시간을 모를 때


def _mmss(text) -> float | None:
    mm, _, ss = str(text or "").partition(":")
    a, b = _num(mm), _num(ss)
    return None if a is None or b is None else a * 60 + b


def segment_sec(net: "Network", line: str, a: str, b: str) -> float:
    """이웃한 두 역 사이를 열차로 가는 초 (서 있는 시간 포함)."""
    sec = (net.seconds or {}).get((line, a, b))
    return sec if sec is not None else DEFAULT_SEGMENT_SEC


def line_key_of(route_name: str) -> str | None:
    """국가철도공단 역간거리 파일의 "선명"을 노선 열쇠(LINE_NAMES의 값)로. "1호선(경인선)" → "1", "수인분당" → "수인분당"."""
    text = str(route_name or "").strip()
    m = re.match(r"(\d)호선", text)
    if m:
        return m.group(1)
    for key in LINE_NAMES.values():
        if not key[0].isdigit() and (text.startswith(key) or key.startswith(text.replace("선", ""))):
            return key
    return None


def _add_railway_orders(paths, adjacent, order, seconds=None) -> None:
    """국가철도공단_<노선>_역간거리 파일들. 운행 계통(선명)마다 처음부터 끝까지의 역 순서를 따로 적는다.
        1호선(경인선): 연천 … 구로 구일 … 인천 / 1호선(광명선): 연천 … 구로 가산디지털단지 … 광명 / 1호선(서동탄선) …
    계통마다 이웃한 두 역을 이으면, 계통들이 겹친 곳은 하나로 합쳐지고 갈라지는 곳(구로·금천구청·병점)은 갈래가 된다."""
    for path in paths:
        rows = _read_rows(path)
        _need(rows, ("선명", "역명"), path)
        previous: dict[str, str] = {}
        for r in rows:
            route, name = r.get("선명", ""), normalize(r.get("역명", ""))
            line = line_key_of(route)
            if not line or not name:
                continue
            graph = adjacent.setdefault(line, {})
            graph.setdefault(name, set())
            seq = order.setdefault(line, [])
            if name not in seq:
                seq.append(name)
            before = previous.get(route)
            if before and before != name:
                graph[name].add(before)
                graph[before].add(name)
                km = _num(r.get("역간거리"))
                if seconds is not None and km is not None and km > 0 and (line, before, name) not in seconds:
                    sec = km / TRAIN_KMH * 3600
                    seconds[(line, before, name)] = seconds[(line, name, before)] = sec
            previous[route] = name


def load_network(order_path, line_info_path, railway_paths=()) -> Network:
    """노선 연결과 역 이름 ↔ 역 ID.

    order_path:     서울교통공사_역간거리 및 소요시간 CSV (연번, 호선, 역명, …) — 1~8호선의 서울교통공사 구간
    line_info_path: 서울시 지하철역 정보(SearchSTNBySubwayLineInfo)의 row를 JSON 목록으로 저장한 파일
                    [{"STATION_NM", "LINE_NUM", "FR_CODE", "STATION_CD"}, ...]
    railway_paths:  국가철도공단_<노선>_역간거리 CSV들 (선명, 역명, …) — 1호선 코레일 구간·수인분당선 등
    """
    import json

    rows = _read_rows(order_path)
    _need(rows, ("호선", "역명"), order_path)
    adjacent: dict[str, dict[str, set[str]]] = {}
    order: dict[str, list[str]] = {}
    seconds: dict = {}
    previous: dict[str, str] = {}
    for r in rows:
        line, name = r.get("호선", ""), normalize(r.get("역명", ""))
        if not line or not name:
            continue  # 파일에 이름이 빈 줄이 있다(4호선)
        graph = adjacent.setdefault(line, {})
        graph.setdefault(name, set())
        order.setdefault(line, []).append(name)
        before = BRANCH_STARTS.get((line, name), previous.get(line))
        if before and before != name:
            graph[name].add(before)
            graph.setdefault(before, set()).add(name)
            run = _mmss(r.get("소요시간"))
            if run is not None and run > 0:
                seconds[(line, before, name)] = seconds[(line, name, before)] = run + DWELL_SEC
        previous[line] = name
    _add_railway_orders(railway_paths, adjacent, order, seconds)
    info = json.loads(Path(line_info_path).read_text(encoding="utf-8"))
    id_of, name_of = {}, {}
    for r in info if isinstance(info, list) else []:
        sub = LINE_IDS.get(str(r.get("LINE_NUM", "")))
        sid = station_id(sub, r.get("FR_CODE", "")) if sub else None
        if sid:
            nm = normalize(r.get("STATION_NM", ""))
            id_of[(sub, nm)] = sid
            name_of[sid] = nm
    return Network(adjacent, order, id_of, name_of, seconds)


# ---------------------------------------------------------------- 역 좌표 (표준데이터)
# 전국도시철도역사정보표준데이터(국가철도공단, 레일포털 파일 id=32)의 "노선명" → 노선 열쇠(LINE_NAMES의 값).
# 코레일 구간은 철도 노선 이름으로 적혀 있다(경부선·경원선·경인선 = 1호선, 일산선 = 3호선 등). 수도권만 둔다.
STANDARD_LINES = {
    "1호선": "1", "경부선": "1", "경원선": "1", "경인선": "1", "장항선": "1",
    "2호선": "2", "3호선": "3", "일산선": "3", "4호선": "4", "안산과천선": "4", "진접선": "4",
    "5호선": "5", "6호선": "6", "7호선": "7", "도시철도 7호선": "7", "8호선": "8", "수도권 광역철도 8호선": "8",
    "서울 도시철도 9호선": "9", "수도권  도시철도 9호선": "9", "경의중앙선": "경의중앙", "분당선": "수인분당",
    "수인선": "수인분당", "신분당선": "신분당", "인천국제공항선": "공항철도", "경춘선": "경춘", "우이신설선": "우이신설",
    "경강선": "경강", "서해선": "서해",
}


class StationCoords(NamedTuple):
    by_line: dict[tuple[str, str], tuple[float, float]]   # (노선 열쇠, 역 이름) → (위도, 경도)
    by_name: dict[str, list[tuple[float, float]]]         # 역 이름 → 그 이름의 역들 (수도권 노선만)
    raw: dict | None = None                               # (노선 열쇠, 역 이름) → 표준데이터의 역사명 ("숭실대입구(살피재)")

    def find(self, line: str | None, name: str) -> tuple[float, float] | None:
        """그 노선의 그 역. 없으면 이름이 같은 역이 한 자리(서로 300 m 안)에만 있을 때 그 자리.
        (경의중앙선 열차가 서는 왕십리처럼, 표준데이터에는 경원선으로만 적힌 역이 있다)"""
        if not name:
            return None
        hit = self.by_line.get((line or "", name))
        if hit:
            return hit
        same = self.by_name.get(name, [])
        if same and all(abs(p[0] - same[0][0]) * 111000 < 300 and abs(p[1] - same[0][1]) * 88000 < 300 for p in same):
            return same[0]
        return None


def load_station_coords(path) -> StationCoords:
    """표준데이터(xlsx를 CSV로 바꾼 것). 칸: 역사명, 노선명, 역위도, 역경도. 역 자체의 좌표라 T Data 파일보다 정확하다."""
    rows = _read_rows(path)
    _need(rows, ("역사명", "노선명", "역위도", "역경도"), path)
    by_line: dict = {}
    by_name: dict = {}
    raw: dict = {}
    for r in rows:
        line = STANDARD_LINES.get(r.get("노선명", ""))
        lat, lng = _num(r.get("역위도")), _num(r.get("역경도"))
        if not line or lat is None or lng is None or not (33 <= lat <= 39 and 124 <= lng <= 132):
            continue
        name = normalize(r.get("역사명", ""))
        by_line.setdefault((line, name), (lat, lng))
        by_name.setdefault(name, []).append((lat, lng))
        raw.setdefault((line, name), r.get("역사명", ""))
    return StationCoords(by_line, by_name, raw)


def load_stations(path) -> dict[str, tuple[float, float]]:
    """역 ID(실시간 API의 statnId와 같은 꼴, 예 "1007000738") → (위도, 경도)."""
    rows = _read_rows(path)
    _need(rows, ("지하철역ID", "지하철역X좌표", "지하철역Y좌표"), path)
    sums: dict[str, list[float]] = {}
    for r in rows:
        x, y = _num(r.get("지하철역X좌표")), _num(r.get("지하철역Y좌표"))
        sid = r.get("지하철역ID", "")
        if x is None or y is None or not sid:
            continue
        lat, lng = tm_to_wgs84(x, y)
        if not (33 <= lat <= 39 and 124 <= lng <= 132):
            continue
        s = sums.setdefault(sid, [0.0, 0.0, 0])
        s[0] += lat
        s[1] += lng
        s[2] += 1
    return {sid: (s[0] / s[2], s[1] / s[2]) for sid, s in sums.items()}


# ---------------------------------------------------------------- 역 출구
# OpenStreetMap의 지하철 출구(railway=subway_entrance, ref = 출구 번호). 2026-12-03에 수도권 범위를 Overpass로 받았다
# (3,053곳, 번호 있는 것 3,026곳, 역 676곳 가운데 657곳이 300 m 안에 출구가 있다). © OpenStreetMap contributors (ODbL)
# 칸: lat, lng, ref, name
EXIT_RADIUS_M = 300.0   # 역 좌표에서 이 거리 안의 출구를 그 역의 출구로 본다


class Exit(NamedTuple):
    lat: float
    lng: float
    ref: str     # 출구 번호 ("4"). 모르면 ""


def load_exits(path) -> list[Exit]:
    rows = _read_rows(path)
    _need(rows, ("lat", "lng", "ref"), path)
    out = []
    for r in rows:
        lat, lng = _num(r.get("lat")), _num(r.get("lng"))
        if lat is not None and lng is not None and 33 <= lat <= 39 and 124 <= lng <= 132:
            out.append(Exit(lat, lng, str(r.get("ref") or "").strip()))
    return out


def exits_near(exits: list[Exit] | None, station: tuple[float, float], radius_m: float = EXIT_RADIUS_M) -> list[Exit]:
    """역(station) 둘레 radius_m 안의 출구들."""
    from geometry import distance_m

    dlat, dlng = radius_m / 111000, radius_m / 88000
    return [e for e in exits or [] if abs(e.lat - station[0]) <= dlat and abs(e.lng - station[1]) <= dlng
            and distance_m(station[0], station[1], e.lat, e.lng) <= radius_m]


def nearest_exit(exits: list[Exit] | None, station: tuple[float, float], toward: tuple[float, float],
                 radius_m: float = EXIT_RADIUS_M) -> Exit | None:
    """역(station) 둘레 radius_m 안의 출구 가운데 toward(걸어오는 곳·걸어갈 곳)에 가장 가까운 것. 없으면 None.
    걷는 길을 역 가운데 한 점으로 받으면 출구를 두고 길을 건너게 될 수 있다 (2026-12-03 숭실대입구 4번 출구)."""
    from geometry import distance_m

    best, best_d = None, None
    dlat, dlng = radius_m / 111000, radius_m / 88000
    for e in exits or []:
        if abs(e.lat - station[0]) > dlat or abs(e.lng - station[1]) > dlng:
            continue
        if distance_m(station[0], station[1], e.lat, e.lng) > radius_m:
            continue
        d = distance_m(toward[0], toward[1], e.lat, e.lng)
        if best_d is None or d < best_d:
            best, best_d = e, d
    return best
