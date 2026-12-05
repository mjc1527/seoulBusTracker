"""OSM 걷는 길 계산 (osmwalk). 작은 가짜 도로망으로 본다.

    A ── 보도 ── B ── 보도 ── C        (위쪽 보도, 동서 방향)
    │            ┆ 횡단보도(15)  │
    │            ┆             │
    D ══ 큰길 가운데 선 ══ E ══ F      (아래, 큰길)
    ↓ D는 G(아래쪽 보도)와 큰길 가운데 선으로만 이어진다
"""
import math
from types import SimpleNamespace

import numpy as np
import pytest

import osmwalk
from walkroute import parse_tmap_route, walk_line

M = 1 / 111_320   # 1 m를 위도로


def _graph(tmp_path, monkeypatch):
    # 점: 위도 37.5 둘레, 100 m 간격
    pts = {"A": (0, 0), "B": (0, 100), "C": (0, 200), "D": (-60, 0), "E": (-60, 100), "F": (-60, 200), "G": (-120, 100)}
    names = list(pts)
    lat = np.array([round((37.5 + y * M) * 1e6) for y, _ in pts.values()], dtype=np.int32)
    lng = np.array([round((127.0 + x * M / 0.7934) * 1e6) for _, x in pts.values()], dtype=np.int32)
    # (a, b, 길이, 종류, 길의 급)
    E = [("A", "B", 100, 11, 0), ("B", "C", 100, 11, 0), ("A", "D", 60, 11, 0), ("C", "F", 60, 11, 0),
         ("B", "E", 60, 15, 0), ("D", "E", 100, 11, 4), ("E", "F", 100, 11, 4), ("E", "G", 60, 17, 0)]
    src, dst, ln, kd, rd = [], [], [], [], []
    for a, b, m, k, r in E:
        for x, y in ((a, b), (b, a)):
            src.append(names.index(x)); dst.append(names.index(y)); ln.append(m); kd.append(k); rd.append(r)
    order = np.argsort(src, kind="stable")
    indptr = np.zeros(len(names) + 1, dtype=np.int32)
    np.add.at(indptr, np.array(src) + 1, 1)
    path = tmp_path / "g.npz"
    np.savez(path, lat=lat, lng=lng, indptr=np.cumsum(indptr).astype(np.int32), nbr=np.array(dst, np.int32)[order],
             length=np.array(ln, np.float32)[order], kind=np.array(kd, np.uint8)[order],
             road=np.array(rd, np.uint8)[order], node_flag=np.zeros(len(names), np.uint8), built=np.array(["t", "t"]))
    monkeypatch.setenv("WALK_GRAPH", str(path))
    monkeypatch.setattr(osmwalk, "_g", None)
    monkeypatch.setattr(osmwalk, "_failed_at", None)
    return {n: (float(lat[i]) / 1e6, float(lng[i]) / 1e6) for i, n in enumerate(names)}


def test_answer_reads_like_tmap(tmp_path, monkeypatch):
    p = _graph(tmp_path, monkeypatch)
    d = osmwalk.walk(p["A"], p["C"])
    w = parse_tmap_route(d)
    assert w.total_m == pytest.approx(200, abs=1) and w.crossings == ()
    line = walk_line(d)
    assert line[0] == pytest.approx(list(p["A"]), abs=1e-6) and line[-1] == pytest.approx(list(p["C"]), abs=1e-6)


def test_crossing_and_steps_are_marked(tmp_path, monkeypatch):
    p = _graph(tmp_path, monkeypatch)
    d = osmwalk.walk(p["B"], p["G"])
    kinds = [f["properties"]["facilityType"] for f in d["features"]]
    assert kinds == ["15", "17"]
    w = parse_tmap_route(d)
    assert len(w.crossings) == 1 and w.crossings[0].length_m == pytest.approx(60, abs=1)
    assert w.flat_m == pytest.approx(60 + 60 / 0.80, abs=1)   # 계단은 평지보다 느리다


def test_big_road_centerline_is_avoided_when_a_crosswalk_is_close(tmp_path, monkeypatch):
    # D → E: 큰길 가운데 선이면 100 m, 보도+횡단보도면 A·B 둘러 220 m. 큰길 비용 3배(300) → 보도로 간다
    p = _graph(tmp_path, monkeypatch)
    kinds = [f["properties"]["facilityType"] for f in osmwalk.walk(p["D"], p["E"])["features"]]
    assert "15" in kinds


def test_start_off_the_network_is_joined_straight(tmp_path, monkeypatch):
    p = _graph(tmp_path, monkeypatch)
    off = (p["A"][0] + 20 * M, p["A"][1])
    w = parse_tmap_route(osmwalk.walk(off, p["B"]))
    assert w.total_m == pytest.approx(120, abs=1.5)


def test_too_far_from_any_path_is_none(tmp_path, monkeypatch):
    p = _graph(tmp_path, monkeypatch)
    assert osmwalk.walk((p["A"][0] + 2000 * M, p["A"][1]), p["B"]) is None


def test_missing_graph_is_none(tmp_path, monkeypatch):
    monkeypatch.setenv("WALK_GRAPH", str(tmp_path / "none.npz"))
    monkeypatch.setattr(osmwalk, "_g", None)
    monkeypatch.setattr(osmwalk, "_failed_at", None)
    assert osmwalk.walk((37.5, 127.0), (37.501, 127.0)) is None


def test_signal_wait_changes_the_choice(tmp_path, monkeypatch):
    # D → E: 보도+횡단보도 220 m vs 큰길 가운데 선(비용 3배 = 300). 신호가 2분 빨강이면 큰길 쪽이 낫다
    p = _graph(tmp_path, monkeypatch)
    asked = []

    def red(lat, lng, path, at):
        asked.append(at)
        return 120.0

    kinds = [f["properties"]["facilityType"] for f in osmwalk.walk(p["D"], p["E"], depart=1000.0, wait=red)["features"]]
    assert "15" not in kinds and asked and asked[0] > 1000.0      # 횡단보도에 닿는 시각으로 물었다
    green = lambda lat, lng, path, at: 0.0  # noqa: E731
    kinds = [f["properties"]["facilityType"] for f in osmwalk.walk(p["D"], p["E"], depart=1000.0, wait=green)["features"]]
    assert "15" in kinds


def _step(p, q, kind="11", road=4, m=None):
    k = 111_320.0
    return osmwalk._Step(p, q, kind, m if m is not None else math.hypot((p[0] - q[0]) * k * 0.7934, (p[1] - q[1]) * k), road)


def _setup_plain(monkeypatch, tmp_path):
    _graph(tmp_path, monkeypatch)
    return osmwalk.graph()


def test_crossing_is_inserted_when_the_big_road_is_crossed(tmp_path, monkeypatch):
    g = _setup_plain(monkeypatch, tmp_path)
    y0, x0 = 37.5, 127.0
    d = lambda m: m / 111_320  # noqa: E731
    west = d(30) / 0.7934
    # 큰길은 남→북. 서쪽 보도에서 큰길로 들어가 100 m 걷고 동쪽 골목으로 나간다 → 한 번 건넜다
    steps = [_step([x0 - west, y0], [x0, y0], road=0), _step([x0, y0], [x0, y0 + d(100)]),
             _step([x0, y0 + d(100)], [x0 + west, y0 + d(100)], road=1)]
    spot = SimpleNamespace(lat=y0 + d(40), lng=x0 + d(5) / 0.7934, length_m=22.0)
    out = osmwalk._infer_crossings(g, steps, [spot])
    cross = [s for s in out if s.kind == "15"]
    assert len(cross) == 1 and cross[0].m == 22.0
    assert sum(s.m for s in out) == pytest.approx(30 + 100 + 30 + 22, abs=1)
    # 같은 쪽으로 나가면 건너지 않는다
    same = steps[:2] + [_step([x0, y0 + d(100)], [x0 - west, y0 + d(100)], road=1)]
    assert [s.kind for s in osmwalk._infer_crossings(g, same, [spot])].count("15") == 0


def test_divided_road_is_one_crossing_even_when_walking_back(tmp_path, monkeypatch):
    # 큰길이 상·하행 두 선(북쪽 동행, 남쪽 서행, 20 m 떨어짐). 북쪽 보도 → 북쪽 선을 동쪽으로 → 가운데 넘어 → 남쪽 선을 서쪽으로
    # → 남쪽 골목. 한 번 건넜다 (거꾸로 걸었어도). 건너는 거리 = 큰길 어림(25) + 두 선 사이(20)
    g = _setup_plain(monkeypatch, tmp_path)
    y0, x0 = 37.5, 127.0
    dy = lambda m: m / 111_320           # noqa: E731
    dx = lambda m: m / 111_320 / 0.7934  # noqa: E731
    n, s = y0 + dy(10), y0 - dy(10)
    steps = [_step([x0, n + dy(30)], [x0, n], road=0),
             _step([x0, n], [x0 + dx(80), n]),                # 북쪽 선, 동쪽으로
             _step([x0 + dx(80), n], [x0 + dx(80), s], road=1),  # 가운데를 넘는 짧은 이음 (골목급)
             _step([x0 + dx(80), s], [x0 + dx(20), s]),         # 남쪽 선, 서쪽으로
             _step([x0 + dx(20), s], [x0 + dx(20), s - dy(30)], road=0)]
    out = osmwalk._infer_crossings(g, steps, [])
    cross = [st for st in out if st.kind == "15"]
    assert len(cross) == 1 and cross[0].m == pytest.approx(25 + 20, abs=1)
    # 같은 쪽(북쪽)으로 돌아 나가면 건너지 않는다
    back = steps[:2] + [_step([x0 + dx(80), n], [x0 + dx(80), n + dy(30)], road=0)]
    assert [st.kind for st in osmwalk._infer_crossings(g, back, [])].count("15") == 0


