"""걸으며 잡은 횡단보도 기록 받기·배우기 (crossing_log, 3단계, 2026-12-04, Fable 검토 반영)."""
import asyncio
import json

import crossing_log as cl
import signal_taps
import usage_log

DAY = 86400.0
MIDNIGHT = 1_796_050_800.0     # 2026-12-01(화) 00:00 한국 시각
KNOWN = {"06-1@37.5000,127.0000": (37.5, 127.0, 20.0), "06-2@37.5000,127.0000": (37.5001, 127.0, 20.0), "06-7@37.5000,127.0000": (37.5, 127.0, 15.0),
         "06-8@37.5000,127.0000": (37.50005, 127.00005, 15.0), **{f"06-{i}@37.6000,127.1000": (37.6, 127.1, 10.0) for i in range(10, 40)}}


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
            elif op == "DEL":
                self.kv.pop(k, None)
                out.append({"result": 1})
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
            elif op == "SMEMBERS":
                out.append({"result": sorted(self.sets.get(k, set()))})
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
    ok = cl.CrossingEvent(key="06-1@37.5000,127.0000", ageSec=60, kind="start", waitSec=31.4, sig=_sig("06-1@37.5000,127.0000", now - 20))
    assert cl.clean_event(ok, now, KNOWN) == {"at": now - 60, "k": "start", "w": 31}
    # 안내 중 길을 다시 구해 서명이 기록보다 나중에 새로 나와도 받는다 (2차 검토: 표 바뀜으로 절반이 버려지던 것)
    assert cl.clean_event(ok.model_copy(update={"sig": _sig("06-1@37.5000,127.0000", now - 1)}), now, KNOWN) is not None
    assert cl.clean_event(ok.model_copy(update={"kind": "jump"}), now, KNOWN) is None
    assert cl.clean_event(ok.model_copy(update={"key": "06-999@37.5000,127.0000"}), now, KNOWN) is None            # 자료에 없는 번호
    assert cl.clean_event(ok.model_copy(update={"key": "06-2@37.5000,127.0000"}), now, KNOWN) is None              # 서명은 06-1 것
    assert cl.clean_event(ok.model_copy(update={"sig": None}), now, KNOWN) is None                # 서명 없음
    assert cl.clean_event(ok.model_copy(update={"ageSec": 3600}), now, KNOWN) is None             # 서명 훨씬 전의 시각
    assert cl.clean_event(ok.model_copy(update={"ageSec": -60}), now, KNOWN) is None              # 앞날
    assert cl.clean_event(ok.model_copy(update={"waitSec": 999}), now, KNOWN) == {"at": now - 60, "k": "start"}


def test_take_stores_once_per_ticket_and_caps_crossings(monkeypatch):
    now = MIDNIGHT + 8 * 3600
    r = _setup(monkeypatch, now)
    ev = lambda key, kind="start": cl.CrossingEvent(key=key, ageSec=30, kind=kind, sig=_sig(key, now - 10))
    asyncio.run(cl.take(cl.CrossingEvents(ticket="T1", events=[ev("06-1@37.5000,127.0000"), ev("06-1@37.5000,127.0000"), ev("06-2@37.5000,127.0000", "pass")])))
    assert len(r.lists["cw:06-1@37.5000,127.0000"]) == 1 and len(r.lists["cw:06-2@37.5000,127.0000"]) == 1
    assert r.sets["cw:changed"] == {"06-1@37.5000,127.0000", "06-2@37.5000,127.0000"}
    assert not any("06-1@37.5000,127.0000" in k for k in r.kv)                       # 중복 막는 키에 번호가 그대로 남지 않는다
    asyncio.run(cl.take(cl.CrossingEvents(ticket=None, events=[ev("06-1@37.5000,127.0000")])))   # 표 없음
    assert len(r.lists["cw:06-1@37.5000,127.0000"]) == 1
    # 한 표로 아무 번호에나: MAX_KEYS_PER_TICKET곳까지만
    asyncio.run(cl.take(cl.CrossingEvents(ticket="T2", events=[ev(f"06-{i}@37.6000,127.1000") for i in range(10, 30)])))
    assert sum(1 for i in range(10, 30) if f"cw:06-{i}@37.6000,127.1000" in r.lists) == cl.MAX_KEYS_PER_TICKET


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
    monkeypatch.setattr(build_signal_taps, "neighbor_cycle", lambda *a, **k: cycle)


