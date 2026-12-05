"""누구나 드나드는 곳(열린 구역)의 테두리와, 그 안 큰 건물을 가로지르는 덧선을 만든다.

열린 구역(KINDS): 대학 캠퍼스, 병원, 백화점·쇼핑몰, 역 건물, 구청·도서관·주민센터 (2026-12-05 사용자 "넓혀 줘" — 처음엔
캠퍼스만). 아파트·회사·학교(외부인 출입을 막는다)는 넣지 않는다. 밤에 문을 닫는지는 모른다.
걷는 길찾기(osmwalk)는 열린 구역 안의 큰 건물은 가로질러 지나갈 수 있다고 본다. 도로망 파일(walk_graph.npz)에는 건물의
용도가 없어서 어느 건물이 캠퍼스 안인지를 campus.json으로 가리고, 건물 입구끼리 잇는 덧선 가운데 바깥 길보다 싼 것만
through.npz에 둔다(앱에서 입구를 그 자리에서 찾으면 건물 40채에 몇 초씩 걸렸다). 2026-12-05 숭실대: 건물 둘이 붙어 있어
남쪽 끝을 돌아 312 m — 실제로는 건물 안으로 지나간다.

    python build_campus.py campus  ../../osm-data/south-korea-latest.osm.pbf ../deploy-data/campus.json
    python build_campus.py through ../deploy-data/walk_graph.npz ../deploy-data/campus.json ../deploy-data/through.npz

도로망을 다시 만들면 through도 다시 만든다(through.npz에 만든 도로망의 built를 적어 두고, 다르면 앱이 쓰지 않는다).
쓰는 것: pyosmium (build_walk_graph.py와 같다), numpy. 서울과 그 둘레(BBOX)만 남긴다.
"""
import json
import sys
import time

BBOX = (37.40, 37.75, 126.70, 127.25)   # 위도 아래·위, 경도 왼쪽·오른쪽 (서울과 둘레)
KINDS = [("amenity", "university"), ("amenity", "college"), ("amenity", "hospital"),
         ("amenity", "townhall"), ("amenity", "library"), ("amenity", "community_centre"),
         ("shop", "mall"), ("shop", "department_store"), ("building", "train_station")]


def areas(src: str) -> list[dict]:
    import osmium

    out = []
    fp = osmium.FileProcessor(src).with_areas().with_filter(osmium.filter.TagFilter(*KINDS))
    for obj in fp:
        if not obj.is_area():
            continue
        kind = next((f"{k}={v}" for k, v in KINDS if obj.tags.get(k) == v), None)
        if kind is None:
            continue
        for ring in obj.outer_rings():
            pts = [(round(n.lat, 7), round(n.lon, 7)) for n in ring]
            if len(pts) < 4:
                continue
            if not any(BBOX[0] <= la <= BBOX[1] and BBOX[2] <= ln <= BBOX[3] for la, ln in pts):
                continue
            out.append({"name": obj.tags.get("name", ""), "kind": kind, "ring": pts})
    return out


def campus(src: str, dst: str) -> None:
    t0 = time.time()
    got = areas(src)
    with open(dst, "w", encoding="utf-8") as f:
        json.dump({"source": src.replace("\\", "/").split("/")[-1], "campuses": got}, f, ensure_ascii=False)
    kinds = {}
    for c in got:
        kinds[c["kind"]] = kinds.get(c["kind"], 0) + 1
    print(f"열린 구역 {len(got)}곳 {kinds} ({time.time() - t0:.0f}초) → {dst}")


def through(graph_path: str, campus_path: str, dst: str) -> None:
    import numpy as np

    import osmwalk

    t0 = time.time()
    with np.load(graph_path) as z:
        g = osmwalk.Graph(z)
    with open(campus_path, encoding="utf-8") as f:
        rings = [[(float(a), float(b)) for a, b in c["ring"]] for c in json.load(f)["campuses"]]

    def progress(n, total, rows):
        print(f"  건물 {n}/{total}, 덧선 {rows}개 ({time.time() - t0:.0f}초)", flush=True)

    out = osmwalk.build_through(g, rings, progress)
    np.savez_compressed(dst, **out)
    print(f"열린 구역 건물 {int(out['buildings'][0])}채, 덧선 {len(out['a'])}개 ({time.time() - t0:.0f}초) → {dst}")


def main() -> None:
    what = sys.argv[1]
    if what == "campus":
        campus(sys.argv[2], sys.argv[3])
    elif what == "through":
        through(sys.argv[2], sys.argv[3], sys.argv[4])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