def test_turning_onto_a_cross_street_counts_the_road_crossed(tmp_path, monkeypatch):
    # 동서 큰길의 북쪽에서 들어와 동쪽으로 걷다가, 교차로에서 남북 큰길로 돌아 남쪽으로 나간다 → 동서 큰길을 한 번 건넜다.
    # 남북 큰길에 대해서는 들어온 쪽(서쪽)과 나간 쪽(서쪽)이 같아 건너지 않는다
    g = _setup_plain(monkeypatch, tmp_path)
    y0, x0 = 37.5, 127.0
    dy = lambda m: m / 111_320           # noqa: E731
    dx = lambda m: m / 111_320 / 0.7934  # noqa: E731
    steps = [_step([x0 - dx(60), y0 + dy(20)], [x0 - dx(60), y0], road=0),
             _step([x0 - dx(60), y0], [x0, y0]),
             _step([x0, y0], [x0, y0 - dy(60)]),
             _step([x0, y0 - dy(60)], [x0 - dx(20), y0 - dy(60)], road=0)]
    out = osmwalk._infer_crossings(g, steps, [])
    assert [st.kind for st in out].count("15") == 1


def test_crosswalk_already_on_the_way_is_not_doubled(tmp_path, monkeypatch):
    # 상·하행 두 선 사이를 OSM 횡단보도(15)로 넘었다 → 이미 건넌 것이라 더 끼워 넣지 않는다
    g = _setup_plain(monkeypatch, tmp_path)
    y0, x0 = 37.5, 127.0
    dy = lambda m: m / 111_320           # noqa: E731
    dx = lambda m: m / 111_320 / 0.7934  # noqa: E731
    n, s = y0 + dy(10), y0 - dy(10)
    steps = [_step([x0, n + dy(30)], [x0, n], road=0),
             _step([x0, n], [x0 + dx(80), n]),
             _step([x0 + dx(80), n], [x0 + dx(80), s], kind="15", road=0),
             _step([x0 + dx(80), s], [x0 + dx(20), s]),
             _step([x0 + dx(20), s], [x0 + dx(20), s - dy(30)], road=0)]
    assert [st.kind for st in osmwalk._infer_crossings(g, steps, [])].count("15") == 1


def test_start_is_joined_to_the_nearest_line_not_the_nearest_point(tmp_path, monkeypatch):
    # A─B 선 가운데(50 m)에서 10 m 옆: 점에 붙이면 A까지 51 m를 곧게 가지만, 선에 붙이면 10 m만 가서 선을 탄다
    p = _graph(tmp_path, monkeypatch)
    mid = (p["A"][0] + 10 * M, (p["A"][1] + p["B"][1]) / 2)
    w = parse_tmap_route(osmwalk.walk(mid, p["C"]))
    assert w.total_m == pytest.approx(10 + 150, abs=1.5)


def test_sidewalk_tags_change_the_cost(tmp_path, monkeypatch):
    # 큰길(급 4) 선: 보도 표시 없음 3배, 보도 있음(1) 1배, 보도가 따로 그려짐(2) 3×2배, 진입로(4) 1.2배
    _graph(tmp_path, monkeypatch)
    g = osmwalk.graph()
    j = int(np.flatnonzero(g.road == 4)[0])
    for side, factor in ((0, 3.0), (1, 1.0), (2, 6.0), (4, 3.6)):
        g.side[j] = side
        sides = g.side.copy()   # 보도 표시만 바꿔 다시 저장하고 읽어 비용을 본다
        np.savez(tmp_path / "s.npz", lat=np.round(g.lat * 1e6).astype(np.int32), lng=np.round(g.lng * 1e6).astype(np.int32),
                 indptr=g.indptr, nbr=g.nbr, length=g.length, kind=g.kind, road=g.road, side=sides,
                 node_flag=g.flag, built=np.array(["t", "t"]))
        with np.load(tmp_path / "s.npz") as zz:
            h = osmwalk.Graph(zz)
        assert h.cost[j] == pytest.approx(h.flat[j] * factor)


def test_graph_builder_reads_sidewalk_tags():
    import build_walk_graph as b
    assert b._side({"highway": "primary", "sidewalk": "both"}, 4) == 1
    assert b._side({"highway": "primary", "sidewalk:left": "separate", "sidewalk:right": "separate"}, 4) == 2
    assert b._side({"highway": "primary", "sidewalk": "no"}, 4) == 3
    assert b._side({"highway": "service", "service": "driveway"}, 1) == 4
    assert b._side({"highway": "footway"}, 0) == 0
    assert b._side({"highway": "secondary"}, 3) == 0


def test_graph_builder_blocks_closed_gates_only():
    import build_walk_graph as b
    assert b._blocks({"barrier": "gate", "access": "private"})
    assert b._blocks({"barrier": "gate", "locked": "yes"})
    assert b._blocks({"barrier": "fence"})
    assert not b._blocks({"barrier": "gate"})                                  # 그냥 문은 지나간다
    assert not b._blocks({"barrier": "gate", "access": "no", "foot": "yes"})   # 사람은 된다
    assert not b._blocks({"barrier": "bollard"})
    assert not b._blocks({"highway": "crossing"})


def _plaza(points):
    """(북쪽 m, 동쪽 m) 점들 → 백만분의 1도 lat·lng 목록."""
    import build_walk_graph as b
    lat = [round((37.5 + y / b.M_LAT) * 1e6) for y, _ in points]
    lng = [round((127.0 + x / b.M_LNG) * 1e6) for _, x in points]
    return lat, lng


def test_plaza_doors_are_linked_straight_across():
    import build_walk_graph as b
    # 40 m 네모 광장 0-1-2-3, 드나드는 곳은 0(남서)과 2(북동)
    lat, lng = _plaza([(0, 0), (0, 40), (40, 40), (40, 0)])
    links = b.plaza_links(lat, lng, [[0, 1, 2, 3, 0]], {0: 2, 2: 2, 1: 1, 3: 1})
    assert [(a, b_) for a, b_, *_ in links] == [(0, 2)]
    assert links[0][2] == pytest.approx(40 * math.sqrt(2), rel=0.01)
    assert links[0][3] == 11 and links[0][4] == 0


def test_plaza_link_stays_inside_a_concave_plaza():
    import build_walk_graph as b
    # ㄴ자 광장 (남쪽 띠 + 동쪽 기둥): 0(남서)과 2(북동 끝)를 곧게 잇는 선은 파인 곳(광장 밖)으로 나간다
    lat, lng = _plaza([(0, 0), (0, 40), (40, 40), (40, 30), (10, 30), (10, 0)])
    ring = [0, 1, 2, 3, 4, 5, 0]
    assert b.plaza_links(lat, lng, [ring], {0: 2, 2: 2}) == []
    assert b.plaza_links(lat, lng, [ring], {5: 2, 3: 2}) == []
    assert len(b.plaza_links(lat, lng, [ring], {1: 2, 4: 2})) == 1      # 1(남동)→4(안쪽 모서리): 광장 안


def test_plaza_link_does_not_go_through_a_building():
    import build_walk_graph as b
    lat, lng = _plaza([(0, 0), (0, 40), (40, 40), (40, 0)])
    uses = {0: 2, 2: 2}
    house = [(37.5 + y / b.M_LAT, 127.0 + x / b.M_LNG) for y, x in [(15, 15), (15, 25), (25, 25), (25, 15)]]
    assert b.plaza_links(lat, lng, [[0, 1, 2, 3, 0]], uses, [house]) == []
    far = [(la + 0.01, ln) for la, ln in house]
    assert len(b.plaza_links(lat, lng, [[0, 1, 2, 3, 0]], uses, [far])) == 1