def test_learns_from_three_clean_walks_on_the_neighbor_cycle_and_uses_only_its_own_number(monkeypatch):
    now = MIDNIGHT + 3 * DAY + 9 * 3600
    r = _setup(monkeypatch, now)
    _neighbor(monkeypatch)
    key = "06-7@37.5000,127.0000"
    _put_starts(r, key, 30.0, 140, days=(0, 1))
    asyncio.run(cl.refresh(now))
    f = json.loads(r.kv["cwfit"])["byKey"][key]["fits"]["weekday"]["1"]
    assert not f["usable"]                                   # 2개로는 안 쓴다
    assert signal_taps.lookup(key, 37.5, 127.0) is None
    _put_starts(r, key, 30.0, 140, days=(2,))                # 곁 주기와 같고 어긋난 것 없는 3개·3일이면 쓴다
    monkeypatch.setattr(cl, "_last_refresh", 0.0)
    assert "cwlearn:lock" not in r.kv                        # 배운 뒤 잠금을 푼다
    asyncio.run(cl.refresh(now + cl.LEARN_EVERY_SEC))
    f = json.loads(r.kv["cwfit"])["byKey"][key]["fits"]["weekday"]["1"]
    assert f["usable"] and f["cycle"] == 140 and r.sets["cw:changed"] == set()
    assert signal_taps.lookup(key, 37.5, 127.0) == key
    # 바로 옆(직각) 횡단보도 06-8은 배운 것이 없다: 06-7을 빌려 쓰지 않는다
    assert signal_taps.lookup("06-8@37.5000,127.0000", 37.50005, 127.00005) is None
    at = MIDNIGHT + 3 * DAY + 8 * 3600                       # 금요일 아침
    pos = (at - MIDNIGHT - 3 * DAY - 30.0) % 140
    assert signal_taps.light(key, at)["green"] == (pos < f["green"])


def test_a_failed_read_does_not_wipe_what_was_learned(monkeypatch):
    now = MIDNIGHT + 3 * DAY + 9 * 3600
    r = _setup(monkeypatch, now)
    _neighbor(monkeypatch)
    _put_starts(r, "06-7@37.5000,127.0000", 30.0, 140, days=(0, 1, 2, 3))
    asyncio.run(cl.learn())
    before = r.kv["cwfit"]
    r.sets["cw:changed"] = {"06-7@37.5000,127.0000"}
    r.fail_lrange = True
    assert asyncio.run(cl.learn()) is None
    assert r.kv["cwfit"] == before and r.sets["cw:changed"] == {"06-7@37.5000,127.0000"}


def test_old_records_are_not_used(monkeypatch):
    now = MIDNIGHT + 3 * DAY + 9 * 3600
    r = _setup(monkeypatch, now)
    _neighbor(monkeypatch)
    _put_starts(r, "06-7@37.5000,127.0000", 30.0, 140, days=(0, 1, 2))
    out = cl.fit_rows({"06-7@37.5000,127.0000": [json.loads(x) for x in r.lists["cw:06-7@37.5000,127.0000"]]}, now=now + (cl.FRESH_DAYS + 5) * DAY)
    assert out == {}


def test_a_fit_without_new_records_for_long_is_dropped(monkeypatch):
    now = MIDNIGHT + 3 * DAY + 9 * 3600
    r = _setup(monkeypatch, now)
    _neighbor(monkeypatch)
    _put_starts(r, "06-7@37.5000,127.0000", 30.0, 140, days=(0, 1, 2))
    out = asyncio.run(cl.learn())
    assert "06-7@37.5000,127.0000" in out["byKey"]
    monkeypatch.setattr(cl.time, "time", lambda: now + (cl.FRESH_DAYS + 1) * DAY)   # 그 뒤로 기록이 오지 않았다
    assert "06-7@37.5000,127.0000" not in asyncio.run(cl.learn())["byKey"]


def test_refresh_without_store_does_nothing(monkeypatch):
    async def none(commands):
        return None
    monkeypatch.setattr(cl, "_redis", none)
    monkeypatch.setattr(cl, "_last_refresh", 0.0)
    asyncio.run(cl.refresh(MIDNIGHT))
    assert signal_taps.lookup("06-7@37.5000,127.0000", 37.5, 127.0) is None


