"""시간표 빈칸을 적은 호출로 채우는 수집기 (2026-12-05, seoul_crosswalk_signal.probe 사용 — 페이블과 같이 설계).

T Data C-ITS를 구(sggCd) 단위로 부르면 그 구의 모든 교차로가 한 번에 온다. 지금 시간대에 시간표(signal_history)
빈칸이 많은 구를 골라, probe가 고른 때에만(구 하나·한 시간에 많아야 14번) 불러 (주기, 초록, 시작점)을 정한다.
남은 시간을 주지 않는 신호(680 등)는 색만으로 좁히고, 같은 요일 종류·같은 시간대의 지난 날 값을 이어 받는다.

    python -X utf8 server/probe_collect.py --sgg 11200            지금 시간대, 그 구만
    python -X utf8 server/probe_collect.py --auto 2               지금 시간대에 빈칸이 많은 구 둘
    python -X utf8 server/probe_collect.py --merge                모은 결과를 시간표에 넣은 새 파일 만들기 (배포는 따로)

받은 값은 deploy-data/probe/obs_YYYYMMDD.jsonl, 정한 값은 plans_YYYYMMDD.jsonl에 쌓는다 (지우지 않는다).
하루 호출 상한 PROBE_DAILY_LIMIT(기본 150) — 서버와 같은 키(하루 1,000번)를 나눠 쓴다. 인증키는 .env의 TDATA_API_KEY.
"""
from __future__ import annotations

import argparse
import csv
import ctypes
import datetime as dt
import glob
import json
import os
import sys
import time

import httpx
from dotenv import load_dotenv

from seoul_crosswalk_signal import fold, history, probe

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, "deploy-data")
OUT = os.path.join(DATA, "probe")
HISTORY = os.path.join(DATA, "signal_history.json")
TDATA_URL = "https://t-data.seoul.go.kr/apig/apiman-gateway/tapi/v2xSignalPhaseTimingFusionCurrentInfo/1.0"
KST = dt.timezone(dt.timedelta(hours=9))
WINDOW_SEC = 3600          # 한 번에 채우는 시간대 (정시부터 한 시간)
MIN_RUN_LEFT = 20 * 60     # 시간대가 이만큼도 안 남았으면 다음 시간대를 잰다


def low_priority():
    if os.name == "nt":
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)


def kst_now() -> dt.datetime:
    return dt.datetime.now(KST)


def midnight_of(now: dt.datetime) -> float:
    return now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def load_schedule(kind: str) -> dict:
    with open(HISTORY, encoding="utf-8") as f:
        return json.load(f)["schedules"].get(kind, {})


