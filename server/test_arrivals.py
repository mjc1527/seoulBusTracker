from datetime import datetime

import pytest

from arrivals import KST, Arrival, bus_times, find_stop_item, parse_arrivals
from runornot import decide, message

MADE = datetime(2026, 11, 29, 13, 22, 7, tzinfo=KST).timestamp()


def stop_row(**changes):
    """버스도착정보조회(getArrInfoByRouteAll)의 한 줄의 모양을 본떠 만든다. 값은 모두 글자로 온다.

    숭실대중문앞(순번 51)에 753번 두 대가 오고 있는 경우다.
    """
    row = {
        "stId": "119000076", "arsId": "20169", "staOrd": "51", "stNm": "숭실대중문앞",
        "arrmsg1": "7분50초후[3번째 전]", "traTime1": "470", "exps1": "414", "kals1": "568", "neus1": "478",
        "vehId1": "111033035", "plainNo1": "서울74사4577", "isLast1": "0", "sectOrd1": "48",
        "arrmsg2": "17분37초후[8번째 전]", "traTime2": "1057", "exps2": "1007",
        "vehId2": "111033543", "plainNo2": "서울74사4590", "isLast2": "0", "sectOrd2": "43",
        "mkTm": "2026-11-29 13:22:07.0", "term": "12",
    }
    row.update(changes)
    return row


def test_parse_reads_two_buses_in_order():
    first, second = parse_arrivals(stop_row())
    assert first == Arrival("111033035", 470, 3, "7분50초후[3번째 전]", False)
    assert second == Arrival("111033543", 1057, 8, "17분37초후[8번째 전]", False)


def test_parse_subtracts_the_age_of_the_prediction():
    # 20초 전에 만들어진 "470초 남음"은 지금 450초다.
    first, second = parse_arrivals(stop_row(), now=MADE + 20)
    assert (first.eta_sec, second.eta_sec) == (450, 1037)
    # 남은 시간보다 오래 지났으면 0이다. 음수가 되지 않는다.
    assert parse_arrivals(stop_row(traTime1="15"), now=MADE + 20)[0].eta_sec == 0
    # 만들어진 시각을 읽을 수 없으면 빼지 않는다.
    assert parse_arrivals(stop_row(mkTm=""), now=MADE + 20)[0].eta_sec == 470


def test_parse_drops_stale_predictions():
    # 2분 넘게 묵은 예측은 멈춘 자료로 보고 버린다.
    assert parse_arrivals(stop_row(), now=MADE + 121) == []
    assert len(parse_arrivals(stop_row(), now=MADE + 119)) == 2
    assert len(parse_arrivals(stop_row(), now=MADE + 300, max_age_sec=600)) == 2


def test_parse_skips_buses_that_are_not_on_their_way():
    # 기점에서 출발을 기다리는 버스: 차량 ID가 "0"이고 남은 시간도 0으로 온다.
    waiting = stop_row(arrmsg1="출발대기", traTime1="0", vehId1="0", arrmsg2="출발대기", traTime2="0", vehId2="0")
    assert parse_arrivals(waiting) == []
    # 회차 지점에서 기다리는 버스: 차량 ID와 남은 시간이 오지만 언제 떠날지 모른다.
    turning = stop_row(arrmsg1="회차대기", traTime1="114")
    assert [a.veh_id for a in parse_arrivals(turning)] == ["111033543"]
    assert parse_arrivals(stop_row(arrmsg1="운행종료", arrmsg2="운행종료")) == []


def test_parse_keeps_arriving_soon_and_marks_the_last_bus():
    soon = parse_arrivals(stop_row(arrmsg1="곧 도착", traTime1="5", isLast1="1"))[0]
    assert (soon.eta_sec, soon.stops_away, soon.is_last) == (5, None, True)


def test_parse_handles_broken_rows():
    assert parse_arrivals(None) == []
    assert parse_arrivals({}) == []
    assert [a.veh_id for a in parse_arrivals(stop_row(traTime1="곧"))] == ["111033543"]
    assert [a.veh_id for a in parse_arrivals(stop_row(traTime1="-3"))] == ["111033543"]
    assert [a.veh_id for a in parse_arrivals(stop_row(vehId2=None))] == ["111033035"]


def test_find_stop_item_by_id_and_sequence():
    other = stop_row(stId="119000077", arsId="20170", staOrd="52")
    items = [other, stop_row(), "글자"]
    assert find_stop_item(items, "119000076")["arsId"] == "20169"
    assert find_stop_item(items, "119000077", seq=52)["arsId"] == "20170"
    assert find_stop_item(items, "119000077", seq=51) is None   # 순번이 다르면 다른 줄이다
    assert find_stop_item(items, "000000000") is None
    assert find_stop_item([], "119000076") is None


def test_bus_times_feeds_the_verdict():
    items = [stop_row()]
    this_bus, next_bus = bus_times(items, "119000076", now=MADE + 20)
    assert (this_bus, next_bus) == (450, 1037)
    # 그대로 판정과 알리는 말에 들어간다.
    answer = decide(this_bus, {"walk": 500, "run": 300, "sprint": 200}, margin_sec=30)
    assert answer == "run"
    assert message(answer, next_bus, this_bus) == "뛰세요. 버스는 7분 뒤 도착합니다. 다음 버스는 17분 뒤 도착합니다."


def test_bus_times_tells_unknown_apart():
    # 정류소가 응답에 없거나, 오고 있는 버스가 없으면 None이다. 0초가 아니다.
    assert bus_times([stop_row()], "000000000") == (None, None)
    waiting = stop_row(arrmsg1="출발대기", vehId1="0", arrmsg2="출발대기", vehId2="0")
    assert bus_times([waiting], "119000076") == (None, None)
    only_one = stop_row(arrmsg2="출발대기", vehId2="0")
    assert bus_times([only_one], "119000076") == (470, None)
    # 버스가 오는 시간을 모르는 채로 판정을 시키면 "못 탑니다"가 아니라 오류가 난다.
    with pytest.raises(ValueError):
        decide(None, {"walk": 500, "run": 300, "sprint": 200})


def test_coming_buses_gives_the_vehicles_in_order():
    from arrivals import coming_buses

    buses = coming_buses([stop_row()], "119000076", 51)
    assert [b.veh_id for b in buses] == ["111033035", "111033543"]
    assert coming_buses([stop_row()], "999", 51) == []


def test_in_last_section_reads_the_message():
    from arrivals import coming_buses

    def first(message):
        return coming_buses([stop_row(arrmsg1=message)], "119000076", 51)[0]

    # 버스가 내 정류소의 바로 앞 구간에 들어왔는지는 안내의 말로 안다.
    assert first("곧 도착").in_last_section is True
    assert first("2분49초후[0번째 전]").in_last_section is True
    assert first("3분4초후[1번째 전]").in_last_section is False
    assert first("7분50초후[3번째 전]").in_last_section is False
    assert first("알 수 없는 안내").in_last_section is False
