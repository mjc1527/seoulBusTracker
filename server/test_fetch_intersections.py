from fetch_intersections import PAGE, read_existing, read_next_page, to_row, write_all, write_next_page
from signals import load_intersections


def test_to_row_keeps_id_name_and_center():
    # T Data "교차로 Map 정보"의 한 줄의 모양. 가운데 좌표는 mapCtptIntLat / mapCtptIntLot으로 온다.
    item = {"itstId": "2589", "itstNm": "숭실대정문", "mapCtptIntLat": 37.4953501, "mapCtptIntLot": 126.9566382,
            "laneWidth": 267.0, "regDt": "2026-07-09T16:31:14.000+00:00"}
    assert to_row(item) == {"itstId": "2589", "itstNm": "숭실대정문", "lat": 37.4953501, "lon": 126.9566382}
    assert to_row({"itstId": 20386, "mapCtptIntLat": 37.5, "mapCtptIntLot": 127.0})["itstNm"] == ""   # 이름이 없어도 된다
    # 번호나 좌표가 없는 줄은 쓰지 않는다.
    assert to_row({"itstNm": "이름만", "mapCtptIntLat": 37.5, "mapCtptIntLot": 127.0}) is None
    assert to_row({"itstId": "1", "itstNm": "좌표 없음", "mapCtptIntLat": None, "mapCtptIntLot": 127.0}) is None


def test_file_can_be_resumed_and_read_by_the_server(tmp_path):
    path = str(tmp_path / "signal_intersections.csv")
    assert read_existing(path) == {}   # 파일이 없으면 처음부터 받는다
    rows = {"2589": to_row({"itstId": "2589", "itstNm": "숭실대정문", "mapCtptIntLat": 37.4953501, "mapCtptIntLot": 126.9566382}),
            "10": to_row({"itstId": "10", "itstNm": "난곡우체국앞", "mapCtptIntLat": 37.4777135, "mapCtptIntLot": 126.9153603})}
    write_all(path, rows)
    # 다시 읽으면 번호로 찾을 수 있고, 거기에 더 받아 이어 쓸 수 있다.
    again = read_existing(path)
    assert set(again) == {"10", "2589"} and again["2589"]["itstNm"] == "숭실대정문"
    again["2590"] = to_row({"itstId": "2590", "itstNm": "숭실대후문", "mapCtptIntLat": 37.4950192, "mapCtptIntLot": 126.9589124})
    write_all(path, again)
    # 서버가 읽는 함수(signals.load_intersections)가 이 파일을 그대로 읽는다.
    loaded = load_intersections(path)
    assert [i.itst_id for i in loaded] == ["10", "2589", "2590"]   # 번호의 크기 순서로 쓴다
    assert (loaded[1].name, loaded[1].lat, loaded[1].lng) == ("숭실대정문", 37.4953501, 126.9566382)


def test_next_page_is_remembered_not_guessed_from_the_row_count(tmp_path):
    path = str(tmp_path / "signal_intersections.csv")
    # 첫 쪽을 받았는데 좌표가 없는 줄이 빠져서 950곳만 남았다고 하자.
    rows = {str(i): {"itstId": str(i), "itstNm": "", "lat": 37.5, "lon": 127.0} for i in range(950)}
    write_all(path, rows)
    # 줄 수로 셈하면 950 // 1000 + 1 = 1쪽을 또 받게 된다. 적어 둔 쪽 번호를 따른다.
    write_next_page(path, 2)
    assert read_next_page(path) == 2
    # 끝까지 받았으면 더 받을 쪽이 없다.
    write_next_page(path, None)
    assert read_next_page(path) is None
    # 적어 둔 것이 없는 예전 파일은 줄 수로 어림한다. 내용이 이상해도 마찬가지다.
    (tmp_path / "signal_intersections.csv.next").unlink()
    assert read_next_page(path) == 950 // PAGE + 1
    (tmp_path / "signal_intersections.csv.next").write_text("둘", encoding="utf-8")
    assert read_next_page(path) == 1
