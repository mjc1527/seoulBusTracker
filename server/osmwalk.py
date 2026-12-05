"""OpenStreetMap 보행 도로망으로 걷는 길을 직접 계산한다. TMAP을 부르지 않는다.

답은 TMAP 보행자 경로 안내와 같은 모양(GeoJSON: 선마다 index·distance·facilityType)이라,
걷는 길을 읽는 코드(walkroute.parse_tmap_route·walk_line·cut_at_exit·walk_from)를 그대로 쓴다.

도로망: build_walk_graph.py가 만든 walk_graph.npz (환경 변수 WALK_GRAPH, 없으면 deploy-data/walk_graph.npz).

길 고르기 (A*): 선마다 "평지로 친 거리" = 길이 ÷ 종류의 비율(walkroute.SLOW_FACTOR: 육교·지하보도·계단은 느리다)에
    횡단보도를 건널 때 기다리는 어림을 더한 값이 가장 작은 길. TMAP은 신호 대기를 길 고르기에 넣지 않는다.

양쪽 보도 도로망(build_walk_graph.add_sides, sided)이면 큰길은 양쪽 보도 두 선이고 건너는 선(15)이 교차로·횡단보도에만 있다.
그래서 큰길 비용(ROAD_COST)과 건넘 추측(_infer_crossings)을 쓰지 않고, 상·하행 사이 가운데로 이어진 건넘만 하나로 묶는다
(_join_crossings). 예전 도로망(가운데 선만)도 그대로 읽는다.
"""
from __future__ import annotations

import heapq
import json
import logging
import math
import os
import time

import numpy as np

from walkroute import FACILITY_CROSSWALK, SLOW_FACTOR

log = logging.getLogger(__name__)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_GRAPH = os.path.join(ROOT, "deploy-data", "walk_graph.npz")
CELL_DEG = 0.002            # 가까운 점 찾기용 칸 (약 200 m)
SNAP_MAX_M = 150.0          # 출발·도착에서 이보다 먼 길에는 붙이지 않는다
# 본 도로망과 끊긴 조각(섬)의 크기 상한. 서울 도로망에 섬 965개·점 1.4만 개, 무작위 자리의 약 1.3%가 섬에 붙어
# 길을 못 찾았다 (2026-12-04 버그 점검: 숭실대 앞 200 m). 이보다 작은 조각에 붙으면 다음으로 가까운 선에 다시 붙인다
ISLAND_MAX = 500
CAND_SLACK_M = 15.0         # 가장 가까운 선보다 이만큼 더 먼 선까지 출발·도착 후보로
CAND_MAX = 6                # 출발·도착 후보 수 상한
SNAP_TRIES = 3
# 큰 건물(build_walk_graph.BUILDING_MIN_M2) 안에서 출발·도착하면 가장 가까운 선(건물 뒤 길일 수 있다)이 아니라 입구로 드나든다.
# 2026-12-04 숭실대 신양관 → 숭실대입구역: 앱이 건물 뒤 길에서 출발했다. OSM 입구 표시는 건물의 약 3%뿐이라(서울 27.9만 채 중
# 7,890채, 숭실대는 0) 표시가 없으면 테두리에서 길과 맞닿은 곳(EXIT_SNAP_M 안)을 EXIT_STEP_M 간격으로 입구 후보로 둔다.
# 어느 입구로 나갈지는 길찾기가 정한다: 건물 안 거리 + 바깥 길이 가장 짧은 입구 = 가야 할 곳 쪽 입구.
POCKET_MOUTH_M = 10.0       # 안뜰이 트인 쪽(볼록 껍질의 건물 벽이 아닌 변) 바깥 이 안도 안뜰로 본다. 휴대폰 위치가 5~10 m 흔들려
                            # 껍질 선 안팎을 오가면 길이 90 m ↔ 240 m로 바뀌었다 (2026-12-04 숭실대 레지던스홀)
INDOOR_FACTOR = 1.3         # 건물 안에서 걷는 거리 / 곧은 거리 (복도가 곧지 않다)
EXIT_SNAP_M = 60.0          # 입구 자리에서 이 안의 길에 붙인다. 20 m로 두었더니 길이 조금 먼 쪽 벽은 후보에서 빠져
#   반대쪽으로 나가 185 m 돌았다 (2026-12-04 서울 곳곳 점검 #35). 대신 입구→길 곧은 선이 다른 건물을 뚫으면 버린다
EXIT_STEP_M = 8.0
# 열린 구역(누구나 드나드는 곳: 캠퍼스·병원·백화점·쇼핑몰·역 건물·구청·도서관·주민센터, build_campus.py →
# deploy-data/campus.json) 안의 큰 건물은 가로질러 지나갈 수 있다고 본다. 입구 후보(_doors)끼리
# 건물 안 곧은 거리 × INDOOR_FACTOR + THROUGH_EXTRA_M으로 잇는다. 2026-12-05 숭실대: 붙어 있는 건물 둘이 서쪽을 막아 남쪽 끝을
# 돌아 312 m(광장까지 곧은 거리 110 m) — 실제로는 건물 안으로 지나간다. 같은 날 캠퍼스에서 넓힘(사용자 "넓혀 줘").
# 아파트·회사·학교는 지나가지 않는다(외부인 출입을 막는다). 밤에 문을 닫는지는 모른다.
# 덧선은 build_campus.py가 미리 만들어 through.npz에 둔다(바깥 길보다 싼 것만). 앱은 그 파일만 읽는다.
CAMPUS_FILE = os.path.join(ROOT, "deploy-data", "campus.json")     # 캠퍼스 테두리 (만들 때만 쓴다, 환경 변수 CAMPUS_FILE)
THROUGH_FILE = os.path.join(ROOT, "deploy-data", "through.npz")    # 덧선 (환경 변수 THROUGH_FILE). 없으면 가로지르지 않는다
THROUGH_EXTRA_M = 20.0      # 건물을 가로지를 때 더하는 어림(문·계단). 바깥 길과 비슷하면 바깥으로 간다
SEARCH_FACTOR = 2.0         # 곧은 거리의 이 배수 + 500 m보다 먼 곳은 찾지 않는다
CROSS_WAIT_M = {1: 15.0, 3: 52.0}   # 신호등 52 m = 43.7초×1.2: 서울 보행 신호 4,178개(T Data 12-01·02 평일 7~22시)의
#   주기·초록으로 아무 때나 닿을 때의 평균 기다림 빨강²/(2·주기) (가운데 45초). 예전 30 m(25초)는 짐작이었다
# 차도 가운데 선을 걸을 때의 비용 배수 (길의 급 0 보행로, 1 골목, 2 3차로급, 3 2차로급, 4 큰길).
# OSM의 큰길은 가운데 선 하나라, 그 선을 따라 걸으면 "건넌다" 없이 반대편으로 넘어간다 (2026-12-03 숭실대입구 → 정문:
# 상도로 가운데 선을 걸어 횡단보도 0개). 서울은 보도·횡단보도가 따로 그려진 곳이 많아 큰길 선을 비싸게 하면 그쪽을 쓴다.
ROAD_COST = (1.0, 1.0, 1.0, 2.0, 3.0)
# 차도의 보도 표시(build_walk_graph._side)마다 곱하는 비용. 0 모름, 1 보도 있음, 2 보도가 따로 그려짐, 3 보도 없음, 4 진입로.
# 보도 있음(sidewalk=both 등)이면 그 큰길을 따라 걷는 게 맞으니 ROAD_COST를 빼고(1), 보도가 따로 그려졌으면 그 보도를 쓰게 2배,
# 진입로·주차장 통로는 Valhalla의 driveway_factor(기본 5)처럼 피하게 했더니 2.5배에서도 시장·단지 안 통로를 두고 크게 돌아서
# (2026-12-04 평가 #12 가락시장: OSRM 959 m, 우리 1,799 m) 살짝만(1.2배) 피한다.
SIDE_COST = (1.0, 1.0, 2.0, 1.5, 1.2)
# 보도 표시가 없는 골목·단지 길(차도 급 1, 보도 모름)의 비용 배수 (양쪽 보도 그래프에서). TMAP은 조금 돌더라도 보도 있는
# 큰길을 따라가고 우리는 골목을 질러갔다 (2026-12-04 TMAP 40쌍, 겹침이 가장 낮은 #3·#11·#14·#18). 1.0·1.2·1.4·1.7·2.0을
# 견주니 1.2에서 TMAP 길과 겹침 평균 76→83%, 50% 밑 3→1쌍, 홀수·짝수 쌍 따로도 같은 쪽으로 좋아졌고 1.7부터 다시 나빠졌다.
# Valhalla 걷기의 alley_factor(기본 2)와 같은 생각이다.
ALLEY_COST = 1.2
# 횡단보도를 건널 때 길 고르기에 더하는 어림(평지 m): 1 표시만, 3 신호등

_g = None
_failed_at: float | None = None


