import json

from collect import save_line, summary


def test_summary_counts_buses():
    assert summary({"buses": [{}, {}, {}], "stale": False}, None) == "버스 3대"


def test_summary_marks_stale_data():
    # 서버가 오래된 데이터를 대신 내준 경우를 표시한다.
    assert summary({"buses": [{}], "stale": True}, None) == "버스 1대 (오래된 데이터)"


def test_summary_shows_error():
    assert summary(None, "서버 오류 503") == "서버 오류 503"


def test_save_line_appends_one_json_line_per_call(tmp_path):
    # 두 번 저장하면 두 줄이 되고, 앞의 줄은 그대로 남는다. 한글도 그대로 저장된다.
    path = tmp_path / "responses.jsonl"
    first = {"routeId": "100100118", "buses": [{"vehId": "1", "plate": "서울74사1234", "nextStId": "111001109"}]}
    save_line(str(path), 1000.5, first, None)
    save_line(str(path), 1015.5, None, "실패: URLError")

    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0]) == {"t": 1000.5, "data": first}
    assert json.loads(lines[1]) == {"t": 1015.5, "error": "실패: URLError"}
    assert "서울74사1234" in lines[0]