def test_remembered_walk_marks_get_a_fresh_signature(monkeypatch):
    """걷는 구간은 6시간 기억하지만 서명은 4시간만 통한다: 내보낼 때 다시 서명한다 (3차 검토 S1)."""
    import walkroute
    monkeypatch.setattr(usage_log, "_sign_key", lambda: b"test-key")
    old = [{"cwKey": "06-1@37.5000,127.0000", "cwSig": usage_log.sign_crossing("06-1@37.5000,127.0000", now=0)}, {"cwKey": None, "kind": "free"}]
    new = walkroute.fresh_signs(old)
    assert usage_log.read_crossing_sig("06-1@37.5000,127.0000", new[0]["cwSig"]) is not None
    assert usage_log.read_crossing_sig("06-1@37.5000,127.0000", old[0]["cwSig"]) is None and new[1] == old[1]


def test_calibrate_measures_reaction_and_noise_at_cits_crossings(monkeypatch):
    """C-ITS 교차로 곁 횡단보도의 출발 기록을 지난 날 기록 시간표와 견줘 반응 시간·흔들림을 잰다."""
    import random
    random.seed(4)
    monkeypatch.setattr(cl, "_crosswalk_points", lambda: {"06-1@37.5000,127.0000": (37.5, 127.0, 20.0), "06-2@37.5000,127.0000": (37.6, 127.1, 20.0)})
    seg = [{"begin": 0, "finish": 86400, "cycle": 140, "phase": 30.0, "green": 25}]
    other = [{"begin": 0, "finish": 86400, "cycle": 140, "phase": 100.0, "green": 25}]
    sched = {"weekday": {"9|ntPdsg": seg, "9|etPdsg": other}, "weekend": {}}
    monkeypatch.setattr(cl, "_neighbor_data", lambda: ({"9": (37.5001, 127.0)}, sched))
    now = MIDNIGHT + 3 * DAY + 20 * 3600
    rows = []
    for i in range(40):                         # 반응 2.5초, 흔들림 σ 2초, 사흘에 걸쳐
        day, k = i % 3, 150 + i * 3
        onset = MIDNIGHT + day * DAY + 30.0 + k * 140
        rows.append({"at": onset + 2.5 + random.gauss(0, 2.0), "k": "start"})
    for i in range(10):                         # 그냥 건넘: 초록(켜지고 10초 뒤) 9번, 빨강(60초 뒤) 1번
        onset = MIDNIGHT + (i % 3) * DAY + 30.0 + (300 + i) * 140
        rows.append({"at": onset + (10 if i else 60), "k": "pass"})
    cal = cl.calibrate_rows({"06-1@37.5000,127.0000": rows, "06-2@37.5000,127.0000": rows}, now=now)   # 06-2는 C-ITS에서 멀다: 안 쓴다
    assert cal["passes"] == 10 and cal["passGreen"] == 0.9
    assert cal["keys"] == 1 and cal["n"] == 40
    assert abs(cal["reaction"] - 2.5) < 0.8 and 1.0 < cal["sigma"] < 3.0
    assert cl._calibrated(cal) == (cal["reaction"], cal["sigma"])
    assert cl._calibrated({"n": 3, "reaction": 4.0}) == (cl.REACTION_SEC, cl.SIGMA_SEC)   # 모자라면 기본값
    assert cl.calibrate_rows({"06-1@37.5000,127.0000": rows[:4]}, now=now) is None


def test_same_number_in_two_places_gives_two_names():
    """전국 자료에서 같은 관리번호가 여러 곳에 있다: 이름에 자리를 붙여 가른다 (디버깅 세션 1번)."""
    from crosswalks import place_key
    a, b = place_key("1161", 37.396, 126.722), place_key("1161", 37.651, 127.179)
    assert a != b and cl.KEY_RE.match(a) and cl.KEY_RE.match(b)    # 짧은 번호도 받는다