def districts() -> dict[str, set]:
    out: dict[str, set] = {}
    with open(os.path.join(DATA, "cits_sgg.csv"), encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            out.setdefault(r["sggCd"].strip(), set()).add(r["itstId"].strip())
    return out


def covered(segs, t) -> bool:
    return any(s["begin"] <= t < s["finish"] for s in segs)


def gaps(schedule: dict, itsts: set, begin: float) -> tuple[int, int]:
    """(그 시간대 가운데에 시간표가 없는 신호 수, 그 구에서 시간표가 있는 신호 수)."""
    keys = [k for k in schedule if k.split("|")[0] in itsts]
    mid = begin + WINDOW_SEC / 2
    return sum(1 for k in keys if not covered(schedule[k], mid)), len(keys)


def calls_today(day: str) -> int:
    path = os.path.join(OUT, f"calls_{day}.txt")
    try:
        with open(path, encoding="utf-8") as f:
            return int(f.read().strip() or 0)
    except (OSError, ValueError):
        return 0


def count_call(day: str):
    os.makedirs(OUT, exist_ok=True)
    n = calls_today(day) + 1
    with open(os.path.join(OUT, f"calls_{day}.txt"), "w", encoding="utf-8") as f:
        f.write(str(n))


def fetch(client: httpx.Client, key: str, sgg: str) -> list[dict]:
    r = client.get(TDATA_URL, params={"apikey": key, "sggCd": sgg, "type": "json", "pageNo": 1, "numOfRows": 1000},
                   timeout=20)
    r.raise_for_status()
    data = r.json()
    rows = data if isinstance(data, list) else next((v for v in data.values() if isinstance(v, list)), []) \
        if isinstance(data, dict) else []
    return [x for x in rows if isinstance(x, dict) and x.get("itstId") is not None]


def earlier_obs(kind: str, sgg: str, begin: float, today: str) -> dict:
    """같은 요일 종류·같은 시간대(자정부터 초)에 이 구에서 받은 지난 날 값 {key: [(stamp, green, remain)]}."""
    out: dict[str, list] = {}
    for path in sorted(glob.glob(os.path.join(OUT, "obs_*.jsonl"))):
        if path.endswith(f"obs_{today}.jsonl"):
            continue
        with open(path, encoding="utf-8") as f:
            for line in f:
                d = json.loads(line)
                if d["kind"] != kind or d["sgg"] != sgg:
                    continue
                for k, v in d["rows"].items():
                    if begin <= v[0] < begin + WINDOW_SEC:   # 값의 stamp로, 옆 시간대(다른 계획)는 섞지 않는다
                        out.setdefault(k, []).append(tuple(v))
    return out


def run(sgg: str, itsts: set, limit: int, dry: bool = False, max_calls: int = probe.MAX_CALLS) -> dict | None:
    now = kst_now()
    day = now.strftime("%Y%m%d")
    midnight = midnight_of(now)
    kind = history.day_type(midnight)
    second = now.timestamp() - midnight
    begin = second // WINDOW_SEC * WINDOW_SEC
    if begin + WINDOW_SEC - second < MIN_RUN_LEFT and begin + WINDOW_SEC < 86400:   # 자정을 넘기지는 않는다
        begin += WINDOW_SEC
    schedule = load_schedule(kind)
    keys_known = [k for k in schedule if k.split("|")[0] in itsts]
    earlier = earlier_obs(kind, sgg, begin, day)
    print(f"구 {sgg} · {kind} · {int(begin // 3600):02d}시대 · 빈칸 {gaps(schedule, itsts, begin)[0]}/{len(keys_known)} · "
          f"지난 날 값 {sum(len(v) for v in earlier.values())}개", flush=True)
    if dry:
        return None
    key = os.getenv("TDATA_API_KEY")
    if not key:
        sys.exit("TDATA_API_KEY가 없습니다 (.env)")
    os.makedirs(OUT, exist_ok=True)
    pr = None
    fails = 0
    retry = None          # 실패한 호출 시각 (확인 호출을 잃지 않게 같은 때로 다시)
    with httpx.Client() as client:
        while True:
            if retry is not None:
                t, retry = retry + 5.0, None
            elif pr is None:
                t = max(kst_now().timestamp() - midnight, begin)
            else:
                t = pr.next_call()
                if t is None:
                    break
            if t >= begin + WINDOW_SEC:   # 시간대를 넘기면 그만 (다음 시간대·다음 날 값이 섞이지 않게)
                print("시간대가 끝나 멈춥니다", flush=True)
                break
            wait = midnight + t - time.time()
            if wait > 0:
                time.sleep(wait)
            if calls_today(day) >= limit:
                print("하루 호출 상한에 닿아 멈춥니다", flush=True)
                break
            try:
                rows = fetch(client, key, sgg)
            except (httpx.HTTPError, ValueError) as e:
                print(f"호출 실패: {type(e).__name__}", flush=True)
                fails += 1
                count_call(day)
                if fails >= 3:
                    break
                retry = t
                continue
            count_call(day)
            real = time.time() - midnight
            # 오래되거나 앞선 stamp(교차로가 값을 못 보낸 채 남은 줄)는 버린다
            got = {k: v for k, v in probe.rows_from_cits(rows, midnight).items() if abs(v[0] - real) <= 60}
            if pr is None and not got:
                print("빈 응답 — 다시", flush=True)
                fails += 1
                if fails >= 3:
                    break
                retry = t
                continue
            with open(os.path.join(OUT, f"obs_{day}.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({"kind": kind, "sgg": sgg, "t": t, "rows": got}, ensure_ascii=False) + "\n")
            if pr is None:
                keys = sorted(got)
                # 옆 시간대 주기·초록 길이를 앞선 짐작으로. 밤에는 자정 뒤(0~6시) 밤 계획을 하루 뒤로 옮겨 붙인다
                # — 0:30과 4:30의 계획이 같은 신호가 평일 79%라 23시대는 곧 올 밤 계획일 때가 많다
                prior = {k: schedule.get(k, []) + [{**g, "begin": g["begin"] + 86400, "finish": g["finish"] + 86400}
                                                   for g in schedule.get(k, []) if g["begin"] < 6 * 3600]
                         for k in keys}
                pr = probe.Probe(keys, prior, t0=t, max_calls=max_calls,   # 색만 주는 신호는 받은 값(남은 시간 없음 3번)으로 저절로 안다
                                 earlier={k: earlier.get(k, []) for k in keys})
                pr._asked = t
            pr.observe(got)
            print(f"  호출 {pr.calls} · {dt.datetime.fromtimestamp(midnight + t, KST):%H:%M:%S} · 신호 {len(got)}", flush=True)
    if pr is None:
        return None
    plans = pr.plans()
    gap_keys = {k for k in pr.keys if not covered(schedule.get(k, []), begin + WINDOW_SEC / 2)}
    pooled = sorted(k for k in plans if pr.n_earlier.get(k, 0) > 0)   # 지난 날 값과 오늘 값이 함께 맞은 것
    rec = {"day": day, "kind": kind, "sgg": sgg, "begin": begin, "finish": begin + WINDOW_SEC, "calls": pr.calls,
           "confirmed": pr.confirmed, "plans": plans, "failed": sorted(pr.failed), "pooled": pooled}
    with open(os.path.join(OUT, f"plans_{day}.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    filled = [k for k in plans if k in gap_keys]
    color = [k for k in filled if plans[k]["how"] == "color"]
    print(f"정함 {len(plans)} (빈칸 {len(gap_keys)} 가운데 {len(filled)}, 색만으로 {len(color)}) · 확인에서 빠짐 {len(pr.failed)}",
          flush=True)
    return rec


def merge(out_path: str):
    """plans_*.jsonl을 모아 시간표 빈칸에만 넣는다.
    서로 다른 두 날 이상이 같거나(주기 같음, 시작점·초록 ±2초), 지난 날 값을 이어 받아 그날 값과 함께 맞고
    확인 호출까지 지난 것(pooled)만 넣는다. 하루치 값만으로는 넣지 않는다 (색만으로 정한 것도 같다)."""
    with open(HISTORY, encoding="utf-8") as f:
        data = json.load(f)
    found: dict[tuple, list] = {}
    for path in sorted(glob.glob(os.path.join(OUT, "plans_*.jsonl"))):
        with open(path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if not r.get("confirmed"):
                    continue
                pooled = set(r.get("pooled", []))
                for k, p in r["plans"].items():
                    found.setdefault((r["kind"], r["begin"], r["finish"], k), []).append((r["day"], p, k in pooled))
    add: dict[str, dict] = {}
    for (kind, begin, finish, k), got in found.items():
        last_day, last, last_pooled = got[-1]
        agree = {d for d, p, _ in got if p["how"] == last["how"] and _same(p, last)}
        days = len(agree) + (1 if last_pooled else 0)
        if days < 2:
            continue
        segs = probe.segments({k: last}, begin, finish, days=days)
        add.setdefault(kind, {}).setdefault(k, []).extend(segs[k])
    n = 0
    for kind, segs in add.items():
        before = data["schedules"].get(kind, {})
        after = fold.fill_gaps(before, segs, min_gap=900)
        n += sum(len(after.get(k, [])) - len(before.get(k, [])) for k in segs)
        data["schedules"][kind] = after
    data["probe"] = {"merged": kst_now().isoformat(timespec="seconds"), "added": n}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    print(f"시간표 빈칸에 넣은 토막 {n}개 → {out_path}")


def _same(a, b) -> bool:
    return (a["cycle"] == b["cycle"] and abs(probe._err(a["phase"], b["phase"], a["cycle"])) <= 2.0
            and abs(a["green"] - b["green"]) <= 2.0)


def main():
    low_priority()
    load_dotenv(os.path.join(ROOT, ".env"))
    load_dotenv(os.path.join(HERE, ".env"))
    ap = argparse.ArgumentParser()
    ap.add_argument("--sgg", help="잴 구 코드 (예: 11200)")
    ap.add_argument("--auto", type=int, default=0, help="지금 시간대에 빈칸이 많은 구를 이만큼 차례로")
    ap.add_argument("--max-calls", type=int, default=probe.MAX_CALLS,
                    help="구 하나·한 시간대 최대 호출 (색만 주는 교차로를 하루에 끝내려면 24, 680 등)")
    ap.add_argument("--dry", action="store_true", help="부르지 않고 무엇을 잴지만 보인다")
    ap.add_argument("--merge", metavar="OUT", nargs="?", const=os.path.join(OUT, "signal_history.probe.json"))
    a = ap.parse_args()
    limit = int(os.getenv("PROBE_DAILY_LIMIT", "150"))
    if a.merge:
        merge(a.merge)
        return
    ds = districts()
    if a.sgg:
        run(a.sgg, ds[a.sgg], limit, a.dry, a.max_calls)
        return
    now = kst_now()
    midnight = midnight_of(now)
    schedule = load_schedule(history.day_type(midnight))
    begin = (now.timestamp() - midnight) // WINDOW_SEC * WINDOW_SEC
    ranked = sorted(ds, key=lambda s: -gaps(schedule, ds[s], begin)[0])
    for s in ranked[: a.auto]:
        run(s, ds[s], limit, a.dry)


if __name__ == "__main__":
    main()
