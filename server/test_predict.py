"""predict.py 테스트 — 노선을 따라 지금 자리 앞당기기."""
import pytest
from shapely.geometry import LineString

import predict

# 북쪽으로 1 km 갔다가 동쪽으로 1 km (미터 단위 노선 선)
LINE = LineString([(0, 0), (0, 1000), (1000, 1000)])


def test_update_speed_is_a_moving_average_of_usable_pairs():
    assert predict.update_speed(None, 100, 20) == 5.0                 # 처음 값은 그대로
    assert predict.update_speed(5.0, 0, 20) == pytest.approx(4.5)     # 서 있던 것도 섞는다(정차 포함 평균)
    assert predict.update_speed(5.0, 100, 2) == 5.0                   # 시각 차이가 너무 짧으면 버린다
    assert predict.update_speed(5.0, 100, 120) == 5.0                 # 너무 길어도 버린다


def test_ahead_distance_uses_k_and_stops_growing():
    assert predict.ahead_m(10.0, 20) == pytest.approx(predict.K * 10 * 20)
    assert predict.ahead_m(10.0, 999) == predict.ahead_m(10.0, predict.MAX_AHEAD_SEC)
    assert predict.ahead_m(None, 10) == pytest.approx(predict.K * predict.DEFAULT_SPEED * 10)


def test_track_follows_the_line_round_the_corner_and_stops_at_the_end():
    (x, y), later = predict.track(LINE, 990, 10.0, 0)
    assert (x, y) == pytest.approx((0, 990))
    # 5초 뒤: 0.6 × 10 × 5 = 30 m → 모퉁이를 돌아 동쪽으로 20 m
    assert later[0][0] == 5 and (later[0][1], later[0][2]) == pytest.approx((20, 1000))
    xs = [p[1] for p in later]
    assert xs == sorted(xs)
    end = predict.track(LINE, 1990, 10.0, 30)[0]
    assert end == pytest.approx((1000, 1000))                        # 선 끝을 넘지 않는다


def test_same_way_checks_the_bus_direction_against_the_line():
    assert predict.heading(LINE, 500) == pytest.approx(0)            # 북쪽
    assert predict.heading(LINE, 1500) == pytest.approx(90)          # 동쪽
    assert predict.same_way(LINE, 500, 10)
    assert not predict.same_way(LINE, 500, 180)                      # 반대 방향 차로의 버스 → 앞당기지 않는다
    assert not predict.same_way(LINE, 500, None)


def test_band_is_longer_ahead_and_grows_with_age():
    back, front = predict.band_m(False, 25)
    assert (back, front) == (115, 210)                               # 20~30초: 뒤 115 m, 앞 210 m
    assert front > back
    assert predict.band_m(False, 5)[1] < predict.band_m(False, 35)[1] < predict.band_m(False, 99)[1]


def test_band_of_a_stopped_bus_is_only_ahead():
    back, front = predict.band_m(True, 25)
    assert back == 0 and front == 270


def test_band_points_follow_the_line_and_are_cut_at_its_ends():
    pts = predict.band_points(LINE, 990, 40, 60)                     # 950 ~ 1050: 모퉁이를 돈다
    assert pts[0] == pytest.approx((0, 950)) and pts[-1] == pytest.approx((50, 1000))
    assert (0, 1000) in [tuple(map(round, p)) for p in pts]
    assert predict.band_points(LINE, 10, 50, 20)[0] == pytest.approx((0, 0))   # 시작점 밖으로 안 나간다
    assert predict.band_points(LINE, 2000, 0, 100) == []                      # 끝에서 앞으로는 없다


def test_band_points_do_not_go_behind_the_start():
    """달리는 버스의 띠는 받은 좌표의 자리(start)보다 뒤로 가지 않는다 (2026-12-04)."""
    pts = predict.band_points(LINE, 500, 100, 50, start=450)                 # 400 대신 450부터
    assert pts[0] == pytest.approx((0, 450)) and pts[-1] == pytest.approx((0, 550))
    assert predict.band_points(LINE, 500, 30, 50, start=450)[0] == pytest.approx((0, 470))   # 이미 앞이면 그대로


def test_band_near_the_line_end_is_not_lost():
    """앞당긴 자리가 노선 끝(2000 m)을 넘어도 받은 자리 ~ 끝의 띠는 남는다 (2026-12-04 디버깅: 끝 11 m 앞 버스의 띠가 비었다)."""
    pts = predict.band_points(LINE, 2270, 190, 250, start=1990)
    assert pts and pts[0] == pytest.approx((990, 1000)) and pts[-1] == pytest.approx((1000, 1000))
