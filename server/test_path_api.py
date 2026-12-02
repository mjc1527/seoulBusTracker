"""GET /api/path/{노선ID} — 노선의 경로를 내주는 주소의 테스트.

main.py는 불러올 때 SEOUL_BUS_KEY가 없으면 멈춘다. 테스트에서는 가짜 값을 넣어 둔다.
서울시 API는 부르지 않는다. 경로를 받는 함수(get_line)를 지어낸 선으로 바꿔 끼운다.
"""
import os

os.environ.setdefault("SEOUL_BUS_KEY", "test-key")  # 진짜 키가 이미 있으면 그대로 둔다. 어차피 부르지 않는다
os.environ["DB_PATH"] = ""      # 기록 파일을 만들지 않는다
os.environ["COUNTDOWN"] = "0"   # 터미널의 "다음 호출까지 N초" 줄을 끈다

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from shapely.geometry import LineString  # noqa: E402

import main  # noqa: E402

ROUTE = "100100118"
# 지어낸 경로: 숭실대 근처의 세 점 (위도, 경도). 서버 안에서는 미터 단위의 선으로 갖고 있다.
POINTS = [(37.4963, 126.9575), (37.4958, 126.9571), (37.4952, 126.9571)]
LINE = LineString([main.to_m(lng, lat) for lat, lng in POINTS])


@pytest.fixture
def client(monkeypatch):
    main._hits.clear()  # 요청 횟수 제한이 앞의 테스트에서 이어지지 않게 한다
    monkeypatch.setattr(main, "ALLOWED_ROUTES", set())

    async def fake_line(route_id):
        return LINE if route_id == ROUTE else None

    monkeypatch.setattr(main, "get_line", fake_line)
    # 서버는 localhost로 들어온 요청만 받는다(ALLOWED_HOSTS). 테스트도 그 주소로 부른다.
    return TestClient(main.app, base_url="http://localhost")


def test_path_returns_lat_lng_pairs_in_order(client):
    got = client.get(f"/api/path/{ROUTE}")
    assert got.status_code == 200
    body = got.json()
    assert body["routeId"] == ROUTE
    assert len(body["path"]) == 3
    # 미터로 바꿨다가 되돌린 값이다. 소수 6자리(약 0.1 m)까지 처음 값과 같아야 한다.
    for (lat, lng), (want_lat, want_lng) in zip(body["path"], POINTS):
        assert lat == pytest.approx(want_lat, abs=2e-6)
        assert lng == pytest.approx(want_lng, abs=2e-6)


def test_path_can_be_cached_by_the_browser(client):
    assert "max-age=3600" in client.get(f"/api/path/{ROUTE}").headers["Cache-Control"]


def test_path_rejects_a_route_id_that_is_not_nine_digits(client):
    assert client.get("/api/path/753").status_code == 400
    assert client.get("/api/path/10010011a").status_code == 400


def test_path_respects_allowed_routes(client, monkeypatch):
    monkeypatch.setattr(main, "ALLOWED_ROUTES", {"100100999"})
    assert client.get(f"/api/path/{ROUTE}").status_code == 403


def test_path_is_502_when_the_route_path_is_unavailable(client):
    # 서울시 API가 경로를 주지 않았을 때(get_line이 None). 화면은 선을 그리지 않을 뿐 버스는 계속 보여 준다.
    assert client.get("/api/path/100100555").status_code == 502
