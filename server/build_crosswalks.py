"""횡단보도 목록(deploy-data/crosswalks.csv)을 두 공공데이터로 만든다 (2026-12-03).

    .venv/Scripts/python server/build_crosswalks.py <전국횡단보도표준데이터.csv> <서울시 교차로 및 횡단보도 시설·위치정보.xlsx> deploy-data/crosswalks.csv [<서울시 보행자작동신호기.xlsx> [<서울시 신호등 부착대 A057_L.xlsx> <서울시 횡단보도 면 A004_A.shp>]]

두 자료:
    전국횡단보도표준데이터 (공공데이터포털)      위치·신호등 유무·초록·빨강 시간·길이. 서울은 동작구만 있다
    서울시 교차로 및 횡단보도 시설·위치정보       서울 25개 구 21,776곳(2026-08-24 판). 위치(EPSG:5186)·보행등 유무.
        (열린데이터광장 OA-23081, 이용 제한 없음)    신호 시간은 없다

만드는 것: 전국 자료와 같은 칸(load_crosswalks가 읽는 칸) + "자료" 칸, UTF-8.
    전국 자료의 줄은 그대로 둔다 (신호 시간이 있다).
    서울 자료의 줄은 전국 자료의 줄이 DUP_M 안에 없을 때만 넣는다. 신호 시간 칸은 비운다.
    → 서울 어디서나 "이 횡단보도에 보행등이 있나"를 알 수 있다. 시간은 실시간 신호·시간표·어림으로 구한다.
원본 파일은 저장소에 넣지 않는다. 만든 파일도 deploy-data/(저장소 밖)에 둔다.

보행자작동신호기 (2026-12-04): 전국 자료의 "보행자작동신호기유무" 칸을 그대로 옮기고, 서울시 보행자작동신호기 위치
(열린데이터광장 OA-15545, A077_P.xlsx, EPSG:5186, 서울 422곳)를 주면 신호기마다 BUTTON_M 안의 가장 가까운 횡단보도에 "Y"를 단다.
    재 보니 신호기 → 가장 가까운 횡단보도 거리는 가운데 값 8 m, 90%가 12 m 안이다.
    버튼을 눌러야 초록이 오는 곳이라, 걷는 길의 그 횡단보도 표시에 button을 켠다 (walkroute.crossing_mark).
(서울시 신호등 부착대 OA-15546의 보행등 위치를 점 하나뿐인 횡단보도에 견주면 "보행등 없음" 횡단보도의 17%가 10 m 안에 보행등이 있고
 "있음"은 53%라, 그 횡단보도의 것인지 옆 횡단보도의 것인지 가를 수 없었다.)

보행등 추정 (2026-12-04): 서울시 횡단보도 면(OA-15554 안 A004_A.shp, EPSG:5186, 2021년판)과 부착대(OA-15546 A057_L.xlsx,
신호등종류 007 = 보행등)를 주면, 면의 긴 쪽 양 끝(건너기 시작·끝나는 곳)에서 각각 POLE_END_M 안에 보행등이 있는 면을 찾고,
그 면 가운데에서 POLE_MATCH_M 안의 "보행등 없음" 줄에 보행등추정 "Y"를 단다. 걷는 길에서는 이 줄을 "기다리지 않음" 대신 "모름"으로 본다.
    서울시 자료의 표시와 견주면 양 끝 모두 8 m 안에 보행등: "있음" 83.2%, "없음" 3.5% (점 방식은 63.6% · 3.9%).
"""
import csv
import math
import re
import struct
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from crosswalks import _read_rows
from geometry import distance_m

DUP_M = 10.0   # 서울 자료의 점이 전국 자료의 점에서 이 안이면 같은 횡단보도로 보고 넣지 않는다
BUTTON_M = 15.0   # 보행자작동신호기에서 이 안의 가장 가까운 횡단보도를 버튼식으로 본다
POLE_END_M = 8.0     # 횡단보도 면의 끝에서 이 안에 보행등이 있으면 그 끝에 보행등이 있다고 본다
POLE_MATCH_M = 10.0  # 횡단보도 면의 가운데에서 이 안의 줄을 같은 횡단보도로 본다
COLUMNS = ["횡단보도관리번호", "소재지도로명주소", "위도", "경도", "보행자신호등유무", "녹색신호시간", "적색신호시간",
           "횡단보도연장", "보행자작동신호기유무", "보행등추정", "건너는방향", "자료"]
AXIS_MATCH_M = 12.0  # 횡단보도 면의 가운데에서 이 안의 가장 가까운 줄에 그 면의 건너는 방향을 단다

