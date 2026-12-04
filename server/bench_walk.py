"""OSM 걷는 길(osmwalk)과 TMAP을 같은 출발·도착으로 견준다 (개발용, 저장소의 서버는 쓰지 않는다).

    1) 출발·도착 쌍 만들기 + TMAP 받아 두기 (TMAP을 쌍마다 한 번 부른다, 받은 것은 파일에 두고 다시 부르지 않는다)
       .venv/Scripts/python server/bench_walk.py fetch --pairs 40 --out ../osm-data/bench_tmap.jsonl
    2) 견주기 (TMAP을 부르지 않는다)
       .venv/Scripts/python server/bench_walk.py compare --tmap ../osm-data/bench_tmap.jsonl
    3) 큰길 가운데 선 비용(osmwalk.ROAD_COST의 급 2·3·4) 여러 값을 한 번에 견주기 (양쪽 보도 도로망이면 쓰지 않으니
       WALK_GRAPH로 build_walk_graph.py --no-sides로 만든 도로망을 가리킬 때만)
       .venv/Scripts/python server/bench_walk.py compare --tmap ../osm-data/bench_tmap.jsonl --road-cost 1,2,3 1,1.5,2 1,1.2,1.5

쌍: 서울 횡단보도 자료(deploy-data/crosswalks.csv)에서 무작위로 고른 곳을 도착점으로, 거기서 300~1,200 m 떨어진 곳을 출발점으로.
실제 사람의 위치가 아니다. 견주는 것:
    거리       OSM 길이 ÷ TMAP 길이
    겹침       OSM 길의 점 가운데 TMAP 길에서 25 m 안에 있는 비율
    횡단보도   건너는 횡단보도 수 (둘 다)
    시간       OSM 계산에 걸린 시간
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import statistics
import sys
import time

import httpx
from dotenv import load_dotenv

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import osmwalk  # noqa: E402
from walkroute import parse_tmap_route, walk_line  # noqa: E402

TMAP_URL = "https://apis.openapi.sk.com/tmap/routes/pedestrian"


def _pairs(n: int, seed: int) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    from crosswalks import load_crosswalks
    pts = [(c.lat, c.lng) for c in load_crosswalks(os.path.join(HERE, "..", "deploy-data", "crosswalks.csv"))
           if 37.45 <= c.lat <= 37.69 and 126.80 <= c.lng <= 127.15]
    rng = random.Random(seed)
    out = []
    for la, ln in rng.sample(pts, n):
        d, th = rng.uniform(300, 1200), rng.uniform(0, 2 * math.pi)
        out.append(((la + d * math.cos(th) / 111_320, ln + d * math.sin(th) / (111_320 * math.cos(math.radians(la)))),
                    (la, ln)))
    return out


def fetch(n: int, out: str, seed: int) -> None:
    load_dotenv(os.path.join(HERE, ".env"))
    key = os.getenv("TMAP_APP_KEY")
    if not key:
        sys.exit("TMAP_APP_KEY 없음")
    done = 0
    with httpx.Client(timeout=20) as c, open(out, "a", encoding="utf-8") as fo:
        for s, e in _pairs(n, seed):
            body = {"startX": s[1], "startY": s[0], "endX": e[1], "endY": e[0], "startName": "start", "endName": "end",
                    "reqCoordType": "WGS84GEO", "resCoordType": "WGS84GEO", "searchOption": "0"}
            r = c.post(TMAP_URL, params={"version": "1"}, headers={"appKey": key, "Accept": "application/json"}, json=body)
            rec = {"start": s, "end": e, "status": r.status_code, "tmap": r.json() if r.status_code == 200 else None}
            fo.write(json.dumps(rec, ensure_ascii=False) + "\n")
            done += 1
            if r.status_code != 200:
                print("TMAP", r.status_code, "— 멈춤")
                break
            time.sleep(0.5)
    print(f"TMAP {done}번 불러 {out}에 둠")


def _near(p, line, m=25.0) -> bool:
    k = 111_320.0
    return any(math.hypot((p[0] - q[0]) * k, (p[1] - q[1]) * k * 0.792) <= m for q in line)


def compare(path: str, road_costs: list[str] | None = None) -> None:
    from crosswalks import load_crosswalks
    infos = load_crosswalks(os.path.join(HERE, "..", "deploy-data", "crosswalks.csv"))
    rows = [json.loads(x) for x in open(path, encoding="utf-8")]
    for rc in road_costs or [None]:
        if rc is not None:
            osmwalk.ROAD_COST = (1.0, 1.0, *[float(x) for x in rc.split(",")])
            osmwalk._g = None   # 비용을 다시 계산하게 도로망을 다시 읽는다
            print(f"== 큰길 비용 {osmwalk.ROAD_COST}")
        _compare(rows, infos)


def _compare(rows, infos) -> None:
    ratio, overlap, cross_o, cross_t, secs, fail = [], [], [], [], [], 0
    for rec in rows:
        if not rec.get("tmap"):
            continue
        t0 = time.perf_counter()
        s, e = tuple(rec["start"]), tuple(rec["end"])
        k = 111_320.0
        near = [c for c in infos if math.hypot((c.lat - (s[0] + e[0]) / 2) * k, (c.lng - (s[1] + e[1]) / 2) * k * 0.792) < 1500]
        o = osmwalk.walk(s, e, crosswalks=near)
        secs.append(time.perf_counter() - t0)
        tr = parse_tmap_route(rec["tmap"])
        if o is None or tr is None:
            fail += 1
            continue
        orr = parse_tmap_route(o)
        ratio.append(orr.total_m / tr.total_m if tr.total_m else 1.0)
        tl, ol = walk_line(rec["tmap"]), walk_line(o)
        overlap.append(sum(_near(p, tl) for p in ol) / max(1, len(ol)))
        cross_o.append(len(orr.crossings))
        cross_t.append(len(tr.crossings))
    n = len(ratio)
    if n == 0:
        print(f"견줄 쌍이 없음 (길 못 찾음 {fail})")
        return
    q = lambda xs, p: sorted(xs)[min(len(xs) - 1, int(p * len(xs)))]  # noqa: E731
    print(f"쌍 {n}개 (길 못 찾음 {fail})")
    print(f"  거리 OSM/TMAP: 가운데 {statistics.median(ratio):.3f}, 90% 범위 {q(ratio, 0.05):.2f}~{q(ratio, 0.95):.2f}, "
          f"TMAP보다 짧음 {sum(r < 0.999 for r in ratio)}개")
    print(f"  겹침(25 m): 가운데 {statistics.median(overlap):.0%}, 80% 넘음 {sum(x >= 0.8 for x in overlap)}개")
    print(f"  횡단보도 수: OSM 합 {sum(cross_o)} / TMAP 합 {sum(cross_t)}, 같은 쌍 {sum(a == b for a, b in zip(cross_o, cross_t))}개")
    print(f"  계산 시간: 가운데 {statistics.median(secs) * 1000:.0f} ms, 가장 김 {max(secs) * 1000:.0f} ms")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--pairs", type=int, default=40)
    f.add_argument("--out", required=True)
    f.add_argument("--seed", type=int, default=7)
    c = sub.add_parser("compare")
    c.add_argument("--tmap", required=True)
    c.add_argument("--road-cost", nargs="*", default=None, help="급 2,3,4의 비용 배수 (예: 1,2,3). 여러 개 주면 차례로 견준다")
    a = ap.parse_args()
    fetch(a.pairs, a.out, a.seed) if a.cmd == "fetch" else compare(a.tmap, a.road_cost)
