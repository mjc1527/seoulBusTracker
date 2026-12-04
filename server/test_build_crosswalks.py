import pytest

from build_crosswalks import merge, tm5186_to_wgs84


def test_tm5186_to_wgs84_puts_the_origin_and_a_seoul_point_in_place():
    assert tm5186_to_wgs84(200000.0, 600000.0) == pytest.approx((38.0, 127.0), abs=1e-9)
    # 서울시 횡단보도 자료 첫 줄 (강남구 한미은행양재): 양재역 둘레
    lat, lng = tm5186_to_wgs84(202870.870397, 543092.856836)
    assert lat == pytest.approx(37.48728, abs=1e-5) and lng == pytest.approx(127.03246, abs=1e-5)


def test_merge_keeps_national_rows_and_adds_seoul_rows_that_are_not_duplicates():
    national = [{"횡단보도관리번호": "A", "위도": "37.5", "경도": "127.0", "보행자신호등유무": "Y", "녹색신호시간": "20",
                 "적색신호시간": "60"}]
    seoul = [
        {"횡단보도관리번호": "서울1", "위도": "37.50003", "경도": "127.0", "보행자신호등유무": "Y", "자료": "서울시"},  # 3 m: 같은 것
        {"횡단보도관리번호": "서울2", "위도": "37.501", "경도": "127.0", "보행자신호등유무": "N", "자료": "서울시"},    # 110 m
    ]
    got = merge(national, seoul)
    assert [r["횡단보도관리번호"] for r in got] == ["A", "서울2"]
    assert got[0]["자료"] == "전국" and got[0]["녹색신호시간"] == "20"