# ---------------------------------------------------------------- EPSG:5186 (GRS80 중부원점, 가산 200000/600000) → 위경도
_A = 6378137.0
_F = 1 / 298.257222101
_E2 = _F * (2 - _F)
_LAT0, _LON0, _FE, _FN = math.radians(38.0), math.radians(127.0), 200000.0, 600000.0


def _meridian(phi: float) -> float:
    e2 = _E2
    return _A * ((1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256) * phi
                 - (3 * e2 / 8 + 3 * e2 ** 2 / 32 + 45 * e2 ** 3 / 1024) * math.sin(2 * phi)
                 + (15 * e2 ** 2 / 256 + 45 * e2 ** 3 / 1024) * math.sin(4 * phi)
                 - (35 * e2 ** 3 / 3072) * math.sin(6 * phi))


def tm5186_to_wgs84(x: float, y: float) -> tuple[float, float]:
    """EPSG:5186 (X 동쪽, Y 북쪽, m) → (위도, 경도). 횡축 메르카토르 역변환 (서울 안에서 1 m보다 작은 오차)."""
    e2 = _E2
    mu = (_meridian(_LAT0) + (y - _FN)) / (_A * (1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256))
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    p1 = (mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu) + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * math.sin(4 * mu)
          + (151 * e1 ** 3 / 96) * math.sin(6 * mu) + (1097 * e1 ** 4 / 512) * math.sin(8 * mu))
    ep2 = e2 / (1 - e2)
    c1, t1 = ep2 * math.cos(p1) ** 2, math.tan(p1) ** 2
    n1 = _A / math.sqrt(1 - e2 * math.sin(p1) ** 2)
    r1 = _A * (1 - e2) / (1 - e2 * math.sin(p1) ** 2) ** 1.5
    d = (x - _FE) / n1
    lat = p1 - (n1 * math.tan(p1) / r1) * (d ** 2 / 2 - (5 + 3 * t1 + 10 * c1 - 4 * c1 ** 2 - 9 * ep2) * d ** 4 / 24
                                          + (61 + 90 * t1 + 298 * c1 + 45 * t1 ** 2 - 252 * ep2 - 3 * c1 ** 2) * d ** 6 / 720)
    lon = _LON0 + (d - (1 + 2 * t1 + c1) * d ** 3 / 6
                   + (5 - 2 * c1 + 28 * t1 - 3 * c1 ** 2 + 8 * ep2 + 24 * t1 ** 2) * d ** 5 / 120) / math.cos(p1)
    return math.degrees(lat), math.degrees(lon)


# ---------------------------------------------------------------- xlsx (첫 시트) 읽기. openpyxl 없이
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _col(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group():
        n = n * 26 + ord(ch) - 64
    return n - 1


def read_xlsx(path: str) -> list[list[str | None]]:
    """첫 시트의 줄들 (머리줄 포함). 칸 값은 글자."""
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(_NS + "si"):
                shared.append("".join(t.text or "" for t in si.iter(_NS + "t")))
        sheet = sorted(n for n in z.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))[0]
        rows = []
        for r in ET.fromstring(z.read(sheet)).iter(_NS + "row"):
            vals = {}
            for c in r.iter(_NS + "c"):
                v = c.find(_NS + "v")
                if v is not None:
                    vals[_col(c.get("r"))] = shared[int(v.text)] if c.get("t") == "s" else v.text
                else:
                    inline = c.find(_NS + "is")
                    vals[_col(c.get("r"))] = "".join(t.text or "" for t in inline.iter(_NS + "t")) if inline is not None else None
            if vals:
                rows.append([vals.get(i) for i in range(max(vals) + 1)])
        return rows


def seoul_rows(xlsx_path: str) -> list[dict]:
    """서울시 횡단보도 자료 → 출력 칸의 줄들."""
    rows = read_xlsx(xlsx_path)
    head = rows[0]
    at = {name: head.index(name) for name in ("자치구", "횡단보도관리번호", "보행등유무", "교차로명", "X좌표", "Y좌표")}
    out = []
    for r in rows[1:]:
        get = lambda k: (r[at[k]] if at[k] < len(r) else None) or ""
        try:
            lat, lng = tm5186_to_wgs84(float(get("X좌표")), float(get("Y좌표")))
        except ValueError:
            continue
        out.append({"횡단보도관리번호": "서울" + get("횡단보도관리번호"),
                    "소재지도로명주소": f"서울특별시 {get('자치구')} {get('교차로명')}".strip(),
                    "위도": f"{lat:.7f}", "경도": f"{lng:.7f}",
                    "보행자신호등유무": "Y" if get("보행등유무") == "유" else "N",
                    "녹색신호시간": "", "적색신호시간": "", "횡단보도연장": "", "보행자작동신호기유무": "", "보행등추정": "", "자료": "서울시"})
    return out


