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


def _sided(tmp_path, monkeypatch):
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
    lat2, lng2, edges2, flags = b.add_sides(lat, lng, edges, {})
    path = tmp_path / "sided.npz"
    b.save(str(path), lat2, lng2, edges2, flags, "t", True)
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
    z = lambda m: _step([127.0, 37.5], [127.0001, 37.5], kind="15", road=0, m=m)  # noqa: E731
    w = lambda m: _step([127.0001, 37.5], [127.0002, 37.5], kind="11", road=0, m=m)  # noqa: E731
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
