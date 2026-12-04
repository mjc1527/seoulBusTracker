"""걸으며 잡은 횡단보도 기록 받기·배우기 (crossing_log, 3단계, 2026-12-04, Fable 검토 반영)."""
import asyncio
import json

import crossing_log as cl
import signal_taps
import usage_log

DAY = 86400.0
MIDNIGHT = 1_796_050_800.0     # 2026-12-01(화) 00:00 한국 시각
KNOWN = {"06-1": (37.5, 127.0, 20.0), "06-2": (37.5001, 127.0, 20.0), "06-7": (37.5, 127.0, 15.0),
         "06-8": (37.50005, 127.00005, 15.0), **{f"06-{i}": (37.6, 127.1, 10.0) for i in range(10, 40)}}


class FakeRedis:
    """Upstash pipeline 흉내."""

    def __init__(self):
        self.kv, self.lists, self.sets = {}, {}, {}
        self.fail_lrange = False

    async def __call__(self, commands):
        out = []
        for c in commands:
            op, k = c[0], c[1]
            if op == "SET":
                if "NX" in c and k in self.kv:
                    out.append({"result": None})
                    continue
                self.kv[k] = c[2]
                out.append({"result": "OK"})
            elif op == "GET":
                out.append({"result": self.kv.get(k)})
            elif op == "EXPIRE":
                out.append({"result": 1})
            elif op == "LPUSH":
                self.lists.setdefault(k, []).insert(0, c[2])
                out.append({"result": len(self.lists[k])})
            elif op == "LTRIM":
                self.lists[k] = self.lists.get(k, [])[c[2]:c[3] + 1]
                out.append({"result": "OK"})
            elif op == "LRANGE":
                out.append({"error": "boom"} if self.fail_lrange else {"result": self.lists.get(k, [])[c[2]:c[3] + 1]})
            elif op == "SADD":
                self.sets.setdefault(k, set()).update(c[2:])
                out.append({"result": 1})
            elif op == "SREM":
                self.sets.setdefault(k, set()).difference_update(c[2:])
                out.append({"result": 1})
            elif op == "SCARD":
                out.append({"result": len(self.sets.get(k, set()))})
            elif op == "SRANDMEMBER":
                out.append({"result": sorted(self.sets.get(k, set()))[: c[2]]})
        return out


def _setup(monkeypatch, now, issued=None):
    r = FakeRedis()
    monkeypatch.setattr(cl, "_redis", r)
    exp = (now - 600 if issued is None else issued) + cl.TICKET_SEC
    monkeypatch.setattr(cl, "read_ticket", lambda t: {"id": t, "exp": exp} if t else None)
    monkeypatch.setattr(cl.time, "time", lambda: now)
    monkeypatch.setattr(cl, "_last_refresh", 0.0)
    monkeypatch.setattr(cl, "_crosswalk_points", lambda: KNOWN)
    monkeypatch.setattr(usage_log, "_sign_key", lambda: b"test-key")
    return r


def _sig(key, made):
    return usage_log.sign_crossing(key, now=made)


