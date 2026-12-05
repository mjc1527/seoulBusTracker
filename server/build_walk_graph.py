"""OpenStreetMap에서 서울 보행 도로망을 만든다 (TMAP 없이 걷는 길을 계산하려고).

    .venv/Scripts/python server/build_walk_graph.py ../osm-data/south-korea-latest.osm.pbf deploy-data/walk_graph.npz

받는 자료: Geofabrik south-korea-latest.osm.pbf (OpenStreetMap 기여자, ODbL). 저장소에는 넣지 않는다.
만드는 것 (numpy npz, 서버의 osmwalk.py가 읽는다):
    lat, lng      점의 위치 (백만분의 1도, int32)
    indptr, nbr   점마다 이어진 점 (CSR)
    length        선의 길이 (m, float32)
    kind          선의 종류: TMAP 시설물 유형과 같은 번호 (11 보도, 12 육교, 14 지하보도, 15 횡단보도, 17 계단)
    road          선이 어떤 길인가: 0 보행로, 1 골목·이면도로, 2 3차로급(tertiary), 3 2차로급(secondary), 4 큰길(primary·trunk)
    side          차도 선의 보도 표시 (OSM sidewalk 태그): 0 모름, 1 보도 있음(both·left·right·yes), 2 보도가 따로 그려짐(separate),
                  3 보도 없음(no·none), 4 차가 드나드는 길(service=driveway·parking_aisle·drive-through). 보행로는 0
    sided         [1]이면 차도 양쪽 보도를 만든 도로망 (add_sides). osmwalk는 이때 큰길 비용·건넘 추측을 쓰지 않는다
    node_flag     점의 표시: 1 횡단보도(highway=crossing), 2 신호등(crossing=traffic_signals 또는 highway=traffic_signals)
    built         만든 날, 원본 파일 이름

걷는 길로 넣는 것: 보행로(footway·pedestrian·path·steps·corridor), 자전거길(보행 금지가 아니면), 차도(골목부터 큰길까지).
자동차 전용(motorway, trunk는 보행 허용 표시가 있을 때만)과 보행 금지(foot=no·private, access=no·private)는 뺀다.

차도 양쪽 보도 (add_sides, 2026-12-04): OSM의 큰길(3차로급 이상)은 대개 가운데 선 하나라, 그 선을 걸으면 "건넌다" 없이
반대편으로 넘어간다. sidewalkify·crossify(AccessMap)·osm2streets(A/B Street)처럼 가운데 선에서 양쪽 보도를 만든다.
큰길 점마다 큰길 선 사이의 칸(모퉁이)마다 점을 하나씩 두고(길 폭 절반만큼 비켜서), 큰길 선은 왼쪽·오른쪽 보도 두 선이 된다.
골목·보행로는 들어오는 방향의 칸에 붙인다. 건너는 선(종류 15, 길이 = 길 폭)은 교차로(이어진 점 셋 이상)와
횡단보도·신호등 점에서만 만든다 (찻길 가운데서 아무 데나 건너지 않는다).
"""
from __future__ import annotations

import heapq
import math
import sys
import time
from datetime import date
from pathlib import Path

import numpy as np
import osmium

# 서울 + 둘레 3 km쯤 (걷는 길은 3 km 안만 계산한다)
BBOX = (37.40, 126.73, 37.73, 127.22)   # 남, 서, 북, 동

FOOT = {"footway", "pedestrian", "path", "steps", "corridor", "living_street"}
ROADS = {"residential": 1, "service": 1, "unclassified": 1, "road": 1, "track": 1,
         "tertiary": 2, "tertiary_link": 2, "secondary": 3, "secondary_link": 3,
         "primary": 4, "primary_link": 4, "trunk": 4, "trunk_link": 4}
NO = {"no", "private"}


def _inside(lat: float, lng: float) -> bool:
    return BBOX[0] <= lat <= BBOX[2] and BBOX[1] <= lng <= BBOX[3]


def _road_class(tags) -> int | None:
    """걷는 길이면 길의 급(0~4), 아니면 None."""
    hw = tags.get("highway")
    foot = tags.get("foot")
    if hw is None or foot in NO or (tags.get("access") in NO and foot not in ("yes", "designated", "permissive")):
        return None
    if hw in FOOT:
        return 0
    if hw == "cycleway":
        return 0 if foot != "no" else None
    if hw in ("trunk", "trunk_link") and foot not in ("yes", "designated") and tags.get("sidewalk") in (None, "no", "none"):
        return None
    return ROADS.get(hw)


SIDE_YES = {"yes", "both", "left", "right"}
FOOT_OK = {"yes", "designated", "permissive"}
WALLS = {"wall", "fence", "hedge", "retaining_wall", "city_wall"}


def _blocks(tags) -> bool:
    """걸어서 지나갈 수 없는 점(barrier). OSRM foot·Valhalla처럼 닫힌 문(access=no·private, locked=yes)과 벽·울타리.
    문·차단기·볼라드 자체는 사람이 지나간다 (서울 안 문 1,185개 가운데 막힌 것은 약 100개, 2026-12-04)."""
    b = tags.get("barrier")
    if b is None or tags.get("foot") in FOOT_OK:
        return False
    return b in WALLS or tags.get("access") in NO or tags.get("locked") == "yes"




def _side(tags, road: int) -> int:
    """차도의 보도 표시. Valhalla(sidewalk_factor·driveway_factor)·OSRM foot 프로필처럼 보도·진입로를 따로 본다."""
    if road == 0:
        return 0
    if tags.get("highway") == "service" and tags.get("service") in ("driveway", "parking_aisle", "drive-through"):
        return 4
    vals = [tags.get("sidewalk"), tags.get("sidewalk:both")]
    lr = [tags.get("sidewalk:left"), tags.get("sidewalk:right")]
    vals += lr
    if any(v in SIDE_YES for v in vals if v) and "separate" not in vals:
        return 1
    if any(v == "separate" for v in vals):
        return 2
    if tags.get("sidewalk") in ("no", "none") or tags.get("sidewalk:both") in ("no", "none") or             (lr[0] in ("no", "none") and lr[1] in ("no", "none")):
        return 3
    return 0


def _width(tags, road: int) -> float:
    """차도를 건너는 거리 어림 (m). 차로 수(lanes)가 있으면 차로마다 3.25 m, 없으면 길의 급마다의 값.
    상·하행이 따로 그려진 한쪽 선(oneway)·회전 차로(_link)는 좁다 (교차로를 건널 때 여러 선을 지나므로)."""
    try:
        lanes = float(str(tags.get("lanes", "")).split(";")[0])
    except ValueError:
        lanes = 0.0
    if lanes > 0:
        return max(6.0, lanes * 3.25)
    if str(tags.get("highway", "")).endswith("_link"):
        return 7.0
    w = WIDTH_M.get(road, 12.0)
    return w / 2 + 1 if tags.get("oneway") in ("yes", "-1", "1") else w


def _kind(tags) -> int:
    hw = tags.get("highway")
    if tags.get("footway") == "crossing" or (hw in ("footway", "path", "cycleway") and tags.get("crossing")):
        return 15
    if hw == "steps":
        return 17
    if hw in FOOT | {"cycleway"} and tags.get("bridge") not in (None, "no"):
        return 12
    level = tags.get("layer") or tags.get("level") or "0"
    try:
        below = float(level.split(";")[0]) < 0
    except ValueError:
        below = False
    if hw in FOOT | {"cycleway"} and (tags.get("tunnel") not in (None, "no") or below):
        return 14
    return 11


def _m(lat1, lng1, lat2, lng2) -> float:
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


WIDTH_M = {2: 12.0, 3: 18.0, 4: 25.0}
END_CROSS_M = 8.0
MOUTH_NEAR_M = 20.0      # 골목 가지의 이 거리 안 점에 OSM 횡단보도 표시가 있으면 어귀 횡단보도
MOUTH_W_M = 8.0          # 어귀 횡단보도 길이를 모를 때      # 큰길이 끝나고 이어지는 작은 길을 건너는 거리 어림
PLAIN_CROSS = 16       # 횡단보도 표시 없이 좁은 길을 건너는 선의 종류 (TMAP은 이런 곳을 횡단보도(15)로 세지 않는다. 답에서는 11)
NEXT_ZEBRA_M = 30.0    # 교차로 점에서 이 안에 횡단보도 점이 있으면 교차로 점에서는 건너는 선을 만들지 않는다    # 길의 급마다 건너는 거리 어림 (osmwalk.CROSS_WIDTH_M과 같다)
M_LAT = 111_320.0
M_LNG = 111_320.0 * math.cos(math.radians(37.55))


def _ew(e) -> float:
    """선 e의 건너는 거리: 7번째 값(_width)이 있으면 그것, 없으면 급마다의 값."""
    return e[6] if len(e) > 6 and e[6] > 0 else WIDTH_M.get(e[4], 12.0)