class Graph:
    def __init__(self, z):
        self.lat = z["lat"].astype(np.float64) / 1e6
        self.lng = z["lng"].astype(np.float64) / 1e6
        self.indptr = z["indptr"]
        self.nbr = z["nbr"]
        self.length = z["length"]
        self.kind = z["kind"]
        self.road = z["road"]
        self.flag = z["node_flag"]
        self.side = z["side"] if "side" in z.files else np.zeros(len(self.nbr), dtype=np.uint8)
        # 양쪽 보도를 만든 도로망(build_walk_graph.add_sides): 큰길을 따라 걷는 건 보도라 큰길 비용을 빼고, 건넘은 선(15)으로 이미 있다
        self.sided = bool("sided" in z.files and int(z["sided"][0]))
        # 골목 어귀 횡단보도 (build_walk_graph.add_sides의 mouths): 보도 점 → [(칸 시작 방향, 칸 너비, 골목 방향, 길이), ...]
        self.mouths: dict[int, list] = {}
        if "mouth_node" in z.files:
            for n, geo in zip(z["mouth_node"].tolist(), z["mouth_geo"].tolist()):
                self.mouths.setdefault(n, []).append(geo)
        self.built = [str(x) for x in z["built"]]
        slow = np.ones(256, dtype=np.float32)
        for k, f in SLOW_FACTOR.items():
            slow[int(k)] = f
        road_cost = np.ones(256, dtype=np.float32)
        road_cost[: len(ROAD_COST)] = ROAD_COST
        self.flat = (self.length / slow[self.kind]).astype(np.float32)           # 평지로 친 거리 (시간 계산용)
        side_cost = np.ones(256, dtype=np.float32)
        side_cost[: len(SIDE_COST)] = SIDE_COST
        road_f = 1.0 if self.sided else np.where(self.side == 1, 1.0, road_cost[self.road])
        alley = np.where((self.kind == 11) & (self.road == 1) & (self.side == 0), ALLEY_COST, 1.0) if self.sided else 1.0
        self.cost = (self.flat * road_f * side_cost[self.side] * alley).astype(np.float32)
        # 칸마다 점 번호 (선이 이어진 점만)
        has = np.diff(self.indptr) > 0
        cells = (np.floor(self.lat / CELL_DEG).astype(np.int64) << 32) + np.floor(self.lng / CELL_DEG).astype(np.int64)
        cells = np.where(has, cells, -1)
        order = np.argsort(cells, kind="stable")
        keys, starts = np.unique(cells[order], return_index=True)
        ends = np.append(starts[1:], len(order))
        self.cells = {int(k): order[s:e] for k, s, e in zip(keys, starts, ends) if k != -1}
        self.m_lat = 111_320.0
        self.m_lng = 111_320.0 * math.cos(math.radians(37.55))
        # 큰 건물 테두리와 입구 (build_walk_graph.save의 buildings). 칸마다 그 칸에 걸친 건물 번호
        self.b_cells: dict[int, list] = {}
        if "bld_ptr" in z.files and len(z["bld_ptr"]) > 1:
            self.b_ptr = z["bld_ptr"]
            self.b_lat = z["bld_lat"].astype(np.float64) / 1e6
            self.b_lng = z["bld_lng"].astype(np.float64) / 1e6
            self.doors: dict[int, list] = {}
            for la, ln, k in zip((z["door_lat"] / 1e6).tolist(), (z["door_lng"] / 1e6).tolist(), z["door_bld"].tolist()):
                self.doors.setdefault(k, []).append((la, ln))
            p = self.b_ptr
            y0 = np.floor(np.minimum.reduceat(self.b_lat, p[:-1]) / CELL_DEG).astype(np.int64)
            y1 = np.floor(np.maximum.reduceat(self.b_lat, p[:-1]) / CELL_DEG).astype(np.int64)
            x0 = np.floor(np.minimum.reduceat(self.b_lng, p[:-1]) / CELL_DEG).astype(np.int64)
            x1 = np.floor(np.maximum.reduceat(self.b_lng, p[:-1]) / CELL_DEG).astype(np.int64)
            for k in range(len(p) - 1):
                for y in range(int(y0[k]), int(y1[k]) + 1):
                    for x in range(int(x0[k]), int(x1[k]) + 1):
                        self.b_cells.setdefault((y << 32) + x, []).append(k)

    def outline(self, k: int) -> list:
        """건물 k의 테두리 [(위도, 경도), ...] (닫지 않음)."""
        a, b = int(self.b_ptr[k]), int(self.b_ptr[k + 1])
        return list(zip(self.b_lat[a:b].tolist(), self.b_lng[a:b].tolist()))

    def building_at(self, lat: float, lng: float) -> int | None:
        """(lat, lng)가 든 큰 건물 번호 (겹치면 작은 것). 없으면 None."""
        best = None
        for k in self.b_cells.get((math.floor(lat / CELL_DEG) << 32) + math.floor(lng / CELL_DEG), ()):
            poly = self.outline(k)
            if _in_poly(lng, lat, [(x, y) for y, x in poly]):
                area = _area(poly)
                if best is None or area < best[0]:
                    best = (area, k)
        return None if best is None else best[1]

    def pocket_of(self, lat: float, lng: float) -> int | None:
        """(lat, lng)가 큰 건물의 오목한 안쪽(ㄷ·ㅁ자 안뜰)에 있으면 그 건물 번호 (겹치면 작은 것). 없으면 None.
        건물 테두리 밖이지만 볼록 껍질 안인 곳, 또는 안뜰이 트인 쪽 바로 앞(POCKET_MOUTH_M 안)이다. 건물 곁에서는 위치가 건물 안 대신 안뜰로 잡히기 쉽다
        (2026-12-04 숭실대 레지던스홀: 안뜰로 잡혀 북쪽 안뜰 길로 240 m 돌아 나옴, 정류소는 건물 바로 앞)."""
        best = None
        for k in self.b_cells.get((math.floor(lat / CELL_DEG) << 32) + math.floor(lng / CELL_DEG), ()):
            poly = self.outline(k)
            if _in_poly(lng, lat, [(x, y) for y, x in poly]):
                continue
            hull = _hull(poly)
            if len(hull) >= 3 and (_in_poly(lng, lat, [(x, y) for y, x in hull]) or self._near_mouth(lat, lng, poly, hull)):
                area = _area(poly)
                if best is None or area < best[0]:
                    best = (area, k)
        return None if best is None else best[1]

    def _near_mouth(self, lat: float, lng: float, poly: list, hull: list) -> bool:
        """(lat, lng)가 볼록 껍질 밖 POCKET_MOUTH_M 안이고, 가장 가까운 껍질 변이 건물 벽이 아닌 변(안뜰 어귀를 가로막는 뚜껑)인가."""
        at = {p: i for i, p in enumerate(poly)}
        n = len(poly)
        best = None
        for a, b in zip(hull, hull[1:] + hull[:1]):
            ay, ax = (a[0] - lat) * self.m_lat, (a[1] - lng) * self.m_lng
            by, bx = (b[0] - lat) * self.m_lat, (b[1] - lng) * self.m_lng
            dy, dx = by - ay, bx - ax
            L2 = dy * dy + dx * dx
            t = 0.0 if L2 == 0 else max(0.0, min(1.0, -(ay * dy + ax * dx) / L2))
            d = math.hypot(ay + t * dy, ax + t * dx)
            if best is None or d < best[0]:
                wall = a in at and b in at and (at[a] - at[b]) % n in (1, n - 1)
                best = (d, not wall)
        return best is not None and best[0] <= POCKET_MOUTH_M and best[1]

    def near(self, lat: float, lng: float) -> tuple[int, float] | None:
        """가장 가까운 점과 거리(m)."""
        cy, cx = math.floor(lat / CELL_DEG), math.floor(lng / CELL_DEG)
        cand = [self.cells.get((y << 32) + x) for y in (cy - 1, cy, cy + 1) for x in (cx - 1, cx, cx + 1)]
        cand = [c for c in cand if c is not None]
        if not cand:
            return None
        idx = np.concatenate(cand)
        d = np.hypot((self.lat[idx] - lat) * self.m_lat, (self.lng[idx] - lng) * self.m_lng)
        k = int(np.argmin(d))
        return int(idx[k]), float(d[k])

    def snap(self, lat: float, lng: float, skip: set | None = None):
        """가장 가까운 선 위의 자리: (거리 m, 점 u, 점 v, 선 번호 j(u→v), u에서 잰 비율 t). 없으면 None.
        OSRM·Valhalla처럼 점이 아니라 선에 붙인다 (가까운 점이 멀어도 선은 가까울 수 있다).
        skip: 붙이지 않을 점들 (본 도로망과 끊긴 작은 조각, _island)."""
        cy, cx = math.floor(lat / CELL_DEG), math.floor(lng / CELL_DEG)
        cand = [self.cells.get((y << 32) + x) for y in (cy - 1, cy, cy + 1) for x in (cx - 1, cx, cx + 1)]
        cand = [c for c in cand if c is not None]
        if not cand:
            return None
        us = np.concatenate(cand)
        counts = self.indptr[us + 1] - self.indptr[us]
        js = np.concatenate([np.arange(self.indptr[u], self.indptr[u + 1]) for u in us])
        if len(js) == 0:
            return None
        u_of = np.repeat(us, counts)
        keep = (self.kind[js] != 15) & (self.kind[js] != 16)   # 횡단보도·찻길 위에는 붙이지 않는다 (길 가운데서 출발하지 않게)
        js, u_of = js[keep], u_of[keep]
        if len(js) == 0:
            return None
        v_of = self.nbr[js]
        ax, ay = self.lng[u_of] * self.m_lng, self.lat[u_of] * self.m_lat
        bx, by = self.lng[v_of] * self.m_lng, self.lat[v_of] * self.m_lat
        px, py = lng * self.m_lng, lat * self.m_lat
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        t = np.where(seg2 > 0, ((px - ax) * dx + (py - ay) * dy) / np.where(seg2 > 0, seg2, 1), 0.0).clip(0, 1)
        d = np.hypot(ax + dx * t - px, ay + dy * t - py)
        if skip:
            out = np.fromiter(skip, dtype=u_of.dtype)
            d = np.where(np.isin(u_of, out) | np.isin(v_of, out), np.inf, d)
            if not np.isfinite(d).any():
                return None
        k = int(np.argmin(d))
        return float(d[k]), int(u_of[k]), int(v_of[k]), int(js[k]), float(t[k])

    def snap_many(self, lat: float, lng: float, within: float, most: int) -> list:
        """within m 안의 선 위 자리들, 가까운 것부터 (선마다 하나, 양방향은 하나로). 모양은 snap과 같다."""
        cy, cx = math.floor(lat / CELL_DEG), math.floor(lng / CELL_DEG)
        cand = [self.cells.get((y << 32) + x) for y in (cy - 1, cy, cy + 1) for x in (cx - 1, cx, cx + 1)]
        cand = [c for c in cand if c is not None]
        if not cand:
            return []
        us = np.concatenate(cand)
        counts = self.indptr[us + 1] - self.indptr[us]
        js = np.concatenate([np.arange(self.indptr[u], self.indptr[u + 1]) for u in us])
        if len(js) == 0:
            return []
        u_of = np.repeat(us, counts)
        keep = (self.kind[js] != 15) & (self.kind[js] != 16)
        js, u_of = js[keep], u_of[keep]
        v_of = self.nbr[js]
        ax, ay = self.lng[u_of] * self.m_lng, self.lat[u_of] * self.m_lat
        bx, by = self.lng[v_of] * self.m_lng, self.lat[v_of] * self.m_lat
        px, py = lng * self.m_lng, lat * self.m_lat
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        t = np.where(seg2 > 0, ((px - ax) * dx + (py - ay) * dy) / np.where(seg2 > 0, seg2, 1), 0.0).clip(0, 1)
        d = np.hypot(ax + dx * t - px, ay + dy * t - py)
        out, seen = [], set()
        for k in np.argsort(d):
            if d[k] > within or len(out) >= most:
                break
            key = (min(u_of[k], v_of[k]), max(u_of[k], v_of[k]))
            if key not in seen:
                seen.add(key)
                out.append((float(d[k]), int(u_of[k]), int(v_of[k]), int(js[k]), float(t[k])))
        return out

    def island(self, u: int, cap: int = None) -> set | None:
        """u가 든 조각의 점들. 점이 cap개를 넘으면(본 도로망) None. 선은 양쪽으로 다 있다(build_walk_graph)."""
        memo = self.__dict__.setdefault("_island", {}) if cap is None else None   # 기본 상한일 때만 기억해 둔다
        if memo is not None and u in memo:
            got = memo[u]
            return None if got is None else set(got)
        cap = ISLAND_MAX if cap is None else cap
        seen, stack = {u}, [u]
        while stack:
            x = stack.pop()
            for j in range(int(self.indptr[x]), int(self.indptr[x + 1])):
                y = int(self.nbr[j])
                if y not in seen:
                    seen.add(y)
                    if len(seen) > cap:
                        if memo is not None:
                            memo[u] = None
                        return None
                    stack.append(y)
        if memo is not None:
            frozen = frozenset(seen)
            for x in seen:
                memo[x] = frozen
        return seen

    def straight(self, a: int, b: int) -> float:
        return math.hypot((self.lat[a] - self.lat[b]) * self.m_lat, (self.lng[a] - self.lng[b]) * self.m_lng)


def graph() -> Graph | None:
    global _g, _failed_at
    if _g is not None:
        return _g
    if _failed_at is not None and time.monotonic() - _failed_at < 300:
        return None
    path = os.getenv("WALK_GRAPH") or DEFAULT_GRAPH
    try:
        t0 = time.time()
        with np.load(path) as z:
            _g = Graph(z)
        log.info("walk graph loaded nodes=%d sec=%.1f", len(_g.lat), time.time() - t0)
    except (OSError, ValueError, KeyError) as e:
        log.warning("walk graph unavailable error=%s", type(e).__name__)
        _failed_at = time.monotonic()
        return None
    return _g


_campus = None   # ([테두리 [(위도, 경도), ...], ...], 칸 → 테두리 번호들)


