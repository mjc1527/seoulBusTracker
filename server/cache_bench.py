"""캐시 효과 실험 (지표 6): 화면 1·5·10개가 같은 노선을 받아 갈 때 서울시 API를 몇 번 부르는가.

서버(main.py)는 노선마다 받은 결과를 TTL(20초) 동안 기억하고, 같은 노선을 동시에 여럿이
물어도 서울시에는 한 번만 묻는다(노선마다 잠금). 이 실험은 그 효과를 숫자로 잰다.

두 가지 방법이 있다.

sim (기본) — 키도, 서울시 호출도 없이 이 컴퓨터 안에서 잰다.
    main.py의 FastAPI 앱을 그대로 띄우고 서울시 API 자리에 가짜 응답을 넣은 뒤, 가짜 시계를
    앞으로 돌려 가며 화면 N개의 요청을 시각 순서대로 보낸다. 10분을 1초 안에 잰다.
    서울시 API를 부르려던 횟수를 세고, 캐시를 끈 서버(TTL 0)와 비교한다.

        python cache_bench.py                                 # 표를 화면에
        python cache_bench.py --out ../results/2026-12-04_cache.md   # 표 + 그림(.svg)

live — 켜 둔 우리 서버에 화면 N개처럼 요청을 보내고, 서버가 남긴 fetch_log에서 서울시 호출을 센다.
    서울시 API를 실제로 부르므로(대략 분당 3번) 하루 한도 안에서 쓴다.

        python cache_bench.py live 100100118 --clients 5 --minutes 5 --db bus_log.db

    주의: 서버의 요청 제한이 IP마다 분당 30번이라, 한 컴퓨터에서 화면 10개(분당 30번)를 흉내 내면
    429가 섞일 수 있다. 429는 서울시를 부르지 않으므로 호출 수 비교에는 영향이 없고, 표에 따로 적는다.

새 라이브러리는 쓰지 않는다 (서버가 이미 쓰는 httpx·FastAPI와 파이썬 기본 모듈).
"""
import argparse
import asyncio
import os
import random
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

POLL_SEC = 20.0            # 화면이 버스 위치를 다시 받는 간격 (client/src/api.js REFRESH_MS)
ROUTE = "100100118"
KST = timezone(timedelta(hours=9))


# ---------------------------------------------------------------- sim: 가짜 시계와 가짜 서울시
class FakeClock:
    """main.py가 쓰는 time.monotonic·time.time·time.perf_counter를 대신한다. now는 실험이 직접 옮긴다."""

    def __init__(self, start: float):
        self.now = start

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return self.now

    def perf_counter(self) -> float:
        return self.now


def _import_main():
    """main.py를 기록·키·출력 없이 불러온다. .env가 있어도 아래 값이 이긴다(load_dotenv는 덮어쓰지 않는다)."""
    os.environ["DB_PATH"] = ""                 # 가짜 응답이 bus_log.db에 섞이면 안 된다
    os.environ["COUNTDOWN"] = "0"
    os.environ["PRINT_BUSES"] = "0"
    os.environ.setdefault("SEOUL_BUS_KEY", "cache-bench-no-key")
    import logging
    import main
    logging.getLogger(main.log.name).setLevel(logging.WARNING)   # 호출마다 찍는 INFO 줄은 끈다
    assert main.DB_PATH == "", "DB_PATH가 비어 있지 않다 — 실험이 기록 파일에 쓰면 안 된다"
    return main


def _fake_envelope(now: float, kind: str) -> dict:
    """서울시 응답 모양. pos는 버스 세 대(좌표 시각 10초 전), path는 노선 선 점 둘."""
    if kind == "path":
        items = [{"gpsX": "126.9500", "gpsY": "37.5000"}, {"gpsX": "126.9500", "gpsY": "37.4900"}]
    else:
        tm = datetime.fromtimestamp(now - 10, KST).strftime("%Y%m%d%H%M%S")
        items = [{"vehId": str(i), "plainNo": f"서울70사{i:04d}", "gpsX": "126.9500", "gpsY": f"{37.499 - i * 0.002:.4f}",
                  "busType": 1, "stopFlag": 0, "sectOrd": i, "dataTm": tm, "isrunyn": "1"} for i in range(3)]
    return {"msgHeader": {"headerCd": "0"}, "msgBody": {"itemList": items}}


