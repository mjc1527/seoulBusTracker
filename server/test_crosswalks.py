import csv

import pytest

from crosswalks import CrosswalkInfo, load_crosswalks, to_crosswalk
from runornot import Signal, time_to_stop

# 전국횡단보도표준데이터에서 숭실대중문앞 정류소 근처의 실제 줄을 가져왔다. (2026-11-29에 확인)
# 계산에 쓰는 칸만 남겼다.
HEADER = ["시도명", "시군구명", "소재지도로명주소", "소재지지번주소", "횡단보도관리번호", "위도", "경도",
          "횡단보도연장", "보행자신호등유무", "녹색신호시간", "적색신호시간"]
ROWS = [
    ["서울특별시", "동작구", "서울특별시 동작구 사당로 22", "", "06-0000006277", "37.4951109", "126.9568675", "7.6", "Y", "22", "34"],
    ["서울특별시", "동작구", "서울특별시 동작구 사당로 22", "", "06-0000037586", "37.4951109", "126.9568992", "8.8", "N", "", ""],
    ["서울특별시", "동작구", "서울특별시 동작구 상도로 378", "", "06-0000006271", "37.49581433", "126.9540602", "29.5", "Y", "37", "100"],
    ["부산광역시", "해운대구", "", "부산광역시 해운대구 우동 1", "26-0000000001", "35.1631", "129.1635", "12", "Y", "30", "90"],
    ["서울특별시", "동작구", "좌표가 없는 줄", "", "06-0000000000", "", "", "5", "N", "", ""],
    ["서울특별시", "동작구", "좌표가 범위 밖인 줄", "", "06-0000000001", "137.5", "126.95", "5", "N", "", ""],
]
STOP = (37.49515, 126.957055)  # 숭실대중문앞 (20169)


def write_csv(path, encoding):
    with open(path, "w", encoding=encoding, newline="") as f:
        writer = csv.writer(f)
        writer.writerow(HEADER)
        writer.writerows(ROWS)
    return str(path)


@pytest.mark.parametrize("encoding", ["cp949", "utf-8-sig", "utf-8"])
def test_load_crosswalks_reads_both_encodings(tmp_path, encoding):
    # 공공데이터포털의 파일은 cp949다. 다시 저장해서 UTF-8이 된 파일도 읽는다.
    crosswalks = load_crosswalks(write_csv(tmp_path / "xw.csv", encoding))
    assert len(crosswalks) == 4  # 좌표가 없거나 범위 밖인 두 줄은 건너뛴다
    first = crosswalks[0]
    assert first.crosswalk_id == "06-0000006277"
    assert first.address == "서울특별시 동작구 사당로 22"
    assert (first.lat, first.lng) == (37.4951109, 126.9568675)
    assert (first.length_m, first.has_signal, first.green_sec, first.red_sec) == (7.6, True, 22, 34)


def test_load_crosswalks_no_signal_has_no_times_and_falls_back_to_lot_address(tmp_path):
    crosswalks = load_crosswalks(write_csv(tmp_path / "xw.csv", "cp949"))
    no_signal = crosswalks[1]
    assert (no_signal.has_signal, no_signal.green_sec, no_signal.red_sec) == (False, None, None)
    assert crosswalks[3].address == "부산광역시 해운대구 우동 1"  # 도로명주소가 비어 있으면 지번주소


def test_load_crosswalks_keeps_only_nearby(tmp_path):
    path = write_csv(tmp_path / "xw.csv", "cp949")
    # 정류소에서 100 m 안에는 사당로 22의 두 곳만 있다. 상도로 378은 약 274 m 떨어져 있다.
    assert [c.crosswalk_id for c in load_crosswalks(path, near=STOP, radius_m=100)] == ["06-0000006277", "06-0000037586"]
    assert len(load_crosswalks(path, near=STOP, radius_m=300)) == 3


def test_load_crosswalks_rejects_a_different_file(tmp_path):
    # 필요한 칸이 없는 파일은 횡단보도 자료가 아니다. 빈 목록을 돌려주면 "횡단보도가 없다"로 잘못 읽힌다.
    path = tmp_path / "other.csv"
    path.write_text("이름,주소\n가,나\n", encoding="utf-8")
    with pytest.raises(ValueError, match="위도"):
        load_crosswalks(str(path))


def test_load_crosswalks_empty_file_is_an_empty_list(tmp_path):
    # 제목 줄만 있는 파일은 횡단보도가 0곳인 자료다.
    path = tmp_path / "empty.csv"
    path.write_text(",".join(HEADER) + "\n", encoding="utf-8")
    assert load_crosswalks(str(path)) == []


def test_to_crosswalk_feeds_time_to_stop():
    info = CrosswalkInfo("06-0000006277", "사당로 22", 37.4951109, 126.9568675, 7.6, True, 22, 34)
    # 실시간 신호가 없으면 0초 ~ 빨강 34초 + 뛰어서 건너는 시간(7.6 m ÷ 2.2 m/s)을 더한다.
    low, high = time_to_stop(240, 1.2, crosswalks=[to_crosswalk(info, at_m=120)])
    assert low == 200
    assert high == pytest.approx(200 + 34 + 7.6 / 2.2)
    # 실시간 신호를 주면 그대로 실린다.
    signal = Signal(0, False, 20)
    assert to_crosswalk(info, at_m=120, signal=signal).signal == signal


def test_to_crosswalk_returns_none_when_there_is_nothing_to_wait_for():
    no_signal = CrosswalkInfo("06-0000037586", "사당로 22", 37.4951109, 126.9568992, 8.8, False, None, None)
    assert to_crosswalk(no_signal, at_m=120) is None
    # 신호등은 있는데 시간이 비어 있거나 0이면 계산할 수 없다.
    assert to_crosswalk(CrosswalkInfo("x", "", 37.5, 127.0, 5.0, True, None, 34), at_m=10) is None
    assert to_crosswalk(CrosswalkInfo("x", "", 37.5, 127.0, 5.0, True, 0, 34), at_m=10) is None