def set_campuses(rings: list) -> None:
    """캠퍼스 테두리를 정한다 (테스트용, 파일 대신). 빈 목록이면 가로지르지 않는다."""
    global _campus
    cells: dict[int, list] = {}
    for i, r in enumerate(rings):
        ys, xs = [p[0] for p in r], [p[1] for p in r]
        for y in range(math.floor(min(ys) / CELL_DEG), math.floor(max(ys) / CELL_DEG) + 1):
            for x in range(math.floor(min(xs) / CELL_DEG), math.floor(max(xs) / CELL_DEG) + 1):
                cells.setdefault((y << 32) + x, []).append(i)
    _campus = ([list(r) for r in rings], cells)


def _campuses():
    if _campus is None:
        path = os.getenv("CAMPUS_FILE") or CAMPUS_FILE
        try:
            with open(path, encoding="utf-8") as f:
                rings = [[(float(a), float(b)) for a, b in c["ring"]] for c in json.load(f).get("campuses", [])]
        except (OSError, ValueError, KeyError, TypeError):
            rings = []
        set_campuses(rings)
    return _campus


def in_campus(lat: float, lng: float) -> bool:
    rings, cells = _campuses()
    return any(_in_poly(lng, lat, [(x, y) for y, x in rings[i]])
               for i in cells.get((math.floor(lat / CELL_DEG) << 32) + math.floor(lng / CELL_DEG), ()))


def passable(g: Graph, k: int) -> bool:
    """큰 건물 k를 가로질러 지나갈 수 있나 — 가운데가 열린 구역(캠퍼스·병원·백화점·역 건물·구청 등, build_campus.KINDS) 안이면."""
    cache = g.__dict__.setdefault("_passable", {})
    if k not in cache:
        poly = g.outline(k)
        cache[k] = in_campus(sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly))
    return cache[k]


WALK_MPS = 1.2              # 닿는 시각을 셀 때의 걷는 속도 (runornot.SPEEDS_MPS["walk"]와 같다)
CROSS_WIDTH_M = {2: 12.0, 3: 18.0, 4: 25.0}   # 횡단보도 자료가 없을 때 길의 급마다 건너는 거리 어림
INDOOR = "11in"             # 건물 안에서 입구까지 걷는 조각. 답에는 facilityType "11" + "indoor": true로 따로 낸다
                            # (건물 나오는 시간이 들어가면 이 조각 대신 그 시간을 쓴다 — runornot_api.ground_times)
PLAIN_CROSS = "16"          # 표시 없이 좁은 길을 건너는 선 (build_walk_graph.PLAIN_CROSS)
MEDIAN_M = 20.0             # 횡단보도 사이를 이만큼 안에서 이어 건너면 한 번 건넌 것 (상·하행 사이 가운데, 회전 차로)
TURN_MIN_M = 3.0            # 이보다 짧은 횡단보도 토막은 꺾임을 볼 때 방향을 모르는 것으로 (_turned)
JOIN_BENT_M = 6.0           # 묶은 횡단보도 선이 처음─끝 곧은 선에서 이보다 벗어나면 묶지 않는다 (아래 _bent)
CROSS_TURN_DEG = 60.0       # 이어지는 두 횡단보도의 건너는 방향이 이보다 다르면 다른 길을 건너는 것: 묶지 않는다.
                            # 2026-12-05 사당로 숭실대후문: 옆 골목 어귀(보행등 없음)와 사당로(보행등 있음)를 잇달아 건너는 것이
                            # 60 m 대각선 횡단보도 하나로 묶여 "신호등 없음"이 됐다
SIDE_MIN_M = 3.0            # 큰길 가운데 선에서 이보다 떨어져야 어느 쪽인지 정한다
MATCH_M = 40.0              # 끼워 넣을 실제 횡단보도는 큰길 구간에서 이 거리 안
OVERSHOOT_MAX_M = 80.0      # 구간 끝을 지나 이보다 더 가야 하는 횡단보도는 쓰지 않는다
NODE_CROSS_W_M = 8.0        # 골목을 가로지르는 횡단보도 길이를 모를 때 (build_walk_graph.MOUTH_W_M과 같다)
NODE_ZEBRA_M = 10.0         # 횡단보도 자료가 가로지른 골목 가지(점에서 ARM_M까지)에서 이 안이면 그 골목의 횡단보도
ARM_M = 15.0


def _route(g: Graph, s, t, depart: float | None = None, wait=None, limit: float | None = None, links=None):
    """A*로 출발 → 도착의 (점 번호들, 비용). 못 찾으면 None.

    links: 도로망 밖의 덧선 {점: [(이웃 점, 비용, 평지 m), ...]} — 캠퍼스 건물을 가로지르는 길 (_through).

    s·t는 점 번호 하나이거나, 선에 붙인 자리처럼 여러 점에서 시작·끝날 때 [(점, 비용, 초), ...].
    wait(lat, lng, path, at)가 있으면 횡단보도(종류 15) 선을 at(에포크 초)에 건너기 시작할 때 기다리는 초를 묻는다
    (신호 시계). None이면 모르는 것이라 CROSS_WAIT_M 어림을 쓴다. 닿는 시각은 depart + 평지 거리 ÷ WALK_MPS + 기다림.
    """
    sources = [(s, 0.0, 0.0)] if isinstance(s, (int, np.integer)) else s
    targets = {t: (0.0, 0.0)} if isinstance(t, (int, np.integer)) else {n: (c, sec) for n, c, sec in t}
    lat, lng, mlat, mlng = g.lat, g.lng, g.m_lat, g.m_lng
    tn = next(iter(targets))
    tpts = [(float(lat[n]), float(lng[n])) for n in targets]   # 어림(h)은 가장 가까운 도착 끝점까지 (여럿이어도 넘치지 않게)
    if limit is None:
        limit = g.straight(sources[0][0], tn) * SEARCH_FACTOR + 500.0
    indptr, nbr, cost, flat, kind, flag = g.indptr, g.nbr, g.cost, g.flat, g.kind, g.flag
    END = -1
    best: dict[int, float] = {}
    prev: dict[int, int] = {}
    inkind: dict[int, int] = {}   # 점에 들어온 선의 종류: 횡단보도가 여러 선으로 이어져도 기다림은 처음 한 번만
    since: dict[int, float] = {}  # 마지막 횡단보도에서 걸은 거리: 상·하행 사이 가운데(MEDIAN_M 안)를 지나 또 건너면 같은 건넘
    heap = []
    for n, c0, s0 in sources:
        if c0 < best.get(n, math.inf):
            best[n] = c0
            heapq.heappush(heap, (c0, c0, s0, n))
    done = set()
    while heap:
        _, gc, sec, u = heapq.heappop(heap)
        if u == END:
            out = [prev[END]]
            while out[-1] in prev:
                out.append(prev[out[-1]])
            return out[::-1], gc
        if u in done:
            continue
        done.add(u)
        if u in targets:   # 도착 선의 끝점: 선 위 자리까지 남은 만큼 더해 "도착"으로
            c = gc + targets[u][0]
            if c < best.get(END, math.inf):
                best[END] = c
                prev[END] = u
                heapq.heappush(heap, (c, c, sec + targets[u][1], END))
        for j in range(indptr[u], indptr[u + 1]):
            v = int(nbr[j])
            if v in done:
                continue
            c = gc + float(cost[j])
            sv = sec + float(flat[j]) / WALK_MPS
            first_zebra = kind[j] == 15 and inkind.get(u) != 15 and since.get(u, math.inf) > MEDIAN_M
            if first_zebra or (kind[j] != 15 and flag[v] and not g.sided):
                w = None
                if wait is not None and depart is not None and first_zebra:
                    path = ((float(lat[u]), float(lng[u])), (float(lat[v]), float(lng[v])))
                    w = wait((path[0][0] + path[1][0]) / 2, (path[0][1] + path[1][1]) / 2, path, depart + sec)
                if w is None:
                    mark = int(flag[v]) | (1 if kind[j] == 15 else 0)
                    if first_zebra and g.sided and g.road[j] >= 3:
                        mark |= 2   # 만든 건너는 선: 2차로급 이상 큰길은 신호등이 있다고 본다
                    extra = CROSS_WAIT_M.get(mark, 0.0)
                    c += extra
                    sv += extra / WALK_MPS
                else:
                    c += w * WALK_MPS
                    sv += w
            if c < best.get(v, math.inf):
                h = min(math.hypot((lat[v] - a) * mlat, (lng[v] - b) * mlng) for a, b in tpts)
                if c + h > limit * 1.5:
                    continue
                best[v] = c
                prev[v] = u
                inkind[v] = int(kind[j])
                since[v] = 0.0 if kind[j] == 15 else since.get(u, math.inf) + float(g.length[j])
                heapq.heappush(heap, (c + h, c, sv, v))
        for v, add, fm in (links.get(u, ()) if links else ()):
            if v in done:
                continue
            c = gc + add
            if c < best.get(v, math.inf):
                h = min(math.hypot((lat[v] - a) * mlat, (lng[v] - b) * mlng) for a, b in tpts)
                if c + h > limit * 1.5:
                    continue
                best[v] = c
                prev[v] = u
                inkind[v] = -1
                since[v] = since.get(u, math.inf) + fm
                heapq.heappush(heap, (c + h, c, sec + fm / WALK_MPS, v))
    return None


def _edge(g: Graph, u: int, v: int) -> int:
    lo, hi = g.indptr[u], g.indptr[u + 1]
    js = [j for j in range(lo, hi) if g.nbr[j] == v]
    return min(js, key=lambda j: g.cost[j]) if js else None   # None: 도로망 밖 덧선(_through)


# ---------------------------------------------------------------- 큰길을 건넌 곳 찾기
class _Step:
    __slots__ = ("p", "q", "kind", "m", "road")

    def __init__(self, p, q, kind, m, road):
        self.p, self.q, self.kind, self.m, self.road = p, q, kind, m, road


def _xy(g: Graph, p) -> tuple[float, float]:
    return p[0] * g.m_lng, p[1] * g.m_lat      # p = [경도, 위도] → 평면 m


def _ll(g: Graph, x: float, y: float) -> list[float]:
    return [round(x / g.m_lng, 7), round(y / g.m_lat, 7)]


def _project(pts, x):
    """평면 점들(선) 위에서 x에 가장 가까운 자리: (거리, 선 번호, 비율 t(끝 선분은 0~1 밖도), 선의 시작부터 잰 길이)."""
    best = None
    along = 0.0
    last = len(pts) - 2
    for k in range(last + 1):
        (ax, ay), (bx, by) = pts[k], pts[k + 1]
        dx, dy = bx - ax, by - ay
        seg = math.hypot(dx, dy)
        if seg == 0:
            continue
        t = ((x[0] - ax) * dx + (x[1] - ay) * dy) / seg ** 2
        tc = min(1.0, max(0.0, t))
        if k == 0 and t < 0:
            tc = t
        if k == last and t > 1:
            tc = t
        px, py = ax + dx * tc, ay + dy * tc
        d = math.hypot(x[0] - px, x[1] - py)
        if best is None or d < best[0]:
            best = (d, k, tc, along + seg * tc)
        along += seg
    return best, along


def _side(pts, x) -> int:
    """큰길 선(pts)의 어느 쪽인가: 1 / -1, 선에 너무 가까우면 0."""
    (d, k, _, _), _ = _project(pts, x)
    (ax, ay), (bx, by) = pts[k], pts[k + 1]
    cross = (bx - ax) * (x[1] - ay) - (by - ay) * (x[0] - ax)
    if d < SIDE_MIN_M:
        return 0
    return 1 if cross > 0 else -1