def test_plaza_stitches_a_road_drawn_just_beside_it():
    import build_walk_graph as b
    # 40 m 네모 광장 0-1-2-3 (드나드는 곳 0), 동쪽 6 m 밖에 남북 길 4─5 (광장과 점을 같이 쓰지 않는다), 30 m 밖에 6
    lat, lng = _plaza([(0, 0), (0, 40), (40, 40), (40, 0), (15, 46), (25, 46), (20, 70)])
    rings = [[0, 1, 2, 3, 0]]
    uses = {0: 2, 4: 1, 5: 1, 6: 1}
    stitch, inner = b.plaza_stitch(lat, lng, rings, uses)
    joined = {e[0] for e in stitch if e[0] in (4, 5, 6)}
    assert joined == {4, 5}                                   # 6은 멀다
    assert len(lat) == 9 and len(rings[0]) == 7               # 동쪽 변 1-2에 새 점 둘을 끼웠다
    assert all(e[2] == pytest.approx(6, abs=0.2) for e in stitch if e[0] in (4, 5))
    links = b.plaza_links(lat, lng, rings, uses, inner=inner)
    assert any({a, b_} == {0, 7} or {a, b_} == {0, 8} for a, b_, *_ in links)   # 서남쪽 0에서 새 점으로 곧게
    # 사이에 담이 있으면 잇지 않는다
    lat, lng = _plaza([(0, 0), (0, 40), (40, 40), (40, 0), (15, 46), (25, 46)])
    wall = [(37.5 + y / b.M_LAT, 127.0 + 43 / b.M_LNG) for y in (0, 40)]
    stitch, _ = b.plaza_stitch(lat, lng, [[0, 1, 2, 3, 0]], {0: 2}, b._Blocks(None, [wall]))
    assert stitch == []


def test_plaza_counts_a_path_inside_it_as_a_door():
    import build_walk_graph as b
    lat, lng = _plaza([(0, 0), (0, 40), (40, 40), (40, 0), (20, 20)])
    stitch, inner = b.plaza_stitch(lat, lng, [[0, 1, 2, 3, 0]], {0: 2, 4: 1})
    assert stitch == [] and inner == [[4]]
    assert [(a, b_) for a, b_, *_ in b.plaza_links(lat, lng, [[0, 1, 2, 3, 0]], {0: 2}, inner=inner)] == [(0, 4)]


def test_station_over_the_tracks_links_both_sides():
    import build_walk_graph as b
    # 동서로 지나는 땅 위 철길(y=20), 그 위에 걸친 역 건물 (x 0~40, y 10~30). 길 점: 0 북쪽(y=33), 1 남쪽(y=7), 2 남쪽 멀리(y=-20)
    lat, lng = _plaza([(33, 20), (7, 20), (-20, 20)])
    ll = lambda y, x: (37.5 + y / b.M_LAT, 127.0 + x / b.M_LNG)   # noqa: E731
    station = [ll(10, 0), ll(10, 40), ll(30, 40), ll(30, 0)]
    rail = [ll(20, -100), ll(20, 100)]
    edges = [(0, 0, 1.0), (1, 2, 27.0)]
    links = b.station_links(lat, lng, [station], [rail], edges)
    assert [(a, b_) for a, b_, *_ in links] == [(0, 1)]          # 2는 역에서 멀다
    assert links[0][2] == pytest.approx(26 * 1.3 + b.STATION_CLIMB_M, rel=0.01) and links[0][3] == 12
    assert b.station_links(lat, lng, [station], [rail], edges, skip={0}) == []        # 지하 점과는 잇지 않는다
    beside = [ll(25, 0), ll(25, 40), ll(45, 40), ll(45, 0)]                            # 철길 옆 역사: 건너지 않는다
    assert b.station_links(lat, lng, [beside], [rail], edges) == []


def test_almost_junction_joins_a_footway_end_to_the_road_beside_it():
    import build_walk_graph as b
    # 계단 0─1 (남북 20 m), 끝 1은 동서 길 2─3에서 4 m 앞에서 끊겼다. 4─5는 그 길과 이어진 막다른 골목 (끝 5가 길 2─3 옆 3 m)
    lat, lng = _plaza([(0, 0), (20, 0), (24, -30), (24, 30), (60, 50), (27, 50)])
    edges = [(0, 1, 20.0, 17, 0, 0, 0.0), (2, 3, 60.0, 11, 1, 0, 0.0), (3, 4, 40.0, 11, 1, 0, 0.0), (4, 5, 33.0, 11, 0, 0, 0.0)]
    out = b.almost_junctions(lat, lng, [e for e in edges], set(), None)
    joins = [e for e in out if e[0] in (1, 5)]
    assert [(e[0]) for e in joins] == [1]                       # 5는 이미 길로 몇 m 안에서 닿는다
    assert joins[0][2] == pytest.approx(4, abs=0.2) and len(lat) == 7    # 길 2─3 위 (24, 0)에 새 점
    assert {(e[0], e[1]) for e in out if e[0] != 1} == {(2, 6), (6, 3)}
    # 사이에 담이 있으면 잇지 않는다
    lat, lng = _plaza([(0, 0), (20, 0), (24, -30), (24, 30)])
    wall = [(37.5 + 22 / b.M_LAT, 127.0 + x / b.M_LNG) for x in (-10, 10)]
    assert b.almost_junctions(lat, lng, edges[:2], set(), b._Blocks(None, [wall])) == []
    assert b.almost_junctions(lat, lng, edges[:2], {1}) == []     # 공중(다리) 끝은 잇지 않는다


def test_plaza_is_a_closed_area():
    import build_walk_graph as b
    assert b._is_plaza({"highway": "pedestrian", "area": "yes"}, True)
    assert not b._is_plaza({"highway": "pedestrian"}, True)               # 닫힌 보행로만으로는 고리 길
    assert not b._is_plaza({"highway": "pedestrian", "area": "yes"}, False)
    assert not b._is_plaza({"highway": "residential", "area": "yes"}, True)
    assert b._is_plaza({"highway": "pedestrian", "type": "multipolygon"}, True, relation=True)
    assert not b._is_plaza({"highway": "pedestrian", "area": "yes", "layer": "1"}, True)   # 다른 층
    assert not b._is_plaza({"highway": "pedestrian", "area": "yes", "location": "roof"}, True)


def test_plaza_on_a_roof_is_left_out_but_a_courtyard_is_not():
    import build_walk_graph as b
    ll = lambda y, x: (37.5 + y * M, 127.0 + x * M / 0.7934)  # noqa: E731
    xy = lambda la, ln: ((ln - 127.0) * b.M_LNG, (la - 37.5) * b.M_LAT)  # noqa: E731
    house = [ll(0, 0), ll(0, 60), ll(40, 60), ll(40, 0)]
    garden = [ll(10, 10), ll(10, 50), ll(30, 50), ll(30, 10)]                      # 건물 위에 그린 광장
    assert b._on_a_roof(garden, b._Blocks([house]), xy)
    assert not b._on_a_roof(garden, b._Blocks([house]), xy, b._Blocks([garden]))   # 그 자리가 건물 안뜰이면 땅
    assert not b._on_a_roof([ll(50, 0), ll(50, 40), ll(80, 40), ll(80, 0)], b._Blocks([house]), xy)   # 건물 옆 광장
    assert not b._on_a_roof([ll(0, 0), ll(0, 60), ll(-30, 60), ll(-30, 0)], b._Blocks([house]), xy)  # 벽을 같이 쓰는 광장


def test_plaza_doors_are_ring_points_with_a_line_that_is_not_the_ring():
    import build_walk_graph as b
    ring = [0, 1, 2, 3, 0]
    edges = [(0, 1, 1, 11, 0, 0), (1, 2, 1, 11, 0, 0), (2, 3, 1, 11, 0, 0), (3, 0, 1, 11, 0, 0),
             (2, 9, 5, 11, 0, 0), (8, 0, 5, 11, 0, 0)]
    assert b.plaza_doors([ring], edges) == {0: 2, 2: 2}


def test_plaza_link_avoids_a_hole():
    import build_walk_graph as b
    lat, lng = _plaza([(0, 0), (0, 40), (40, 40), (40, 0)])
    pond = [(37.5 + y * M, 127.0 + x * M / 0.7934) for y, x in [(15, 15), (15, 25), (25, 25), (25, 15)]]
    uses = {0: 2, 2: 2, 1: 2}
    pairs = lambda links: {(a, b_) for a, b_, *_ in links}  # noqa: E731
    assert (0, 2) in pairs(b.plaza_links(lat, lng, [[0, 1, 2, 3, 0]], uses))
    assert (0, 2) not in pairs(b.plaza_links(lat, lng, [[0, 1, 2, 3, 0]], uses, blocks=b._Blocks([pond])))  # 연못을 지난다


def _sided(tmp_path, monkeypatch, zebras=None, faces=None):
    """큰길 W─C─E─F(급 4, 동서), C에서 북쪽 골목 N(급 1), E에서 남쪽 보행로 S, E에서 북쪽 보행로 Q. 양쪽 보도를 만든다.
    (큰길이 끝나는 점에서는 양쪽 보도가 만나 그냥 돌아갈 수 있어서, 큰길을 F까지 늘인다)"""
    import build_walk_graph as b
    pts = {"W": (0, -100), "C": (0, 0), "E": (0, 100), "N": (60, 0), "S": (-40, 80), "Q": (40, 80), "F": (0, 200)}
    names = list(pts)
    lat = [round((37.5 + y * M) * 1e6) for y, _ in pts.values()]
    lng = [round((127.0 + x * M / 0.7934) * 1e6) for _, x in pts.values()]
    ix = names.index
    edges = [(ix("W"), ix("C"), 100.0, 11, 4, 0), (ix("C"), ix("E"), 100.0, 11, 4, 0), (ix("E"), ix("F"), 100.0, 11, 4, 0),
             (ix("C"), ix("N"), 60.0, 11, 1, 0),
             (ix("E"), ix("S"), 44.7, 11, 0, 0), (ix("E"), ix("Q"), 44.7, 11, 0, 0)]
    mouths: list = []
    lat2, lng2, edges2, flags = b.add_sides(lat, lng, edges, {}, zebras, mouths, faces)
    path = tmp_path / "sided.npz"
    b.save(str(path), lat2, lng2, edges2, flags, "t", True, mouths)
    monkeypatch.setenv("WALK_GRAPH", str(path))
    monkeypatch.setattr(osmwalk, "_g", None)
    monkeypatch.setattr(osmwalk, "_failed_at", None)
    return {n: ((37.5 + y * M), (127.0 + x * M / 0.7934)) for n, (y, x) in pts.items()}