def test_clean_event_keeps_only_sane_values(monkeypatch):
    now = MIDNIGHT + 8 * 3600
    monkeypatch.setattr(usage_log, "_sign_key", lambda: b"test-key")
    ok = cl.CrossingEvent(key="06-1", ageSec=60, kind="start", waitSec=31.4, sig=_sig("06-1", now - 20))
    assert cl.clean_event(ok, now, KNOWN) == {"at": now - 60, "k": "start", "w": 31}
    # 안내 중 길을 다시 구해 서명이 기록보다 나중에 새로 나와도 받는다 (2차 검토: 표 바뀜으로 절반이 버려지던 것)
    assert cl.clean_event(ok.model_copy(update={"sig": _sig("06-1", now - 1)}), now, KNOWN) is not None
    assert cl.clean_event(ok.model_copy(update={"kind": "jump"}), now, KNOWN) is None
    assert cl.clean_event(ok.model_copy(update={"key": "06-999"}), now, KNOWN) is None            # 자료에 없는 번호
    assert cl.clean_event(ok.model_copy(update={"key": "06-2"}), now, KNOWN) is None              # 서명은 06-1 것
    assert cl.clean_event(ok.model_copy(update={"sig": None}), now, KNOWN) is None                # 서명 없음
    assert cl.clean_event(ok.model_copy(update={"ageSec": 3600}), now, KNOWN) is None             # 서명 훨씬 전의 시각
    assert cl.clean_event(ok.model_copy(update={"ageSec": -60}), now, KNOWN) is None              # 앞날
    assert cl.clean_event(ok.model_copy(update={"waitSec": 999}), now, KNOWN) == {"at": now - 60, "k": "start"}


def test_take_stores_once_per_ticket_and_caps_crossings(monkeypatch):
    now = MIDNIGHT + 8 * 3600
    r = _setup(monkeypatch, now)
    ev = lambda key, kind="start": cl.CrossingEvent(key=key, ageSec=30, kind=kind, sig=_sig(key, now - 10))
    asyncio.run(cl.take(cl.CrossingEvents(ticket="T1", events=[ev("06-1"), ev("06-1"), ev("06-2", "pass")])))
    assert len(r.lists["cw:06-1"]) == 1 and len(r.lists["cw:06-2"]) == 1
    assert r.sets["cw:changed"] == {"06-1", "06-2"}
    assert not any("06-1" in k for k in r.kv)                       # 중복 막는 키에 번호가 그대로 남지 않는다
    asyncio.run(cl.take(cl.CrossingEvents(ticket=None, events=[ev("06-1")])))   # 표 없음
    assert len(r.lists["cw:06-1"]) == 1
    # 한 표로 아무 번호에나: MAX_KEYS_PER_TICKET곳까지만
    asyncio.run(cl.take(cl.CrossingEvents(ticket="T2", events=[ev(f"06-{i}") for i in range(10, 30)])))
    assert sum(1 for i in range(10, 30) if f"cw:06-{i}" in r.lists) == cl.MAX_KEYS_PER_TICKET