class _Spot:
    """끼워 넣을 수 있는 횡단보도 자리. OSM 횡단보도 점이거나 횡단보도 자료 한 줄."""
    __slots__ = ("lat", "lng", "length_m")

    def __init__(self, lat, lng, length_m=0.0):
        self.lat, self.lng, self.length_m = lat, lng, length_m


def _crossing_spots(g: Graph, pts, infos) -> list:
    """큰길 구간(pts, 평면 m) 둘레의 횡단보도 자리: OSM 횡단보도 점(highway=crossing) + 횡단보도 자료.
    서울 횡단보도 자료는 1,057곳뿐이라(2026-12-03) OSM 점(약 2만 7천)을 같이 쓴다. 길이는 15 m 안의 자료 값."""
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    pad = MATCH_M + OVERSHOOT_MAX_M
    lo_lat, hi_lat = (min(ys) - pad) / g.m_lat, (max(ys) + pad) / g.m_lat
    lo_lng, hi_lng = (min(xs) - pad) / g.m_lng, (max(xs) + pad) / g.m_lng
    infos = [c for c in (infos or ()) if lo_lat <= c.lat <= hi_lat and lo_lng <= c.lng <= hi_lng]
    out = list(infos)
    for cy in range(math.floor(lo_lat / CELL_DEG), math.floor(hi_lat / CELL_DEG) + 1):
        for cx in range(math.floor(lo_lng / CELL_DEG), math.floor(hi_lng / CELL_DEG) + 1):
            idx = g.cells.get((cy << 32) + cx)
            if idx is None:
                continue
            for i in idx[(g.flag[idx] & 1) == 1]:
                la, ln = float(g.lat[i]), float(g.lng[i])
                if lo_lat <= la <= hi_lat and lo_lng <= ln <= hi_lng:
                    near = [c.length_m for c in infos
                            if math.hypot((c.lat - la) * g.m_lat, (c.lng - ln) * g.m_lng) <= 15 and c.length_m > 0]
                    out.append(_Spot(la, ln, near[0] if near else 0.0))
    return out


TURN_DEG = 50.0      # 큰길 구간 안에서 이보다 꺾이면 다른 길(갈래)로 본다
PARALLEL_DEG = 25.0  # 두 갈래가 이보다 덜 어긋나고
PAIR_M = 45.0        # 이보다 가까우면 한 길이다 (상·하행이 따로 그려진 큰길, 또는 끊겼다 이어진 같은 길)
GAP_M = 30.0         # 큰길 구간 사이에 낀 이보다 짧은 보행로·횡단보도는 한 구간으로 잇는다


def _major(st) -> bool:
    return st.road >= 2 and st.kind == "11"


def _heading(a, b) -> float:
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))


def _angle(h1: float, h2: float) -> float:
    """두 방향의 차이 (0~180도)."""
    return abs((h1 - h2 + 180.0) % 360.0 - 180.0)