def test_sided_graph_crosses_only_at_the_junction(tmp_path, monkeypatch):
    p = _sided(tmp_path, monkeypatch)
    w = parse_tmap_route(osmwalk.walk(p["N"], p["S"]))   # 북쪽 골목 → 큰길 남쪽: C 교차로에서 한 번 건넌다
    assert len(w.crossings) == 1 and w.crossings[0].length_m == pytest.approx(25)
    assert w.total_m == pytest.approx(60 + 25 + 100 + 44.7, abs=2)
    w = parse_tmap_route(osmwalk.walk(p["N"], p["Q"]))   # 같은 북쪽이면 건너지 않는다
    assert w.crossings == () and w.total_m == pytest.approx(60 + 100 + 44.7, abs=2)



def _cover_faces(extra=()):
    """C 둘레 9칸(build_walk_graph.COVER_DEG)마다 큰길에서 100 m 넘게 떨어진 면 하나씩 — 면 자료가 있는 곳으로 만든다."""
    import build_walk_graph as b
    cy, cx = int(37.5 // b.COVER_DEG), int(127.0 // b.COVER_DEG)
    far = [((cy + dy + 0.5) * b.COVER_DEG, (cx + dx + 0.5) * b.COVER_DEG, 10.0, False, 0.0)
           for dy in (-2, -1, 0, 1, 2) for dx in (-2, -1, 0, 1, 2)]
    return far + list(extra)


def test_no_crosswalk_across_a_major_arm_means_no_crossing_there(tmp_path, monkeypatch):
    # 면 자료가 있는 곳에서 큰길 가지를 건너는 횡단보도가 어디에도 없으면 교차로에서 큰길을 건너지 않는다 (2026-12-04 상도로62길)
    direct = 60 + 25 + 100 + 44.7
    p = _sided(tmp_path, monkeypatch, faces=_cover_faces())
    assert parse_tmap_route(osmwalk.walk(p["N"], p["S"])).total_m > direct + 50
    # C의 동쪽 가지를 남북으로 건너는 면이 있으면 C에서 건넌다
    on_arm = (37.5, 127.0 + 10 * M / 0.7934, 25.0, True)
    p = _sided(tmp_path, monkeypatch, faces=_cover_faces([(*on_arm, 0.0)]))
    assert parse_tmap_route(osmwalk.walk(p["N"], p["S"])).total_m == pytest.approx(direct, abs=2)
    # 같은 자리라도 동서로 건너는 면(옆 골목 어귀의 것)이면 큰길 횡단보도가 아니다
    p = _sided(tmp_path, monkeypatch, faces=_cover_faces([(*on_arm, 90.0)]))
    assert parse_tmap_route(osmwalk.walk(p["N"], p["S"])).total_m > direct + 50
    # 긴 면은 가운데가 멀어도 그 선이 가지에 걸치면 그 가지의 횡단보도다 (가운데가 가지 점에서 북쪽 25 m, 길이 60 m)
    long_face = (37.5 + 25 * M, 127.0 + 10 * M / 0.7934, 60.0, True, 0.0, True)
    p = _sided(tmp_path, monkeypatch, faces=_cover_faces([long_face]))
    assert parse_tmap_route(osmwalk.walk(p["N"], p["S"])).total_m == pytest.approx(direct, abs=2)
    # 가지를 건너는 면이 교차로 가장자리(가지 점보다 먼 동쪽 35 m)에 있어도 이 가지를 건너는 길이 있다: 교차로에서 건넌다
    p = _sided(tmp_path, monkeypatch, faces=_cover_faces([(37.5, 127.0 + 35 * M / 0.7934, 6.0, True, 0.0)]))
    assert parse_tmap_route(osmwalk.walk(p["N"], p["S"])).total_m == pytest.approx(direct, abs=2)
    # 면 자료가 없는 곳(서울 밖)은 예전처럼 건넌다
    p = _sided(tmp_path, monkeypatch)
    assert parse_tmap_route(osmwalk.walk(p["N"], p["S"])).total_m == pytest.approx(direct, abs=2)


def test_walking_past_a_side_street_crosswalk_counts_it(tmp_path, monkeypatch):
    # 큰길 북쪽 보도로 C를 지나 Q로: 북쪽 골목 N 어귀에 횡단보도 자료가 있으면 그 어귀를 건넌다 (TMAP처럼), 거리는 그대로
    here = lambda p: (p["C"][0] + 8 * M, p["C"][1] - 50 * M / 0.7934)   # noqa: E731
    p = _sided(tmp_path, monkeypatch)
    plain = parse_tmap_route(osmwalk.walk(here(p), p["Q"]))
    assert plain.crossings == ()
    p = _sided(tmp_path, monkeypatch, zebras=[(37.5 + 10 * M, 127.0, 0.0, False)])
    w = parse_tmap_route(osmwalk.walk(here(p), p["Q"]))
    assert len(w.crossings) == 1 and w.crossings[0].length_m == pytest.approx(8)
    assert w.total_m == pytest.approx(plain.total_m, abs=0.5)
    w = parse_tmap_route(osmwalk.walk(p["N"], p["Q"]))   # 골목에서 나와 꺾으면 그 골목은 건너지 않는다
    assert w.crossings == ()


def _building_graph(tmp_path, monkeypatch, doors=(), front=12, others=(), islet=False, house=None):
    """건물(동서 60 m × 남북 40 m, 남서 모서리 (0, 0)). 뒤(북쪽 5 m)에 길 B1─B2, 앞(남쪽 12 m)에 길 F1─F2,
    두 길은 서쪽 끝(x -100)에서만 이어진다. doors: 입구 (북쪽 m, 동쪽 m)."""
    import build_walk_graph as b
    pts = {"B1": (45, -100), "B2": (45, 160), "F1": (-front, -100), "F2": (-front, 160)}
    names = list(pts)
    ll = lambda y, x: (37.5 + y * M, 127.0 + x * M / 0.7934)  # noqa: E731
    lat = [round(ll(*v)[0] * 1e6) for v in pts.values()]
    lng = [round(ll(*v)[1] * 1e6) for v in pts.values()]
    ix = names.index
    edges = [(ix("B1"), ix("B2"), 260.0, 11, 0, 0), (ix("F1"), ix("F2"), 260.0, 11, 0, 0), (ix("B1"), ix("F1"), 57.0, 11, 0, 0)]
    if islet:   # 남쪽 벽 3 m 밖에 끊긴 짧은 선 하나 (본 도로망과 안 이어짐)
        for y, x in ((-3, -30), (-3, 90)):
            lat.append(round(ll(y, x)[0] * 1e6))
            lng.append(round(ll(y, x)[1] * 1e6))
        edges.append((len(lat) - 2, len(lat) - 1, 120.0, 11, 0, 0))
    house = [ll(*p) for p in house] if house else [ll(0, 0), ll(0, 60), ll(40, 60), ll(40, 0)]
    path = tmp_path / "bld.npz"
    b.save(str(path), lat, lng, edges, {}, "t", False, [],
           [(house, [ll(*d) for d in doors])] + [([ll(*p) for p in o], []) for o in others])
    monkeypatch.setenv("WALK_GRAPH", str(path))
    monkeypatch.setattr(osmwalk, "_g", None)
    monkeypatch.setattr(osmwalk, "_failed_at", None)
    return ll


def test_inside_a_building_leaves_by_the_side_facing_where_i_go(tmp_path, monkeypatch):
    ll = _building_graph(tmp_path, monkeypatch)
    # 건물 안 북쪽(뒤 길까지 15 m, 앞 길까지 42 m)에서 앞 길의 정류장으로: 가장 가까운 뒤 길로 나가면 서쪽으로 빙 돌아 300 m 넘게
    w = osmwalk.walk(ll(30, 30), ll(-12, 30))
    assert parse_tmap_route(w).total_m == pytest.approx(30 + 12, abs=2)     # 남쪽 벽까지 30 m + 앞 길까지 12 m
    coords = [c for f in w["features"] for c in f["geometry"]["coordinates"]]
    assert any(abs(c[1] - ll(0, 0)[0]) < 2e-6 for c in coords)              # 남쪽 벽(입구)을 지난다
    # 뒤 길에 있는 곳으로 가면 뒤로 나간다
    assert parse_tmap_route(osmwalk.walk(ll(30, 30), ll(45, 30))).total_m == pytest.approx(10 + 5, abs=2)
    # 건물 밖에서는 그대로 가장 가까운 길
    assert parse_tmap_route(osmwalk.walk(ll(50, 30), ll(45, 80))).total_m == pytest.approx(5 + 50, abs=2)


def test_inside_a_building_a_farther_front_road_still_counts(tmp_path, monkeypatch):
    # 앞 길이 남쪽 벽에서 30 m (예전 20 m 한도 밖)여도 그쪽으로 나간다
    ll = _building_graph(tmp_path, monkeypatch, front=30)
    assert parse_tmap_route(osmwalk.walk(ll(30, 30), ll(-30, 30))).total_m == pytest.approx(30 + 30, abs=2)


def test_inside_a_building_does_not_exit_through_the_next_building(tmp_path, monkeypatch):
    # 남쪽 벽과 앞 길 사이(남쪽 2~28 m)를 다른 건물이 막으면 남쪽으로는 못 나간다
    ll = _building_graph(tmp_path, monkeypatch, front=30, others=[[(-2, -10), (-2, 70), (-28, 70), (-28, -10)]])
    assert parse_tmap_route(osmwalk.walk(ll(30, 30), ll(-30, 30))).total_m > 200


def test_inside_a_building_skips_a_cut_off_piece_beside_the_wall(tmp_path, monkeypatch):
    # 남쪽 벽 옆 끊긴 조각에 붙으면 길을 못 찾거나 돌아간다: 그 조각을 빼고 앞 길에 붙는다 (2026-12-04 점검 2차 #20)
    monkeypatch.setattr(osmwalk, "ISLAND_MAX", 3)
    ll = _building_graph(tmp_path, monkeypatch, islet=True)
    # 도착은 앞 길 동쪽 150 m (조각에서 멀리): 남쪽으로 나가 앞 길을 따라 ~150 m, 조각에 붙으면 북쪽으로 나가 400 m 넘게 돈다
    assert parse_tmap_route(osmwalk.walk(ll(30, 30), ll(-12, 150))).total_m < 200


def test_courtyard_of_a_c_shaped_building_can_leave_through_the_building(tmp_path, monkeypatch):
    # ㄷ자 건물(북쪽이 트인 안뜰 x 15~45, y 15~40)의 안뜰로 위치가 잡혀도 건물을 지나 앞 길로 나갈 수 있다
    # (2026-12-04 숭실대 레지던스홀: 안뜰 길로 북쪽에 나가 240 m 돌았는데 정류소는 건물 바로 앞)
    c = [(0, 0), (0, 60), (40, 60), (40, 45), (15, 45), (15, 15), (40, 15), (40, 0)]
    ll = _building_graph(tmp_path, monkeypatch, house=c)
    assert osmwalk.graph().pocket_of(*ll(25, 30)) is not None and osmwalk.graph().building_at(*ll(25, 30)) is None
    assert parse_tmap_route(osmwalk.walk(ll(25, 30), ll(-12, 30))).total_m == pytest.approx(25 + 12, abs=2)
    # 뒤 길로 가면 안뜰에서 그대로 북쪽으로
    assert parse_tmap_route(osmwalk.walk(ll(25, 30), ll(45, 30))).total_m == pytest.approx(20, abs=2)
    # 트인 쪽 바로 앞(껍질 선 밖 3 m)도 안뜰이다: 휴대폰 위치가 몇 m 흔들려도 같은 길 (2026-12-04 레지던스홀 90 m ↔ 240 m)
    assert osmwalk.graph().pocket_of(*ll(43, 30)) is not None
    assert parse_tmap_route(osmwalk.walk(ll(43, 30), ll(-12, 30))).total_m == pytest.approx(43 + 12, abs=2)
    # 트인 쪽에서 멀리(16 m) 떨어진 곳, 건물 벽 바로 바깥은 안뜰이 아니다
    assert osmwalk.graph().pocket_of(*ll(56, 30)) is None
    assert osmwalk.graph().pocket_of(*ll(20, 63)) is None


def test_a_mapped_entrance_is_the_only_way_out(tmp_path, monkeypatch):
    # 입구 표시가 북쪽 벽에만 있으면 앞 길의 정류장으로 가도 북쪽 입구로 나간다
    ll = _building_graph(tmp_path, monkeypatch, doors=[(40, 30)])
    assert parse_tmap_route(osmwalk.walk(ll(30, 30), ll(-12, 30))).total_m > 300


def _alley_cross(tmp_path, monkeypatch, flags=None):
    """보행로 P─X─R(동서, 급 0)이 골목 Y1─X─Y2(남북, 급 1)를 X에서 가로지른다. 양쪽 보도를 만든 도로망으로 저장."""
    import build_walk_graph as b
    pts = {"P": (0, -50), "X": (0, 0), "R": (0, 50), "Y1": (50, 0), "Y2": (-50, 0)}
    names = list(pts)
    lat = [round((37.5 + y * M) * 1e6) for y, _ in pts.values()]
    lng = [round((127.0 + x * M / 0.7934) * 1e6) for _, x in pts.values()]
    ix = names.index
    edges = [(ix("P"), ix("X"), 50.0, 11, 0, 0), (ix("X"), ix("R"), 50.0, 11, 0, 0),
             (ix("Y1"), ix("X"), 50.0, 11, 1, 0), (ix("X"), ix("Y2"), 50.0, 11, 1, 0)]
    fl = {ix(k): v for k, v in (flags or {}).items()}
    lat2, lng2, edges2, fl2 = b.add_sides(lat, lng, edges, fl, None, [])
    path = tmp_path / "alley.npz"
    b.save(str(path), lat2, lng2, edges2, fl2, "t", True, [])
    monkeypatch.setenv("WALK_GRAPH", str(path))
    monkeypatch.setattr(osmwalk, "_g", None)
    monkeypatch.setattr(osmwalk, "_failed_at", None)
    return {n: ((37.5 + y * M), (127.0 + x * M / 0.7934)) for n, (y, x) in pts.items()}


def test_crossing_an_alley_counts_only_with_a_crosswalk_there(tmp_path, monkeypatch):
    # 근거가 없으면 골목을 가로질러도 횡단보도로 세지 않는다
    p = _alley_cross(tmp_path, monkeypatch)
    plain = parse_tmap_route(osmwalk.walk(p["P"], p["R"]))
    assert plain.crossings == () and plain.total_m == pytest.approx(100, abs=1)
    # 횡단보도 자료가 골목 가지 옆(X 북쪽 6 m, 동쪽 3 m)에 있으면 센다: 길이는 자료의 길이, 거리 합은 그대로
    zebra = SimpleNamespace(lat=37.5 + 6 * M, lng=127.0 + 3 * M / 0.7934, length_m=6.0)
    w = parse_tmap_route(osmwalk.walk(p["P"], p["R"], crosswalks=[zebra]))
    assert len(w.crossings) == 1 and w.crossings[0].length_m == pytest.approx(6)
    assert w.total_m == pytest.approx(100, abs=1)
    # 멀리(40 m) 있는 자료는 이 골목의 것이 아니다
    far = SimpleNamespace(lat=37.5 + 40 * M, lng=127.0 + 30 * M / 0.7934, length_m=6.0)
    assert parse_tmap_route(osmwalk.walk(p["P"], p["R"], crosswalks=[far])).crossings == ()
    # 골목으로 꺾어 들어가면 어느 길가로 걷느냐에 달려 세지 않는다
    assert parse_tmap_route(osmwalk.walk(p["P"], p["Y1"], crosswalks=[zebra])).crossings == ()


def test_crossing_an_alley_at_an_osm_crossing_node_counts(tmp_path, monkeypatch):
    p = _alley_cross(tmp_path, monkeypatch, flags={"X": 1})   # X가 highway=crossing
    w = parse_tmap_route(osmwalk.walk(p["P"], p["R"]))
    assert len(w.crossings) == 1 and w.crossings[0].length_m == pytest.approx(osmwalk.NODE_CROSS_W_M)


def test_sided_graph_snaps_to_my_side_of_the_road(tmp_path, monkeypatch):
    # 큰길 남쪽 8 m에서 출발해 남쪽 보행로로: 남쪽 보도에 붙어 건너지 않는다
    p = _sided(tmp_path, monkeypatch)
    here = (p["C"][0] - 8 * M, p["C"][1] + 30 * M / 0.7934)
    assert parse_tmap_route(osmwalk.walk(here, p["S"])).crossings == ()
    here = (p["C"][0] + 8 * M, p["C"][1] + 30 * M / 0.7934)   # 북쪽 8 m면 C에서 건넌다
    assert len(parse_tmap_route(osmwalk.walk(here, p["S"])).crossings) == 1


def test_crossing_width_from_lanes_oneway_and_links():
    import build_walk_graph as b
    assert b._width({"highway": "primary", "lanes": "8"}, 4) == 26.0
    assert b._width({"highway": "primary", "oneway": "yes"}, 4) == 13.5     # 상·하행 한쪽 선
    assert b._width({"highway": "primary_link"}, 4) == 7.0
    assert b._width({"highway": "secondary"}, 3) == 18.0


def test_crossings_split_by_a_short_median_are_one():
    # 한 줄로 이어진 걸음들 (동쪽으로, 거리만큼). 곧게 이어 건너므로 _bent에 걸리지 않는다
    at = [0.0]

    def leg(kind, m):
        x0 = at[0]
        at[0] += m
        return _step([127.0 + x0 / 88_000, 37.5], [127.0 + at[0] / 88_000, 37.5], kind=kind, road=0, m=m)

    z = lambda m: leg("15", m)  # noqa: E731
    w = lambda m: leg("11", m)  # noqa: E731
    out = osmwalk._join_crossings([w(50), z(13), w(8), z(13), w(60), z(10), w(30)])
    assert [s.kind for s in out] == ["11", "15", "15", "15", "11", "15", "11"]   # 13 + 8 + 13이 한 횡단보도, 60 m 뒤 또 하나
    assert sum(x.m for x in out[1:4]) == pytest.approx(13 + 8 + 13)


def test_end_of_a_big_road_is_not_a_free_way_around(tmp_path, monkeypatch):
    # 큰길 W─C(급 4)가 C에서 끝나고 골목 C─D(급 1)로 곧게 이어진다. 큰길 북쪽 → 남쪽은 C 끝에서도 건넘이 하나 있다
    import build_walk_graph as b
    pts = {"W": (0, -200), "C": (0, 0), "D": (0, 100), "N": (40, -100), "S": (-40, -100), "X": (0, -100)}
    names = list(pts)
    lat = [round((37.5 + y * M) * 1e6) for y, _ in pts.values()]
    lng = [round((127.0 + x * M / 0.7934) * 1e6) for _, x in pts.values()]
    ix = names.index
    edges = [(ix("W"), ix("X"), 100.0, 11, 4, 0), (ix("X"), ix("C"), 100.0, 11, 4, 0), (ix("C"), ix("D"), 100.0, 11, 1, 0),
             (ix("X"), ix("N"), 40.0, 11, 0, 0), (ix("X"), ix("S"), 40.0, 11, 0, 0)]
    lat2, lng2, edges2, flags = b.add_sides(lat, lng, edges, {})
    path = tmp_path / "end.npz"
    b.save(str(path), lat2, lng2, edges2, flags, "t", True)
    monkeypatch.setenv("WALK_GRAPH", str(path))
    monkeypatch.setattr(osmwalk, "_g", None)
    monkeypatch.setattr(osmwalk, "_failed_at", None)
    p = {n: ((37.5 + y * M), (127.0 + x * M / 0.7934)) for n, (y, x) in pts.items()}
    w = parse_tmap_route(osmwalk.walk(p["N"], p["S"]))
    assert len(w.crossings) == 1
    # C(큰길 끝)는 두 칸으로 나뉘고, 그 사이는 이어지는 골목을 건너는 선(8 m) 하나로만 이어진다
    ends = [e for e in edges2 if e[3] == b.PLAIN_CROSS and e[2] == b.END_CROSS_M]
    assert len(ends) == 1
    assert len([e for e in edges2 if e[4] == 4 and e[3] == 11]) == 4      # 큰길 두 선 × 양쪽


def test_unmarked_narrow_crossing_is_plain_walking_and_zebra_next_door_wins():
    import build_walk_graph as b
    # 큰길 W─C─E(급 4, 25 m 폭)와 C에서 북쪽 3차로급 아닌 좁은 큰길(급 2, 12 m) C─N, E는 횡단보도 점(C에서 20 m)
    lat = [0, 0, 0, 100]
    lng = [-100, 0, 20, 0]
    lat = [round(37.5e6 + y) for y in lat]
    lng = [round(127.0e6 + x) for x in lng]
    edges = [(0, 1, 100.0, 11, 4, 0), (1, 2, 20.0, 11, 4, 0), (1, 3, 100.0, 11, 2, 0)]
    _, _, out, _ = b.add_sides(lat, lng, edges, {2: 1})
    at_c = [e for e in out if e[3] in (15, b.PLAIN_CROSS) and e[4] in (2, 4) and e[2] > 0]
    kinds = sorted((e[4], e[3]) for e in at_c)
    # C에서: 서쪽 큰길(급 4)은 횡단보도(15), 북쪽 좁은 길(급 2)은 그냥 건넘(16), 동쪽 큰길은 20 m 옆 E의 횡단보도에서
    assert kinds == [(2, b.PLAIN_CROSS), (4, 15)]     # 동쪽 큰길을 건너는 선은 C에 없다


def test_crosswalk_data_marks_a_mid_block_crossing_with_its_length():
    import build_walk_graph as b
    # 곧은 큰길 A─B─C(급 4, 표시 없음, 이어진 점 둘): 원래는 B에서 건너지 못한다. 자료에 B 옆 5 m 횡단보도(길이 31 m, 신호등)가 있으면 건넌다
    lat = [round(37.5e6)] * 3
    lng = [round(127.0e6 - 1000), round(127.0e6), round(127.0e6 + 1000)]
    edges = [(0, 1, 88.0, 11, 4, 0), (1, 2, 88.0, 11, 4, 0)]
    _, _, out, _ = b.add_sides(lat, lng, edges, {})
    assert not [e for e in out if e[3] == 15]
    near_b = (37.5, 127.0 + 5 / b.M_LNG, 31.0, True)
    _, _, out, flags = b.add_sides(lat, lng, edges, {}, [near_b])
    cross = [e for e in out if e[3] == 15]
    assert cross and all(e[2] == 31.0 for e in cross) and all(flags.get(e[1], 0) & 2 for e in cross)


def test_joined_crossing_keeps_its_shape():
    z = _step([127.0, 37.5], [127.0001, 37.5], kind="15", road=0, m=13)
    w = _step([127.0001, 37.5], [127.0001, 37.5001], kind="11", road=0, m=8)
    z2 = _step([127.0001, 37.5001], [127.0002, 37.5001], kind="15", road=0, m=13)
    out = osmwalk._join_crossings([z, w, z2])
    assert [s.kind for s in out] == ["15"] * 3 and out[1].p == [127.0001, 37.5]   # 꺾인 모양 그대로, 셋 다 횡단보도


def test_crossings_around_a_corner_are_not_one_bent_crosswalk():
    # 2026-12-05 숭실대입구역 상도로 교차로: 북서쪽으로 18 m 건너고 모서리에서 동쪽으로 18 m 건넌 것(약 57도 꺾임)이
    # 40 m 횡단보도 하나로 묶여 지도 줄무늬가 처음─끝을 곧게 이어 길 한가운데를 가로질렀다
    nw = _step([126.9543278, 37.4952764], [126.954153, 37.495458], kind="15", road=0, m=25)
    east = _step([126.954153, 37.495458], [126.954356, 37.495475], kind="15", road=0, m=18)
    assert not osmwalk._turned(nw, east)            # 방향만 보면 묶일 만하다
    assert osmwalk._bent([nw.p, nw.q, east.q])
    out = osmwalk._join_crossings([_step([126.9545, 37.4951], nw.p, kind="11", road=0, m=20), nw, east])
    w = parse_tmap_route({"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "LineString", "coordinates": coords}, "properties": {"index": i, "distance": m, "facilityType": kind}}
        for i, (kind, coords, m) in enumerate(osmwalk._pieces(out))]})
    assert len(w.crossings) == 2                     # 곧은 횡단보도 둘
    assert all(len(c.path) == 2 for c in w.crossings)
    # 가운데 섬에서 몇 m 어긋난 같은 건넘은 그대로 하나 (test_joined_crossing_keeps_its_shape)
    assert not osmwalk._bent([[127.0, 37.5], [127.0001, 37.5], [127.0001, 37.5001], [127.0002, 37.5001]])