def test_a_record_arriving_while_learning_is_learned_next_time(monkeypatch):
    """맞추는 사이 같은 번호에 새 기록이 오면 "바뀜" 표시가 남는다 (디버깅 세션 3번). 배운 뒤 잠금은 풀린다(4번)."""
    now = MIDNIGHT + 3 * DAY + 9 * 3600
    r = _setup(monkeypatch, now)
    _neighbor(monkeypatch)
    key = "06-7@37.5000,127.0000"
    _put_starts(r, key, 30.0, 140, days=(0, 1, 2, 3))
    real_fit = cl.fit_rows

    def fit_and_meanwhile_a_new_record(*a, **k):
        r.sets["cw:changed"].add(key)            # POST /api/crossings가 그 사이에 SADD
        return real_fit(*a, **k)
    monkeypatch.setattr(cl, "fit_rows", fit_and_meanwhile_a_new_record)
    asyncio.run(cl.refresh(now))
    assert key in r.sets["cw:changed"] and "cwlearn:lock" not in r.kv


def test_crossing_without_length_learns_only_with_a_length_from_the_route(monkeypatch):
    """자료에 길이가 없는 곳(서울 신호등 횡단보도의 84%)은 길 안내가 잰 길이(L)가 있어야 초록 길이를 정한다 (4차 검토 M1)."""
    now = MIDNIGHT + 6 * DAY + 9 * 3600
    _setup(monkeypatch, now)
    _neighbor(monkeypatch)
    key = "06-9@37.5000,127.0000"
    monkeypatch.setattr(cl, "_crosswalk_points", lambda: {key: (37.5, 127.0, 0.0)})
    rows = [{"at": MIDNIGHT + d * DAY + 30.0 + k * 140 + cl.REACTION_SEC, "k": "start"}
            for d, k in ((0, 200), (1, 217), (2, 231), (3, 246), (6, 190))]   # 평일 아침 칸
    f = cl.fit_rows({key: rows}, now=now).get(key)
    assert f is None or not any(x["usable"] for b in f["fits"].values() for x in b.values())
    rows = [{**r, "L": 15} for r in rows]
    f = cl.fit_rows({key: rows}, now=now)[key]
    assert f["where"][2] == 15 and f["fits"]["weekday"]["1"]["usable"]


def test_a_changed_length_breaks_the_signature(monkeypatch):
    """길 안내가 잰 길이도 서명에 들어 있다: 화면이 길이를 바꿔 보내면 받지 않는다 (5차 검토 R2)."""
    now = MIDNIGHT + 8 * 3600
    monkeypatch.setattr(usage_log, "_sign_key", lambda: b"test-key")
    key = "06-1@37.5000,127.0000"
    sig = usage_log.sign_crossing(key, now=now - 20, length_m=18)
    ok = cl.CrossingEvent(key=key, ageSec=60, kind="start", sig=sig, lengthM=18)
    assert cl.clean_event(ok, now, KNOWN)["L"] == 18
    assert cl.clean_event(ok.model_copy(update={"lengthM": 80}), now, KNOWN) is None


def test_bus_cycle_is_the_prior_only_without_a_cits_neighbor(monkeypatch, tmp_path):
    """곁 C-ITS가 없을 때만 버스로 어림한 주기를 처음 짐작으로 쓴다 (build_bus_cycles.py)."""
    key = "06-9@37.5000,127.0000"
    f = tmp_path / "bus.json"
    f.write_text(json.dumps({"cycles": {key: {"weekday": {"1": {"cycle": 170, "prob": 0.995, "passes": 30}}}}}))
    monkeypatch.setenv("BUS_CYCLES", str(f))
    monkeypatch.setattr(cl, "_bus", None)
    at = MIDNIGHT + 8 * 3600                       # 화요일 08:00 → 평일 칸 1
    assert cl.bus_cycle(key, at) == 170
    assert cl.bus_cycle(key, MIDNIGHT + 12 * 3600) is None    # 다른 칸
    assert cl.bus_cycle("06-8@37.5000,127.0000", at) is None
    seen = []
    import seoul_crosswalk_signal.mixed as mixed
    real = mixed.fit_mixed
    monkeypatch.setattr(mixed, "fit_mixed", lambda *a, **k: seen.append(a[3]) or real(*a, **k))
    monkeypatch.setattr(cl, "_crosswalk_points", lambda: {key: (37.5, 127.0, 15.0)})
    monkeypatch.setattr(cl, "_neighbor_data", lambda: ({}, {}))      # 곁 C-ITS 없음
    rows = [{"at": MIDNIGHT + d * DAY + 30.0 + k * 170 + cl.REACTION_SEC, "k": "start"} for d, k in ((0, 160), (1, 170))]
    cl.fit_rows({key: rows}, now=MIDNIGHT + 2 * DAY)
    assert seen and all(p == 170 for p in seen)
