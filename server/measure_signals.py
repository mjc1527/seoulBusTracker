"""신호 교차로의 실시간 보행 신호를 몇 분 동안 받아서, 방향 이름마다 되풀이되는 모양을 재어 파일에 둔다.

"달릴지 말지"는 횡단보도에 닿는 순간의 신호를 미리 계산한다. 그러려면 그 횡단보도의 신호가 어떤 모양으로
되풀이되는지 알아야 한다. 횡단보도 자료의 값은 실제와 다른 곳이 있고 시간대에 따라서도 바뀌므로, 직접 재 둔다.
잰 모양은 잰 시각의 시간대(평일/주말 × 새벽·아침·낮·저녁·밤)에만 쓰인다. 시연할 시간대에 미리 재 둔다.

사용법 (server 폴더에서):

    python measure_signals.py 2589                    # 숭실대정문을 5초 간격으로 5분 (60번 호출)
    python measure_signals.py 2589 2590 --minutes 4   # 두 곳을 4분 (96번 호출)

T Data(서울시 교통정보)는 하루 1,000번까지 부를 수 있다. 호출 수 = 분 × 12 × 교차로 수.
인증키는 .env의 TDATA_API_KEY에서 읽는다. 화면과 파일에 찍지 않는다.
잰 모양은 --store 파일에 쌓인다. 주지 않으면 .env의 SIGNAL_STORE, 그것도 없으면 signal_patterns.json이다.
서버가 읽는 파일과 같아야 한다. 이 파일은 저장소에 올리지 않는다.
중간에 멈추려면 Ctrl+C. 그때까지 받은 것으로 재 본다.
"""
import argparse
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from dotenv import load_dotenv

from signals import DIRECTIONS, patterns_by_direction, pedestrian_readings, phase_lengths
from signalstore import load_store, put_pattern, save_store, time_band

URL = "https://t-data.seoul.go.kr/apig/apiman-gateway/tapi/v2xSignalPhaseTimingFusionCurrentInfo/1.0"
INTERVAL_SEC = 5.0
NAMES = {"nt": "북", "ne": "북동", "et": "동", "se": "남동", "st": "남", "sw": "남서", "wt": "서", "nw": "북서"}


def fetch(key: str, itst_id: str) -> tuple[dict | None, str | None]:
    """교차로 하나의 실시간 신호를 한 번 받는다. (응답의 첫 줄, 오류) 가운데 하나만 값이 있다."""
    query = urllib.parse.urlencode({"apikey": key, "itstId": itst_id, "type": "json", "pageNo": 1, "numOfRows": 10})
    try:
        with urllib.request.urlopen(f"{URL}?{query}", timeout=10) as response:
            data = json.load(response)
    except urllib.error.HTTPError as e:
        return None, f"서버 오류 {e.code}"
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        return None, f"실패: {type(e).__name__}"  # 주소에 인증키가 들어 있으므로 오류의 종류만 알린다
    rows = first_rows(data)
    return (rows[0], None) if rows else (None, "줄이 없다")


def first_rows(data) -> list:
    """응답에서 줄의 목록을 꺼낸다. 목록이 그대로 오기도 하고 한 겹 안에 들어 있기도 하다."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for value in data.values():
            if isinstance(value, list):
                return value
    return []


def describe(pattern) -> str:
    return " → ".join(f"초록 {g:.0f}초, 빨강 {r:.0f}초" for g, r in pattern) + f" (한 바퀴 {sum(g + r for g, r in pattern):.0f}초)"


def main() -> None:
    load_dotenv()  # 아래 --store의 기본값이 .env의 SIGNAL_STORE를 따르도록 먼저 읽는다
    parser = argparse.ArgumentParser(description="신호 교차로의 보행 신호가 되풀이되는 모양을 재어 파일에 둔다.")
    parser.add_argument("itst_ids", nargs="+", help="T Data의 교차로 번호 (예: 2589)")
    parser.add_argument("--minutes", type=float, default=5.0, help="받는 시간(분). 한 바퀴 반보다 길어야 한다 (기본 5)")
    parser.add_argument("--store", default=os.getenv("SIGNAL_STORE", "signal_patterns.json"), help="모양을 쌓는 파일")
    args = parser.parse_args()

    key = os.getenv("TDATA_API_KEY")
    if not key:
        raise SystemExit(".env에 TDATA_API_KEY가 있어야 한다")

    count = max(1, int(args.minutes * 60 / INTERVAL_SEC))
    print(f"교차로 {', '.join(args.itst_ids)} | {INTERVAL_SEC:g}초 간격으로 {count}번씩, 모두 {count * len(args.itst_ids)}번 호출")
    received: dict[str, list] = {itst_id: [] for itst_id in args.itst_ids}
    errors = 0
    start = time.monotonic()
    try:
        for i in range(count):
            for itst_id in args.itst_ids:
                got = time.time()
                row, error = fetch(key, itst_id)
                if error:
                    errors += 1
                else:
                    received[itst_id].append((got, row))
            if (i + 1) % 12 == 0:
                print(f"  {int((i + 1) * INTERVAL_SEC)}초 지남 | 오류 {errors}")
            wait = start + (i + 1) * INTERVAL_SEC - time.monotonic()
            if i + 1 < count and wait > 0:
                time.sleep(wait)
    except KeyboardInterrupt:
        print("\n멈춤. 여기까지 받은 것으로 잰다.")

    store = load_store(args.store)
    now = time.time()
    saved = 0
    for itst_id in args.itst_ids:
        patterns = patterns_by_direction(received[itst_id])
        print(f"\n교차로 {itst_id} | 받은 값 {len(received[itst_id])}개 | 시간대: {time_band(now)}")
        if not patterns:
            print("  모양을 재지 못했다. 자료가 멈춰 있거나, 되풀이되는 것을 볼 만큼 길게 받지 못했다. 본 것:")
            series: dict[str, list] = {}
            for got, row in received[itst_id]:
                for code, signal in pedestrian_readings(row, got).items():
                    series.setdefault(code, []).append(signal)
            for code in sorted(series, key=DIRECTIONS.get):
                phases = phase_lengths(series[code])
                seen = "끝나는 시각이 거꾸로 감" if phases is None else " ".join(
                    ("초록 " if is_green else "빨강 ") + f"{length:.0f}" for is_green, length in phases)
                print(f"    {NAMES[code]}({code}): 값 {len(series[code])}개 | {seen or '색이 바뀌는 것을 두 번 보지 못함'}")
            if not series:
                print("    쓸 수 있는 값이 하나도 없다. (만들어진 지 60초가 넘은 멈춘 자료이거나 보행 신호가 없는 교차로)")
        for code in sorted(patterns, key=DIRECTIONS.get):
            put_pattern(store, itst_id, code, patterns[code], now)
            saved += 1
            print(f"  {NAMES[code]}({code}): {describe(patterns[code])}")
    if saved:
        save_store(args.store, store)
        print(f"\n모양 {saved}개를 {args.store} 에 넣었다.")


if __name__ == "__main__":
    main()
