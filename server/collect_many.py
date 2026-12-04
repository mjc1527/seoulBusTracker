"""여러 노선을 정해 둔 시간대에만 모은다. 서울시 호출이 하루 예산을 넘지 않게 스스로 멈춘다.

collect.py는 노선 하나를 정해진 횟수만큼 부른다. 이 스크립트는 며칠 동안 켜 두는 용도다.

    서버를 먼저 켠 뒤 (server 폴더에서):
    python collect_many.py 100100081 100100118 100100077 100100116 100100117 \\
        --windows 07:00-09:00,12:00-13:00,17:30-19:30 --budget 5000 \\
        --save-dir ../../bus-data

- 시간대(한국 시각) 안에서만 노선마다 --interval초(기본 20)에 한 번 서버를 부른다.
- 예산: 서버가 bus_log.db의 fetch_log에 남긴 "오늘(한국 날짜) 서울시 버스 호출 수"를 세어,
  --budget 이상이면 그날은 더 부르지 않는다. 앱으로 띄운 화면이 부른 것도 함께 센다.
  노선 5개 × 20초 간격 = 시간당 900번. 위 시간대(5시간)면 하루 약 4,500번이다.
- 서버가 429(요청 너무 많음)나 503(서버 자체 상한)을 주면 5분 쉰다.
- --save-dir를 주면 받은 응답을 날짜별 .jsonl 파일에 덧붙인다(정류소 순번 등 bus_log.db에 없는 값).
  저장소에 올리지 않는다.
서울시 API를 직접 부르지 않는다. 기록은 서버가 남긴다. 멈추려면 Ctrl+C.
"""
import argparse
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone

from collect import fetch, save_line, summary

KST = timezone(timedelta(hours=9))
BACKOFF_SEC = 300


def parse_windows(text: str) -> list[tuple[int, int]]:
    """"07:00-09:00,17:30-19:30" → [(420, 540), (1050, 1170)] (하루 중 분)."""
    out = []
    for part in text.split(","):
        a, b = part.strip().split("-")
        start, end = (int(h) * 60 + int(m) for h, m in (a.split(":"), b.split(":")))
        if not 0 <= start < end <= 24 * 60:
            raise ValueError(f"시간대가 이상하다: {part}")
        out.append((start, end))
    return out


def in_windows(now: datetime, windows: list[tuple[int, int]]) -> bool:
    minute = now.hour * 60 + now.minute
    return any(start <= minute < end for start, end in windows)


def day_start(now: datetime) -> float:
    """now(한국 시각)가 속한 날의 0시(에포크 초)."""
    return now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def calls_today(db_path: str, now: datetime) -> int:
    """오늘(한국 날짜) 서버가 서울시 버스 API를 부른 횟수 (위치 + 노선 경로). 파일이 없으면 0."""
    if not os.path.exists(db_path):
        return 0
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
    try:
        row = con.execute("SELECT COUNT(*) FROM fetch_log WHERE ts >= ? AND kind IN ('pos', 'path')",
                          (day_start(now),)).fetchone()
    except sqlite3.OperationalError:  # 서버가 아직 표를 만들지 않음
        return 0
    finally:
        con.close()
    return row[0]


def main() -> None:
    p = argparse.ArgumentParser(description="여러 노선을 정해 둔 시간대에만, 하루 예산 안에서 모은다.")
    p.add_argument("routes", nargs="+", help="노선 ID들 (예: 100100118)")
    p.add_argument("--windows", default="07:00-09:00,12:00-13:00,17:30-19:30", help="모을 시간대 (한국 시각)")
    p.add_argument("--interval", type=float, default=20.0, help="노선마다 부르는 간격(초), 기본 20")
    p.add_argument("--budget", type=int, default=5000, help="오늘 서울시 버스 호출이 이만큼이면 멈춤, 기본 5000")
    p.add_argument("--db", default="bus_log.db", help="서버가 쓰는 기록 파일 (호출 수를 세는 데만 읽는다)")
    p.add_argument("--base", default="http://127.0.0.1:8000", help="서버 주소")
    p.add_argument("--save-dir", help="받은 응답을 날짜별 .jsonl로 쌓을 폴더 (저장소 밖 권장)")
    p.add_argument("--days", type=float, default=7, help="이 날수가 지나면 끝냄, 기본 7")
    p.add_argument("--until", help='이 시각(한국, "YYYY-MM-DD HH:MM")에 끝냄. 주면 --days 대신 쓴다 '
                                   "(다시 켜도 끝나는 날이 밀리지 않게)")
    args = p.parse_args()

    windows = parse_windows(args.windows)
    per_hour = len(args.routes) * 3600 / args.interval
    print(f"노선 {len(args.routes)}개, {args.interval:g}초 간격 → 시간대 안에서 시간당 약 {per_hour:.0f}번. "
          f"시간대 {args.windows}, 하루 예산 {args.budget}번, "
          f"{args.until + '까지' if args.until else f'{args.days:g}일 동안'}.", flush=True)
    if args.save_dir:
        os.makedirs(args.save_dir, exist_ok=True)

    end = (datetime.strptime(args.until, "%Y-%m-%d %H:%M").replace(tzinfo=KST).timestamp() if args.until
           else time.time() + args.days * 86400)
    if time.time() >= end:
        print("끝나는 시각이 이미 지났다.", flush=True)
        return
    paused_until, stopped_day, was_in = 0.0, None, None
    try:
        while time.time() < end:
            now = datetime.now(KST)
            inside = in_windows(now, windows)
            if inside != was_in:
                print(f"{now:%m-%d %H:%M} {'모으기 시작' if inside else '시간대 밖 — 기다림'}", flush=True)
                was_in = inside
            if not inside or time.time() < paused_until or stopped_day == now.date():
                time.sleep(30)
                continue
            used = calls_today(args.db, now)
            if used >= args.budget:
                print(f"{now:%m-%d %H:%M} 오늘 호출 {used}번 — 예산 {args.budget}번에 닿아 오늘은 멈춤", flush=True)
                stopped_day = now.date()
                continue
            tick = time.monotonic()
            errors = []
            for route in args.routes:
                called_at = time.time()
                data, error = fetch(f"{args.base}/api/buses/{route}")
                if args.save_dir:
                    save_line(os.path.join(args.save_dir, f"collect_{now:%Y-%m-%d}.jsonl"), called_at,
                              None if data is None else {"routeId": route, **data}, error)
                if error:
                    errors.append(f"{route} {summary(data, error)}")
            if errors:
                print(f"{now:%m-%d %H:%M:%S} " + " · ".join(errors), flush=True)
                if any("429" in e or "503" in e for e in errors):
                    print(f"  → {BACKOFF_SEC // 60}분 쉼", flush=True)
                    paused_until = time.time() + BACKOFF_SEC
            if now.minute % 30 == 0 and now.second < args.interval:
                print(f"{now:%m-%d %H:%M} 오늘 호출 {used}번 (예산 {args.budget})", flush=True)
            time.sleep(max(0.0, args.interval - (time.monotonic() - tick)))
    except KeyboardInterrupt:
        print("\n멈춤.")
    print("끝.", flush=True)


if __name__ == "__main__":
    main()
