"""서울의 신호 교차로 목록(번호·이름·가운데 좌표)을 T Data에서 받아 CSV 파일로 둔다.

"달릴지 말지"는 횡단보도 곁에 어느 신호 교차로가 있는지를 이 목록으로 찾는다. (signals.nearest_intersection)
실시간 신호는 교차로 번호로만 받을 수 있어서, 번호와 좌표를 이어 주는 이 목록이 먼저 있어야 한다.

사용법 (server 폴더에서):

    python fetch_intersections.py                         # signal_intersections.csv 에 쓴다
    python fetch_intersections.py --out ../../itst.csv    # 다른 곳에 쓴다

받은 뒤 .env에 그 파일의 경로를 적는다:  SIGNAL_INTERSECTIONS_CSV=signal_intersections.csv

T Data의 "교차로 Map 정보"는 한 번에 1,000곳씩 준다. 자주 부르면 막히므로(HTTP 429) 한 번 실행에
받을 수 있는 만큼만 받고 멈춘다. 어디까지 받았는지를 옆의 파일(<파일>.next)에 적어 두고, 다시 실행하면
그다음 쪽부터 이어서 받는다. 몇 시간 뒤에 다시 실행한다.
(2026-11-28~29에는 1,000곳을 받은 뒤 6시간쯤 지나야 다음 1,000곳을 받을 수 있었다)
인증키는 .env의 TDATA_API_KEY에서 읽는다. 화면과 파일에 찍지 않는다.
이 파일은 저장소에 올리지 않는다.
"""
import argparse
import csv
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from dotenv import load_dotenv

URL = "https://t-data.seoul.go.kr/apig/apiman-gateway/tapi/v2xCrossroadMapInformation/1.0"
PAGE = 1000      # 한 번에 받는 줄 수
MAX_PAGES = 10   # 한 번 실행에 받는 쪽 수의 상한
COLUMNS = ["itstId", "itstNm", "lat", "lon"]


def to_row(item: dict) -> dict | None:
    """T Data의 한 줄에서 번호·이름·가운데 좌표만 뽑는다. 번호나 좌표가 없으면 None."""
    itst_id = item.get("itstId")
    lat, lon = item.get("mapCtptIntLat"), item.get("mapCtptIntLot")
    if itst_id in (None, "") or lat in (None, "") or lon in (None, ""):
        return None
    return {"itstId": str(itst_id), "itstNm": str(item.get("itstNm") or ""), "lat": lat, "lon": lon}


def read_existing(path: str) -> dict[str, dict]:
    """이미 받아 둔 파일을 읽는다. 없으면 빈 것."""
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        return {row["itstId"]: {name: row.get(name, "") for name in COLUMNS} for row in csv.DictReader(f)
                if row.get("itstId")}


def write_all(path: str, rows: dict[str, dict]) -> None:
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        for itst_id in sorted(rows, key=lambda x: (len(x), x)):
            writer.writerow(rows[itst_id])
    os.replace(temp, path)


def read_next_page(path: str) -> int | None:
    """다음에 받을 쪽 번호를 옆의 파일(<path>.next)에서 읽는다. 끝까지 받았으면 None.

    받은 줄 수로 쪽 번호를 셈하지 않는 까닭: 좌표가 없는 줄은 버리고 같은 번호는 하나로 합치므로,
    한 쪽을 받아도 1,000줄이 안 될 수 있다. 줄 수로 셈하면 같은 쪽을 다시 받거나 끝난 줄로 잘못 알게 된다.
    옆의 파일이 없으면(예전에 받은 것이면) 줄 수로 어림한다.
    """
    try:
        with open(path + ".next", encoding="utf-8") as f:
            text = f.read().strip()
    except OSError:
        return len(read_existing(path)) // PAGE + 1
    if text == "done":
        return None
    try:
        return max(1, int(text))
    except ValueError:
        return len(read_existing(path)) // PAGE + 1


def write_next_page(path: str, page: int | None) -> None:
    with open(path + ".next", "w", encoding="utf-8", newline="\n") as f:
        f.write("done\n" if page is None else f"{page}\n")


def fetch_page(key: str, page: int) -> tuple[list | None, str | None]:
    """한 쪽을 받는다. (줄들, 오류) 가운데 하나만 값이 있다. 주소에 키가 있으므로 오류는 종류만 알린다."""
    query = urllib.parse.urlencode({"apikey": key, "type": "json", "pageNo": page, "numOfRows": PAGE})
    try:
        with urllib.request.urlopen(f"{URL}?{query}", timeout=30) as response:
            data = json.load(response)
    except urllib.error.HTTPError as e:
        return None, "너무 자주 불렀다 (429)" if e.code == 429 else f"서버 오류 {e.code}"
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        return None, f"실패: {type(e).__name__}"
    if isinstance(data, list):
        return data, None
    if isinstance(data, dict):
        for value in data.values():
            if isinstance(value, list):
                return value, None
    return [], None


def main() -> None:
    load_dotenv()  # 아래 --out의 기본값이 .env의 SIGNAL_INTERSECTIONS_CSV를 따르도록 먼저 읽는다
    parser = argparse.ArgumentParser(description="서울의 신호 교차로 목록을 T Data에서 받아 CSV로 둔다.")
    parser.add_argument("--out", default=os.getenv("SIGNAL_INTERSECTIONS_CSV", "signal_intersections.csv"),
                        help="쓸 파일 (기본 signal_intersections.csv)")
    args = parser.parse_args()

    key = os.getenv("TDATA_API_KEY")
    if not key:
        raise SystemExit(".env에 TDATA_API_KEY가 있어야 한다")

    rows = read_existing(args.out)
    start = read_next_page(args.out) if rows else 1
    if start is None:
        print(f"이미 끝까지 받았다. ({len(rows)}곳) 다시 받으려면 {args.out} 과 {args.out}.next 를 지우고 실행한다.")
        return
    if rows:
        print(f"이미 받은 교차로 {len(rows)}곳. {start}쪽부터 이어서 받는다.")
    next_page: int | None = start
    for page in range(start, start + MAX_PAGES):
        if page != start:
            time.sleep(5)  # 잇달아 부르면 막힌다
        items, error = fetch_page(key, page)
        if error:
            print(f"{page}쪽: {error}. 받은 데까지만 둔다. 몇 시간 뒤에 다시 실행하면 이어서 받는다.")
            break
        before = len(rows)
        for item in items:
            row = to_row(item) if isinstance(item, dict) else None
            if row:
                rows[row["itstId"]] = row
        print(f"{page}쪽: 받은 줄 {len(items)} · 새 교차로 {len(rows) - before} · 모두 {len(rows)}곳")
        next_page = page + 1
        if len(items) < PAGE:  # 한 쪽을 다 채우지 못했으면 마지막 쪽이다
            next_page = None
            print("끝까지 받았다.")
            break

    if rows:
        write_all(args.out, rows)
        write_next_page(args.out, next_page)
        print(f"{args.out} 에 {len(rows)}곳을 썼다.")
    else:
        print("받은 것이 없다.")


if __name__ == "__main__":
    main()
