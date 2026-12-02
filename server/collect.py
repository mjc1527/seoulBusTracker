"""우리 서버를 정해진 간격으로 불러 bus_log.db에 기록이 쌓이게 한다.

서버(main.py)는 요청이 올 때만 서울시 API를 부른다. 그래서 일정한 간격의 기록을
얻으려면 누군가 일정한 간격으로 서버를 불러야 한다. 이 스크립트가 그 일을 한다.
서울시 API를 직접 부르지 않는다. 기록은 서버가 남긴다.

사용법 (서버를 먼저 켠 뒤, 다른 터미널의 server 폴더에서):

    python collect.py 100100118                           # 15초 간격으로 120번 (30분)
    python collect.py 100100118 --count 90 --interval 20  # 20초 간격으로 90번 (30분)
    python collect.py 100100118 --save ../../bus-data/753.jsonl   # 받은 응답도 파일에 쌓는다

--save 를 주면 서버의 응답을 한 번에 한 줄씩(JSON Lines) 파일 끝에 덧붙인다.
bus_log.db에는 없는 값(다음 정류소 nextStId, 구간 순번 sectOrd, 보정된 좌표, 방위각)이
응답에는 있어서, 버스가 정류소 사이를 지나는 데 걸린 시간을 재려면 이 파일이 필요하다.
이 파일은 저장소에 올리지 않는다. 저장소 밖의 폴더에 두는 것을 권한다.

주의: 서버의 캐시 시간보다 긴 간격으로 부르면 부를 때마다 서울시 API가 한 번 호출된다.
서버의 하루 호출 상한(DAILY_LIMIT, 기본 9000)을 넘지 않게 횟수를 정한다.
중간에 멈추려면 Ctrl+C.
"""
import argparse
import json
import time
import urllib.error
import urllib.request


def fetch(url: str) -> tuple[dict | None, str | None]:
    """서버를 한 번 부른다. (응답, 오류) 가운데 하나만 값이 있다."""
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return json.load(response), None
    except urllib.error.HTTPError as e:
        return None, f"서버 오류 {e.code}"
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        return None, f"실패: {type(e).__name__}"


def summary(data: dict | None, error: str | None) -> str:
    """화면에 찍을 한 줄 요약."""
    if error:
        return error
    note = " (오래된 데이터)" if data.get("stale") else ""
    return f"버스 {len(data.get('buses', []))}대{note}"


def save_line(path: str, called_at: float, data: dict | None, error: str | None) -> None:
    """부른 시각과 응답(또는 오류)을 파일 끝에 한 줄로 덧붙인다.

    한 줄의 모양: {"t": 부른 시각(에포크 초), "data": 서버 응답} 또는 {"t": ..., "error": "..."}
    """
    record = {"t": called_at, "error": error} if error else {"t": called_at, "data": data}
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="우리 서버를 일정한 간격으로 불러 기록을 쌓는다.")
    parser.add_argument("route_id", help="노선 ID (숫자 9자리, 예: 100100118)")
    parser.add_argument("--count", type=int, default=120, help="부를 횟수 (기본 120)")
    parser.add_argument("--interval", type=float, default=15.0, help="부르는 간격(초) (기본 15)")
    parser.add_argument("--base", default="http://127.0.0.1:8000", help="서버 주소")
    parser.add_argument("--save", metavar="파일", help="받은 응답을 한 줄씩 덧붙일 파일 (.jsonl). 없으면 저장하지 않는다")
    args = parser.parse_args()

    url = f"{args.base}/api/buses/{args.route_id}"
    minutes = args.count * args.interval / 60
    print(f"{url} 을 {args.interval:g}초 간격으로 {args.count}번 부른다. (약 {minutes:.0f}분)")
    print(f"서울시 API는 최대 {args.count}번 호출된다. (서버를 켜고 처음이면 노선 경로를 받느라 한 번 더)")
    if args.save:
        print(f"받은 응답을 {args.save} 에 덧붙인다.")

    start = time.monotonic()
    try:
        for i in range(args.count):
            called_at = time.time()
            data, error = fetch(url)
            if args.save:
                save_line(args.save, called_at, data, error)
            print(f"[{i + 1}/{args.count}] {time.strftime('%H:%M:%S')} {summary(data, error)}")
            # 부르는 데 걸린 시간만큼 덜 쉬어서 간격이 밀리지 않게 한다
            wait = start + (i + 1) * args.interval - time.monotonic()
            if i + 1 < args.count and wait > 0:
                time.sleep(wait)
    except KeyboardInterrupt:
        print("\n멈춤.")


if __name__ == "__main__":
    main()