def test_crossings_in_different_directions_are_not_joined():
    # 2026-12-05 사당로 숭실대후문: 옆 골목 어귀(동쪽으로)를 건너고 바로 사당로(남쪽으로)를 건너는 것이 한 횡단보도로 묶였다
    east = _step([127.0, 37.5], [127.00015, 37.5], kind="15", road=0, m=13)
    walk = _step([127.00015, 37.5], [127.0002, 37.5], kind="11", road=0, m=5)
    south = _step([127.0002, 37.5], [127.0002, 37.49978], kind="15", road=0, m=25)
    assert osmwalk._turned(east, south) and not osmwalk._turned(east, east)
    out = osmwalk._join_crossings([east, walk, south])
    assert [s.kind for s in out] == ["15", "11", "15"]   # 사이의 보도는 그대로 걷는 길
    tilted = _step([127.0002, 37.5], [127.00032, 37.49992], kind="15", road=0, m=13)   # 약 40도: 가운데 섬에서 조금 꺾인 같은 건넘
    assert not osmwalk._turned(east, tilted)


def test_start_is_not_snapped_onto_a_crosswalk(tmp_path, monkeypatch):
    p = _graph(tmp_path, monkeypatch)
    g = osmwalk.graph()
    mid_be = ((p["B"][0] + p["E"][0]) / 2, p["B"][1] + 3 * M / 0.7934)   # B─E 횡단보도 가운데 옆 3 m
    sn = g.snap(*mid_be)
    assert g.kind[sn[3]] != 15


