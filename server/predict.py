"""버스의 "지금 자리" 어림 — 서울시 좌표는 받을 때 이미 약 17초 전 것이라, 노선을 따라 조금 앞당긴다.

API를 더 부르지 않는다. 이미 받은 좌표와 노선 선만 쓴다.

    지금 자리 = 노선 위 마지막 좌표에서 노선 진행 방향으로  K × 노선 속도 × min(지난 초, MAX_AHEAD_SEC)  만큼

노선 속도는 그 노선 버스들이 최근 달린 속도(정류소·신호에 선 시간 포함)의 지수 이동 평균이다.
K를 1보다 작게 두는 까닭: 버스가 언제 설지(정류소·신호) 모르니 다 믿으면 지나쳐 버린다.
2026-11-28 ~ 12-03 bus_log.db(버스 699대)로 비교했을 때(실제 위치 = 서울시 좌표를 시각으로 이은 선):
    지금까지(15초 미끄러짐)  화면과 실제의 거리 중앙값 124 m, 95% 341 m
    받은 좌표 그대로          90 m, 290 m
    이 방식 K = 0.6           73 m, 250 m   (K 0.4 ~ 0.8 모두 70 ~ 78 m, 0.6이 평균이 가장 작았다)
"""
import math

K = 0.6                  # 노선 속도 가운데 앞당길 몫
MAX_AHEAD_SEC = 45.0     # 이보다 오래된 좌표는 더 앞당기지 않는다(그 뒤로는 알 수 없다)
DEFAULT_SPEED = 4.0      # 노선 속도를 아직 모를 때(m/s, 정차 포함 시내버스 평균 정도)
SPEED_ALPHA = 0.1        # 이동 평균에 새 값을 섞는 몫
SPEED_MIN_DT, SPEED_MAX_DT = 5.0, 60.0  # 두 좌표의 시각 차이가 이 안일 때만 속도를 잰다
AHEAD_SEC = (5, 10, 15, 20, 25, 30, 35)  # 화면에 넘겨 줄 앞날의 자리. 다시 받는 간격(20초, 여러 노선이면 30초)보다 길게


def update_speed(old: float | None, moved_m: float, dt_sec: float) -> float | None:
    """노선 속도(m/s)의 이동 평균을 새 관측 하나로 갱신한다. 쓸 수 없는 관측이면 그대로 둔다."""
    if not (SPEED_MIN_DT <= dt_sec <= SPEED_MAX_DT) or not math.isfinite(moved_m) or moved_m < 0:
        return old
    speed = moved_m / dt_sec
    return speed if old is None else old * (1 - SPEED_ALPHA) + speed * SPEED_ALPHA


def ahead_m(speed: float | None, age_sec: float) -> float:
    """좌표가 찍힌 뒤 age_sec초 지났을 때 노선을 따라 앞당길 거리(m)."""
    v = DEFAULT_SPEED if speed is None else speed
    return K * v * min(max(0.0, age_sec), MAX_AHEAD_SEC)


def along(line, measure: float, dist: float) -> tuple[float, float]:
    """노선 선(shapely LineString, 미터 단위)의 measure 지점에서 진행 방향으로 dist만큼 간 점 (x, y). 끝을 넘지 않는다."""
    q = line.interpolate(min(line.length, max(0.0, measure + dist)))
    return q.x, q.y


def heading(line, measure: float, step: float = 10.0) -> float | None:
    """노선 선의 measure 지점에서 진행 방향(북쪽 0도, 시계 방향). 선 끝이라 잴 수 없으면 None."""
    a = line.interpolate(max(0.0, min(line.length, measure)))
    b = line.interpolate(max(0.0, min(line.length, measure + step)))
    if a.distance(b) < 1e-6:
        return None
    return (math.degrees(math.atan2(b.x - a.x, b.y - a.y)) + 360) % 360


def same_way(line, measure: float, bearing: float | None) -> bool:
    """버스가 달린 방향(bearing)이 노선 선의 진행 방향과 맞는가 (90도 안).

    가는 길과 오는 길이 같은 도로를 지나는 노선에서는 가장 가까운 점이 반대 방향 쪽 선 위일 수 있다.
    그때 노선을 따라 앞당기면 버스가 뒤로 가므로, 방향이 안 맞으면 앞당기지 않는다."""
    if bearing is None:
        return False
    h = heading(line, measure)
    if h is None:
        return False
    diff = abs((h - bearing + 180) % 360 - 180)
    return diff <= 90


# 예측 구간(띠): 실제 버스가 10번 중 9번 들어오는 노선 위 범위. 좌표가 오래될수록 길다.
# 2026-11-28 ~ 12-03 bus_log.db로 쟀다 — 진행 방향으로 잰 "실제 − 예측"의 5% ~ 95%.
#   달리는 버스: 예측은 조금 덜 가는 편이라 앞으로 더 길다.
#   서 있는 버스: 20 m 넘게 뒤로 간 경우가 3% 이하라 앞쪽으로만 그린다(받은 자리 ~ 앞 n m).
# (좌표 나이 상한, 뒤 m, 앞 m)
BAND_MOVING = ((10, 45, 110), (20, 75, 160), (30, 115, 210), (40, 190, 250), (math.inf, 270, 285))
BAND_STOPPED = ((10, 0, 170), (20, 0, 235), (30, 0, 270), (40, 0, 285), (math.inf, 0, 305))
BAND_SEC = (0, 10, 20, 30)  # 띠를 이 초마다 다시 정해 준다(지도는 20초, 여러 노선이면 30초마다 다시 받는다)


def band_m(stopped: bool, age_sec: float) -> tuple[float, float]:
    """(뒤 m, 앞 m). 좌표가 찍힌 뒤 age_sec초 지났을 때."""
    for top, back, front in (BAND_STOPPED if stopped else BAND_MOVING):
        if age_sec < top:
            return back, front
    return BAND_MOVING[-1][1:]  # 닿지 않는다(마지막 상한이 무한대)


def band_points(line, center: float, back: float, front: float, start: float = 0.0) -> list[tuple[float, float]]:
    """노선 선 위 center − back ~ center + front 구간의 점들 (x, y). 선 끝에서 잘린다.

    start보다 뒤로는 그리지 않는다. 달리는 버스는 start에 받은 좌표의 자리를 준다 —
    버스는 마지막으로 받은 자리에서 뒤로 가지 않으니, 띠도 거기서 시작한다 (2026-12-04)."""
    from shapely.ops import substring

    center = min(max(0.0, center), line.length)   # 앞당긴 자리가 노선 끝을 넘으면 끝에 둔다(넘은 채로 재면 띠가 통째로 사라진다)
    a = max(0.0, start, center - back)
    b = min(line.length, center + front)
    if b - a < 1:
        return []
    return list(substring(line, a, b).coords)


def track(line, measure: float, speed: float | None, age_sec: float) -> tuple[tuple[float, float], list]:
    """(지금 자리 (x, y), [(지금부터 초, x, y), ...]). 앞날의 자리는 AHEAD_SEC마다."""
    now = along(line, measure, ahead_m(speed, age_sec))
    later = [(s, *along(line, measure, ahead_m(speed, age_sec + s))) for s in AHEAD_SEC]
    return now, later
