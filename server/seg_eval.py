"""구간별 이동 시간 예측 실험 — 지금 방식(노선 속도 하나 × 0.6)과 비교.

노선 선 대신 같은 차의 실제 궤적(연속 좌표를 이은 선)을 길로 쓴다. 미래 궤적은 '길의 모양'으로만 쓰고,
속도는 그 시각 이전 데이터로만 정한다(미래를 엿보지 않음).

정답 = 좌표 시각 t에서 h초 뒤, 궤적 위를 시각으로 보간한 자리.
예측 = t의 자리에서 궤적을 따라 d만큼 간 자리. 오차 = 두 점 사이 거리(m).

사용 (server 폴더에서): python seg_eval.py bus_log.db   — 칸 크기는 CELL=100 처럼 바꿀 수 있다
결과: results/2026-12-04_segment.md. 읽기 전용으로 열고, 새 라이브러리는 쓰지 않는다.
"""
import math
import sqlite3
import statistics
import sys
from collections import defaultdict

LAT0 = 37.55
MX = 111320 * math.cos(math.radians(LAT0))
MY = 110540
HS = (20, 30, 40)           # 좌표 나이(초) — 실제 화면에서 좌표는 보통 17~45초 묵어 있다
MAX_GAP = 120               # 이보다 벌어지면 궤적을 끊는다
MAX_JUMP = 1500             # 한 번에 이만큼 넘게 뛰면 끊는다
import os
CELL = int(os.getenv("CELL", "150"))                  # 구간 칸 크기(m)
STEP = 10                   # 예측할 때 궤적을 따라 걷는 걸음(m)
RECENT_SEC = 600            # "바로 앞 차" 기록으로 쓸 유효 시간
MIN_SPEED = 0.3


def load(db):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = c.execute("select distinct route_id, veh_id, data_ts, lng, lat, stopped from observations "
                     "where data_ts is not null order by route_id, veh_id, data_ts").fetchall()
    tracks = []
    cur, key = [], None
    for r, v, t, lng, lat, st in rows:
        x, y = lng * MX, lat * MY
        if cur and (key != (r, v) or t - cur[-1][0] > MAX_GAP
                    or math.hypot(x - cur[-1][1], y - cur[-1][2]) > MAX_JUMP):
            if len(cur) >= 3:
                tracks.append((key[0], cur))
            cur = []
        if cur and t == cur[-1][0]:
            continue
        key = (r, v)
        cur.append((t, x, y, st))
    if len(cur) >= 3:
        tracks.append((key[0], cur))
    return tracks


def cum(track):
    s = [0.0]
    for a, b in zip(track, track[1:]):
        s.append(s[-1] + math.hypot(b[1] - a[1], b[2] - a[2]))
    return s


def point_at_s(track, s_list, i, s):
    """track[i]에서 궤적을 따라 s(m) 간 점. 끝이면 마지막 점."""
    target = s_list[i] + s
    j = i
    while j + 1 < len(track) and s_list[j + 1] < target:
        j += 1
    if j + 1 >= len(track):
        return track[-1][1], track[-1][2]
    seg = s_list[j + 1] - s_list[j]
    f = 0 if seg == 0 else (target - s_list[j]) / seg
    a, b = track[j], track[j + 1]
    return a[1] + f * (b[1] - a[1]), a[2] + f * (b[2] - a[2])


def s_at_time(track, s_list, t):
    for j in range(len(track) - 1):
        if track[j][0] <= t <= track[j + 1][0]:
            dt = track[j + 1][0] - track[j][0]
            f = 0 if dt == 0 else (t - track[j][0]) / dt
            return s_list[j] + f * (s_list[j + 1] - s_list[j])
    return None