def merge(national: list[dict], seoul: list[dict]) -> list[dict]:
    """전국 자료 + (전국 자료와 겹치지 않는) 서울 자료."""
    out = [{**{k: row.get(k, "") for k in COLUMNS[:-1]}, "자료": "전국"} for row in national]
    cell = 0.001   # 약 100 m 칸으로 가까운 점만 견준다
    grid: dict[tuple[int, int], list[tuple[float, float]]] = {}
    for row in out:
        try:
            lat, lng = float(row["위도"]), float(row["경도"])
        except ValueError:
            continue
        grid.setdefault((int(lat / cell), int(lng / cell)), []).append((lat, lng))
    added = 0
    for row in seoul:
        lat, lng = float(row["위도"]), float(row["경도"])
        i, j = int(lat / cell), int(lng / cell)
        near = [p for di in (-1, 0, 1) for dj in (-1, 0, 1) for p in grid.get((i + di, j + dj), [])]
        if any(distance_m(lat, lng, a, b) <= DUP_M for a, b in near):
            continue
        out.append(row)
        added += 1
    return out


def button_points(xlsx_path: str) -> list[tuple[float, float]]:
    """서울시 보행자작동신호기(OA-15545) → [(위도, 경도), ...]."""
    rows = read_xlsx(xlsx_path)
    head = rows[0]
    xi, yi = head.index("XCE"), head.index("YCE")
    out = []
    for r in rows[1:]:
        try:
            out.append(tm5186_to_wgs84(float(r[xi]), float(r[yi])))
        except (TypeError, ValueError, IndexError):
            continue
    return out


def mark_buttons(rows: list[dict], buttons: list[tuple[float, float]]) -> int:
    """신호기마다 BUTTON_M 안의 가장 가까운 횡단보도 줄에 보행자작동신호기유무 "Y"를 단다. 새로 단 줄의 수."""
    cell = 0.001
    grid: dict[tuple[int, int], list[dict]] = {}
    for row in rows:
        try:
            lat, lng = float(row["위도"]), float(row["경도"])
        except (KeyError, ValueError):
            continue
        grid.setdefault((int(lat / cell), int(lng / cell)), []).append(row)
    added = 0
    for lat, lng in buttons:
        i, j = int(lat / cell), int(lng / cell)
        near = [(distance_m(lat, lng, float(r["위도"]), float(r["경도"])), r)
                for di in (-1, 0, 1) for dj in (-1, 0, 1) for r in grid.get((i + di, j + dj), [])]
        near = [x for x in near if x[0] <= BUTTON_M]
        if near:
            row = min(near, key=lambda x: x[0])[1]
            if row.get("보행자작동신호기유무") != "Y":
                row["보행자작동신호기유무"] = "Y"
                added += 1
    return added


def pole_points(xlsx_path: str) -> list[tuple[float, float]]:
    """서울시 신호등 부착대(OA-15546) 가운데 보행등(SNLP_KND_CDE 007) → [(X, Y), ...] EPSG:5186 그대로."""
    rows = read_xlsx(xlsx_path)
    head = rows[0]
    ki, xi, yi = head.index("SNLP_KND_CDE"), head.index("XCE"), head.index("YCE")
    out = []
    for r in rows[1:]:
        try:
            if r[ki] == "007":
                out.append((float(r[xi]), float(r[yi])))
        except (TypeError, ValueError, IndexError):
            continue
    return out


def read_polygons(shp_path: str) -> list[list[tuple[float, float]]]:
    """셰이프파일(.shp)의 면들 → 면마다 바깥 테두리의 점 [(X, Y), ...]. 면이 아닌 것·점이 4개보다 적은 것은 뺀다."""
    with open(shp_path, "rb") as f:
        data = f.read()
    out, at = [], 100
    while at + 8 <= len(data):
        length = struct.unpack(">i", data[at + 4:at + 8])[0] * 2
        rec = data[at + 8:at + 8 + length]
        at += 8 + length
        if len(rec) < 44 or struct.unpack("<i", rec[:4])[0] != 5:
            continue
        parts, points = struct.unpack("<ii", rec[36:44])
        start = 44 + 4 * parts
        end = struct.unpack("<i", rec[48:52])[0] if parts > 1 else points   # 첫 테두리만
        ring = [struct.unpack("<dd", rec[start + 16 * i:start + 16 * i + 16]) for i in range(end)]
        if len(ring) >= 4:
            out.append(ring)
    return out