def _roads(g: Graph, run: list) -> list:
    """큰길 구간을 길마다 묶는다. 한 길 = [(갈래의 점들, 걸음 번호들, 방향 부호), ...].
    갈래는 곧게 이어지는 큰길 선이고, 나란하고 가까운 갈래(상·하행 두 선)는 한 길로 묶되 거꾸로 가는 갈래는 방향 부호 -1."""
    branches: list[list] = []   # [점들, 걸음 번호들, 방향(도)]
    last = None
    for idx, st in enumerate(run):
        if not _major(st):
            last = None
            continue
        p, q = _xy(g, st.p), _xy(g, st.q)
        h = _heading(p, q) if st.m >= 2 else None
        cur = branches[-1] if last == idx - 1 and branches else None
        if cur is not None and (h is None or cur[2] is None or _angle(h, cur[2]) <= TURN_DEG):
            cur[0].append(q)
            cur[1].append(idx)
            if cur[2] is None:
                cur[2] = h
        else:
            branches.append([[p, q], [idx], h])
        last = idx
    roads: list[tuple[list, float | None]] = []   # (갈래들, 첫 갈래의 방향)
    for pts, idxs, h in branches:
        mid = pts[len(pts) // 2]
        home = None
        for road, h0 in roads:
            if h is None or h0 is None or min(_angle(h, h0), 180 - _angle(h, h0)) > PARALLEL_DEG:
                continue
            if min(_project(b[0], mid)[0][0] for b in road) <= PAIR_M:
                home = (road, h0)
                break
        if home is None:
            roads.append(([(pts, idxs, 1)], h))
        else:
            home[0].append((pts, idxs, 1 if _angle(h, home[1]) <= 90 else -1))
    return [road for road, _ in roads]


def _road_side(road, x) -> int:
    """길(갈래들)의 어느 쪽인가: 가장 가까운 갈래로 재고 그 갈래의 방향 부호를 곱한다. 너무 가까우면 0."""
    best = min(road, key=lambda b: _project(b[0], x)[0][0])
    return _side(best[0], x) * best[2]


def _crosses_road(g: Graph, road, st) -> bool:
    """횡단보도 걸음(st)이 이 길을 건너는가: 길과 거의 수직이고(45도 넘게 어긋나고) 길에서 MATCH_M 안."""
    p, q = _xy(g, st.p), _xy(g, st.q)
    if math.hypot(q[0] - p[0], q[1] - p[1]) < 1:
        return False
    mid = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
    pts, _, _ = min(road, key=lambda b: _project(b[0], mid)[0][0])
    (d, k, _, _), _ = _project(pts, mid)
    if d > MATCH_M:
        return False
    a = _angle(_heading(p, q), _heading(pts[k], pts[k + 1]))
    return 45.0 < a < 135.0


def _infer_crossings(g: Graph, steps: list, infos) -> list:
    """큰길(3차로급 이상) 가운데 선으로 걸은 구간에서, 들어온 쪽과 나간 쪽이 다른 길마다 그 길을 건넌 것이다.
    가장 가까운 실제 횡단보도(infos: crosswalks.CrosswalkInfo + OSM 횡단보도 점)에서 건너는 횡단보도 선(15)을 끼워 넣는다.
    횡단보도가 구간 밖이면 거기까지 갔다 오는 거리를 더한다. 구간 40 m 안에 횡단보도가 없으면 그 길의 끝에서 건넌다.

    상·하행이 따로 그려진 큰길(두 선)은 한 길로 묶어서 본다. 한 선을 따라가다 가운데를 넘어 다른 선으로 거꾸로 가도,
    들어온 쪽과 나간 쪽을 같은 방향 기준으로 잰다. 건너는 거리에는 두 선 사이 거리를 더한다.
    구간에 꺾인 큰길(교차로에서 다른 큰길로 돈 것)이 있으면 길마다 따로 본다.
    이미 그 길을 건너는 횡단보도(종류 15)를 지났으면 끼워 넣지 않는다."""
    out, i, n = [], 0, len(steps)
    while i < n:
        if not _major(steps[i]) or i == 0 or i == n - 1:
            out.append(steps[i])
            i += 1
            continue
        a = b = i
        j = i + 1
        while j < n - 1:
            if _major(steps[j]):
                b = j
                j += 1
                continue
            k, gap = j, 0.0
            while k < n - 1 and not _major(steps[k]) and gap + steps[k].m <= GAP_M:
                gap += steps[k].m
                k += 1
            if k > j and k < n - 1 and _major(steps[k]):
                j = k
                continue
            break
        i = b + 1
        out.extend(_cross_run(g, steps[a - 1], steps[a:b + 1], steps[b + 1], infos))
    return out


def _cross_run(g: Graph, before, run: list, after, infos) -> list:
    entry, exit_ = _xy(g, before.p), _xy(g, after.q)
    zebras = [st for st in [before, *run, after] if st.kind == FACILITY_CROSSWALK]
    plan: dict[int, list] = {}   # 걸음 번호 -> [(비율, 갔다 오는 거리, 건너는 거리, 가운데, 두 끝), ...]
    for road in _roads(g, run):
        sp, sq = _road_side(road, entry), _road_side(road, exit_)
        if sp == 0 or sq == 0 or sp == sq or any(_crosses_road(g, road, z) for z in zebras):
            continue
        level = max(run[x].road for _, idxs, _ in road for x in idxs)
        every = [p for pts, _, _ in road for p in pts]
        pick = None
        for info in _crossing_spots(g, every, infos):
            x = (info.lng * g.m_lng, info.lat * g.m_lat)
            for pts, idxs, sign in road:
                (d, k, t, s_along), total = _project(pts, x)
                over = max(0.0, -s_along, s_along - total)
                if d <= MATCH_M and over <= OVERSHOOT_MAX_M and (pick is None or (over, d) < pick[0]):
                    pick = ((over, d), pts, idxs, sign, k, min(1.0, max(0.0, t)), info)
        if pick is None:
            pts, idxs, sign = road[-1]
            over, k, t, info = 0.0, len(idxs) - 1, 1.0, None
        else:
            (over, _), pts, idxs, sign, k, t, info = pick
        (ax, ay), (bx, by) = pts[k], pts[k + 1]
        cx, cy = ax + (bx - ax) * t, ay + (by - ay) * t
        apart = 0.0
        if info is None or info.length_m <= 0:
            others = [b for b in road if b[0] is not pts]
            apart = min((_project(b[0], (cx, cy))[0][0] for b in others), default=0.0)
            apart = apart if apart <= PAIR_M else 0.0
        width = info.length_m if info is not None and info.length_m > 0 else CROSS_WIDTH_M.get(level, 15.0) + apart
        seg = math.hypot(bx - ax, by - ay) or 1.0
        nx, ny = -(by - ay) / seg, (bx - ax) / seg        # 이 갈래의 왼쪽(side 1) 방향
        s = sp * sign                                     # 들어온 쪽을 이 갈래 기준으로
        ends = [_ll(g, cx + nx * s * width / 2, cy + ny * s * width / 2),
                _ll(g, cx - nx * s * width / 2, cy - ny * s * width / 2)]
        plan.setdefault(idxs[k], []).append((t, over, width, _ll(g, cx, cy), ends))
    out = []
    for idx, part in enumerate(run):
        if idx not in plan:
            out.append(part)
            continue
        cur, prev_t = part.p, 0.0
        for t, over, width, c, ends in sorted(plan[idx], key=lambda e: e[0]):
            out.append(_Step(cur, c, part.kind, part.m * (t - prev_t) + 2 * over, part.road))   # 밖이면 갔다 오는 거리
            out.append(_Step(ends[0], ends[1], FACILITY_CROSSWALK, width, 0))
            cur, prev_t = c, t
        out.append(_Step(cur, part.q, part.kind, part.m * (1 - prev_t), part.road))
    return out


def _mouth_cross(g: Graph, prev: int, u: int, nxt: int) -> float:
    """보도 점 u를 prev → nxt로 지나며 가로지르는 골목 어귀 횡단보도 길이의 합 (없으면 0).
    u가 있는 칸(두 큰길 가지 사이) 안에서 들어온 방향과 나가는 방향 사이에 있는 골목 가지만 건넌다."""
    def heading(v):
        return math.atan2((g.lat[v] - g.lat[u]) * g.m_lat, (g.lng[v] - g.lng[u]) * g.m_lng)

    total = 0.0
    hin, hout = heading(prev), heading(nxt)
    for a0, span, arm, w in g.mouths.get(u, ()):
        def rel(h):   # 칸 시작에서 잰 방향 (칸 밖으로 살짝 벗어난 것은 음수로)
            t = (h - a0) % (2 * math.pi)
            return t - 2 * math.pi if t > (span + 2 * math.pi) / 2 else t
        lo, hi = sorted((rel(hin), rel(hout)))
        if lo < rel(arm) < hi:
            total += w
    return total


def _node_cross(g: Graph, prev: int, u: int, nxt: int, zebras) -> float:
    """점 u를 prev → nxt로 지나며 골목(차도 가운데 선, 급 1)을 가로지르면 그 횡단보도 길이 (아니면 0).

    가로지른다 = 골목 가지가 들어온 방향과 나가는 방향의 양쪽에 다 있다 (따로 그린 보도가 골목을 지나는 점,
    작은 길 네거리를 곧게 지나는 점). 꺾어 들어가는 것은 어느 쪽 길가로 걷느냐에 달려 세지 않는다.
    근거가 있어야 횡단보도로 센다: OSM 횡단보도 점(highway=crossing), 또는 가로지른 골목 가지 NODE_ZEBRA_M 안의 횡단보도 자료.
    근거가 없으면 -NODE_CROSS_W_M: 횡단보도 없이 차도를 건너는 곳이다 (2026-12-05 사용자: "횡단보도 없어. 근데 차도야 — 넣어").
    (2026-12-04 TMAP 40쌍: 우리 길이 TMAP 횡단보도 양 끝을 다 지나는데 안 센 22곳 가운데 이런 곳이 있었다.)"""
    if u in g.mouths or prev == nxt:
        return 0.0
    for j in range(int(g.indptr[u]), int(g.indptr[u + 1])):   # 횡단보도 선으로 드나들면 이미 셌다
        if int(g.nbr[j]) in (prev, nxt) and g.kind[j] == 15:
            return 0.0

    def heading(v):
        return math.atan2((g.lat[v] - g.lat[u]) * g.m_lat, (g.lng[v] - g.lng[u]) * g.m_lng)

    arms = [int(g.nbr[j]) for j in range(int(g.indptr[u]), int(g.indptr[u + 1]))
            if g.kind[j] == 11 and g.road[j] == 1 and g.side[j] != 4 and int(g.nbr[j]) not in (prev, nxt)]
    if len(arms) < 2:
        return 0.0
    hin = heading(prev)
    turn = (heading(nxt) - hin) % (2 * math.pi)
    sides = [0 < (heading(v) - hin) % (2 * math.pi) < turn for v in arms]
    if all(sides) or not any(sides):
        return 0.0
    if g.flag[u] & 1:
        return NODE_CROSS_W_M
    for z in zebras or ():
        if abs(z.lat - g.lat[u]) > 0.0003 or abs(z.lng - g.lng[u]) > 0.0004:   # 약 30 m 밖
            continue
        for v in arms:
            # 점 u에서 가지 쪽 ARM_M까지의 선분과 횡단보도 자료 자리의 거리
            ax = (g.lng[v] - g.lng[u]) * g.m_lng
            ay = (g.lat[v] - g.lat[u]) * g.m_lat
            L = math.hypot(ax, ay) or 1.0
            ax, ay = ax / L * min(L, ARM_M), ay / L * min(L, ARM_M)
            px, py = (z.lng - g.lng[u]) * g.m_lng, (z.lat - g.lat[u]) * g.m_lat
            t = max(0.0, min(1.0, (px * ax + py * ay) / (ax * ax + ay * ay or 1.0)))
            if math.hypot(px - t * ax, py - t * ay) <= NODE_ZEBRA_M:
                return z.length_m if z.length_m > 0 else NODE_CROSS_W_M
    return -NODE_CROSS_W_M


def _split_crossing(steps: list, i: int, w: float, kind: str = FACILITY_CROSSWALK) -> None:
    """steps[i]가 끝나고 steps[i + 1]이 시작하는 점에 길이 w의 건넘을 끼운다: 두 조각에서 w/2씩(조각의 45%까지) 떼어 낸다.
    kind: 횡단보도(15) 또는 표시 없이 차도를 건넘(PLAIN_CROSS)"""
    s1, s2 = steps[i], steps[i + 1]
    cut1, cut2 = min(w / 2, 0.45 * s1.m), min(w / 2, 0.45 * s2.m)

    def along(p, q, f):
        return [round(p[0] + (q[0] - p[0]) * f, 7), round(p[1] + (q[1] - p[1]) * f, 7)]

    a = along(s1.p, s1.q, 1 - cut1 / s1.m) if s1.m > 0 else s1.q
    b = along(s2.p, s2.q, cut2 / s2.m) if s2.m > 0 else s2.p
    s1.q, s1.m, s2.p, s2.m = a, s1.m - cut1, b, s2.m - cut2
    steps.insert(i + 1, _Step(a, b, kind, cut1 + cut2, 1))


PLAIN_NEAR_M = 10.0         # 이 거리 안에 이미 건넘(횡단보도·표시 없는 건넘)이 있으면 선이 엇갈려도 새로 끼우지 않는다


def _plain_crossings(g: Graph, steps: list) -> None:
    """보도 조각(종류 11, 급 0)이 골목 가운데 선(급 1, 진입로·주차장 통로 제외)과 점을 나누지 않고 엇갈리면 그 자리에
    표시 없는 건넘(PLAIN_CROSS)을 끼운다. _node_cross는 점에서 갈라지는 골목만 보므로, 경로의 처음·끝 조각처럼 선 중간에서
    골목을 지나는 곳을 놓친다 (2026-12-05 사당로 북쪽 보도 끝 골목: 도착 자리까지 곧은 선이 골목을 건넜다)."""
    marks = [st for st in steps if st.kind in (FACILITY_CROSSWALK, PLAIN_CROSS)]

    def near_mark(x):
        return any(_flat_m(x, m.p) <= PLAIN_NEAR_M or _flat_m(x, m.q) <= PLAIN_NEAR_M for m in marks)

    i = 0
    while i < len(steps):
        st = steps[i]
        if st.kind != "11" or st.road != 0 or st.m < 2:
            i += 1
            continue
        p, q = (st.p[1], st.p[0]), (st.q[1], st.q[0])   # (위도, 경도)
        cy0, cy1 = sorted((math.floor(p[0] / CELL_DEG), math.floor(q[0] / CELL_DEG)))
        cx0, cx1 = sorted((math.floor(p[1] / CELL_DEG), math.floor(q[1] / CELL_DEG)))
        cand = [g.cells.get((y << 32) + x) for y in range(cy0, cy1 + 1) for x in range(cx0, cx1 + 1)]
        cand = [c for c in cand if c is not None]
        hits = []
        if cand:
            us = np.concatenate(cand)
            js = np.concatenate([np.arange(g.indptr[w], g.indptr[w + 1]) for w in us])
            u_of = np.repeat(us, g.indptr[us + 1] - g.indptr[us])
            v_of = g.nbr[js]
            keep = (g.road[js] == 1) & (g.kind[js] == 11) & (g.side[js] != 4) & (u_of < v_of)
            for a, b in zip(u_of[keep], v_of[keep]):
                r, s = (float(g.lat[a]), float(g.lng[a])), (float(g.lat[b]), float(g.lng[b]))
                if not _cross(p, q, r, s):
                    continue
                # 엇갈린 자리 (pq 위 비율 f)
                d1 = (q[0] - p[0], q[1] - p[1])
                d2 = (s[0] - r[0], s[1] - r[1])
                den = d1[0] * d2[1] - d1[1] * d2[0]
                if not den:
                    continue
                f = ((r[0] - p[0]) * d2[1] - (r[1] - p[1]) * d2[0]) / den
                if f * st.m < 1 or (1 - f) * st.m < 1:   # 조각 끝(선 위 자리)에서 그 선 자신과 엇갈린 것으로 잡힌 오차
                    continue
                x = [round(st.p[0] + (st.q[0] - st.p[0]) * f, 7), round(st.p[1] + (st.q[1] - st.p[1]) * f, 7)]
                if not near_mark(x) and all(abs(f - h) * st.m > PLAIN_NEAR_M for h, _ in hits):
                    hits.append((f, x))
        if not hits:
            i += 1
            continue
        # 엇갈린 자리마다 조각을 나누고 그 사이에 건넘을 끼운다 (거리 합은 그대로)
        hits.sort()
        parts, prev_f, cur = [], 0.0, st.p
        for f, x in hits:
            parts.append(_Step(cur, x, st.kind, st.m * (f - prev_f), st.road))
            cur, prev_f = x, f
        parts.append(_Step(cur, st.q, st.kind, st.m * (1 - prev_f), st.road))
        steps[i:i + 1] = parts
        for k in range(len(hits) - 1, -1, -1):
            _split_crossing(steps, i + k, NODE_CROSS_W_M, PLAIN_CROSS)
            marks.append(steps[i + k + 1])
        i += 2 * len(hits) + 1


def _axis(st, min_m: float = 0.5) -> float | None:
    """조각의 방향 (북쪽에서 시계 방향 0~180도, p·q = [경도, 위도]). min_m보다 짧으면 None."""
    dy = (st.q[1] - st.p[1]) * 111_320.0
    dx = (st.q[0] - st.p[0]) * 111_320.0 * math.cos(math.radians(st.p[1]))
    return None if math.hypot(dx, dy) < min_m else math.degrees(math.atan2(dx, dy)) % 180.0


def _flat_m(p, q) -> float:
    """두 점([경도, 위도]) 사이의 평면 거리(m)."""
    return math.hypot((q[1] - p[1]) * 111_320.0, (q[0] - p[0]) * 111_320.0 * math.cos(math.radians(p[1])))


def _long_axis(steps, i: int, step: int) -> float | None:
    """steps[i]부터 step 방향(+1 앞, -1 뒤)으로 이어진 횡단보도 걸음 가운데 처음 만나는 TURN_MIN_M 이상 걸음의 방향."""
    while 0 <= i < len(steps) and steps[i].kind == FACILITY_CROSSWALK:
        x = _axis(steps[i], TURN_MIN_M)
        if x is not None:
            return x
        i += step
    return None


def _turned_axes(x: float | None, y: float | None) -> bool:
    """두 방향이 CROSS_TURN_DEG보다 다른가 (모르면 False). 3 m 미만 토막은 _long_axis로 앞뒤의 긴 걸음 방향을 쓴다:
    토막을 "안 꺾임"으로 치면 직각 횡단보도가 모서리 보도째 묶였다 (2026-12-05 Fable 4차 검증, 강남 37.492855,127.029696)"""
    if x is None or y is None:
        return False
    d = abs(x - y) % 180.0
    return min(d, 180.0 - d) > CROSS_TURN_DEG


def _turned(a, b) -> bool:
    """두 횡단보도 조각의 건너는 방향이 CROSS_TURN_DEG보다 다른가 (방향을 모르면 False).
    모양이 TURN_MIN_M보다 짧은 토막은 방향을 모르는 것으로 친다. OSM 횡단보도 점의 가운데 선은 1~3 m 토막이라 방향이
    제멋대로여서, 양쪽 0 m 건넘(_nonempty)과 꺾였다고 잡혀 한 횡단보도가 셋으로 쪼개졌다 (2026-12-05 Fable 검증)"""
    x, y = _axis(a, TURN_MIN_M), _axis(b, TURN_MIN_M)
    if x is None or y is None:
        return False
    d = abs(x - y) % 180.0
    return min(d, 180.0 - d) > CROSS_TURN_DEG


def _bent(coords) -> bool:
    """점들([경도, 위도])이 처음─끝 곧은 선에서 JOIN_BENT_M보다 벗어나는가. 지도는 횡단보도를 처음과 끝을 잇는 곧은
    줄무늬로 그리고 신호 방향도 처음·끝으로 고른다. 교차로 모서리에서 두 횡단보도를 ㄱ자·ㄷ자로 이어 건넌 것이 하나로 묶이면
    줄무늬가 걷는 길을 벗어나 길 한가운데를 비스듬히 가로질렀다 (2026-12-05 사용자 화면, 숭실대입구역 상도로 교차로:
    북서쪽 18 m + 동쪽 18 m가 40 m 횡단보도 하나로, 줄무늬는 그 사이를 곧게).
    옆으로 벗어난 거리만 잰다: 선 방향으로 끝을 지나쳤다 돌아오는 것(상·하행 복제 점이 겹쳐 되짚는 것)은 줄무늬가 곧아 한
    횡단보도다. 끝을 지나친 거리까지 재면 그것이 셋으로 쪼개졌다 (2026-12-05 Fable 2·4차 검증)."""
    if len(coords) < 3:
        return False
    a, b = coords[0], coords[-1]
    k = math.cos(math.radians(a[1])) * 111_320.0
    bx, by = (b[0] - a[0]) * k, (b[1] - a[1]) * 111_320.0
    length = math.hypot(bx, by)
    for p in coords[1:-1]:
        px, py = (p[0] - a[0]) * k, (p[1] - a[1]) * 111_320.0
        off = math.hypot(px, py) if length < 0.5 else abs(px * by - py * bx) / length
        if off > JOIN_BENT_M:
            return True
    return False


def _join_crossings(steps: list) -> list:
    """횡단보도 선 사이가 MEDIAN_M 안의 보도뿐이면 (상·하행 사이 가운데·회전 차로 섬) 한 횡단보도로 묶는다.
    길이는 건너는 선과 그 사이를 모두 더한 것이다. TMAP처럼 큰 교차로를 건너는 긴 횡단보도 하나가 된다.
    사이의 보도도 종류만 횡단보도로 바꿔 두면 답을 만들 때 이어진 같은 종류끼리 한 선으로 합쳐진다 (모양은 그대로)."""
    out: list = []
    i, n = 0, len(steps)
    while i < n:
        st = steps[i]
        if st.kind != FACILITY_CROSSWALK:
            out.append(st)
            i += 1
            continue
        group, j = [st], i + 1
        while j < n:
            k, gap = j, 0.0
            while k < n and steps[k].kind != FACILITY_CROSSWALK and gap + steps[k].m <= MEDIAN_M:
                gap += steps[k].m
                k += 1
            joined = [*group, *steps[j:k + 1]]
            if (k < n and steps[k].kind == FACILITY_CROSSWALK
                    and not _turned_axes(_long_axis(group, 0, 1), _long_axis(steps, k, 1))
                    and not _bent([joined[0].p, *(x.q for x in joined)])):
                group.extend(steps[j:k + 1])
                j = k + 1
            else:
                break
        for x in group:   # 사이의 보도도 횡단보도로 쳐서 모양은 그대로 두고 한 선으로 이어지게 한다
            out.append(_Step(x.p, x.q, FACILITY_CROSSWALK, x.m, 0 if x.kind == FACILITY_CROSSWALK else -1))
        i = j
    return out


def _in_poly(x: float, y: float, poly: list) -> bool:
    inside = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _hull(poly) -> list:
    """[(위도, 경도), ...]의 볼록 껍질 (Andrew monotone chain)."""
    pts = sorted(set(poly))
    if len(pts) < 3:
        return pts

    def turn(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower: list = []
    for p in pts:
        while len(lower) >= 2 and turn(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: list = []
    for p in reversed(pts):
        while len(upper) >= 2 and turn(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _area(poly) -> float:
    return abs(sum(x1 * y2 - x2 * y1 for (y1, x1), (y2, x2) in zip(poly, poly[1:] + poly[:1]))) / 2


def _cross(p, q, r, s) -> bool:
    """선분 pq와 rs가 끝점이 아닌 곳에서 엇갈리나."""
    def o(a, b, c):
        v = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        return 0 if abs(v) < 1e-12 else (1 if v > 0 else -1)
    return o(p, q, r) * o(p, q, s) < 0 and o(r, s, p) * o(r, s, q) < 0


JUMP_ROAD = 2               # 출발·도착 자리에서 후보 선까지 곧은 선이 이 급 이상의 길(가운데 선·보도)을 넘으면 그 후보는 버린다


def _jumps_road(g: Graph, p, sn) -> bool:
    """자리 p(위도, 경도)에서 후보 sn이 붙은 선 위 자리까지 곧은 선이 다른 큰길 선(급 JUMP_ROAD 이상, 건너는 선 제외)을 넘나.
    넘으면 그 후보는 길 건너편이다: 그리로 붙이면 횡단보도 없이 찻길을 건너는 셈이 된다 (2026-12-05 사당로: 남쪽 건물에서
    출발했는데 북쪽 보도에서 시작해 숭실대입구 앞 횡단보도가 길에서 빠졌다)."""
    _, u, v, j, t = sn
    q = (float(g.lat[u] + (g.lat[v] - g.lat[u]) * t), float(g.lng[u] + (g.lng[v] - g.lng[u]) * t))
    if math.hypot((q[0] - p[0]) * g.m_lat, (q[1] - p[1]) * g.m_lng) < 1.0:
        return False
    cy0, cy1 = sorted((math.floor(p[0] / CELL_DEG), math.floor(q[0] / CELL_DEG)))
    cx0, cx1 = sorted((math.floor(p[1] / CELL_DEG), math.floor(q[1] / CELL_DEG)))
    cand = [g.cells.get((y << 32) + x) for y in range(cy0 - 1, cy1 + 2) for x in range(cx0 - 1, cx1 + 2)]
    cand = [c for c in cand if c is not None]
    if not cand:
        return False
    us = np.concatenate(cand)
    counts = g.indptr[us + 1] - g.indptr[us]
    js = np.concatenate([np.arange(g.indptr[w], g.indptr[w + 1]) for w in us])
    if len(js) == 0:
        return False
    u_of = np.repeat(us, counts)
    v_of = g.nbr[js]
    keep = (g.road[js] >= JUMP_ROAD) & (g.kind[js] != 15) & (g.kind[js] != 16) & (u_of < v_of)
    keep &= ~(((u_of == u) & (v_of == v)) | ((u_of == v) & (v_of == u)))
    for a, b in zip(u_of[keep], v_of[keep]):
        if _cross(p, q, (float(g.lat[a]), float(g.lng[a])), (float(g.lat[b]), float(g.lng[b]))):
            return True
    return False


def _exits(g: Graph, k: int, p) -> list:
    """건물 k 안의 자리 p에서 나가는 출발 후보: [(후보 (거리, u, v, j, t), (입구 위도, 경도), 건물 안 m, 입구에서 길까지 m)].
    거리 = 건물 안 곧은 거리 × INDOOR_FACTOR + 입구에서 길까지. 선마다 가장 가까운 입구 하나."""
    best: dict[tuple, tuple] = {}
    for sn, e in _doors(g, k):
        _, u, v, _, _ = sn
        inside = math.hypot((e[0] - p[0]) * g.m_lat, (e[1] - p[1]) * g.m_lng)
        d = inside * INDOOR_FACTOR + sn[0]
        key = (min(u, v), max(u, v))
        if key not in best or d < best[key][0][0]:
            best[key] = ((d, *sn[1:]), e, inside, sn[0])
    return list(best.values())


def _doors(g: Graph, k: int) -> list:
    """건물 k의 입구 후보와 그 입구가 붙는 선: [(후보 (거리, u, v, j, t), (입구 위도, 경도)), ...] (건물마다 한 번 구해 둔다).
    입구 표시가 없으면 테두리를 EXIT_STEP_M 간격으로. 입구에서 길까지의 곧은 선이 건물을 다시 뚫거나 큰길을 넘으면 버린다."""
    cache = g.__dict__.setdefault("_door_cache", {})
    if k not in cache:
        cache[k] = _find_doors(g, k)
    return cache[k]


def _find_doors(g: Graph, k: int) -> list:
    poly = g.outline(k)
    doors = g.doors.get(k)
    reach = EXIT_SNAP_M
    if doors:
        spots = doors
    else:
        spots = []
        for (y1, x1), (y2, x2) in zip(poly, poly[1:] + poly[:1]):
            L = math.hypot((y2 - y1) * g.m_lat, (x2 - x1) * g.m_lng)
            n = max(1, math.ceil(L / EXIT_STEP_M))
            spots += [(y1 + (y2 - y1) * i / n, x1 + (x2 - x1) * i / n) for i in range(n)]
    edges = list(zip(poly, poly[1:] + poly[:1]))
    others = {o for y in range(math.floor((min(p[0] for p in poly) - 0.0006) / CELL_DEG), math.floor((max(p[0] for p in poly) + 0.0006) / CELL_DEG) + 1)
              for x in range(math.floor((min(p[1] for p in poly) - 0.0008) / CELL_DEG), math.floor((max(p[1] for p in poly) + 0.0008) / CELL_DEG) + 1)
              for o in g.b_cells.get((y << 32) + x, ()) if o != k}
    walls = [(r, s) for o in others for op in [g.outline(o)] for r, s in zip(op, op[1:] + op[:1])]
    out = []
    for e in spots:
        sn = g.snap(*e)
        skip: set = set()
        for _ in range(SNAP_TRIES):   # 본 도로망과 끊긴 작은 조각에 붙으면 그 조각을 빼고 다시 (_off_islands와 같다)
            isl = g.island(sn[1]) if sn is not None else None
            if isl is None:
                break
            skip |= isl
            nxt = g.snap(*e, skip=skip)
            if nxt is None:   # 둘레에 다른 길이 아예 없으면 그대로 (도로망 전체가 작은 곳)
                break
            sn = nxt          # 다른 길이 있으면 그쪽 (reach보다 멀면 아래에서 이 입구를 버린다)
        if sn is None or sn[0] > reach:
            continue
        # 가장 가까운 선과 거의 같은 거리(+CAND_SLACK_M)의 다른 선도 (walk의 출발 후보와 같다). 광장 테두리와 그 곁의 길처럼
        # 몇 m 사이로 나란한 두 선이 서로 이어지지 않은 곳이 있다 (2026-12-05 숭실대 원형 광장 동쪽: 건물 출구가 광장과 안
        # 이어진 줄에만 붙어 남쪽으로 내려갔다 되돌아왔다)
        near = [sn] + [c for c in g.snap_many(*e, sn[0] + CAND_SLACK_M, CAND_MAX)
                       if {c[1], c[2]} != {sn[1], sn[2]} and c[0] <= reach and g.island(c[1]) is None]
        for c in near:
            _, u, v, _, t = c
            q = (float(g.lat[u] + (g.lat[v] - g.lat[u]) * t), float(g.lng[u] + (g.lng[v] - g.lng[u]) * t))
            if c[0] > 0.5:
                mid = ((e[0] + q[0]) / 2, (e[1] + q[1]) / 2)
                if _in_poly(mid[1], mid[0], [(x, y) for y, x in poly]) or any(_cross(e, q, r, s) for r, s in edges) \
                        or any(_cross(e, q, r, s) for r, s in walls):
                    continue
                if _jumps_road(g, e, c):   # 입구에서 길 건너편 보도로 붙지 않는다
                    continue
            out.append((c, e))
    return out


class _Geo:
    """(점, 이웃 점) → 조각들 [(p [경도, 위도], q, 종류, m), ...]: 점 → 선 위 자리 → 입구 → (건물 안) → 입구 → 선 위 자리 → 이웃 점.
    덧선 파일의 줄 번호만 들고 있다가 쓸 때 만든다."""

    def __init__(self, g: Graph, z: dict | None):
        self.g, self.z, self.at = g, z, {}
        if z is not None:
            self.at = {(int(a), int(b)): i for i, (a, b) in enumerate(zip(z["a"].tolist(), z["b"].tolist()))}

    def __getitem__(self, key):
        i, z, g = self.at[key], self.z, self.g
        qa, ea, eb, qb = ([float(z["pts"][i, n, 1]) / 1e6, float(z["pts"][i, n, 0]) / 1e6] for n in range(4))
        la, da, inside, db, lb = (float(x) for x in z["lens"][i])
        pn = [float(g.lng[key[0]]), float(g.lat[key[0]])]
        pm = [float(g.lng[key[1]]), float(g.lat[key[1]])]
        return [(pn, qa, "11", la), (qa, ea, "11", da), (ea, eb, INDOOR, inside), (eb, qb, "11", db), (qb, pm, "11", lb)]


def _through(g: Graph) -> tuple[dict, _Geo]:
    """캠퍼스 건물을 가로지르는 덧선 ({점: [(이웃 점, 비용, 평지 m), ...]}, _Geo). build_campus.py가 미리 만든 through.npz를 읽는다
    (건물 입구를 그 자리에서 찾으면 숭실대 둘레 40채에 몇 초씩 걸렸다). 파일이 없거나 다른 도로망으로 만든 것이면 덧선 없음."""
    got = g.__dict__.get("_through")
    if got is None:
        z = None
        path = os.getenv("THROUGH_FILE") or THROUGH_FILE
        try:
            with np.load(path) as f:
                z = {k: f[k] for k in f.files}
            if [str(x) for x in z["built"]] != g.built:
                log.warning("through links skipped: made for another walk graph")
                z = None
        except (OSError, ValueError, KeyError):
            z = None
        got = install_through(g, z)
    return got


def install_through(g: Graph, z: dict | None) -> tuple[dict, _Geo]:
    """덧선 자료(build_through의 결과, 없으면 None)를 도로망에 붙인다."""
    links: dict[int, list] = {}
    if z is not None:
        for a, b, c, f in zip(z["a"].tolist(), z["b"].tolist(), z["cost"].tolist(), z["flat"].tolist()):
            links.setdefault(int(a), []).append((int(b), float(c), float(f)))
    g.__dict__["_through"] = (links, _Geo(g, z))
    return g.__dict__["_through"]


def _outdoor(g: Graph, a: int, cap: float) -> dict[int, float]:
    """점 a에서 도로망만으로 cap 비용 안에 닿는 점들의 가장 싼 비용 (신호 기다림은 빼고)."""
    best, heap = {a: 0.0}, [(0.0, a)]
    while heap:
        c, u = heapq.heappop(heap)
        if c > best.get(u, math.inf):
            continue
        for j in range(int(g.indptr[u]), int(g.indptr[u + 1])):
            v, nc = int(g.nbr[j]), c + float(g.cost[j])
            if nc <= cap and nc < best.get(v, math.inf):
                best[v] = nc
                heapq.heappush(heap, (nc, v))
    return best


THROUGH_SAVE_M = 50.0       # 건물을 가로지르는 덧선은 바깥 길보다 이만큼 넘게,
THROUGH_SAVE_FRAC = 0.3     # 그리고 이 비율 넘게 짧을 때만 둔다. 나란한 보도가 곁에 있는데 건물을 뚫지 않게 (2026-12-05 사당로 북쪽 숭실대 건물)


def _on_main_road(g: Graph, n: int) -> bool:
    """점 n이 큰길(2급 이상: 가운데 선·만든 보도·건너는 선)에 붙어 있나. 건물 덧선의 두 끝은 캠퍼스 안 길이어야 한다:
    큰길 보도에서 들어가 큰길 보도로 나오는 건 캠퍼스를 가로지르는 게 아니라 길가 건물을 뚫는 것이다 (2026-12-05)."""
    return bool((g.road[int(g.indptr[n]):int(g.indptr[n + 1])] >= 2).any())


def build_through(g: Graph, rings: list, progress=None) -> dict:
    """캠퍼스 테두리(rings) 안 큰 건물을 가로지르는 덧선 가운데, 두 끝이 큰길이 아니고 바깥 길보다 확실히 짧은 것만 모은다
    (through.npz로 저장). 확실히 = THROUGH_SAVE_M 넘게, THROUGH_SAVE_FRAC 넘게."""
    set_campuses(rings)
    g.__dict__.pop("_passable", None)   # 앞서 다른 캠퍼스로 가린 결과를 버린다
    rows = []
    ks = [k for k in range(len(g.b_ptr) - 1) if passable(g, k)] if getattr(g, "b_cells", None) else []
    for n, k in enumerate(ks):
        by_src: dict[int, list] = {}
        for (a, b), item in _building_links(g, k).items():
            by_src.setdefault(a, []).append((b, item))
        for a, items in by_src.items():
            if _on_main_road(g, a):
                continue
            near = _outdoor(g, a, max(max(item[0] + THROUGH_SAVE_M, item[0] / (1 - THROUGH_SAVE_FRAC)) for _, item in items))
            for b, (cost, fm, pieces) in items:
                out_cost = near.get(b, math.inf)
                if _on_main_road(g, b) or cost > out_cost - THROUGH_SAVE_M or cost > out_cost * (1 - THROUGH_SAVE_FRAC):
                    continue
                rows.append((a, b, cost, fm, pieces))
        g.__dict__.get("_link_cache", {}).pop(k, None)
        if progress and (n + 1) % 100 == 0:
            progress(n + 1, len(ks), len(rows))
    best: dict[tuple, tuple] = {}
    for r in rows:   # 두 건물이 같은 두 점을 이으면 싼 것 하나
        if (r[0], r[1]) not in best or r[2] < best[(r[0], r[1])][2]:
            best[(r[0], r[1])] = r
    rows = list(best.values())
    pts = [[[round(r[4][n][1][1] * 1e6), round(r[4][n][1][0] * 1e6)] for n in range(4)] for r in rows]   # 선 위 자리·입구·입구·선 위 자리
    return {"a": np.array([r[0] for r in rows], dtype=np.int32), "b": np.array([r[1] for r in rows], dtype=np.int32),
            "cost": np.array([r[2] for r in rows], dtype=np.float32), "flat": np.array([r[3] for r in rows], dtype=np.float32),
            "pts": np.array(pts, dtype=np.int32).reshape(-1, 4, 2),
            "lens": np.array([[p[3] for p in r[4]] for r in rows], dtype=np.float32).reshape(-1, 5),
            "buildings": np.array([len(ks)], dtype=np.int32), "built": np.array(g.built)}


def _building_links(g: Graph, k: int) -> dict:
    """건물 k를 가로지르는 덧선 {(점, 이웃 점): (비용, 평지 m, 조각들)} (건물마다 한 번 구해 둔다)."""
    cache = g.__dict__.setdefault("_link_cache", {})
    if k in cache:
        return cache[k]
    ends = []   # 입구마다 그 입구가 붙은 선의 두 끝점: (입구 번호, 점, 점까지 비용, 평지 m, 길이 m, 선 위 자리, 입구, 입구→선 m, 선)
    doors = _doors(g, k)
    for i, (sn, e) in enumerate(doors):
        d, u, v, j, t = sn
        q = [float(g.lng[u] + (g.lng[v] - g.lng[u]) * t), float(g.lat[u] + (g.lat[v] - g.lat[u]) * t)]
        for n, frac in ((u, t), (v, 1 - t)):
            ends.append((i, int(n), float(g.cost[j]) * frac, float(g.flat[j]) * frac, float(g.length[j]) * frac,
                         q, [e[1], e[0]], d, (min(u, v), max(u, v))))
    out: dict[tuple, tuple] = {}
    for ia, na, ca, fa, la, qa, ea, da, ja in ends:
        for ib, nb, cb, fb, lb, qb, eb, db, jb in ends:
            if ia == ib or na == nb or ja == jb:
                continue
            inside = math.hypot((ea[1] - eb[1]) * g.m_lat, (ea[0] - eb[0]) * g.m_lng) * INDOOR_FACTOR
            cost = ca + da + inside + THROUGH_EXTRA_M + db + cb
            if (na, nb) in out and out[(na, nb)][0] <= cost:
                continue
            pn, pm = [float(g.lng[na]), float(g.lat[na])], [float(g.lng[nb]), float(g.lat[nb])]
            pieces = [(pn, qa, "11", la), (qa, ea, "11", da), (ea, eb, INDOOR, inside), (eb, qb, "11", db), (qb, pm, "11", lb)]
            out[(na, nb)] = (cost, fa + da + inside + db + fb, pieces)
    cache[k] = out
    return out


def _off_islands(g: Graph, start, end, a, b):
    """출발·도착 자리 a·b가 끊긴 작은 조각에 붙었으면 그 조각을 빼고 다시 붙인다. 둘이 같은 조각이면 그대로(그 안에서 간다)."""
    def resnap(p, sn):
        skip: set = set()
        for _ in range(SNAP_TRIES):
            isl = g.island(sn[1])
            if isl is None:
                return sn
            skip |= isl
            nxt = g.snap(*p, skip=skip)
            if nxt is None:
                return sn
            sn = nxt
        return sn

    isl_a = g.island(a[1])
    if isl_a is not None and b[1] in isl_a:
        return a, b
    return (resnap(start, a) if isl_a is not None else a), resnap(end, b)


def _nonempty(steps: list) -> list:
    """0 m 걸음을 뺀다. 모양이 있는 횡단보도는 남긴다 (OSM 횡단보도 점에서 차도를 건너는 선은 길이를 OSM 횡단보도 선이 갖는다)."""
    return [st for st in steps if st.m > 0.05 or (st.kind == FACILITY_CROSSWALK and _flat_m(st.p, st.q) > 0.5)]


def _pieces(steps: list) -> list:
    """같은 종류가 이어지는 걸음끼리 한 선으로: [종류, [[경도, 위도], ...], 거리 m] 목록."""
    pieces: list[list] = []
    prev = None   # 바로 앞 조각 (진짜 횡단보도끼리 방향이 꺾이면 한 선으로 잇지 않는다, CROSS_TURN_DEG)
    for i, st in enumerate(steps):
        split = (st.kind == FACILITY_CROSSWALK and prev is not None and prev.kind == FACILITY_CROSSWALK
                 and ((prev.road != -1 and st.road != -1 and _turned(prev, st))
                      or (pieces and pieces[-1][0] == st.kind and _bent([*pieces[-1][1], st.p, st.q]))))
        # 횡단보도 바로 뒤 횡단보도가 조금 떨어져 시작하면(사이의 보도가 건넘 폭에 먹혀 0 m라 빠졌다) 한 선으로 잇는다.
        # 2026-12-05 숭실대입구역: 상도로를 건너는 점 둘(12 m 사이)이 끊긴 횡단보도 둘(12 m·6 m)로 나와 아이콘이 둘 떴다
        bridge = (pieces and st.kind == FACILITY_CROSSWALK and pieces[-1][0] == st.kind and prev is not None
                  and prev.kind == st.kind and not split
                  and _flat_m(pieces[-1][1][-1], st.p) <= MEDIAN_M)
        prev = st
        if pieces and pieces[-1][0] == st.kind and pieces[-1][1][-1] == st.p and not split:
            pieces[-1][1].append(st.q)
            pieces[-1][2] += st.m
        elif bridge:
            pieces[-1][1] += [st.p, st.q]
            pieces[-1][2] += st.m
        else:
            pieces.append([st.kind, [st.p, st.q], st.m])
    # 0 m 차도 건넘(OSM 횡단보도 점의 양쪽)이 든 횡단보도는 걸음 길이 합과 처음─끝 거리 중 큰 값. 합만 쓰면 모양보다 짧았다
    # (숭실대입구역 31 m 면이 11.9 m로 나와 건너는 시간이 15초쯤 짧았다)
    zero = [any(st.kind == FACILITY_CROSSWALK and st.m <= 0.05 and _flat_m(st.p, st.q) > 0.5 and st.p in pc[1] and st.q in pc[1]
                for st in steps) if pc[0] == FACILITY_CROSSWALK else False for pc in pieces]
    for pc, z in zip(pieces, zero):
        if z:
            pc[2] = max(pc[2], _flat_m(pc[1][0], pc[1][-1]))
    return pieces


def walk(start: tuple[float, float], end: tuple[float, float], depart: float | None = None, wait=None,
         crosswalks=None) -> dict | None:
    """start → end의 걷는 길을 TMAP 응답 모양으로. 도로망이 없거나 길을 못 찾으면 None.

    depart·wait: 출발 시각(에포크 초)과 횡단보도 기다림을 묻는 함수 (_route). 주면 신호에 따라 길을 고른다.
    crosswalks: 둘레의 횡단보도 자료 (crosswalks.CrosswalkInfo 목록). 큰길을 건넌 곳에 실제 횡단보도를 끼워 넣는다.
    """
    g = graph()
    if g is None:
        return None
    a, b = g.snap(*start), g.snap(*end)
    if a is not None and b is not None:
        a, b = _off_islands(g, start, end, a, b)
    if a is None or b is None or a[0] > SNAP_MAX_M or b[0] > SNAP_MAX_M:
        return None
    pt = lambda i: [round(float(g.lng[i]), 7), round(float(g.lat[i]), 7)]  # noqa: E731

    def on_edge(sn):   # 선 위의 자리 [경도, 위도]
        _, u, v, _, t = sn
        return [round(float(g.lng[u] + (g.lng[v] - g.lng[u]) * t), 7),
                round(float(g.lat[u] + (g.lat[v] - g.lat[u]) * t), 7)]

    def piece(p, q, j, frac):   # 선 j의 일부(frac)
        return _Step(p, q, str(int(g.kind[j])), float(g.length[j]) * frac, int(g.road[j]))

    # 출발·도착 후보: 가장 가까운 선(a·b)과 거의 같은 거리(+CAND_SLACK_M)의 다른 선들 (Valhalla처럼 여러 자리에서 시작·끝).
    # 길 한가운데(횡단보도 가운데 같은 곳)에서는 가장 가까운 선 하나가 먼 쪽 보도일 수 있다 (2026-12-04 평가 #1: 240 m 돌아감)
    via: dict[tuple, tuple] = {}   # 건물 입구로 드나드는 후보 → (입구, 건물 안 m, 입구에서 길까지 m)

    def cands(p, sn):
        k = g.building_at(*p) if getattr(g, "b_cells", None) else None
        if k is not None:   # 큰 건물 안: 입구들로만 드나든다
            ex = _exits(g, k, p)
            if ex:
                for c, e, inside, out_m in ex:
                    via[c] = (e, inside, out_m)
                return [c for c, *_ in ex]
        out = [sn]
        for c in g.snap_many(*p, sn[0] + CAND_SLACK_M, CAND_MAX):
            if {c[1], c[2]} != {sn[1], sn[2]} and not _jumps_road(g, p, c):
                out.append(c)
        k = g.pocket_of(*p) if getattr(g, "b_cells", None) else None
        if k is not None:   # 큰 건물의 안뜰: 사실은 건물 안일 수 있어 건물 입구들도 후보로 (가까운 길도 그대로 둔다)
            for c, e, inside, out_m in _exits(g, k, p):
                if c not in out:
                    via[c] = (e, inside, out_m)
                    out.append(c)
        return out

    ca, cb = cands(start, a), cands(end, b)

    def ends(cs):
        """후보들의 끝점마다 (비용, 초, 후보, 그 점이 u인가) 가장 싼 것."""
        best: dict[int, tuple] = {}
        for c in cs:
            d, u, v, j, t = c
            for n, frac, at_u in ((u, t, True), (v, 1 - t, False)):
                cost = d + float(g.cost[j]) * frac
                if n not in best or cost < best[n][0]:
                    best[n] = (cost, (d + float(g.flat[j]) * frac) / WALK_MPS, c, at_u)
        return best

    src, dst = ends(ca), ends(cb)

    def access(p, c, pc):
        """내 위치 p에서 후보 c의 선 위 자리 pc까지 곧게 (건물 안이면 입구를 거쳐)."""
        if c in via:
            e, inside, out_m = via[c]
            pe = [round(e[1], 7), round(e[0], 7)]
            return ([_Step([p[1], p[0]], pe, INDOOR, inside, 0)] if inside > 1 else []) + \
                   ([_Step(pe, pc, "11", out_m, 0)] if out_m > 1 else [])
        return [_Step([p[1], p[0]], pc, "11", c[0], 0)] if c[0] > 1 else []
    direct = None   # 같은 선 위의 출발·도착: 그 선을 따라 곧장
    for c1 in ca:
        for c2 in cb:
            if {c1[1], c1[2]} == {c2[1], c2[2]}:
                t2 = c2[4] if c2[1] == c1[1] else 1 - c2[4]
                cost = c1[0] + c2[0] + float(g.cost[c1[3]]) * abs(t2 - c1[4])
                if direct is None or cost < direct[0]:
                    direct = (cost, c1, c2, t2)
    limit = math.hypot((start[0] - end[0]) * g.m_lat, (start[1] - end[1]) * g.m_lng) * SEARCH_FACTOR + 500.0
    links, geo = _through(g)
    found = _route(g, [(n, c, sec) for n, (c, sec, _, _) in src.items()],
                   [(n, c, sec) for n, (c, sec, _, _) in dst.items()], depart, wait, limit, links=links)
    steps = []
    if direct is not None and (found is None or found[1] >= direct[0]):
        _, c1, c2, t2 = direct
        a, b = c1, c2
        pa, pb = on_edge(a), on_edge(b)
        steps += access(start, a, pa)
        steps.append(piece(pa, pb, c1[3], abs(t2 - c1[4])))
    elif found is None:
        return None
    else:
        nodes = found[0]
        first, last = nodes[0], nodes[-1]
        _, _, a, first_is_u = src[first]
        _, _, b, last_is_u = dst[last]
        pa, pb = on_edge(a), on_edge(b)
        steps += access(start, a, pa)
        ja, ta = a[3], a[4]
        steps.append(piece(pa, pt(first), ja, ta if first_is_u else 1 - ta))
        end_at = [len(steps) - 1]   # nodes[k]에서 끝나는 조각의 순번
        hops = set()                # 건물을 가로지른 k (nodes[k] → nodes[k + 1])
        for k, (u, v) in enumerate(zip(nodes, nodes[1:])):
            j = _edge(g, u, v)
            link = next((c for w, c, _ in links.get(u, ()) if w == v), None)
            if link is not None and (j is None or link < float(g.cost[j])):
                hops.add(k)
                steps += [_Step([round(x, 7) for x in p], [round(x, 7) for x in q], kind, m, 0)
                          for p, q, kind, m in geo[(u, v)]]
            else:
                steps.append(_Step(pt(u), pt(v), str(int(g.kind[j])), float(g.length[j]), int(g.road[j])))
            end_at.append(len(steps) - 1)
        jb, tb = b[3], b[4]
        steps.append(piece(pt(last), pb, jb, tb if last_is_u else 1 - tb))
        if g.sided:   # 큰길 보도로 골목 어귀를 지나거나 골목을 가로지르면 그 점 앞뒤를 조금씩 떼어 건넘으로 (거리 합은 그대로)
            seq = [a[2] if first_is_u else a[1], *nodes, b[2] if last_is_u else b[1]]
            for k in range(len(nodes) - 1, -1, -1):
                if k in hops or k - 1 in hops:   # 건물로 드나드는 점: 골목 어귀를 지나는 게 아니다
                    continue
                w = (_mouth_cross(g, seq[k], nodes[k], seq[k + 2]) or _node_cross(g, seq[k], nodes[k], seq[k + 2], crosswalks)
                     if seq[k] != seq[k + 2] else 0.0)
                if w > 0:
                    _split_crossing(steps, end_at[k], w)
                elif w < 0:   # 횡단보도 없이 골목(차도)을 가로지른다: 표시 없는 건넘으로 끼운다 (시간은 그대로, 지도에만 다르게)
                    _split_crossing(steps, end_at[k], -w, PLAIN_CROSS)
    # 0 m 걸음은 버리되, 모양이 있는 횡단보도는 남긴다. OSM 횡단보도 점에서 차도를 건너는 선은 길이를 OSM 횡단보도 선이 갖고
    # 0 m라, 버리면 횡단보도 모양이 빠지고 1 m 조각만 남아 지도 줄무늬가 엉뚱한 방향으로 그려졌다 (2026-12-05 숭실대입구역 31 m)
    steps = _nonempty(steps)
    steps += [_Step(st.q, st.p, st.kind, st.m, st.road) for st in reversed(access(end, b, pb))]
    if g.sided:   # 선 중간에서 골목 가운데 선과 엇갈리는 곳 (출발·도착 자리에서 길까지 곧은 선 포함)
        _plain_crossings(g, steps)
    if not g.sided:
        steps = _infer_crossings(g, steps, crosswalks)
    else:
        # 표시 없이 좁은 길을 건너는 선(build_walk_graph.PLAIN_CROSS)은 걷는 길(11)로 답하되 "plain"을 달아 따로 둔다.
        # 시간 계산(TMAP처럼 횡단보도로 세지 않는다)은 그대로고, 지도가 "횡단보도 없는 차도 건넘"으로 그린다 (2026-12-05)
        steps = _join_crossings(steps)
    pieces = _pieces(steps)
    if not pieces:
        pieces.append(["11", [[start[1], start[0]], [end[1], end[0]]], 0.0])
    total = sum(m for *_, m in pieces)
    features = [{"type": "Feature", "geometry": {"type": "LineString", "coordinates": coords},
                 "properties": {"index": i, "distance": round(m, 1), "facilityType": "11" if kind in (INDOOR, PLAIN_CROSS) else kind,
                                "source": "osm", **({"indoor": True} if kind == INDOOR else {}),
                                **({"plain": True} if kind == PLAIN_CROSS else {})}}
                for i, (kind, coords, m) in enumerate(pieces)]
    return {"type": "FeatureCollection", "features": features,
            "properties": {"totalDistance": round(total, 1), "source": "osm", "graph": g.built}}


def crossings(data: dict) -> int:
    """테스트·비교용: 답에 든 횡단보도 선의 수."""
    return sum(1 for f in data.get("features", []) if f["properties"].get("facilityType") == FACILITY_CROSSWALK)