def test_start_in_the_middle_of_the_road_can_use_the_other_sidewalk(tmp_path, monkeypatch):
    # 큰길 한가운데에서 1 m 북쪽(횡단보도 가운데 같은 곳): 가장 가까운 선은 북쪽 보도지만 남쪽 보도도 2 m 차이라 후보다.
    # 남쪽으로 가면 남쪽 보도에서 출발해 건너지 않는다
    p = _sided(tmp_path, monkeypatch)
    here = (p["C"][0] + 1 * M, p["C"][1] + 50 * M / 0.7934)
    w = parse_tmap_route(osmwalk.walk(here, p["S"]))
    assert w.crossings == ()


def _campus_graph(tmp_path, monkeypatch):
    """_building_graph와 같은 건물·두 길인데, 길에 10 m마다 점이 있다 (실제 OSM 길처럼). 덧선은 길의 점에 붙는다."""
    import build_walk_graph as b
    ll = lambda y, x: (37.5 + y * M, 127.0 + x * M / 0.7934)  # noqa: E731
    lat, lng, edges = [], [], []
    for y in (45, -12):
        first = len(lat)
        for x in range(-100, 161, 10):
            lat.append(round(ll(y, x)[0] * 1e6))
            lng.append(round(ll(y, x)[1] * 1e6))
            if x > -100:
                edges.append((len(lat) - 2, len(lat) - 1, 10.0, 11, 0, 0))
        if y == -12:
            edges.append((0, first, 57.0, 11, 0, 0))   # 두 길은 서쪽 끝에서만 이어진다
    path = tmp_path / "campus.npz"
    b.save(str(path), lat, lng, edges, {}, "t", False, [], [([ll(0, 0), ll(0, 60), ll(40, 60), ll(40, 0)], [])])
    monkeypatch.setenv("WALK_GRAPH", str(path))
    monkeypatch.setattr(osmwalk, "_g", None)
    monkeypatch.setattr(osmwalk, "_failed_at", None)
    return ll