def heading_bucket(dx, dy):
    return int(((math.degrees(math.atan2(dx, dy)) + 360) % 360 + 22.5) // 45) % 8


def cell_key(route, x, y, dx, dy):
    return route, int(x // CELL), int(y // CELL), heading_bucket(dx, dy)


def main(db):
    tracks = load(db)
    # 모든 사건(구간 하나를 지난 기록, 평가할 시점)을 시각순으로 섞어 '그때까지 알던 것'만 쓰게 한다.
    passes = []   # (끝 시각, route, 칸 키들, 속도)
    evals = []    # (시각, track idx, point idx)
    for ti, (route, tr) in enumerate(tracks):
        for i, (a, b) in enumerate(zip(tr, tr[1:])):
            dt = b[0] - a[0]
            d = math.hypot(b[1] - a[1], b[2] - a[2])
            if 5 <= dt <= 60:
                dx, dy = b[1] - a[1], b[2] - a[2]
                # 이 쌍이 지나간 칸들(STEP마다)
                keys = set()
                if d < 1:   # 서 있음: 방향을 모르니 앞뒤 궤적에서 방향을 빌린다
                    k = i + 2
                    while k < len(tr) and math.hypot(tr[k][1] - a[1], tr[k][2] - a[2]) < 5:
                        k += 1
                    if k < len(tr):
                        dx, dy = tr[k][1] - a[1], tr[k][2] - a[2]
                        keys.add(cell_key(route, a[1], a[2], dx, dy))
                else:
                    n = max(1, int(d // STEP))
                    for m in range(n + 1):
                        f = m / n
                        keys.add(cell_key(route, a[1] + f * dx, a[2] + f * dy, dx, dy))
                if keys:
                    passes.append((b[0], route, tuple(keys), d / dt, None))
        for i in range(len(tr)):
            evals.append((tr[i][0], ti, i))
    events = [(p[0], 0, p) for p in passes] + [(e[0], 1, e) for e in evals]
    events.sort(key=lambda e: (e[0], e[1]))

    route_speed = {}                       # 지금 방식: 노선 EMA (enrich와 같은 규칙)
    hist = defaultdict(lambda: [0, 0.0, 0.0])  # 칸 → [n, 합, 제곱합]
    recent = {}                            # 칸 → (시각, 속도)
    s_lists = [cum(tr) for _, tr in tracks]
    results = defaultdict(lambda: defaultdict(list))   # 방법 → h → 오차들
    used = 0
    cover = defaultdict(list)
    bycov = defaultdict(list)

    def cell_speed(route, x, y, dx, dy, now, mode, prior):
        k = cell_key(route, x, y, dx, dy)
        n, sm, sq = hist[k]
        if n >= 3:
            mean = sm / n
            var = max(1.0, sq / n - mean * mean)
        else:
            mean, var = prior, 9.0
        if mode == "hist":
            return mean
        r = recent.get(k)
        if r and now - r[0] <= RECENT_SEC:
            # 1차 칼만: 평소(평균, 분산 var) + 앞 차(측정 잡음 R, 오래될수록 커짐)
            R = 4.0 * (1 + (now - r[0]) / 120)
            g = var / (var + R)
            return mean + g * (r[1] - mean)
        return mean

    def walk(route, tr, sl, i, h, now, mode, prior, k_scale):
        """궤적을 따라 STEP씩 가며 칸 속도로 시간을 쓴다. h초 동안 간 거리."""
        t_left, s = h, 0.0
        while t_left > 0:
            x0, y0 = point_at_s(tr, sl, i, s)
            x1, y1 = point_at_s(tr, sl, i, s + STEP)
            dx, dy = x1 - x0, y1 - y0
            if abs(dx) + abs(dy) < 1e-6:     # 궤적 끝
                break
            v = max(MIN_SPEED, cell_speed(route, x0, y0, dx, dy, now, mode, prior)) * k_scale
            need = STEP / v
            if need >= t_left:
                s += v * t_left
                break
            s += STEP
            t_left -= need
        return s

    for t, kind, payload in events:
        if kind == 0:
            _, route, keys, v, _ = payload
            old = route_speed.get(route)
            route_speed[route] = v if old is None else old * 0.9 + v * 0.1
            for k in keys:
                h_ = hist[k]
                h_[0] += 1; h_[1] += v; h_[2] += v * v
                recent[k] = (t, v)
            continue
        _, ti, i = payload
        route, tr = tracks[ti]
        sl = s_lists[ti]
        # 미래 궤적이 h초 넘게 있어야 정답이 있다
        for h in HS:
            s_true = s_at_time(tr, sl, tr[i][0] + h)
            if s_true is None:
                continue
            xt, yt = point_at_s(tr, sl, i, s_true - sl[i])
            stopped = tr[i][3] == 1
            prior = route_speed.get(route, 4.0)
            preds = {
                "그대로": 0.0,
                "지금(노선속도×0.6)": 0.0 if stopped else 0.6 * prior * min(h, 45),
            }
            for kk in (0.6, 0.8, 1.0):
                preds[f"구간평소×{kk}"] = 0.0 if stopped else walk(route, tr, sl, i, h, t, "hist", prior, kk)
                preds[f"구간+앞차×{kk}"] = 0.0 if stopped else walk(route, tr, sl, i, h, t, "kalman", prior, kk)
            for kk in (0.6, 0.8):
                preds[f"지금×{kk} 선버스도"] = kk * prior * min(h, 45)
            preds["구간평소×0.8 선버스도"] = walk(route, tr, sl, i, h, t, "hist", prior, 0.8)
            k0 = cell_key(route, tr[i][1], tr[i][2], *(lambda a, b: (b[0]-a[0], b[1]-a[1]))(point_at_s(tr, sl, i, 0), point_at_s(tr, sl, i, STEP)))
            cover[h].append(hist[k0][0] >= 3)
            for name in ("지금(노선속도×0.6)", "구간평소×0.8 선버스도"):
                xp, yp = point_at_s(tr, sl, i, preds[name])
                bycov[(name, hist[k0][0] >= 3)].append((t, math.hypot(xp - xt, yp - yt)))
            for name, d in preds.items():
                xp, yp = point_at_s(tr, sl, i, d)
                results[name][h].append((t, math.hypot(xp - xt, yp - yt)))
            used += 1

    print(f"CELL={CELL} 궤적 {len(tracks)}개, 평가 {used}건(나이별 합), 출발 칸에 평소 기록(3건+) 있는 비율 {sum(cover[20])/len(cover[20]):.0%}")
    # 앞 절반(시각순)은 배수 고르기용, 뒤 절반이 시험
    all_t = sorted(t for v in results["그대로"].values() for t, _ in v)
    cut = all_t[len(all_t) // 2]
    for part, keep in (("앞 절반(고르기)", lambda t: t < cut), ("뒤 절반(시험)", lambda t: t >= cut)):
        print(f"\n== {part}")
        for name in results:
            errs = [e for h in HS for t, e in results[name][h] if keep(t)]
            byh = " ".join(f"{h}s:{statistics.median([e for t, e in results[name][h] if keep(t)]):.0f}" for h in HS)
            q = statistics.quantiles(errs, n=20)
            print(f"{name:20s} n={len(errs):5d} 중앙값 {statistics.median(errs):5.0f} m  95% {q[18]:5.0f} m  평균 {statistics.mean(errs):5.0f}  ({byh})")
    _cov(bycov, cut)


def _cov(bycov, cut):
    print("\n== 뒤 절반, 출발 칸에 평소 기록이 있나 없나")
    for (name, has), v in sorted(bycov.items()):
        e = [x for t, x in v if t >= cut]
        print(f"{name:20s} 기록{'있음' if has else '없음'} n={len(e):5d} 중앙값 {statistics.median(e):4.0f} m 95% {statistics.quantiles(e, n=20)[18]:4.0f} m")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "bus_log.db")