def polygon_ends(ring: list[tuple[float, float]]) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]]:
    """횡단보도 면 → (가운데, 한쪽 끝, 다른 쪽 끝). 점들이 가장 길게 퍼진 방향(건너는 방향)의 양 끝이다."""
    if len(ring) > 1 and ring[0] == ring[-1]:   # 닫는 점(첫 점과 같은 끝 점)은 한 번만 센다
        ring = ring[:-1]
    n = len(ring)
    mx, my = sum(p[0] for p in ring) / n, sum(p[1] for p in ring) / n
    sxx = sum((p[0] - mx) ** 2 for p in ring)
    syy = sum((p[1] - my) ** 2 for p in ring)
    sxy = sum((p[0] - mx) * (p[1] - my) for p in ring)
    angle = 0.5 * math.atan2(2 * sxy, sxx - syy)
    ux, uy = math.cos(angle), math.sin(angle)
    along = [(p[0] - mx) * ux + (p[1] - my) * uy for p in ring]
    lo, hi = min(along), max(along)
    cx, cy = mx + (lo + hi) / 2 * ux, my + (lo + hi) / 2 * uy
    half = (hi - lo) / 2
    return (cx, cy), (cx - half * ux, cy - half * uy), (cx + half * ux, cy + half * uy)


def mark_pole_ends(rows: list[dict], poles: list[tuple[float, float]], polygons: list[list[tuple[float, float]]]) -> int:
    """양 끝 모두 POLE_END_M 안에 보행등이 있는 횡단보도 면마다, 가운데에서 POLE_MATCH_M 안의 가장 가까운
    "보행등 없음" 줄에 보행등추정 "Y"를 단다 (가장 가까운 줄이 "있음"이면 달지 않는다). 새로 단 줄의 수."""
    cell = 20.0
    pole_grid: dict[tuple[int, int], list[tuple[float, float]]] = {}
    for x, y in poles:
        pole_grid.setdefault((int(x // cell), int(y // cell)), []).append((x, y))

    def pole_near(x: float, y: float) -> bool:
        i, j = int(x // cell), int(y // cell)
        return any(math.hypot(px - x, py - y) <= POLE_END_M
                   for di in (-1, 0, 1) for dj in (-1, 0, 1) for px, py in pole_grid.get((i + di, j + dj), []))

    deg = 0.001
    row_grid: dict[tuple[int, int], list[dict]] = {}
    for row in rows:
        try:
            lat, lng = float(row["위도"]), float(row["경도"])
        except (KeyError, ValueError):
            continue
        row_grid.setdefault((int(lat / deg), int(lng / deg)), []).append(row)
    added = 0
    for ring in polygons:
        center, end1, end2 = polygon_ends(ring)
        if not (pole_near(*end1) and pole_near(*end2)):
            continue
        lat, lng = tm5186_to_wgs84(*center)
        i, j = int(lat / deg), int(lng / deg)
        near = [(distance_m(lat, lng, float(r["위도"]), float(r["경도"])), r)
                for di in (-1, 0, 1) for dj in (-1, 0, 1) for r in row_grid.get((i + di, j + dj), [])]
        near = [x for x in near if x[0] <= POLE_MATCH_M]
        if not near:
            continue
        row = min(near, key=lambda x: x[0])[1]
        if str(row.get("보행자신호등유무", "")).strip().upper() != "Y" and row.get("보행등추정") != "Y":
            row["보행등추정"] = "Y"
            added += 1
    return added


def mark_axes(rows: list[dict], polygons: list[list[tuple[float, float]]]) -> int:
    """줄마다 AXIS_MATCH_M 안의 가장 가까운 횡단보도 면의 건너는 방향(북쪽에서 시계 방향 0~180도)을 "건너는방향"에 단다.
    단 줄의 수. 점 하나뿐인 자료로는 그 횡단보도가 큰길을 건너는지 옆 골목 어귀를 건너는지 모른다 (2026-12-04 상도로62길:
    골목 어귀를 건너는 신호 없는 횡단보도를 큰길을 건너는 길에 붙여 "신호등 없음"으로 안내). 면은 긴 쪽이 건너는 방향이다."""
    deg = 0.001
    faces: dict[tuple[int, int], list] = {}
    for ring in polygons:
        center, e1, e2 = polygon_ends(ring)
        if math.hypot(e2[0] - e1[0], e2[1] - e1[1]) < 2.0:
            continue
        lat, lng = tm5186_to_wgs84(*center)
        axis = math.degrees(math.atan2(e2[0] - e1[0], e2[1] - e1[1])) % 180.0
        faces.setdefault((int(lat / deg), int(lng / deg)), []).append((lat, lng, axis))
    added = 0
    for row in rows:
        try:
            lat, lng = float(row["위도"]), float(row["경도"])
        except (KeyError, ValueError):
            continue
        i, j = int(lat / deg), int(lng / deg)
        near = [(distance_m(lat, lng, a, b), ax) for di in (-1, 0, 1) for dj in (-1, 0, 1) for a, b, ax in faces.get((i + di, j + dj), [])]
        near = [x for x in near if x[0] <= AXIS_MATCH_M]
        if near:
            row["건너는방향"] = f"{min(near)[1]:.0f}"
            added += 1
    # 전국 자료의 줄은 서울시 자료의 같은 번호 줄("서울" + 번호)과 같은 횡단보도다. 점이 면에서 멀어도 그 줄의 방향을 쓴다
    by_num = {str(r.get("횡단보도관리번호", "")).removeprefix("서울"): r["건너는방향"] for r in rows if r.get("건너는방향")}
    for row in rows:
        if not row.get("건너는방향"):
            got = by_num.get(str(row.get("횡단보도관리번호", "")).removeprefix("서울"))
            if got:
                row["건너는방향"] = got
                added += 1
    return added


def write_faces(polygons: list[list[tuple[float, float]]], poles: list[tuple[float, float]], out_csv: str) -> int:
    """횡단보도 면마다 한 줄: 위도·경도(가운데), 건너는방향(도), 길이(m), 양끝보행등(Y/N). 쓴 줄의 수.
    줄 자료(crosswalks.csv)에는 면의 6할쯤만 있어(서울 줄 2만 1천 · 면 3만 7천), 도로망을 만들 때 "이 큰길 가지를 건너는
    횡단보도가 칠해져 있나"를 이 파일로 본다 (build_walk_graph.add_sides). 2021년판이라 그 뒤 생긴 것은 줄 자료로 메운다."""
    cell = 20.0
    grid: dict[tuple[int, int], list[tuple[float, float]]] = {}
    for x, y in poles:
        grid.setdefault((int(x // cell), int(y // cell)), []).append((x, y))

    def pole_near(x: float, y: float) -> bool:
        i, j = int(x // cell), int(y // cell)
        return any(math.hypot(px - x, py - y) <= POLE_END_M
                   for di in (-1, 0, 1) for dj in (-1, 0, 1) for px, py in grid.get((i + di, j + dj), []))
    n = 0
    with open(out_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["위도", "경도", "건너는방향", "길이", "양끝보행등"])
        for ring in polygons:
            center, e1, e2 = polygon_ends(ring)
            length = math.hypot(e2[0] - e1[0], e2[1] - e1[1])
            if length < 2.0:
                continue
            lat, lng = tm5186_to_wgs84(*center)
            axis = math.degrees(math.atan2(e2[0] - e1[0], e2[1] - e1[1])) % 180.0
            w.writerow([f"{lat:.6f}", f"{lng:.6f}", f"{axis:.0f}", f"{length:.1f}", "Y" if pole_near(*e1) and pole_near(*e2) else "N"])
            n += 1
    return n


def main(national_csv: str, seoul_xlsx: str, out_csv: str, button_xlsx: str | None = None,
         pole_xlsx: str | None = None, crosswalk_shp: str | None = None) -> None:
    national = _read_rows(national_csv)
    seoul = seoul_rows(seoul_xlsx)
    rows = merge(national, seoul)
    if button_xlsx:
        buttons = button_points(button_xlsx)
        print(f"보행자작동신호기 {len(buttons)}곳 → 횡단보도 {mark_buttons(rows, buttons)}줄에 표시")
    if pole_xlsx and crosswalk_shp:
        poles, polygons = pole_points(pole_xlsx), read_polygons(crosswalk_shp)
        print(f"보행등 {len(poles)}개 · 횡단보도 면 {len(polygons)}개 → 보행등추정 {mark_pole_ends(rows, poles, polygons)}줄에 표시")
        print(f"건너는 방향 {mark_axes(rows, polygons)}줄에 표시")
        faces_csv = str(Path(out_csv).with_name("crosswalk_faces.csv"))
        print(f"횡단보도 면 {write_faces(polygons, poles, faces_csv)}개 → {faces_csv}")
    with open(out_csv, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    print(f"전국 {len(national)}줄 + 서울 {len(rows) - len(national)}줄(서울 자료 {len(seoul)}줄 중 겹치지 않는 것) → {out_csv}")


if __name__ == "__main__":
    if len(sys.argv) not in (4, 5, 7):
        sys.exit(__doc__)
    main(*sys.argv[1:])