def test_campus_building_can_be_walked_through(tmp_path, monkeypatch):
    # 2026-12-05 숭실대: 건물이 길을 막아 빙 돌았다. 캠퍼스 안 큰 건물은 입구끼리 건물 안으로 지나간다.
    # 뒤 길(북쪽 5 m)에서 앞 길(남쪽 12 m)로: 바깥으로는 서쪽 끝(x -100)까지 돌아 300 m 넘게, 건물을 지나면 5 + 40 + 12 m 남짓
    ll = _campus_graph(tmp_path, monkeypatch)
    monkeypatch.setattr(osmwalk, "_campus", None)
    monkeypatch.setenv("THROUGH_FILE", str(tmp_path / "none.npz"))
    g = osmwalk.graph()
    around = parse_tmap_route(osmwalk.walk(ll(45, 30), ll(-12, 30))).total_m
    assert around > 300
    # 캠퍼스 밖이면 덧선이 없다 (아파트·일반 건물은 지나가지 않는다)
    assert len(osmwalk.build_through(g, [])["a"]) == 0
    campus = [ll(-50, -50), ll(-50, 120), ll(100, 120), ll(100, -50)]
    osmwalk.install_through(g, osmwalk.build_through(g, [campus]))
    w = osmwalk.walk(ll(45, 30), ll(-12, 30))
    assert parse_tmap_route(w).total_m == pytest.approx(5 + 40 * osmwalk.INDOOR_FACTOR + 12, abs=4)
    inside = [f for f in w["features"] if f["properties"].get("indoor")]
    assert len(inside) == 1 and inside[0]["properties"]["facilityType"] == "11"
    # 바깥 길로도 가까운 곳(같은 뒤 길 위)은 그대로 바깥으로
    assert not any(f["properties"].get("indoor") for f in osmwalk.walk(ll(45, 0), ll(45, 60))["features"])


def test_through_links_from_another_graph_are_not_used(tmp_path, monkeypatch):
    ll = _campus_graph(tmp_path, monkeypatch)
    monkeypatch.setattr(osmwalk, "_campus", None)
    g = osmwalk.graph()
    z = osmwalk.build_through(g, [[ll(-50, -50), ll(-50, 120), ll(100, 120), ll(100, -50)]])
    z["built"] = np.array(["다른", "도로망"])
    np.savez(tmp_path / "through.npz", **z)
    monkeypatch.setenv("THROUGH_FILE", str(tmp_path / "through.npz"))
    assert osmwalk._through(g)[0] == {}


def test_walk_from_inside_a_building_marks_the_indoor_piece(tmp_path, monkeypatch):
    # 건물 안 출발: 입구까지의 조각은 "indoor": true로 따로 (건물 나오는 시간과 겹쳐 세지 않게 — runornot_api.ground_times)
    ll = _building_graph(tmp_path, monkeypatch)
    feats = osmwalk.walk(ll(30, 30), ll(-12, 30))["features"]
    assert feats[0]["properties"].get("indoor") is True and feats[0]["properties"]["facilityType"] == "11"
    assert not any(f["properties"].get("indoor") for f in feats[1:])
    assert not any(f["properties"].get("indoor") for f in osmwalk.walk(ll(-12, -50), ll(-12, 30))["features"])


def _cross_at(b, faces=None, flags=None, extra=None, zebra_way=False):
    """큰길(급 4) 세 가지 W·E·N이 C(37.5, 127.0)에서 만나는 교차로. extra: W 가지에 끼울 점 X의 서쪽 거리(m).
    add_sides가 만든 건너는 선(15·16)의 가운데 (동쪽 m, 북쪽 m) 목록을 돌려준다."""
    ll = lambda y, x: (round((37.5 + y * M) * 1e6), round((127.0 + x / b.M_LNG) * 1e6))  # noqa: E731
    pts = [(0, 0), (0, -100), (0, 100), (100, 0)]          # C, W, E, N
    edges = [(0, 2, 100.0, 11, 4, 0), (0, 3, 100.0, 11, 4, 0)]
    if extra:
        pts.append((0, -extra))                               # X: W 가지 위 C에서 extra m
        edges += [(0, 4, float(extra), 11, 4, 0), (4, 1, 100.0 - extra, 11, 4, 0)]
        if zebra_way:   # X에 닿은 OSM 횡단보도 선 (X 북쪽 10 m 보행로까지)
            pts.append((10, -extra))
            edges.append((4, 5, 10.0, 15, 0, 0))
    else:
        edges.append((0, 1, 100.0, 11, 4, 0))
    lat = [ll(y, x)[0] for y, x in pts]
    lng = [ll(y, x)[1] for y, x in pts]
    lat2, lng2, out, _ = b.add_sides(lat, lng, edges, flags or {}, None, None, faces)
    mids = []
    for a, c, *_ in (e for e in out if e[3] in (15, b.PLAIN_CROSS)):
        mids.append((((lng2[a] + lng2[c]) / 2 / 1e6 - 127.0) * b.M_LNG, ((lat2[a] + lat2[c]) / 2 / 1e6 - 37.5) * b.M_LAT))
    return mids


def test_crosswalk_on_one_arm_does_not_keep_a_crossing_on_the_opposite_arm():
    # 2026-12-05 숭실대입구역 상도로 교차로: 북서쪽 가지의 횡단보도(면 31 m) 하나로 곧게 이어지는 남동쪽 가지에도 건너는 선이
    # 남아, 횡단보도 없는 남동쪽을 지그재그로 건넜다. 서쪽 20 m 면(남북으로 건넘)은 서쪽 가지만 건넌다
    import build_walk_graph as b
    west = (37.5, 127.0 - 20 / b.M_LNG, 25.0, True, 0.0, True)
    far_cell = (37.5 + 0.01, 127.0, 10.0, False, 0.0, True)   # 둘레 칸에 면이 있어 "면 자료가 있는 곳"
    mids = _cross_at(b, faces=[west, far_cell])
    assert any(x < -2 and abs(y) < 4 for x, y in mids)        # 서쪽 가지는 건넌다 (건너는 선 가운데는 교차로 점 곁)
    assert not any(x > 2 and abs(y) < 4 for x, y in mids)     # 동쪽 가지에는 건너는 선이 없다


def test_no_second_crossing_at_the_junction_when_the_crosswalk_point_is_next_door():
    # 서쪽 가지 18 m에 OSM 횡단보도 점 X, 면도 X 위. 교차로 점 C에서는 서쪽 가지를 건너지 않고 X에서만 건넌다
    # (예전에는 면이 잡히면 이 규칙을 건너뛰어 교차로 한가운데에 비스듬한 건넘이 하나 더 생겼다)
    import build_walk_graph as b
    face = (37.5, 127.0 - 18 / b.M_LNG, 25.0, True, 0.0, True)
    mids = _cross_at(b, faces=[face], flags={4: 1}, extra=18)
    west = [x for x, y in mids if x < -2 and abs(y) < 4]
    assert len(west) == 1 and abs(west[0] + 18) < 3