def _put_starts(r, key, phase, cycle, days, hour=8.0):
    for day in days:
        n = int((hour * 3600 - phase) // cycle) + 1 + day * 3
        green_on = MIDNIGHT + day * DAY + phase + n * cycle
        r.lists.setdefault(f"cw:{key}", []).append(json.dumps({"at": round(green_on + cl.REACTION_SEC), "k": "start"}))
    r.sets.setdefault("cw:keys", set()).add(key)
    r.sets.setdefault("cw:changed", set()).add(key)


def _neighbor(monkeypatch, cycle=140.0):
    monkeypatch.setattr(cl, "_neighbor_data", lambda: ({"x": (37.5, 127.0)}, {}))
    import build_signal_taps
    monkeypatch.setattr(build_signal_taps, "neighbor_cycle", lambda *a: cycle)


def test_learns_from_three_walks_on_different_days_and_uses_only_its_own_number(monkeypatch):
    now = MIDNIGHT + 3 * DAY + 9 * 3600
    r = _setup(monkeypatch, now)
    _neighbor(monkeypatch)
    _put_starts(r, "06-7", 30.0, 140, days=(0, 1))
    asyncio.run(cl.refresh(now))
    f = json.loads(r.kv["cwfit"])["byKey"]["06-7"]["fits"]["weekday"]["1"]
    assert not f["usable"]                                   # 걸음 기록 2개로는 이웃 주기가 있어도 안 쓴다
    assert signal_taps.lookup("06-7", 37.5, 127.0) is None
    _put_starts(r, "06-7", 30.0, 140, days=(2,))
    monkeypatch.setattr(cl, "_last_refresh", 0.0)
    r.kv.pop("cwlearn:lock")                                 # 잠금은 120초 뒤 풀린다 (흉내에는 만료가 없다)
    asyncio.run(cl.refresh(now + cl.LEARN_EVERY_SEC))
    f = json.loads(r.kv["cwfit"])["byKey"]["06-7"]["fits"]["weekday"]["1"]
    assert f["usable"] and f["cycle"] == 140 and r.sets["cw:changed"] == set()
    assert signal_taps.lookup("06-7", 37.5, 127.0) == "06-7"
    # 바로 옆(직각) 횡단보도 06-8은 배운 것이 없다: 06-7을 빌려 쓰지 않는다
    assert signal_taps.lookup("06-8", 37.50005, 127.00005) is None
    at = MIDNIGHT + 3 * DAY + 8 * 3600                       # 금요일 아침
    pos = (at - MIDNIGHT - 3 * DAY - 30.0) % 140
    assert signal_taps.light("06-7", at)["green"] == (pos < f["green"])


def test_a_failed_read_does_not_wipe_what_was_learned(monkeypatch):
    now = MIDNIGHT + 3 * DAY + 9 * 3600
    r = _setup(monkeypatch, now)
    _neighbor(monkeypatch)
    _put_starts(r, "06-7", 30.0, 140, days=(0, 1, 2))
    asyncio.run(cl.learn())
    before = r.kv["cwfit"]
    r.sets["cw:changed"] = {"06-7"}
    r.fail_lrange = True
    assert asyncio.run(cl.learn()) is None
    assert r.kv["cwfit"] == before and r.sets["cw:changed"] == {"06-7"}


def test_old_records_are_not_used(monkeypatch):
    now = MIDNIGHT + 3 * DAY + 9 * 3600
    r = _setup(monkeypatch, now)
    _neighbor(monkeypatch)
    _put_starts(r, "06-7", 30.0, 140, days=(0, 1, 2))
    out = cl.fit_rows({"06-7": [json.loads(x) for x in r.lists["cw:06-7"]]}, now=now + (cl.FRESH_DAYS + 5) * DAY)
    assert out == {}


def test_a_fit_without_new_records_for_long_is_dropped(monkeypatch):
    now = MIDNIGHT + 3 * DAY + 9 * 3600
    r = _setup(monkeypatch, now)
    _neighbor(monkeypatch)
    _put_starts(r, "06-7", 30.0, 140, days=(0, 1, 2))
    out = asyncio.run(cl.learn())
    assert "06-7" in out["byKey"]
    monkeypatch.setattr(cl.time, "time", lambda: now + (cl.FRESH_DAYS + 1) * DAY)   # 그 뒤로 기록이 오지 않았다
    assert "06-7" not in asyncio.run(cl.learn())["byKey"]


def test_refresh_without_store_does_nothing(monkeypatch):
    async def none(commands):
        return None
    monkeypatch.setattr(cl, "_redis", none)
    monkeypatch.setattr(cl, "_last_refresh", 0.0)
    asyncio.run(cl.refresh(MIDNIGHT))
    assert signal_taps.lookup("06-7", 37.5, 127.0) is None


def test_remembered_walk_marks_get_a_fresh_signature(monkeypatch):
    """걷는 구간은 6시간 기억하지만 서명은 4시간만 통한다: 내보낼 때 다시 서명한다 (3차 검토 S1)."""
    import walkroute
    monkeypatch.setattr(usage_log, "_sign_key", lambda: b"test-key")
    old = [{"cwKey": "06-1", "cwSig": usage_log.sign_crossing("06-1", now=0)}, {"cwKey": None, "kind": "free"}]
    new = walkroute.fresh_signs(old)
    assert usage_log.read_crossing_sig("06-1", new[0]["cwSig"]) is not None
    assert usage_log.read_crossing_sig("06-1", old[0]["cwSig"]) is None and new[1] == old[1]
