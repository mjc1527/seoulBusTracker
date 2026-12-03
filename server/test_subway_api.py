"""지하철 주소(subway_api)의 계산 부분. 2026-12-02 화면 점검에서 고친 것들."""

import asyncio
from types import SimpleNamespace

import subway
import subway_api
import subway_data as sd
import trip


def test_ride_progress_without_train_counts_from_boarding(monkeypatch):
    # 탄 열차를 위치 응답에서 못 찾으면, 탄 뒤 지난 시간으로 역마다 남은 초를 어림한다 (전에는 "-"만 나왔다)
    monkeypatch.setattr(sd, "segment_sec", lambda net, line, a, b: 120.0)
    path = ["숭실대입구", "남성", "이수"]
    assert subway_api.ride_progress(None, "7", path, None, None) == [
        {"name": "남성", "etaSec": None, "estimated": True}, {"name": "이수", "etaSec": None, "estimated": True}]
    got = subway_api.ride_progress(None, "7", path, "어딘가", None, since_board=150)
    assert [g["etaSec"] for g in got] == [0, 90]          # 지난 역은 0에서 멈춘다


def test_ride_progress_with_train_ignores_since_board(monkeypatch):
    monkeypatch.setattr(sd, "segment_sec", lambda net, line, a, b: 120.0)
    got = subway_api.ride_progress(None, "7", ["숭실대입구", "남성", "이수"], "남성", "1", since_board=999)
    assert [g["etaSec"] for g in got] == [120]


def _leg():
    return trip.Leg("subway:3", "3호선", "0339", "고속터미널", 37.5, 127.0, "0340", "교대", 37.49, 127.01, "subway", "3", 1)


def _patch_transfer(monkeypatch, transfer):
    monkeypatch.setattr(subway_api, "data", lambda: SimpleNamespace(net=None, coords=None, depths=[], transfers=[transfer] if transfer else []))
    seen = {}

    def direction(ctx, leg):
        return None, None, ctx.trains[sd.normalize(leg.board_name)]

    def build(my, trains, ground, station, access):
        seen.update(my=my, ground=ground)
        return {"answer": "ok"}

    monkeypatch.setattr(trip, "subway_direction", direction)
    monkeypatch.setattr(subway, "build_answer", build)
    return seen


def test_same_station_transfer_uses_transfer_distance_not_street(monkeypatch):
    # 고속터미널 7호선 → 3호선: 역을 나갔다 들어오는 시간 대신 환승 거리로 센다
    seen = _patch_transfer(monkeypatch, sd.Transfer("7", "고속터미널", "3호선", 240.0, 240.0))

    async def no_walk(*a, **k):
        raise AssertionError("같은 역 환승에서 걷는 길을 부르면 안 된다")

    monkeypatch.setattr(subway_api.ron, "fetch_walk", no_walk)
    got = asyncio.run(subway_api.answer_for(None, _leg(), (37.5, 127.0), 0.0, exit_sec=60, trains=[],
                                            from_line="7", from_station="고속터미널"))
    assert got == {"answer": "ok"}
    assert seen["my"]["walk"] == 60 + subway.transfer_sec(240.0, "walk")
    assert seen["my"]["sprint"] == seen["my"]["run"] == 60 + subway.transfer_sec(240.0, "run")
    assert seen["ground"]["walkSource"] == "transfer" and seen["ground"]["walkM"] == 240


def test_same_station_transfer_without_distance_uses_default(monkeypatch):
    seen = _patch_transfer(monkeypatch, None)
    asyncio.run(subway_api.transfer_answer(None, _leg(), 0.0, 0.0, [], "7"))
    assert seen["my"]["walk"] == trip.SUBWAY_TRANSFER_SEC
    assert seen["my"]["run"] == trip.SUBWAY_TRANSFER_SEC * 0.6


def test_line_segments_draws_each_neighbor_pair_once():
    # 가-나-다 + 나-라 갈래. 좌표 모르는 라는 빠진다
    net = SimpleNamespace(adjacent={"7": {"가": {"나"}, "나": {"가", "다", "라"}, "다": {"나"}, "라": {"나"}}})
    where = {"가": (37.0, 127.0), "나": (37.1, 127.0), "다": (37.2, 127.0)}
    coords = SimpleNamespace(find=lambda line, name: where.get(name))
    got = subway_api.line_segments(net, coords, "7")
    assert sorted(got) == [[[37.0, 127.0], [37.1, 127.0]], [[37.1, 127.0], [37.2, 127.0]]]
    assert subway_api.line_segments(net, coords, "9") == []


def test_approach_points_follow_the_line_in_order(monkeypatch):
    monkeypatch.setattr(subway_api.subway, "line_path", lambda net, line, a, b: ["가", "나", "다"])
    where = {"가": (37.0, 127.0), "나": (37.1, 127.0), "다": (37.2, 127.0)}
    coords = SimpleNamespace(find=lambda line, name: where.get(name))
    assert subway_api.approach_points(None, coords, "7", "가", "다") == [[37.0, 127.0], [37.1, 127.0], [37.2, 127.0]]
    monkeypatch.setattr(subway_api.subway, "line_path", lambda net, line, a, b: None)
    assert subway_api.approach_points(None, coords, "7", "가", "없음") == []