DROP_NEAR_M = 40.0     # 큰길 가지를 안 건너게 하는 건 교차로 점에서 이 안에 그 가지를 건너는 횡단보도 자료가 하나도 없을 때만 (면은 교차로 가장자리 20~40 m에 그려진다)
ARM_FAR_TOL_DEG = 50.0  # arm_far는 가지 쪽 자료만 보므로 건너는 방향을 조금 더 넓게 본다. 비스듬한 교차로의 진짜 면이 41~44도
                        # 어긋나 40도에 걸렸는데, 전에는 반대쪽 가지의 면이 우연히 근거가 되어 살아 있었다 (2026-12-05 Fable, 강서 37.4917,126.8407)
ARM_BACK_M = 5.0       # 교차로 점에서 가지 반대쪽으로 이보다 뒤에 있는 횡단보도는 그 가지를 건너는 것이 아니다 (arm_far)
ZEBRA_NEAR_M = 15.0    # 횡단보도 자료(전국횡단보도표준데이터)의 자리가 큰길 가지에서 이 안이면 그 가지의 횡단보도로 본다


def _zebra_grid(zebras) -> dict:
    """횡단보도 자료 [(위도, 경도, 길이 m, 신호등 있음), ...] → 약 50 m 칸마다 목록."""
    grid: dict = {}
    for z in zebras or ():
        grid.setdefault((int(z[0] // 0.0005), int(z[1] // 0.0005)), []).append(z)
    return grid


AXIS_TOL_DEG = 40.0   # 횡단보도의 건너는 방향이 이보다 더 틀어지면 그 가지를 건너는 횡단보도가 아니다 (crosswalks.AXIS_TOL_DEG)
COVER_DEG = 0.002     # 서울시 횡단보도 면 자료가 있는 곳을 가르는 칸 (약 200 m). 둘레 칸 하나에라도 면이 있으면 서울 안


def _axis_off(a: float, b: float) -> float:
    d = abs(a - b) % 180.0
    return min(d, 180.0 - d)


def _face_dist(z, la: float, ln: float) -> float:
    """(위도, 경도)에서 횡단보도 면 z까지(m): 가운데를 지나 건너는 방향으로 길이만큼 그은 선까지의 거리.
    큰 교차로의 긴 횡단보도(30 m 넘음)는 가운데 점에서 재면 걸친 가지가 15 m 밖으로 빠진다 (2026-12-04 숭실대입구 상도로)."""
    y, x = (la - z[0]) * M_LAT, (ln - z[1]) * M_LNG
    uy, ux = math.cos(math.radians(z[4])), math.sin(math.radians(z[4]))
    t = max(-z[2] / 2, min(z[2] / 2, y * uy + x * ux))
    return math.hypot(y - t * uy, x - t * ux)


def _zebra_near(grid: dict, la: float, ln: float, within: float, cross: float | None = None):
    """(위도, 경도)에서 within m 안의 가장 가까운 횡단보도 자료. 없으면 None.
    cross: 건너는 방향(도). 주면 건너는 방향을 아는 자료(5번째 값) 가운데 그쪽으로 건너지 않는 것은 뺀다
    (점은 가까워도 옆 골목 어귀를 건너는 횡단보도일 수 있다 — 2026-12-04 상도로62길)."""
    best, cy, cx = None, int(la // 0.0005), int(ln // 0.0005)
    for y in (cy - 1, cy, cy + 1):
        for x in (cx - 1, cx, cx + 1):
            for z in grid.get((y, x), ()):
                if cross is not None and len(z) > 4 and z[4] is not None and _axis_off(z[4], cross) > AXIS_TOL_DEG:
                    continue
                d = _face_dist(z, la, ln) if len(z) > 5 and z[5] else math.hypot((z[0] - la) * M_LAT, (z[1] - ln) * M_LNG)
                if d <= within and (best is None or d < best[0]):
                    best = (d, z)
    return best[1] if best else None


def _zebra_m(z, la: float, ln: float) -> float:
    """(위도, 경도)에서 횡단보도 자료 z까지(m). 면이면 건너는 선까지, 아니면 점까지."""
    return _face_dist(z, la, ln) if len(z) > 5 and z[5] else math.hypot((z[0] - la) * M_LAT, (z[1] - ln) * M_LNG)


def load_faces(path: str) -> list:
    """build_crosswalks.write_faces가 만든 횡단보도 면 → [(위도, 경도, 길이, 양끝 보행등, 건너는 방향, True(면)), ...]. 없으면 []."""
    import csv
    try:
        with open(path, encoding="utf-8") as f:
            return [(float(r["위도"]), float(r["경도"]), float(r["길이"]), r["양끝보행등"] == "Y", float(r["건너는방향"]), True)
                    for r in csv.DictReader(f) if _inside(float(r["위도"]), float(r["경도"]))]
    except (OSError, KeyError, ValueError):
        return []


def add_sides(lat: list, lng: list, edges: list, flags: dict, zebras=None,
              mouths: list | None = None, faces=None) -> tuple[list, list, list, dict]:
    """큰길 가운데 선을 양쪽 보도 + 건너는 선으로 바꾼다. lat·lng: 점 위치(백만분의 1도), edges: (a, b, 길이, 종류, 급, 보도),
    flags: 점 번호 → 표시. 새 (lat, lng, edges, flags)를 돌려준다. 원래 큰길 점은 선이 없는 점으로 남는다.
    zebras: 횡단보도 자료 [(위도, 경도, 길이 m, 신호등 있음), ...] (도). 큰길 가지 가까이에 있으면 그 가지의 건너는 선을
    횡단보도로 하고 길이(있으면)·신호등을 쓴다. OSM에 안 그려진 횡단보도가 많아서다 (서울 둘레 자료 2만 7천여 곳).
    mouths: 목록을 주면 골목 어귀 횡단보도를 넣는다 — (보도 점, 칸 시작 방향, 칸 너비, 골목 방향, 건너는 거리).
    큰길 보도를 따라 걷다 옆 골목(차도) 어귀를 건너는 곳으로, 그 골목 가지 가까이 횡단보도 자료나 OSM 횡단보도 점이 있는 것만.
    골목은 가운데 선 하나라 그래프에서는 보도 점 하나로 지나간다. 그래서 길을 찾은 뒤 osmwalk가 그 자리에 건넘을 끼운다
    (2026-12-04 TMAP 40쌍: TMAP 건넘 104개 가운데 43개가 우리가 큰길 보도로 지나며 세지 않은 골목 어귀)."""
    # faces: 서울시 횡단보도 면 [(위도, 경도, 길이, 양끝 보행등, 건너는 방향), ...]. 칠해진 횡단보도라 zebras와 같이 찾고,
    # 면 자료가 있는 곳(COVER_DEG 칸)에서는 그 가지를 건너는 횡단보도가 자료·면·OSM 어디에도 없으면 큰길(3급, 10 m 넘음)을
    # 건너는 선을 만들지 않는다 (예전에는 "OSM에 안 그려진 것"으로 보고 만들어, 횡단보도 없는 큰길을 건넜다 — 2026-12-04 상도로62길).
    zebras = list(zebras or ()) + list(faces or ())
    covered = {(int(f[0] // COVER_DEG), int(f[1] // COVER_DEG)) for f in faces or ()}
    from bisect import bisect_right
    from collections import defaultdict

    lat, lng, flags = list(lat), list(lng), dict(flags)
    major = [e[4] >= 2 and e[3] == 11 for e in edges]

    def ang(a, b):
        return math.atan2((lat[b] - lat[a]) * M_LAT, (lng[b] - lng[a]) * M_LNG)

    inc = defaultdict(list)
    for i, (a, b, *_) in enumerate(edges):
        inc[a].append((ang(a, b), i, b))
        inc[b].append((ang(b, a), i, a))
    sec: dict[int, tuple[list, list, dict]] = {}   # 점 → (큰길 방향들, 칸마다 새 점, 큰길 선 번호 → 순번)
    for u, items in inc.items():
        mj = sorted(((x[0], x[1]) for x in items if major[x[1]]), key=lambda x: x[0])
        if not mj:
            continue
        if len(mj) == 1 and len({x[2] for x in items}) >= 2:
            # 큰길이 여기서 끝나고 골목·보행로로 이어진다: 한 칸이면 양쪽 보도가 만나 그냥 돌아 넘어가므로,
            # 큰길을 곧게 늘인 선(None)으로 두 칸을 나눈다. 그 선을 넘는 것도 건넘이다 (이어지는 작은 길을 건넌다)
            back = mj[0][0] + math.pi
            mj.append((back - 2 * math.pi if back > math.pi else back, None))
            mj.sort(key=lambda x: x[0])
        k = len(mj)
        clones = []
        for p in range(k):
            a0 = mj[p][0]
            a1 = mj[(p + 1) % k][0] if k > 1 else a0 + 2 * math.pi
            if a1 <= a0:
                a1 += 2 * math.pi
            bis = (a0 + a1) / 2
            w = max(_ew(edges[i]) for _, i in (mj[p], mj[(p + 1) % k]) if i is not None)
            lat.append(round(lat[u] + math.sin(bis) * w / 2 / M_LAT * 1e6))
            lng.append(round(lng[u] + math.cos(bis) * w / 2 / M_LNG * 1e6))
            if u in flags:
                flags[len(lat) - 1] = flags[u]
            clones.append(len(lat) - 1)
        sec[u] = ([x[0] for x in mj], clones, {x[1]: p for p, x in enumerate(mj)})   # None: 늘인 선

    def after(u, i):
        _, clones, pos = sec[u]
        return clones[pos[i]]

    def before(u, i):
        _, clones, pos = sec[u]
        return clones[pos[i] - 1]

    def corner(u, a):
        if u not in sec:
            return u
        angles, clones, _ = sec[u]
        return clones[bisect_right(angles, a) - 1]   # -1이면 마지막 칸 (한 바퀴)

    out = []
    for i, (a, b, m, kind, road, side, *_) in enumerate(edges):
        if major[i]:
            out.append((after(a, i), before(b, i), m, kind, road, side))     # 왼쪽 보도
            out.append((before(a, i), after(b, i), m, kind, road, side))     # 오른쪽 보도
        else:
            out.append((corner(a, ang(a, b)), corner(b, ang(b, a)), m, kind, road, side))
    grid = _zebra_grid(zebras)

    def arm_zebra(u, i):
        """점 u에서 큰길 가지 i 쪽(10 m 또는 반)의 자리 가까이 있는 횡단보도 자료."""
        if not grid:
            return None
        a, b = edges[i][0], edges[i][1]
        v = b if a == u else a
        f = min(10.0, edges[i][2] / 2) / max(edges[i][2], 0.1)
        la = (lat[u] + (lat[v] - lat[u]) * f) / 1e6
        ln = (lng[u] + (lng[v] - lng[u]) * f) / 1e6
        arm = math.degrees(math.atan2((lng[v] - lng[u]) * M_LNG, (lat[v] - lat[u]) * M_LAT))
        return _zebra_near(grid, la, ln, ZEBRA_NEAR_M, cross=(arm + 90.0) % 180.0)   # 가지를 가로질러 건넌다

    def arm_far(u, i):
        """점 u 둘레 DROP_NEAR_M 안에 큰길 가지 i를 가로질러 건너는 횡단보도 자료(건너는 방향을 아는 것)가 있나
        (면은 교차로 가장자리에 그려져 가지 점에서 조금 떨어져 있어도 이 가지를 건너는 길이다).
        가지 쪽에 있는 것만 센다: 곧게 이어지는 큰길은 반대쪽 가지의 횡단보도도 건너는 방향이 같아, 교차로 북서쪽 횡단보도
        하나로 남동쪽 가지에도 건너는 선이 생겼다 (2026-12-05 사용자 화면, 숭실대입구역 상도로 교차로: 횡단보도 없는 남동쪽을
        지그재그로 건넜다. 31 m 면의 가운데가 교차로 점에서 가지 반대쪽으로 17 m)."""
        if not grid:
            return False
        a, b = edges[i][0], edges[i][1]
        v = b if a == u else a
        arm = math.degrees(math.atan2((lng[v] - lng[u]) * M_LNG, (lat[v] - lat[u]) * M_LAT))
        cross = (arm + 90.0) % 180.0
        ux, uy = math.sin(math.radians(arm)), math.cos(math.radians(arm))   # 가지 방향 (동, 북)
        # 가지 끝이 다른 교차로 점이면 그 너머의 횡단보도는 근거로 쓰지 않는다. 상·하행이 따로 그려진 큰길에서 12 m 이음선이
        # 30 m 앞 옆길 횡단보도를 근거로 남아, 길 한가운데를 길 방향으로 25 m "건넜다" (2026-12-05 Fable 검증, 숭실대입구역)
        ahead_is_junction = len({x[2] for x in inc[v]}) >= 3
        la, ln = lat[u] / 1e6, lng[u] / 1e6
        cy, cx = int(la // 0.0005), int(ln // 0.0005)
        for y in (cy - 1, cy, cy + 1):
            for x in (cx - 1, cx, cx + 1):
                for z in grid.get((y, x), ()):
                    if len(z) < 5 or z[4] is None or _axis_off(z[4], cross) > ARM_FAR_TOL_DEG:
                        continue   # 건너는 방향을 모르는 줄은 어느 길을 건너는지 몰라 멀리서는 근거로 쓰지 않는다 (2026-12-04 상도로62길 06-0000040999)
                    along = (z[1] - ln) * M_LNG * ux + (z[0] - la) * M_LAT * uy
                    if along < -ARM_BACK_M:
                        continue   # 교차로 점에서 가지 반대쪽 (다른 가지를 건너는 횡단보도)
                    if ahead_is_junction and along > edges[i][2] + ARM_BACK_M:
                        continue   # 가지 끝의 다른 교차로 점 너머: 그 점의 가지를 건너는 횡단보도 (상·하행 교차로 점 사이 이음선)
                    d = _face_dist(z, la, ln) if len(z) > 5 and z[5] else math.hypot((z[0] - la) * M_LAT, (z[1] - ln) * M_LNG)
                    if d <= DROP_NEAR_M:
                        return True
        return False

    def in_cover(u):
        cy, cx = int(lat[u] / 1e6 // COVER_DEG), int(lng[u] / 1e6 // COVER_DEG)
        # 둘레(약 300 m) 칸 하나에라도 면이 있으면 면 자료가 있는 곳(서울 안). 학교·언덕처럼 면이 없는 칸이 곁에 있어도 그렇다
        return any((cy + dy, cx + dx) in covered for dy in (-1, 0, 1) for dx in (-1, 0, 1))

    for u, (angles, clones, pos) in sec.items():
        if len(clones) < 2:
            continue
        nbrs = {x[2] for x in inc[u]}
        end = None in pos
        data = {i: arm_zebra(u, i) for i in pos if i is not None}
        if len(nbrs) < 3 and not flags.get(u) and not end and not any(data.values()):
            continue
        zebra = any(edges[i][3] == 15 for _, i, _ in inc[u])   # 횡단보도 선이 이미 닿아 있으면 그 길이가 건너는 거리
        marked = zebra or bool(flags.get(u, 0) & 3)   # 횡단보도·신호등 표시가 있는 점
        arms = list(pos.items())
        if len(arms) == 2 and None not in pos:
            # 큰길 가지 둘(곧은 길의 가운데 점): 두 칸 사이를 건너는 길은 하나뿐이다. 자료가 있는 가지(없으면 넓은 쪽)로 하나만
            arms = [max(arms, key=lambda a: (data.get(a[0]) is not None, _ew(edges[a[0]])))]
        for i, p in arms:
            if i is None:   # 큰길 끝에서 이어지는 작은 길을 건넌다 (표시가 없으면 그냥 길을 건너는 것)
                out.append((clones[p - 1], clones[p], 0.0 if zebra else END_CROSS_M, 15 if marked else PLAIN_CROSS, 1, 0))
                continue
            z = data.get(i)
            if not marked:
                other = edges[i][1] if edges[i][0] == u else edges[i][0]
                # 교차로 바로 옆(30 m 안) 횡단보도 점에서 건넌다: 교차로 점에서 또 만들면 건넘이 겹친다.
                # 찾은 자료(z)가 그 횡단보도 점 쪽에 있으면 같은 횡단보도다. 전에는 자료가 잡히면 이 규칙을 건너뛰어,
                # 진짜 횡단보도(OSM 점·면 31 m)를 두고 교차로 한가운데에 비스듬한 건넘이 하나 더 생겼다
                # (2026-12-05 사용자 화면, 숭실대입구역 상도로 교차로: 회색 줄무늬가 길을 대각선으로 가로질렀다)
                # 횡단보도 점: 표시(1)가 있거나 횡단보도 선(15)이 닿은 점. 한쪽 차로의 횡단보도 점은 표시 없이 선만 닿아 있었다
                crossing_pt = flags.get(other, 0) & 1 or any(edges[k][3] == 15 for _, k, _ in inc[other])
                if (crossing_pt and edges[i][2] <= NEXT_ZEBRA_M
                        and (z is None or _zebra_m(z, lat[other] / 1e6, lng[other] / 1e6) <= _zebra_m(z, lat[u] / 1e6, lng[u] / 1e6))):
                    continue
            # 면의 길이는 쓰지 않는다: 상·하행이 따로 그려진 큰길은 면 하나가 두 선을 함께 건넌다 (선마다 건너는 거리는 _ew)
            face = z is not None and len(z) > 5 and z[5]
            w = 0.0 if zebra else (z[2] if z is not None and z[2] > 0 and not face else _ew(edges[i]))
            if not marked and z is None and edges[i][4] >= 3 and w >= 10 and in_cover(u) and not arm_far(u, i):
                continue   # 면 자료가 있는 곳인데 교차로 둘레 40 m 안에 이 큰길 가지를 건너는 횡단보도가 없다: 건너지 않는다
            if z is not None and z[3]:
                for c in (clones[p - 1], clones[p]):
                    flags[c] = flags.get(c, 0) | 2   # 자료에 신호등이 있다: 기다림 어림을 신호등으로
            # 표시가 없어도 큰길(2차로급 이상, 10 m 넘음)은 횡단보도가 있다고 본다 (OSM에 안 그려진 것). 좁은 길·회전 차로는 그냥 건넌다
            kind = 15 if marked or z is not None or (edges[i][4] >= 3 and w >= 10) else PLAIN_CROSS
            out.append((clones[p - 1], clones[p], w, kind, edges[i][4], 0))   # 급은 건너는 길의 급
    if mouths is not None:
        for u, (angles, clones, pos) in sec.items():
            k = len(angles)
            for a, i, v in inc[u]:
                if major[i] or edges[i][3] != 11 or edges[i][4] < 1:
                    continue   # 보행로·횡단보도 가지는 건너지 않는다
                z = arm_zebra(u, i)
                if z is None and not (flags.get(v, 0) & 1 and edges[i][2] <= MOUTH_NEAR_M):
                    continue
                p = bisect_right(angles, a) - 1
                a0, a1 = angles[p], angles[(p + 1) % k]
                span = (a1 - a0) % (2 * math.pi) or 2 * math.pi
                w = z[2] if z is not None and z[2] > 0 else MOUTH_W_M
                mouths.append((clones[p], a0, span, a, w))
    return lat, lng, out, flags


PLAZA_DOORS_MAX = 80     # 광장 하나에서 서로 다 잇는 드나드는 점 수 상한 (넘으면 가까운 것끼리만 — 아주 큰 광장)


def _is_plaza(tags, closed: bool, relation: bool = False) -> bool:
    """걸어서 아무 데나 지나갈 수 있는 땅 위의 면(광장): 닫힌 보행로 + area=yes. (area=yes가 없는 닫힌 보행로는 고리 길이다)
    multipolygon 관계는 그 자체로 면이라 area=yes가 없어도 광장이다. 층이 다른 면(layer·level·옥상·다리 위)은 땅의 길과
    곧게 잇거나 가로지르면 안 되니 뺀다 (2026-12-04 서울 곳곳 점검 #2: 건물 옥상 정원을 가로질렀다)."""
    if tags.get("layer", "0") not in ("0", "") or tags.get("level", "0") not in ("0", "")             or tags.get("bridge", "no") != "no" or tags.get("tunnel", "no") != "no" or tags.get("location") in ("roof", "rooftop"):
        return False
    return (closed and (relation or tags.get("area") == "yes")
            and tags.get("highway") in ("pedestrian", "footway", "path"))


def _on_a_roof(ring_ll: list, blocks: "_Blocks", xy, yards: "_Blocks | None" = None) -> bool:
    """광장 테두리 점 절반 넘게가 건물 안이면 옥상·데크 위 광장으로 본다 (태그 없이 건물 위에 그린 곳).
    건물 안뜰(multipolygon 건물의 구멍, yards)은 땅이라 건물 안으로 치지 않는다. 테두리가 건물 벽과 점을 같이 쓰면
    안/밖이 애매해서, 점마다 광장 가운데 쪽으로 1 m 옮겨서 본다."""
    polys, _ = blocks.near([p[0] for p in ring_ll], [p[1] for p in ring_ll], xy)
    holes = yards.near([p[0] for p in ring_ll], [p[1] for p in ring_ll], xy)[0] if yards else []
    pts = [xy(*p) for p in ring_ll]
    cx, cy = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
    n = 0
    for x, y in pts:
        d = math.hypot(cx - x, cy - y) or 1.0
        x, y = x + (cx - x) / d * min(1.0, d), y + (cy - y) / d * min(1.0, d)
        if any(_in_poly(x, y, bp) for bp in polys) and not any(_in_poly(x, y, h) for h in holes):
            n += 1
    return n * 2 > len(pts)


def _seg_cross(p, q, r, s) -> bool:
    """선분 pq와 rs가 끝점이 아닌 곳에서 엇갈리나 (평면 xy, m)."""
    def o(a, b, c):
        v = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        return 0 if abs(v) < 1e-6 else (1 if v > 0 else -1)
    return o(p, q, r) * o(p, q, s) < 0 and o(r, s, p) * o(r, s, q) < 0


def _in_poly(x: float, y: float, poly: list) -> bool:
    inside = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


STITCH_M = 10.0          # 광장 테두리에서 이 안의 길 점은 점을 같이 쓰지 않아도 광장과 잇는다 (바로 옆에 그려진 길)
BARRIERS = ("wall", "fence", "retaining_wall", "hedge", "guard_rail", "city_wall", "handrail")


class _Blocks:
    """건물(닫힌 면)과 담·펜스(선)를 칸에 나눠 두고, 광장 둘레에서 곧은 선이 막히는지 본다."""
    CELL = 0.002

    def __init__(self, buildings=None, barriers=None):
        from collections import defaultdict
        self.grid = defaultdict(list)
        for pts, closed in [(b, True) for b in buildings or ()] + [(b, False) for b in barriers or ()]:
            ys, xs = [p[0] for p in pts], [p[1] for p in pts]
            for cy in range(math.floor(min(ys) / self.CELL), math.floor(max(ys) / self.CELL) + 1):
                for cx in range(math.floor(min(xs) / self.CELL), math.floor(max(xs) / self.CELL) + 1):
                    self.grid[(cy, cx)].append((pts, closed))

    def near(self, ys, xs, xy):
        """위도 ys·경도 xs 범위 둘레의 (면 목록, 선분 목록) — xy로 평면 m에 옮겨서."""
        c = self.CELL
        found = {id(b): b for cy in range(math.floor((min(ys) - 1e-4) / c), math.floor((max(ys) + 1e-4) / c) + 1)
                 for cx in range(math.floor((min(xs) - 1e-4) / c), math.floor((max(xs) + 1e-4) / c) + 1)
                 for b in self.grid.get((cy, cx), ())}
        polys, segs = [], []
        for pts, closed in found.values():
            q = [xy(la, ln) for la, ln in pts]
            if closed:
                polys.append(q)
                segs += zip(q, q[1:] + q[:1])
            else:
                segs += zip(q, q[1:])
        return polys, segs


def _blocked(p, q, polys, segs) -> bool:
    mx, my = (p[0] + q[0]) / 2, (p[1] + q[1]) / 2
    return any(_seg_cross(p, q, r, s) for r, s in segs) or any(_in_poly(mx, my, bp) for bp in polys)


def plaza_stitch(lat: list, lng: list, rings: list, uses: dict, blocks: "_Blocks | None" = None,
                 skip: set | None = None) -> tuple[list, list]:
    """광장과, 광장에 점을 같이 쓰지 않고 바로 옆(STITCH_M 안)에 그려지거나 광장 안을 지나는 길을 잇는다.
    OSM에서 광장(면)과 옆 길을 따로 그려 둔 곳이 많다: 숭실대 학교 가운데 광장은 동쪽 길과 6 m 떨어져 그려져
    광장 안을 가로지르는 선이 있어도 들어갈 수 없었다 (2026-12-04).

    테두리 밖 가까운 점: 가장 가까운 테두리 위치에 새 점을 끼워(점에서 2 m 안이면 그 점) 곧게 잇는다.
    테두리 안의 점: 광장 안 드나드는 곳으로 돌려준다 (plaza_links가 다른 드나드는 곳과 잇는다).
    사이에 건물·담이 있으면 잇지 않는다. skip: 다리·굴·층이 다른 점 (잇지 않는다).
    lat·lng·rings·uses는 고친다 (새 점·끼운 점·드나드는 곳 표시). 돌려주는 것: (새 선 목록, 광장마다 안쪽 점 목록)."""
    blocks = blocks or _Blocks()
    skip = skip or set()
    n0 = len(lat)
    ay, ax = np.array(lat[:n0], dtype=np.int64), np.array(lng[:n0], dtype=np.int64)
    order = np.argsort(ay, kind="stable")
    ys_sorted = ay[order]
    dy, dx = round(STITCH_M / M_LAT * 1e6) + 1, round(STITCH_M / M_LNG * 1e6) + 1
    out, inner = [], []
    for r, ring0 in enumerate(rings):
        ring = ring0[:-1] if ring0[0] == ring0[-1] else list(ring0)
        if len(ring) < 3:
            inner.append([])
            continue
        la0, ln0 = lat[ring[0]] / 1e6, lng[ring[0]] / 1e6

        def xy(la, ln):
            return ((ln - ln0) * M_LNG, (la - la0) * M_LAT)

        poly = [xy(lat[i] / 1e6, lng[i] / 1e6) for i in ring]
        ys, xs = [lat[i] for i in ring], [lng[i] for i in ring]
        lo, hi = np.searchsorted(ys_sorted, min(ys) - dy), np.searchsorted(ys_sorted, max(ys) + dy, side="right")
        cand = order[lo:hi]
        cand = cand[(ax[cand] >= min(xs) - dx) & (ax[cand] <= max(xs) + dx)]
        on = set(ring)
        polys, segs = blocks.near([y / 1e6 for y in ys], [x / 1e6 for x in xs], xy)
        ins: dict[int, list] = {}       # 테두리 k번째 변 → [(비율, 새 점)]
        here = []
        for c in cand.tolist():
            if c in on or c in skip:
                continue
            p = xy(lat[c] / 1e6, lng[c] / 1e6)
            if _in_poly(p[0], p[1], poly):
                here.append(c)
                continue
            best = None
            for k, (a, b) in enumerate(zip(poly, poly[1:] + poly[:1])):
                vx, vy = b[0] - a[0], b[1] - a[1]
                L2 = vx * vx + vy * vy
                t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * vx + (p[1] - a[1]) * vy) / L2))
                q = (a[0] + t * vx, a[1] + t * vy)
                d = math.dist(p, q)
                if d <= STITCH_M and (best is None or d < best[0]):
                    best = (d, k, t, q)
            if best is None:
                continue
            d, k, t, q = best
            L = math.dist(poly[k], poly[(k + 1) % len(poly)])
            if t * L <= 2.0:
                q, tgt = poly[k], ring[k]
            elif (1 - t) * L <= 2.0:
                q, tgt = poly[(k + 1) % len(poly)], ring[(k + 1) % len(ring)]
            else:
                tgt = None
            if _blocked(p, q, polys, segs):
                continue
            if tgt is None:
                tgt = len(lat)
                lat.append(round((la0 + q[1] / M_LAT) * 1e6))
                lng.append(round((ln0 + q[0] / M_LNG) * 1e6))
                ins.setdefault(k, []).append((t, tgt))
            uses[tgt] = uses.get(tgt, 0) + 2
            out.append((c, tgt, max(math.dist(p, q), 0.1), 11, 0, 0, 0.0))
        if ins:   # 끼운 점을 테두리에 넣고 앞뒤 점과 잇는다 (원래 변도 남는다: 같은 길이라 길찾기에 해가 없다)
            nr = []
            for k, i in enumerate(ring):
                nr.append(i)
                prev = i
                for t, v in sorted(ins.get(k, ())):
                    nr.append(v)
                    out.append((prev, v, max(_m(lat[prev] / 1e6, lng[prev] / 1e6, lat[v] / 1e6, lng[v] / 1e6), 0.1), 11, 0, 0, 0.0))
                    prev = v
                if prev != i:
                    j = ring[(k + 1) % len(ring)]
                    out.append((prev, j, max(_m(lat[prev] / 1e6, lng[prev] / 1e6, lat[j] / 1e6, lng[j] / 1e6), 0.1), 11, 0, 0, 0.0))
            rings[r] = nr + [nr[0]]
        inner.append(here)
    return out, inner


def plaza_links(lat: list, lng: list, rings: list, uses: dict, buildings: list | None = None,
                inner: list | None = None, blocks: "_Blocks | None" = None) -> list:
    """광장을 가로지르는 선. 광장 테두리에서 다른 길과 만나는 점(드나드는 곳)끼리, 곧은 선이 광장 안으로만 지나가고
    건물·담을 뚫지 않으면 잇는다. OpenTripPlanner가 걷는 면(area)을 다루는 방식(visibility graph)과 같다.
    테두리만 있으면 광장을 빙 돌아서 실제보다 길어진다 (2026-12-04 숭실대 백마상·정문 광장: 학교 가운데 길 대신 사당로로 돌았다).

    lat·lng: 점 위치(백만분의 1도), rings: 광장마다 테두리 점 번호(처음 = 끝),
    uses: 점 번호 → 그 점을 지나는 길 수 (2 이상이면 다른 길과 만나는 점),
    buildings: 건물 테두리 [(위도, 경도), ...]의 목록 (blocks를 주면 그것을 쓴다),
    inner: 광장마다 광장 안에 있는 길 점 (plaza_stitch). 돌려주는 것: (a, b, 길이, 종류 11, 급 0, 보도 0, 0.0)의 목록."""
    blocks = blocks or _Blocks(buildings)
    out = []
    for r, ring in enumerate(rings):
        ring = ring[:-1] if ring[0] == ring[-1] else ring
        if len(ring) < 3:
            continue
        la0, ln0 = lat[ring[0]] / 1e6, lng[ring[0]] / 1e6

        def xy(la, ln):
            return ((ln - ln0) * M_LNG, (la - la0) * M_LAT)

        poly = [xy(lat[i] / 1e6, lng[i] / 1e6) for i in ring]
        doors = list(dict.fromkeys([i for i in ring if uses.get(i, 0) >= 2] + list((inner or [])[r] if inner else [])))
        if len(doors) < 2:
            continue
        polys, segs = blocks.near([lat[i] / 1e6 for i in ring], [lng[i] / 1e6 for i in ring], xy)
        edges = list(zip(poly, poly[1:] + poly[:1]))
        pos = {i: xy(lat[i] / 1e6, lng[i] / 1e6) for i in doors}
        if len(doors) <= PLAZA_DOORS_MAX:
            pairs = [(a, b) for k, a in enumerate(doors) for b in doors[k + 1:]]
        else:   # 아주 큰 광장: 드나드는 점마다 가까운 10개까지만
            pairs = sorted({(min(a, b), max(a, b)) for a in doors
                            for b in sorted(doors, key=lambda b: math.dist(pos[a], pos[b]))[1:11]})
        for a, b in pairs:
            p, q = pos[a], pos[b]
            d = math.dist(p, q)
            if d < 1.0 or any(_seg_cross(p, q, r_, s) for r_, s in edges):
                continue
            mx, my = (p[0] + q[0]) / 2, (p[1] + q[1]) / 2
            if not _in_poly(mx, my, poly) or _blocked(p, q, polys, segs):
                continue
            out.append((a, b, d, 11, 0, 0, 0.0))
    return out


BUILDING_MIN_M2 = 200.0   # 이보다 큰 건물만 도로망 파일에 넣는다 (안에서 출발하면 입구로 나가게, 지도에 파랗게 칠하게, osmwalk). 2026-12-05 500 → 200: 숭실대 연구관(466 m²)·글로벌브레인홀(448 m²) 안에서 건물로 못 알아봄. 더 작은 집은 어느 쪽 길이든 몇 m 차이
NOT_ENTRANCE = ("no", "emergency", "service", "garage", "staircase")   # 걸어서 드나드는 입구가 아닌 것


def _area_m2(pts) -> float:
    a = 0.0
    for (y1, x1), (y2, x2) in zip(pts, pts[1:] + pts[:1]):
        a += x1 * M_LNG * y2 * M_LAT - x2 * M_LNG * y1 * M_LAT
    return abs(a) / 2


def _areas(src: str) -> tuple[list, dict, list, list, list]:
    """원본을 한 번 더 읽어 면(area)을 모은다 — 닫힌 길과 multipolygon 관계 모두 (osmium 면 조립).
    돌려주는 것: 건물 테두리 [(위도, 경도), ...] 목록 (바깥 고리마다 하나), 건물 번호 → 입구 [(위도, 경도), ...],
    관계로 그려진 광장 [(바깥 고리 [(OSM 점 번호, 위도, 경도), ...], 구멍 [[(위도, 경도), ...], ...]), ...],
    건물 안뜰(건물 구멍) [[(위도, 경도), ...], ...], 역 건물(building=train_station) 테두리 [[(위도, 경도), ...], ...].
    광장이 관계로 그려진 곳(서울 169곳, 구멍 600개 — 서울광장·청계광장 같은 큰 광장)은 닫힌 길만 보면 빠진다."""
    ents: dict[int, tuple] = {}
    out, doors, plazas, yards, stations = [], {}, [], [], []
    fp = osmium.FileProcessor(src).with_areas().with_filter(osmium.filter.KeyFilter("building", "entrance", "highway"))
    for obj in fp:
        if obj.is_node():
            e = obj.tags.get("entrance")
            if e and e not in NOT_ENTRANCE and obj.location.valid() and _inside(obj.location.lat, obj.location.lon):
                ents[obj.id] = (obj.location.lat, obj.location.lon)
            continue
        if not obj.is_area():
            continue
        is_b = obj.tags.get("building", "no") != "no"
        is_p = not obj.from_way() and _is_plaza(obj.tags, True, relation=True)   # 닫힌 길 광장은 첫 읽기에서 이미 모았다
        if not (is_b or is_p):
            continue
        try:
            for ring in obj.outer_rings():
                pts = [(n.ref, n.lat, n.lon) for n in ring]
                if len(pts) < 4 or not _inside(pts[0][1], pts[0][2]):
                    continue
                if is_b:
                    d = [ents[r] for r, *_ in pts[:-1] if r in ents]
                    if d:
                        doors[len(out)] = d
                    out.append([(a, b) for _, a, b in pts[:-1]])
                    if obj.tags.get("building") == "train_station":
                        stations.append(out[-1])
                    yards += [[(n.lat, n.lon) for n in h][:-1] for h in obj.inner_rings(ring)]
                else:
                    holes = [[(n.lat, n.lon) for n in h][:-1] for h in obj.inner_rings(ring)]
                    plazas.append((pts, [h for h in holes if len(h) >= 3]))
        except osmium.InvalidLocationError:
            continue
    return out, doors, plazas, yards, stations


def plaza_doors(rings: list, edges: list) -> dict:
    """광장 테두리 점 중 드나드는 곳: 그 광장 테두리가 아닌 선이 닿는 점. 돌려주는 것: 점 번호 → 2 (plaza_links의 uses 모양)."""
    on = {i for r in rings for i in r}
    ring_e = {(min(a, b), max(a, b)) for r in rings for a, b in zip(r, r[1:])}
    out: dict[int, int] = {}
    for a, b, *_ in edges:
        if (a in on or b in on) and (min(a, b), max(a, b)) not in ring_e:
            if a in on:
                out[a] = 2
            if b in on:
                out[b] = 2
    return out


ALMOST_M = 6.0      # 끝이 막힌 보행로 끝점에서 이 안의 다른 길은 OSM에서 잇다 만 것으로 보고 잇는다
ALMOST_FAR_M = 40.0  # 단, 그 길이 지금 도로망으로 이만큼 안에서 이미 닿는 곳이면 잇지 않는다 (막다른 골목 끝 옆 같은 길)


def almost_junctions(lat: list, lng: list, edges: list, skip: set = frozenset(), blocks: "_Blocks | None" = None,
                     sided: bool = False) -> list:
    """OSM에서 잇다 만 곳(almost junction): 보행로·계단(급 0)의 끝이 막힌 점이 ALMOST_M 안의 다른 길과 점을 같이
    쓰지 않는 곳. 구로역 육교·계단 묶음은 옆 보도 몇 m 앞에서 끊겨 도로망과 떨어진 조각이었다 (2026-12-04).
    가장 가까운 점(없으면 선 위 자리에 새 점을 끼워)과 곧게 잇는다. 사이에 건물·담이 있거나, 그 자리가 지금 도로망으로
    ALMOST_FAR_M 안에서 이미 닿으면 잇지 않는다. skip: 다리·굴·층이 다른 점 (공중의 끝을 아래 길과 잇지 않는다).
    sided: 큰길을 양쪽 보도로 나눈 뒤(add_sides 다음)에 부른다 — 계단 끝은 보도에서 2~4 m인데 가운데 선에서는 10 m 넘는다.
    나누기 전이면 큰길 가운데 선(급 2 넘음)에는 끝점에만 잇는다. 건너는 선(종류 15·16)·다리·굴 선에는 잇지 않는다.
    lat·lng는 고친다(새 점). 돌려주는 것: 새 선 목록."""
    from collections import defaultdict
    adj: dict = defaultdict(list)
    for e in edges:
        a, b = e[0], e[1]
        if a != b:
            adj[a].append((b, e[2]))
            adj[b].append((a, e[2]))
    foot_end = set()
    for e in edges:
        if e[4] == 0 and e[3] in (11, 17):
            foot_end.update((e[0], e[1]))
    ends = [u for u in foot_end if u not in skip and len({v for v, _ in adj[u]}) == 1]
    if not ends:
        return []
    cell = 0.0002
    grid_n: dict = defaultdict(list)
    for u in adj:
        grid_n[(lat[u] // round(cell * 1e6), lng[u] // round(cell * 1e6))].append(u)
    grid_e: dict = defaultdict(list)
    for k, e in enumerate(edges):
        a, b = e[0], e[1]
        if a == b or a in skip or b in skip or e[3] in (12, 14, 15, 16):
            continue
        y0, y1 = sorted((lat[a], lat[b]))
        x0, x1 = sorted((lng[a], lng[b]))
        c = round(cell * 1e6)
        if (y1 - y0) // c * ((x1 - x0) // c) > 400:
            continue
        for cy in range(y0 // c, y1 // c + 1):
            for cx in range(x0 // c, x1 // c + 1):
                grid_e[(cy, cx)].append(k)
    c = round(cell * 1e6)
    out = []
    for u in ends:
        if len({v for v, _ in adj[u]}) != 1:   # 앞에서 다른 끝과 이어졌다
            continue
        la0, ln0 = lat[u] / 1e6, lng[u] / 1e6
        xy = lambda la, ln: ((ln - ln0) * M_LNG, (la - la0) * M_LAT)   # noqa: E731
        cy, cx = lat[u] // c, lng[u] // c
        # 지금 도로망으로 ALMOST_FAR_M 안에서 닿는 점들
        near = {u: 0.0}
        heap = [(0.0, u)]
        while heap:
            d, x = heapq.heappop(heap)
            if d > near.get(x, math.inf):
                continue
            for y, L in adj[x]:
                nd = d + L
                if nd <= ALMOST_FAR_M and nd < near.get(y, math.inf):
                    near[y] = nd
                    heapq.heappush(heap, (nd, y))
        best = None
        for gy in (cy - 1, cy, cy + 1):
            for gx in (cx - 1, cx, cx + 1):
                for k in grid_e.get((gy, gx), ()):
                    e = edges[k]
                    a, b = e[0], e[1]
                    if a in near and b in near:
                        continue
                    pa, pb = xy(lat[a] / 1e6, lng[a] / 1e6), xy(lat[b] / 1e6, lng[b] / 1e6)
                    vx, vy = pb[0] - pa[0], pb[1] - pa[1]
                    L2 = vx * vx + vy * vy
                    t = 0.0 if L2 == 0 else max(0.0, min(1.0, (-pa[0] * vx - pa[1] * vy) / L2))
                    q = (pa[0] + t * vx, pa[1] + t * vy)
                    d = math.hypot(*q)
                    if d <= ALMOST_M and (best is None or d < best[0]):
                        best = (d, k, t, q)
        if best is None:
            continue
        d, k, t, q = best
        e = edges[k]
        a, b = e[0], e[1]
        L = e[2] or 0.1
        if t * L <= 2.0 and a not in near:
            tgt, q = a, xy(lat[a] / 1e6, lng[a] / 1e6)
        elif (1 - t) * L <= 2.0 and b not in near:
            tgt, q = b, xy(lat[b] / 1e6, lng[b] / 1e6)
        else:
            tgt = None
        if blocks is not None:
            polys, segs = blocks.near([la0, la0 + q[1] / M_LAT], [ln0, ln0 + q[0] / M_LNG], xy)
            if _blocked((0.0, 0.0), q, polys, segs):
                continue
        if tgt is None and e[4] >= 2 and not sided:   # 큰길 가운데 선은 나중에 양쪽 보도로 나뉜다 (add_sides): 끝점에만
            continue
        if tgt is None:   # 선 위에 새 점: 원래 선은 두고 양쪽 끝과 같은 종류로 잇는다
            tgt = len(lat)
            lat.append(round((la0 + q[1] / M_LAT) * 1e6))
            lng.append(round((ln0 + q[0] / M_LNG) * 1e6))
            out.append((a, tgt, max(e[2] * t, 0.1), *e[3:]))
            out.append((tgt, b, max(e[2] * (1 - t), 0.1), *e[3:]))
        out.append((u, tgt, max(math.hypot(*q), 0.1), 11, 0, 0, 0.0))
        adj[u].append((tgt, 0.1))   # 같은 끝을 두 번 잇지 않게, 짝도 끝이 아니게
        adj[tgt].append((u, 0.1))
    return out


RAILS = ("rail", "subway", "light_rail", "narrow_gauge")
STATION_DOOR_M = 12.0     # 역 건물 테두리에서 이 안의 길 점은 역 안 통로로 드나든다
STATION_CLIMB_M = 20.0    # 역 안 통로는 철길 위로 오르내린다: 계단 두 번을 거리로 어림해 더한다
STATION_NEAREST = 3       # 드나드는 점마다 건너편의 가까운 점 몇 개와 잇나


def station_links(lat: list, lng: list, stations: list, rails: list, edges: list, skip: set = frozenset()) -> list:
    """철길 위에 걸친 역 건물(building=train_station)의 자유통로: OSM에는 역 건물 면만 있고 그 안에서 철길을 건너는
    통로가 거의 없다(송내역·구로역, 2026-12-04 자동 점검에서 4~6배 돌거나 못 찾음). 역 건물이 땅 위 철길과 겹치면
    건물 테두리 STATION_DOOR_M 안의 길 점들을 철길 건너편의 가까운 점들과 잇는다 (가운데가 건물 안인 선만).
    길이 = 곧은 거리 × 1.3 + STATION_CLIMB_M, 종류 12(육교처럼 위로 건넘). skip: 지하·굴 점 (역 통로와 잇지 않는다).
    stations: [[(위도, 경도), ...], ...], rails: 땅 위 철길 [[(위도, 경도), ...], ...]."""
    if not stations or not rails:
        return []
    cell = 0.001
    rail_cells: dict = {}
    for r in rails:
        for p, q in zip(r, r[1:]):   # 긴 선분은 지나는 칸마다 (끝점 칸만 넣으면 역 둘레 칸에서 안 보인다)
            n = max(1, math.ceil(max(abs(q[0] - p[0]), abs(q[1] - p[1])) / (cell / 2)))
            for c in {(math.floor((p[0] + (q[0] - p[0]) * k / n) / cell), math.floor((p[1] + (q[1] - p[1]) * k / n) / cell))
                      for k in range(n + 1)}:
                rail_cells.setdefault(c, []).append((p, q))
    used = {i for a, b, *_ in edges for i in (a, b)}
    node_cells: dict = {}
    for i in used:
        if i not in skip:
            node_cells.setdefault((math.floor(lat[i] / 1e6 / cell), math.floor(lng[i] / 1e6 / cell)), []).append(i)
    out = []
    for poly in stations:
        if len(poly) < 3:
            continue
        la0, ln0 = poly[0]
        xy = lambda la, ln: ((ln - ln0) * M_LNG, (la - la0) * M_LAT)   # noqa: E731
        P = [xy(*p) for p in poly]
        ys, xs = [p[0] for p in poly], [p[1] for p in poly]
        pad = 0.0003
        cy = range(math.floor((min(ys) - pad) / cell), math.floor((max(ys) + pad) / cell) + 1)
        cx = range(math.floor((min(xs) - pad) / cell), math.floor((max(xs) + pad) / cell) + 1)
        segs = {s for y in cy for x in cx for s in rail_cells.get((y, x), ())}
        R = [(xy(*p), xy(*q)) for p, q in segs]
        ring = list(zip(P, P[1:] + P[:1]))
        if not any(_in_poly(*a, P) or _in_poly(*b, P) or any(_seg_cross(a, b, r, s) for r, s in ring) for a, b in R):
            continue   # 철길과 겹치지 않는 역 건물 (지하역, 철길 옆 역사)

        def gap(p):
            if _in_poly(*p, P):
                return 0.0
            best = math.inf
            for (x1, y1), (x2, y2) in ring:
                dx, dy = x2 - x1, y2 - y1
                t = max(0.0, min(1.0, ((p[0] - x1) * dx + (p[1] - y1) * dy) / (dx * dx + dy * dy or 1)))
                best = min(best, math.hypot(p[0] - x1 - t * dx, p[1] - y1 - t * dy))
            return best

        doors = [(i, xy(lat[i] / 1e6, lng[i] / 1e6)) for y in cy for x in cx for i in node_cells.get((y, x), ())]
        doors = [(i, p) for i, p in doors if gap(p) <= STATION_DOOR_M]
        seen = set()
        for i, p in doors:
            other = []
            for j, q in doors:
                if j == i or not any(_seg_cross(p, q, r, s) for r, s in R):
                    continue
                if not _in_poly((p[0] + q[0]) / 2, (p[1] + q[1]) / 2, P):
                    continue
                other.append((math.hypot(p[0] - q[0], p[1] - q[1]), j))
            for d, j in sorted(other)[:STATION_NEAREST]:
                key = (min(i, j), max(i, j))
                if key not in seen:
                    seen.add(key)
                    out.append((i, j, d * 1.3 + STATION_CLIMB_M, 12, 0, 0, 0.0))
    return out


def build(src: str, out: str, sides: bool = True, dump_plazas: str | None = None) -> None:
    t0 = time.time()
    ids: dict[int, int] = {}        # OSM 점 번호 → 우리 번호
    lat: list[int] = []
    lng: list[int] = []
    flag: dict[int, int] = {}       # OSM 점 번호 → 표시
    edges: list[tuple] = []   # (a, b, 길이, 종류, 급, 보도, 건너는 거리)
    side_n = [0] * 5               # 보도 표시마다 길 수 (sides 인자와 이름이 겹쳐 --no-sides가 듣지 않던 것, 2026-12-04)
    mouths: list = []
    blocked: set[int] = set()       # 지나갈 수 없는 점 (닫힌 문 등): 그 점에 닿는 선을 만들지 않는다
    rings: list[list[int]] = []     # 광장 테두리 점 번호들
    barriers: list[list] = []       # 담·펜스 선 [(위도, 경도), ...] (광장 잇기를 막는다)
    layered: set[int] = set()       # 다리·굴·다른 층 길의 점 (광장과 잇지 않는다)
    under: set[int] = set()         # 굴·지하 길의 점 (역 안 통로와 잇지 않는다)
    rails: list[list] = []          # 땅 위 철길 [(위도, 경도), ...] (역 안 통로가 건너는 것)

    def idx(n) -> int:
        i = ids.get(n.ref)
        if i is None:
            i = ids[n.ref] = len(lat)
            lat.append(round(n.lat * 1e6))
            lng.append(round(n.lon * 1e6))
        return i

    fp = osmium.FileProcessor(src).with_locations().with_filter(osmium.filter.KeyFilter("highway", "barrier", "railway"))
    ways = 0
    for obj in fp:
        if obj.is_node():
            loc = obj.location
            if not loc.valid() or not _inside(loc.lat, loc.lon):
                continue
            hw, cr = obj.tags.get("highway"), obj.tags.get("crossing")
            f = 0
            if hw == "crossing" or cr:
                f |= 1
            if hw == "traffic_signals" or cr == "traffic_signals" or obj.tags.get("crossing:signals") == "yes":
                f |= 2
            if f:
                flag[obj.id] = f
            if _blocks(obj.tags):
                blocked.add(obj.id)
            continue
        if not obj.is_way():
            continue
        road = _road_class(obj.tags)
        if road is None:
            t = obj.tags
            if t.get("railway") in RAILS and "highway" not in t and t.get("tunnel", "no") == "no"                     and t.get("bridge", "no") == "no" and t.get("layer", "0") in ("0", ""):
                try:
                    pts = [(n.lat, n.lon) for n in obj.nodes]
                except osmium.InvalidLocationError:
                    continue
                if any(_inside(a, b) for a, b in pts):
                    rails.append(pts)
            elif obj.tags.get("barrier") in BARRIERS and "highway" not in obj.tags:
                try:
                    pts = [(n.lat, n.lon) for n in obj.nodes]
                except osmium.InvalidLocationError:
                    continue
                if len(pts) >= 2 and any(_inside(a, b) for a, b in pts):
                    barriers.append(pts)
            continue
        kind = _kind(obj.tags)
        side = _side(obj.tags, road)
        width = _width(obj.tags, road) if road >= 2 else 0.0
        nodes = [n for n in obj.nodes if n.location.valid()]
        if not any(_inside(n.lat, n.lon) for n in nodes):
            continue
        ways += 1
        side_n[side] += 1
        if (obj.tags.get("bridge", "no") != "no" or obj.tags.get("tunnel", "no") != "no"
                or obj.tags.get("layer", "0") != "0" or obj.tags.get("indoor", "no") != "no"):
            layered.update(idx(n) for n in nodes if n.ref not in blocked)
        if _kind(obj.tags) == 14 or obj.tags.get("tunnel", "no") != "no":
            under.update(idx(n) for n in nodes if n.ref not in blocked)
        if _is_plaza(obj.tags, len(nodes) >= 4 and nodes[0].ref == nodes[-1].ref):
            rings.append([idx(n) for n in nodes if n.ref not in blocked])
        for a, b in zip(nodes, nodes[1:]):
            if a.ref == b.ref or a.ref in blocked or b.ref in blocked:
                continue
            ia, ib = idx(a), idx(b)
            edges.append((ia, ib, _m(a.lat, a.lon, b.lat, b.lon), kind, road, side, width))
    print(f"읽음: 길 {ways}개, 점 {len(lat)}개, 선 {len(edges)}개, 표시된 점 {len(flag)}개, 막힌 점 {len(blocked)}개 ({time.time() - t0:.0f}초)", flush=True)
    print(f"길의 보도 표시 (모름·있음·따로·없음·진입로): {side_n}", flush=True)

    t1 = time.time()
    buildings, doors, rel_plazas, yards, stations = _areas(src)
    holes: list = []
    for pts, hs in rel_plazas:   # 관계로 그려진 광장: 테두리를 걷는 선으로 넣고(테두리 길에 태그가 없는 곳이 많다) 구멍은 막힌 곳으로
        ring = []
        for ref, la, ln in pts:
            if ref in blocked:
                continue
            i = ids.get(ref)
            if i is None:
                i = ids[ref] = len(lat)
                lat.append(round(la * 1e6))
                lng.append(round(ln * 1e6))
            ring.append(i)
        if len(ring) < 4:
            continue
        for a, b in zip(ring, ring[1:]):
            if a != b:
                edges.append((a, b, _m(lat[a] / 1e6, lng[a] / 1e6, lat[b] / 1e6, lng[b] / 1e6), 11, 0, 0, 0.0))
        rings.append(ring if ring[0] == ring[-1] else ring + [ring[0]])
        holes += hs
    big = [k for k, b in enumerate(buildings) if _area_m2(b) >= BUILDING_MIN_M2]
    print(f"건물 {len(buildings)}채 (입구 표시 {len(doors)}채), 넓이 {BUILDING_MIN_M2:.0f} m² 넘는 것 {len(big)}채 ({time.time() - t1:.0f}초)", flush=True)
    if rings:
        t1 = time.time()
        cell = 0.002
        cells = {(math.floor(lat[i] / 1e6 / cell) + dy, math.floor(lng[i] / 1e6 / cell) + dx)
                 for r in rings for i in r for dy in (-1, 0, 1) for dx in (-1, 0, 1)}
        bld = [b for b in buildings if any((math.floor(la / cell), math.floor(ln / cell)) in cells for la, ln in b)]
        blocks = _Blocks(bld + holes, barriers)
        roof_blocks, yard_blocks = _Blocks(bld), _Blocks([y for y in yards if len(y) >= 3])
        n0 = len(rings)
        keep = []
        for r in rings:
            ll = [(lat[i] / 1e6, lng[i] / 1e6) for i in r[:-1]]
            la0, ln0 = ll[0]
            if not _on_a_roof(ll, roof_blocks, lambda la, ln: ((ln - ln0) * M_LNG, (la - la0) * M_LAT), yard_blocks):
                keep.append(r)
        rings = keep
        print(f"옥상·데크 위로 보고 뺀 광장 {n0 - len(rings)}곳", flush=True)
        on_ring = {i for r in rings for i in r}
        stitch, inner = plaza_stitch(lat, lng, rings, {}, blocks, layered - on_ring)
        edges += stitch
        links = plaza_links(lat, lng, rings, plaza_doors(rings, edges), inner=inner, blocks=blocks)
        edges += links
        if dump_plazas:   # 점검용: 광장 테두리 [(위도, 경도), ...] 목록
            import json
            with open(dump_plazas, "w", encoding="utf-8") as f:
                json.dump([[(lat[i] / 1e6, lng[i] / 1e6) for i in r] for r in rings], f)
        print(f"광장 {len(rings)}곳 (관계 {len(rel_plazas)}곳·구멍 {len(holes)}개), 근처 건물 {len(bld)}채·담 {len(barriers)}개, "
              f"옆 길과 잇는 선 {len(stitch)}개, "
              f"광장 가로지르는 선 {len(links)}개 ({time.time() - t1:.0f}초)", flush=True)
    t1 = time.time()
    st_links = station_links(lat, lng, stations, rails, edges, under)
    edges += st_links
    print(f"역 건물 {len(stations)}채·땅 위 철길 {len(rails)}개, 역 안 통로 선 {len(st_links)}개 ({time.time() - t1:.0f}초)", flush=True)
    flag_i = {ids[o]: f for o, f in flag.items() if o in ids}
    if sides:
        t1 = time.time()
        zebras = None
        try:
            from crosswalks import load_crosswalks
            zebras = [(c.lat, c.lng, c.length_m, c.has_signal, c.axis_deg) for c in
                      load_crosswalks(str(Path(__file__).resolve().parent.parent / "deploy-data" / "crosswalks.csv"))
                      if _inside(c.lat, c.lng)]
            print(f"횡단보도 자료 {len(zebras)}곳", flush=True)
        except (OSError, ImportError, ValueError) as e:
            print(f"횡단보도 자료 없음 ({type(e).__name__}) — OSM 표시만 쓴다", flush=True)
        faces = load_faces(str(Path(__file__).resolve().parent.parent / "deploy-data" / "crosswalk_faces.csv"))
        print(f"횡단보도 면 {len(faces)}개", flush=True)
        lat, lng, edges, flag_i = add_sides(lat, lng, edges, flag_i, zebras, mouths, faces)
        print(f"양쪽 보도: 점 {len(lat)}개, 선 {len(edges)}개, 골목 어귀 횡단보도 {len(mouths)}개 ({time.time() - t1:.0f}초)", flush=True)
    t1 = time.time()   # 잇다 만 끝: 보도를 나눈 뒤 (계단 끝이 보도 몇 m 앞에서 끊긴 곳)
    almost = almost_junctions(lat, lng, edges, layered | under, _Blocks(buildings, barriers), sided=sides)
    edges += almost
    print(f"잇다 만 보행로 끝 이은 선 {len(almost)}개 ({time.time() - t1:.0f}초)", flush=True)
    save(out, lat, lng, edges, flag_i, Path(src).name, sides, mouths, [(buildings[k], doors.get(k, [])) for k in big])
    print(f"저장: {out} ({Path(out).stat().st_size / 1e6:.1f} MB, {time.time() - t0:.0f}초)")


def save(out: str, lat: list, lng: list, edges: list, flag_i: dict, name: str, sided: bool, mouths=None,
         buildings=None) -> None:
    """buildings: [(테두리 [(위도, 경도), ...], 입구 [(위도, 경도), ...]), ...] — 건물 안에서 출발·도착할 때 입구로 (osmwalk)."""
    n = len(lat)
    buildings = buildings or []
    b_ptr = np.cumsum([0] + [len(b) for b, _ in buildings]).astype(np.int32)
    b_pts = np.array([p for b, _ in buildings for p in b], dtype=np.float64).reshape(-1, 2)
    e_pts = np.array([(*p, k) for k, (_, d) in enumerate(buildings) for p in d], dtype=np.float64).reshape(-1, 3)
    e = np.array([(a, b) for a, b, *_ in edges], dtype=np.int32)
    ln = np.array([x[2] for x in edges], dtype=np.float32)
    kd = np.array([x[3] for x in edges], dtype=np.uint8)
    rd = np.array([x[4] for x in edges], dtype=np.uint8)
    sd = np.array([x[5] for x in edges], dtype=np.uint8)
    # 걷는 길은 양쪽으로 다닌다: 선마다 두 방향
    src_i = np.concatenate([e[:, 0], e[:, 1]])
    dst_i = np.concatenate([e[:, 1], e[:, 0]])
    order = np.argsort(src_i, kind="stable")
    indptr = np.zeros(n + 1, dtype=np.int64)
    np.add.at(indptr, src_i + 1, 1)
    indptr = np.cumsum(indptr).astype(np.int32)
    node_flag = np.zeros(n, dtype=np.uint8)
    for i, f in flag_i.items():
        node_flag[i] = f
    np.savez_compressed(
        out, lat=np.array(lat, dtype=np.int32), lng=np.array(lng, dtype=np.int32), indptr=indptr,
        nbr=dst_i[order], length=np.concatenate([ln, ln])[order], kind=np.concatenate([kd, kd])[order],
        road=np.concatenate([rd, rd])[order], side=np.concatenate([sd, sd])[order], node_flag=node_flag,
        built=np.array([date.today().isoformat(), name]), sided=np.array([1 if sided else 0], dtype=np.uint8),
        mouth_node=np.array([m[0] for m in mouths or []], dtype=np.int32),
        mouth_geo=np.array([m[1:] for m in mouths or []], dtype=np.float32).reshape(-1, 4),
        bld_ptr=b_ptr, bld_lat=np.round(b_pts[:, 0] * 1e6).astype(np.int32), bld_lng=np.round(b_pts[:, 1] * 1e6).astype(np.int32),
        door_lat=np.round(e_pts[:, 0] * 1e6).astype(np.int32), door_lng=np.round(e_pts[:, 1] * 1e6).astype(np.int32),
        door_bld=e_pts[:, 2].astype(np.int32))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    rest = sys.argv[3:]
    build(sys.argv[1], sys.argv[2], sides="--no-sides" not in rest,
          dump_plazas=rest[rest.index("--dump-plazas") + 1] if "--dump-plazas" in rest else None)
