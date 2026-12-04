"""익명 사용 기록 (usage_log.py) — 표에 맞는 것만 받고, 저장소가 없으면 버리고, 열쇠 없이는 못 본다."""
import json

from fastapi.testclient import TestClient

import usage_log


def test_clean_keeps_only_table_fields():
    got = usage_log.clean("judge", {"said": "run", "last": "walk", "slackSec": 31.234, "caught": True, "mode": "bus",
                                     "lat": 37.5, "lng": 127.0})
    assert got == {"said": "run", "last": "walk", "slackSec": 31.23, "caught": True, "mode": "bus"}


def test_clean_drops_bad_values():
    assert usage_log.clean("judge", {"said": "fly", "caught": "yes", "slackSec": 99999}) is None
    assert usage_log.clean("speed", {"walk": float("nan"), "run": True}) is None
    assert usage_log.clean("nope", {"a": 1}) is None
    assert usage_log.clean("exit", {"sec": 95}) == {"sec": 95.0}


def test_summary_and_judge_rate():
    rows = [{"said": "run", "last": "run", "slackSec": 30, "caught": True},
            {"said": "run", "last": "run", "slackSec": 4, "caught": False},
            {"said": "unlikely", "last": "unlikely", "caught": False}]
    s = usage_log.summarize("judge", rows)
    assert s["right"] == {"n": 3, "right": 2, "rate": 0.667, "missed": 1, "missedSlackSec": [4]}
    assert s["caught"] == {"True": 1, "False": 2}
    assert s["slackSec"]["n"] == 2


def _client(monkeypatch, store):
    import main

    monkeypatch.setenv("KV_REST_API_URL", "https://example.upstash.io")
    monkeypatch.setenv("KV_REST_API_TOKEN", "token")

    async def fake(commands):
        for cmd in commands:
            if cmd[0] == "LPUSH":
                store.setdefault(cmd[1], []).insert(0, cmd[2])
            elif cmd[0] == "LRANGE":
                return [{"result": store.get(cmd[1], [])[cmd[2]:cmd[3] + 1]}]
            elif cmd[0] == "SET":
                if cmd[1] in store:
                    return [{"result": None}]
                store[cmd[1]] = cmd[2]
                return [{"result": "OK"}]
        return [{"result": 1}]

    monkeypatch.setattr(usage_log, "_redis", fake)
    return TestClient(main.app, base_url="http://localhost")


def test_post_then_show(monkeypatch):
    store = {}
    monkeypatch.setenv("COLLECT_ADMIN_KEY", "secret")
    with _client(monkeypatch, store) as c:
        t = usage_log.make_ticket("walk", 40, "bus")
        assert c.post("/api/events", json={"kind": "exit", "data": {"sec": 80, "lat": 1}, "ticket": t}).status_code == 204
        assert c.post("/api/events", json={"kind": "bogus", "data": {}}).status_code == 204
        row = json.loads(store["ev:exit"][0])
        assert row["sec"] == 80.0 and "lat" not in row and row["t"] % 60 == 0
        assert c.get("/api/events/exit").status_code == 404
        assert c.get("/api/events/exit", headers={"X-Admin-Key": "wrong"}).status_code == 404
        got = c.get("/api/events/exit", headers={"X-Admin-Key": "secret"}).json()
        assert got["count"] == 1 and got["summary"]["sec"]["median"] == 80.0


def test_no_admin_key_means_no_view(monkeypatch):
    monkeypatch.delenv("COLLECT_ADMIN_KEY", raising=False)
    with _client(monkeypatch, {}) as c:
        assert c.get("/api/events/judge", headers={"X-Admin-Key": ""}).status_code == 404


def test_no_store_is_quiet(monkeypatch):
    import asyncio
    for k in ("KV_REST_API_URL", "KV_REST_API_TOKEN", "UPSTASH_REDIS_REST_URL", "UPSTASH_REDIS_REST_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    assert asyncio.run(usage_log._redis([["PING"]])) is None


def test_without_ticket_nothing_is_kept(monkeypatch):
    store = {}
    with _client(monkeypatch, store) as c:
        c.post("/api/events", json={"kind": "exit", "data": {"sec": 80}})
        c.post("/api/events", json={"kind": "exit", "data": {"sec": 80}, "ticket": "abc.def"})
        good = usage_log.make_ticket("walk", 40, "bus")
        forged = good.split(".")[0] + "." + usage_log._b64(b"x" * 32)
        c.post("/api/events", json={"kind": "exit", "data": {"sec": 80}, "ticket": forged})
    assert "ev:exit" not in store


def test_ticket_once_per_kind(monkeypatch):
    store = {}
    with _client(monkeypatch, store) as c:
        t = usage_log.make_ticket("run", 25, "bus")
        for _ in range(3):
            c.post("/api/events", json={"kind": "exit", "data": {"sec": 80}, "ticket": t})
        c.post("/api/events", json={"kind": "board", "data": {"awayM": 30}, "ticket": t})
    assert len(store["ev:exit"]) == 1 and len(store["ev:board"]) == 1


def test_judge_takes_server_values_not_client(monkeypatch):
    store = {}
    with _client(monkeypatch, store) as c:
        t = usage_log.make_ticket("run", 25, "bus")
        last = usage_log.make_ticket("walk", 70, "bus")
        c.post("/api/events", json={"kind": "judge", "ticket": t, "lastTicket": last,
                                     "data": {"said": "walk", "slackSec": 999, "caught": True, "mode": "subway"}})
    row = json.loads(store["ev:judge"][0])
    assert row["said"] == "run" and row["slackSec"] == 25 and row["mode"] == "bus" and row["last"] == "walk"
    assert row["caught"] is True


def test_expired_ticket(monkeypatch):
    monkeypatch.setenv("KV_REST_API_URL", "https://example.upstash.io")
    monkeypatch.setenv("KV_REST_API_TOKEN", "token")
    t = usage_log.make_ticket("walk", 10, "bus", now=0)
    assert usage_log.read_ticket(t) is None
    assert usage_log.read_ticket(usage_log.make_ticket("walk", 10, "bus"))["said"] == "walk"


def test_stamp_front_slack_per_bus(monkeypatch):
    monkeypatch.setenv("KV_REST_API_URL", "https://example.upstash.io")
    monkeypatch.setenv("KV_REST_API_TOKEN", "token")
    front = {"mode": "bus", "options": [{"answer": "run", "busEtaSec": 200, "first": {"mySec": {"run": 150}}},
                                        {"answer": "miss", "busEtaSec": 50, "first": {"mySec": {"run": 150}}}]}
    usage_log.stamp_front(front)
    a, b = (usage_log.read_ticket(o["ticket"]) for o in front["options"])
    assert a["slackSec"] == 50 and a["said"] == "run" and b["said"] == "miss" and "slackSec" not in b


def test_no_store_no_ticket(monkeypatch):
    for k in ("KV_REST_API_URL", "KV_REST_API_TOKEN", "UPSTASH_REDIS_REST_URL", "UPSTASH_REDIS_REST_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    assert "ticket" not in usage_log.stamp({"answer": "walk", "busEtaSec": 100, "mySec": {"walk": 50}})