@dataclass
class SimResult:
    clients: int
    cache: bool
    together: bool          # True면 화면이 모두 같은 순간에 요청한다 (동시에 연 경우)
    minutes: float
    requests: int           # 화면들이 서버에 보낸 요청
    calls: int              # 서버가 서울시 API(버스 위치)를 부른 횟수
    errors: int             # 200이 아닌 응답

    @property
    def calls_per_min(self) -> float:
        return self.calls / self.minutes


def schedule(clients: int, minutes: float, together: bool, seed: int) -> list[list[tuple[float, int]]]:
    """요청 시각표. 같은 순간에 보내는 요청끼리 한 묶음으로, 시각 순서대로 돌려준다.

    따로 연 화면은 처음 연 시각이 0~20초 사이에 흩어지고, 그 뒤 20초마다(±0.3초 흔들림) 다시 받는다.
    """
    rnd = random.Random(seed)
    end = minutes * 60
    events: dict[float, list[int]] = {}
    for c in range(clients):
        t = 0.0 if together else rnd.uniform(0, POLL_SEC)
        while t < end:
            events.setdefault(round(t, 3), []).append(c)
            t += POLL_SEC + (0 if together else rnd.uniform(-0.3, 0.3))
    return [[(t, c) for c in cs] for t, cs in sorted(events.items())]


async def _run_sim(main, clients: int, minutes: float, cache: bool, together: bool, seed: int) -> SimResult:
    import httpx

    start = 1_800_000_000.0
    clock = FakeClock(start)
    calls = {"pos": 0}

    async def fake_get_json(url: str, route_id: str) -> dict:
        kind = "path" if "getRoutePath" in url else "pos"
        calls[kind] = calls.get(kind, 0) + 1
        await asyncio.sleep(0.01)          # 서울시가 답하는 동안 다른 요청이 들어올 틈 (잠금이 하는 일을 보이려고)
        return _fake_envelope(clock.now, kind)

    saved = {name: getattr(main, name) for name in ("time", "get_json", "TTL", "RATE_LIMIT", "DAILY_LIMIT",
                                                    "ALLOWED_ROUTES", "PRINT_BUSES")}
    main.time, main.get_json = clock, fake_get_json
    main.TTL = main.TTL if cache else 0
    main.RATE_LIMIT, main.DAILY_LIMIT, main.ALLOWED_ROUTES, main.PRINT_BUSES = 10**9, 0, set(), False
    for d in (main.cache, main.locks, main.path_cache, main.route_state, main.route_speed, main._hits):
        d.clear()
    requests = errors = 0
    try:
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
            for batch in schedule(clients, minutes, together, seed):
                clock.now = start + batch[0][0]
                replies = await asyncio.gather(*(http.get(f"/api/buses/{ROUTE}") for _ in batch))
                requests += len(replies)
                errors += sum(r.status_code != 200 for r in replies)
    finally:
        for name, value in saved.items():
            setattr(main, name, value)
    return SimResult(clients, cache, together, minutes, requests, calls["pos"], errors)


def simulate(clients_list=(1, 5, 10), minutes: float = 10, seed: int = 7) -> list[SimResult]:
    """화면 수마다 세 경우를 잰다: 캐시 켬(따로 연 화면), 캐시 켬(동시에 연 화면), 캐시 끔(따로 연 화면)."""
    main = _import_main()
    out = []
    for n in clients_list:
        for cache, together in ((True, False), (True, True), (False, False)):
            out.append(asyncio.run(_run_sim(main, n, minutes, cache, together, seed)))
    return out


