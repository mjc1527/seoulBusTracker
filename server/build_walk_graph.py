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
END_CROSS_M = 8.0      # 큰길이 끝나고 이어지는 작은 길을 건너는 거리 어림
PLAIN_CROSS = 16       # 횡단보도 표시 없이 좁은 길을 건너는 선의 종류 (TMAP은 이런 곳을 횡단보도(15)로 세지 않는다. 답에서는 11)
NEXT_ZEBRA_M = 30.0    # 교차로 점에서 이 안에 횡단보도 점이 있으면 교차로 점에서는 건너는 선을 만들지 않는다    # 길의 급마다 건너는 거리 어림 (osmwalk.CROSS_WIDTH_M과 같다)
M_LAT = 111_320.0
M_LNG = 111_320.0 * math.cos(math.radians(37.55))


def _ew(e) -> float:
    """선 e의 건너는 거리: 7번째 값(_width)이 있으면 그것, 없으면 급마다의 값."""
    return e[6] if len(e) > 6 and e[6] > 0 else WIDTH_M.get(e[4], 12.0)


ZEBRA_NEAR_M = 15.0    # 횡단보도 자료(전국횡단보도표준데이터)의 자리가 큰길 가지에서 이 안이면 그 가지의 횡단보도로 본다


def _zebra_grid(zebras) -> dict:
    """횡단보도 자료 [(위도, 경도, 길이 m, 신호등 있음), ...] → 약 50 m 칸마다 목록."""
    grid: dict = {}
    for z in zebras or ():
        grid.setdefault((int(z[0] // 0.0005), int(z[1] // 0.0005)), []).append(z)
    return grid


def _zebra_near(grid: dict, la: float, ln: float, within: float):
    """(위도, 경도)에서 within m 안의 가장 가까운 횡단보도 자료. 없으면 None."""
    best, cy, cx = None, int(la // 0.0005), int(ln // 0.0005)
    for y in (cy - 1, cy, cy + 1):
        for x in (cx - 1, cx, cx + 1):
            for z in grid.get((y, x), ()):
                d = math.hypot((z[0] - la) * M_LAT, (z[1] - ln) * M_LNG)
                if d <= within and (best is None or d < best[0]):
                    best = (d, z)
    return best[1] if best else None


def add_sides(lat: list, lng: list, edges: list, flags: dict, zebras=None) -> tuple[list, list, list, dict]:
    """큰길 가운데 선을 양쪽 보도 + 건너는 선으로 바꾼다. lat·lng: 점 위치(백만분의 1도), edges: (a, b, 길이, 종류, 급, 보도),
    flags: 점 번호 → 표시. 새 (lat, lng, edges, flags)를 돌려준다. 원래 큰길 점은 선이 없는 점으로 남는다.
    zebras: 횡단보도 자료 [(위도, 경도, 길이 m, 신호등 있음), ...] (도). 큰길 가지 가까이에 있으면 그 가지의 건너는 선을
    횡단보도로 하고 길이(있으면)·신호등을 쓴다. OSM에 안 그려진 횡단보도가 많아서다 (서울 둘레 자료 2만 7천여 곳)."""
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
        return _zebra_near(grid, la, ln, ZEBRA_NEAR_M)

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
            if not marked and z is None:
                other = edges[i][1] if edges[i][0] == u else edges[i][0]
                if flags.get(other, 0) & 1 and edges[i][2] <= NEXT_ZEBRA_M:
                    continue   # 교차로 바로 옆(30 m 안) 횡단보도 점에서 건넌다: 교차로 점에서 또 만들면 건넘이 겹친다
            w = 0.0 if zebra else (z[2] if z is not None and z[2] > 0 else _ew(edges[i]))
            if z is not None and z[3]:
                for c in (clones[p - 1], clones[p]):
                    flags[c] = flags.get(c, 0) | 2   # 자료에 신호등이 있다: 기다림 어림을 신호등으로
            # 표시가 없어도 큰길(2차로급 이상, 10 m 넘음)은 횡단보도가 있다고 본다 (OSM에 안 그려진 것). 좁은 길·회전 차로는 그냥 건넌다
            kind = 15 if marked or z is not None or (edges[i][4] >= 3 and w >= 10) else PLAIN_CROSS
            out.append((clones[p - 1], clones[p], w, kind, edges[i][4], 0))   # 급은 건너는 길의 급
    return lat, lng, out, flags


def build(src: str, out: str, sides: bool = True) -> None:
    t0 = time.time()
    ids: dict[int, int] = {}        # OSM 점 번호 → 우리 번호
    lat: list[int] = []
    lng: list[int] = []
    flag: dict[int, int] = {}       # OSM 점 번호 → 표시
    edges: list[tuple] = []   # (a, b, 길이, 종류, 급, 보도, 건너는 거리)
    sides = [0] * 5
    blocked: set[int] = set()       # 지나갈 수 없는 점 (닫힌 문 등): 그 점에 닿는 선을 만들지 않는다

    def idx(n) -> int:
        i = ids.get(n.ref)
        if i is None:
            i = ids[n.ref] = len(lat)
            lat.append(round(n.lat * 1e6))
            lng.append(round(n.lon * 1e6))
        return i

    fp = osmium.FileProcessor(src).with_locations().with_filter(osmium.filter.KeyFilter("highway", "barrier"))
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
            continue
        kind = _kind(obj.tags)
        side = _side(obj.tags, road)
        width = _width(obj.tags, road) if road >= 2 else 0.0
        nodes = [n for n in obj.nodes if n.location.valid()]
        if not any(_inside(n.lat, n.lon) for n in nodes):
            continue
        ways += 1
        sides[side] += 1
        for a, b in zip(nodes, nodes[1:]):
            if a.ref == b.ref or a.ref in blocked or b.ref in blocked:
                continue
            ia, ib = idx(a), idx(b)
            edges.append((ia, ib, _m(a.lat, a.lon, b.lat, b.lon), kind, road, side, width))
    print(f"읽음: 길 {ways}개, 점 {len(lat)}개, 선 {len(edges)}개, 표시된 점 {len(flag)}개, 막힌 점 {len(blocked)}개 ({time.time() - t0:.0f}초)", flush=True)
    print(f"길의 보도 표시 (모름·있음·따로·없음·진입로): {sides}", flush=True)

    flag_i = {ids[o]: f for o, f in flag.items() if o in ids}
    if sides:
        t1 = time.time()
        zebras = None
        try:
            from crosswalks import load_crosswalks
            zebras = [(c.lat, c.lng, c.length_m, c.has_signal) for c in
                      load_crosswalks(str(Path(__file__).resolve().parent.parent / "deploy-data" / "crosswalks.csv"))
                      if _inside(c.lat, c.lng)]
            print(f"횡단보도 자료 {len(zebras)}곳", flush=True)
        except (OSError, ImportError, ValueError) as e:
            print(f"횡단보도 자료 없음 ({type(e).__name__}) — OSM 표시만 쓴다", flush=True)
        lat, lng, edges, flag_i = add_sides(lat, lng, edges, flag_i, zebras)
        print(f"양쪽 보도: 점 {len(lat)}개, 선 {len(edges)}개 ({time.time() - t1:.0f}초)", flush=True)
    save(out, lat, lng, edges, flag_i, Path(src).name, sides)
    print(f"저장: {out} ({Path(out).stat().st_size / 1e6:.1f} MB, {time.time() - t0:.0f}초)")


def save(out: str, lat: list, lng: list, edges: list, flag_i: dict, name: str, sided: bool) -> None:
    n = len(lat)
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
        built=np.array([date.today().isoformat(), name]), sided=np.array([1 if sided else 0], dtype=np.uint8))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    build(sys.argv[1], sys.argv[2], sides="--no-sides" not in sys.argv[3:])