def test_zero_length_crosswalk_steps_keep_their_shape():
    # OSM 횡단보도 점에서 차도를 건너는 선은 0 m (길이는 OSM 횡단보도 선이 갖는다). 버리면 모양이 빠져 1 m 조각만 남았다
    walk = _step([127.0, 37.5], [127.0001, 37.5], kind="11", road=0, m=9)
    road = _step([127.0001, 37.5], [127.0001, 37.5001], kind="15", road=4, m=0.0)
    zebra = _step([127.0001, 37.5001], [127.0001, 37.50011], kind="15", road=0, m=12)
    empty = _step([127.0001, 37.50011], [127.0001, 37.50011], kind="11", road=0, m=0.0)
    assert osmwalk._nonempty([walk, road, zebra, empty]) == [walk, road, zebra]


def test_crosswalk_split_by_a_short_middle_stub_is_one_piece():
    # OSM 횡단보도 점: 양쪽 차도 건넘은 0 m(모양 13 m), 가운데 OSM 횡단보도 선은 1.2 m 토막(방향 제멋대로).
    # 토막을 꺾임으로 보면 한 횡단보도가 셋으로 쪼개졌다 (2026-12-05 Fable 검증, 37.498769,126.951307)
    k = 1 / (111_320 * math.cos(math.radians(37.5)))
    p0 = [127.0, 37.5]
    p1 = [127.0 + 13 * 0.83 * k, 37.5 + 13 * 0.56 * M]             # 56도로 13 m
    p2 = [p1[0] + 1.2 * 0.88 * k, p1[1] - 1.2 * 0.47 * M]          # 118도로 1.2 m
    p3 = [p2[0] + 13 * 0.83 * k, p2[1] + 13 * 0.56 * M]
    steps = [_step([126.9999, 37.5], p0, kind="11", road=0, m=10),
             _step(p0, p1, kind="15", road=4, m=0.0), _step(p1, p2, kind="15", road=0, m=12.5),
             _step(p2, p3, kind="15", road=4, m=0.0), _step(p3, [127.0004, 37.5003], kind="11", road=0, m=10)]
    pieces = osmwalk._pieces(osmwalk._join_crossings(osmwalk._nonempty(steps)))
    zebras = [pc for pc in pieces if pc[0] == "15"]
    assert len(zebras) == 1
    assert zebras[0][2] == pytest.approx(osmwalk._flat_m(p0, p3), abs=0.5)   # 길이는 처음─끝 (12.5 m 합보다 길다)


def test_crossing_point_touched_only_by_a_crosswalk_line_also_blocks_the_junction_crossing():
    # 한쪽 차로의 횡단보도 점은 표시 없이 횡단보도 선(15)만 닿아 있었다: 그 점도 "바로 옆 횡단보도 점"이다
    import build_walk_graph as b
    face = (37.5, 127.0 - 18 / b.M_LNG, 25.0, True, 0.0, True)
    mids = _cross_at(b, faces=[face], extra=18, zebra_way=True)
    west = [x for x, y in mids if x < -2 and abs(y) < 4]
    assert len(west) <= 1 and all(abs(x + 18) < 3 for x in west)


def test_crosswalk_beyond_the_next_junction_does_not_keep_a_connector_crossing():
    # C─D 12 m 이음선(D도 교차로). D 너머(C에서 30 m) 면은 D의 가지를 건너는 것: C의 동쪽 가지에 건너는 선을 남기지 않는다
    # (2026-12-05 Fable 검증, 숭실대입구역: 이음선이 옆길 횡단보도를 근거로 남아 길 한가운데를 길 방향으로 건넜다)
    import build_walk_graph as b
    ll = lambda y, x: (round((37.5 + y * M) * 1e6), round((127.0 + x / b.M_LNG) * 1e6))  # noqa: E731
    pts = [(0, 0), (0, -100), (100, 0), (0, 12), (100, 12), (0, 112), (-100, 12)]   # C, W, N, D, DN, DE, DS
    lat = [ll(y, x)[0] for y, x in pts]
    lng = [ll(y, x)[1] for y, x in pts]
    edges = [(0, 1, 100.0, 11, 4, 0), (0, 2, 100.0, 11, 4, 0), (0, 3, 12.0, 11, 4, 0),
             (3, 4, 100.0, 11, 4, 0), (3, 5, 100.0, 11, 4, 0), (3, 6, 100.0, 11, 4, 0)]
    face = (37.5, 127.0 + 30 / b.M_LNG, 20.0, True, 0.0, True)        # D 동쪽 가지(남북으로 건넘)
    lat2, lng2, out, _ = b.add_sides(lat, lng, edges, {}, None, None, [face])
    mids = [(((lng2[a] + lng2[c]) / 2 / 1e6 - 127.0) * b.M_LNG, ((lat2[a] + lat2[c]) / 2 / 1e6 - 37.5) * b.M_LAT)
            for a, c, *_ in (e for e in out if e[3] in (15, b.PLAIN_CROSS))]
    assert not any(0 < x < 8 and abs(y) < 4 for x, y in mids)          # C의 동쪽(이음선) 가지
    assert any(x > 14 and abs(y) < 4 for x, y in mids)                 # D의 동쪽 가지는 건넌다


def test_parallel_carriageway_crossings_that_double_back_are_one_crosswalk():
    # 상·하행 횡단보도 점의 복제 점이 겹쳐 가운데 선이 6 m 넘게 되짚어도, 나란하면 한 횡단보도 (처음─끝 길이 하나)
    # (2026-12-05 Fable 2차 검증, 37.65452,127.06049: 셋으로 갈려 19.6 + 10.3 + 19.5 m)
    k = 1 / (111_320 * math.cos(math.radians(37.5)))
    x = lambda m: [127.0 + m * k, 37.5]  # noqa: E731   동쪽으로 m
    steps = [_step(x(-20), x(0), kind="11", road=0, m=20),
             _step(x(0), x(10), kind="15", road=4, m=0.0),        # 0 m 차도 건넘 (모양 10 m)
             _step(x(10), x(-8), kind="15", road=0, m=10.3),      # 가운데 선이 시작점 뒤로 8 m 되짚는다
             _step(x(-8), x(22), kind="15", road=4, m=0.0),
             _step(x(22), x(40), kind="11", road=0, m=18)]
    pieces = osmwalk._pieces(osmwalk._join_crossings(osmwalk._nonempty(steps)))
    zebras = [pc for pc in pieces if pc[0] == "15"]
    assert len(zebras) == 1 and zebras[0][2] == pytest.approx(22, abs=0.5)


def test_corner_crossings_joined_by_a_short_stub_stay_two():
    # 긴 건넘(남북 18 m) + OSM 횡단보도 선 토막(모양 0.5 m, 길이 13.5 m) + 직각 긴 건넘(동서 26 m): 토막을 "안 꺾임"으로 치면
    # 하나로 묶여 교차로를 대각선으로 가로지르는 줄무늬가 나왔다 (2026-12-05 Fable 3차 검증, 강남 37.492855,127.029696)
    k = 1 / (111_320 * math.cos(math.radians(37.5)))
    at = lambda e, n: [127.0 + e * k, 37.5 + n * M]  # noqa: E731   (동 m, 북 m)
    steps = [_step(at(0, -20), at(0, 0), kind="11", road=0, m=20),
             _step(at(0, 0), at(0, 18), kind="15", road=4, m=0.0),
             _step(at(0, 18), at(0.4, 18.3), kind="15", road=0, m=13.5),
             _step(at(0.4, 18.3), at(26.4, 18.3), kind="15", road=4, m=0.0),
             _step(at(26.4, 18.3), at(40, 18.3), kind="11", road=0, m=14)]
    pieces = osmwalk._pieces(osmwalk._join_crossings(osmwalk._nonempty(steps)))
    assert len([pc for pc in pieces if pc[0] == "15"]) == 2


def test_slowly_curving_crosswalk_steps_are_split_when_they_drift_sideways():
    # 10 m 걸음이 15도씩 돌아 남쪽 50 m → 동쪽 20 m: 이웃끼리는 안 꺾여도 처음─끝 선에서 옆으로 6 m 넘게 벗어나면 가른다
    # (2026-12-05 Fable 4차 검증, 잠실 37.512122,127.092212: 71.8 m 한 조각, 옆으로 19 m)
    k = 1 / (111_320 * math.cos(math.radians(37.5)))
    e, n, steps = 0.0, 0.0, [_step([126.9999, 37.5], [127.0, 37.5], kind="11", road=0, m=9)]
    for deg in (180, 180, 180, 180, 165, 150, 135, 120, 105, 90):
        e2, n2 = e + 10 * math.sin(math.radians(deg)), n + 10 * math.cos(math.radians(deg))
        steps.append(_step([127.0 + e * k, 37.5 + n * M], [127.0 + e2 * k, 37.5 + n2 * M], kind="15", road=4, m=10))
        e, n = e2, n2
    pieces = osmwalk._pieces(osmwalk._join_crossings(osmwalk._nonempty(steps)))
    zebras = [pc for pc in pieces if pc[0] == "15"]
    assert len(zebras) >= 2
    assert not any(osmwalk._bent(pc[1]) for pc in zebras)