def sim_report(results: list[SimResult], ttl: float, image: str | None = None) -> str:
    minutes = results[0].minutes
    lines = [
        "## 측정 조건",
        "",
        f"- 방법: `server/cache_bench.py` sim — `main.py` 앱을 그대로 띄우고 서울시 API 자리에 가짜 응답을 넣어,"
        f" 가짜 시계로 {minutes:g}분을 흉내 냈다. 서울시 API는 부르지 않았다.",
        f"- 화면: 같은 노선 하나를 {POLL_SEC:g}초마다 받는다 (`client/src/api.js`의 `REFRESH_MS`).",
        f"  따로 연 화면은 처음 연 시각이 0~{POLL_SEC:g}초 사이에 흩어지고, 매번 ±0.3초 흔들린다.",
        f"- 서버: 캐시 켬 = 지금 설정(TTL {ttl:g}초, 노선마다 잠금), 캐시 끔 = TTL 0초(요청마다 서울시를 부름).",
        "",
        "## 결과",
        "",
        "| 화면 수 | 경우 | 서버가 받은 요청 | 서울시 호출 | 분당 호출 | 요청 대비 호출 | 오류 |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        case = "캐시 끔" if not r.cache else ("캐시 켬 · 동시에 연 화면" if r.together else "캐시 켬 · 따로 연 화면")
        lines.append(f"| {r.clients} | {case} | {r.requests:,} | {r.calls:,} | {r.calls_per_min:.1f} |"
                     f" {100 * r.calls / r.requests:.0f}% | {r.errors} |")
    on = {r.clients: r for r in results if r.cache and not r.together}
    off = {r.clients: r for r in results if not r.cache}
    big = max(on)
    lines += [
        "",
        "## 확인한 것",
        "",
        f"- 캐시를 켜면 화면이 1개든 {big}개든 서울시 호출이 분당 약 {60 / ttl:.0f}번"
        f" (TTL {ttl:g}초에 한 번)을 넘지 않는다: 화면 1개 {on[1].calls_per_min:.1f}번 →"
        f" {big}개 {on[big].calls_per_min:.1f}번.",
        f"- 캐시를 끄면 호출이 화면 수에 비례한다: 화면 {big}개에서 분당 {off[big].calls_per_min:.1f}번."
        f" 캐시가 화면 {big}개일 때 호출을 {100 * (1 - on[big].calls / off[big].calls):.0f}% 줄였다.",
        "- 화면 여럿이 같은 순간에 물어도 서울시에는 한 번만 묻는다 (노선마다 잠금).",
        f"- 화면 1개만 띄워도 요청의 {100 * (1 - on[1].calls / on[1].requests):.0f}%는 캐시에서 나갔다."
        f" 화면이 {POLL_SEC:g}초(±0.3초)마다 받는데 TTL도 {ttl:g}초라, 조금 일찍 온 요청은 캐시의 값(최대 {ttl:g}초 전)을 받는다."
        " 서울시가 버스 좌표를 약 20초마다 갱신하므로(11/28 측정) 화면이 놓치는 새 좌표는 거의 없다.",
        f"- 하루로 치면: 버스 위치만 세어 노선 하나를 하루 종일 띄워 둬도 약 {24 * 60 * 60 / ttl:,.0f}번이다."
        " 서울시 운영 계정 한도(하루 10,000번) 안에서 동시에 하루 종일 띄울 수 있는 노선은 둘쯤이고,"
        " 화면 수와는 상관없다.",
        "",
        "## 읽을 때 주의",
        "",
        "- 서버 한 대(프로세스 하나) 기준이다. 서버가 여러 대로 뜨면(예: Vercel) 캐시가 서버마다 따로라 호출이 그만큼 늘 수 있다.",
        "- 화면이 노선 여러 개를 띄우면 30초마다 받는다 (`MULTI_REFRESH_MS`). 이 실험은 노선 하나만 쟀다.",
        "- 실제 서울시를 부르는 확인은 `python cache_bench.py live …`로 한다 (위 설명).",
    ]
    if image:
        lines += ["", "## 그림", "", f"![캐시 효과]({image})"]
    return "\n".join(lines) + "\n"


def sim_chart(results: list[SimResult], ttl: float) -> str:
    import svgplot
    on = [r for r in results if r.cache and not r.together]
    off = [r for r in results if not r.cache]
    return svgplot.bars(
        [f"화면 {r.clients}개" for r in on],
        [("캐시 끔", svgplot.GREY, [r.calls_per_min for r in off]),
         ("캐시 켬", svgplot.BLUE, [r.calls_per_min for r in on])],
        title="캐시 효과 — 서울시 API 분당 호출",
        subtitle=f"같은 노선을 {POLL_SEC:g}초마다 받는 화면 수에 따라 · TTL {ttl:g}초 · {on[0].minutes:g}분 흉내",
        x_label="같은 노선을 띄운 화면 수", y_label="분당 서울시 호출",
    )


# ---------------------------------------------------------------- live: 켜 둔 서버에 실제로
def live(url: str, route: str, clients: int, minutes: float, db_path: str, seed: int) -> dict:
    """화면 N개처럼 서버를 부르고, 같은 시간 동안 서버가 서울시를 부른 횟수를 fetch_log에서 센다."""
    rnd = random.Random(seed)
    stop_at = time.time() + minutes * 60
    status: list[int] = []
    lock = threading.Lock()

    def poller(offset: float) -> None:
        time.sleep(offset)
        while time.time() < stop_at:
            try:
                with urllib.request.urlopen(f"{url}/api/buses/{route}", timeout=10) as r:
                    code = r.status
            except urllib.error.HTTPError as e:
                code = e.code
            except (urllib.error.URLError, TimeoutError):
                code = 0
            with lock:
                status.append(code)
            time.sleep(POLL_SEC)

    started = time.time()
    threads = [threading.Thread(target=poller, args=(rnd.uniform(0, POLL_SEC),), daemon=True) for _ in range(clients)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    ended = time.time()
    time.sleep(1)  # 서버가 기록을 다 쓰도록
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        calls = db.execute("select count(*) from fetch_log where kind='pos' and route_id=? and ts between ? and ?",
                           (route, started, ended + 1)).fetchone()[0]
    finally:
        db.close()
    return {"clients": clients, "minutes": (ended - started) / 60, "requests": len(status),
            "ok": status.count(200), "rate_limited": status.count(429),
            "other_errors": sum(c not in (200, 429) for c in status), "calls": calls}


def main() -> None:
    p = argparse.ArgumentParser(description="캐시 효과 실험 (지표 6)")
    sub = p.add_subparsers(dest="mode")
    p.add_argument("--clients", default="1,5,10", help="화면 수 목록 (기본 1,5,10)")
    p.add_argument("--minutes", type=float, default=10, help="흉내 낼 시간(분). 기본 10")
    p.add_argument("--seed", type=int, default=7, help="화면을 연 시각을 흩는 난수 씨앗")
    p.add_argument("--out", help="결과 표(.md)를 저장할 파일. 같은 이름의 .svg 그림도 만든다")
    lv = sub.add_parser("live", help="켜 둔 서버에 실제로 요청 (서울시 API를 부름)")
    lv.add_argument("route", nargs="?", default=ROUTE)
    lv.add_argument("--clients", type=int, default=5)
    lv.add_argument("--minutes", type=float, default=5)
    lv.add_argument("--url", default="http://127.0.0.1:8000")
    lv.add_argument("--db", default="bus_log.db", help="서버가 쓰는 기록 파일 (서버의 DB_PATH)")
    lv.add_argument("--seed", type=int, default=7)
    args = p.parse_args()

    if args.mode == "live":
        r = live(args.url, args.route, args.clients, args.minutes, args.db, args.seed)
        print(f"화면 {r['clients']}개 · {r['minutes']:.1f}분: 요청 {r['requests']}번"
              f" (200 {r['ok']} · 429 {r['rate_limited']} · 그 밖 {r['other_errors']})"
              f" → 서울시 호출 {r['calls']}번 (분당 {r['calls'] / r['minutes']:.1f})")
        return

    clients = [int(x) for x in args.clients.split(",")]
    if 1 not in clients:
        sys.exit("--clients에 1을 넣는다 (비교 기준)")
    results = simulate(clients, args.minutes, args.seed)
    import main as server
    ttl = server.TTL
    image = None
    if args.out:
        svg_path = os.path.splitext(args.out)[0] + ".svg"
        with open(svg_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(sim_chart(results, ttl))
        image = os.path.basename(svg_path)
    report = sim_report(results, ttl, image)
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(f"# 캐시 효과 (지표 6) — {datetime.now(KST):%Y-%m-%d}\n\n" + report)
        print(f"저장함: {args.out}, {image}")
    else:
        print(report)


if __name__ == "__main__":
    main()
