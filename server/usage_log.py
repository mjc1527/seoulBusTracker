"""익명 사용 기록 모으기 (2026-12-04). 저장소는 Upstash Redis (버셀 Storage에서 연결).

왜: 여유값·기준 속도·건물 나오는 시간 어림·"탔다" 판정 거리는 모두 임시 값이다. 실제로 쓰는 사람들의 기록으로 다시 맞춘다.

무엇을 모으나 — 아래 KINDS 표 하나가 전부다. 새 기록을 모으려면 표에 한 줄을 넣고,
화면에서 report("이름", {...})(client/src/report.js)를 부르면 된다.
    칸의 모양:  (작은 수, 큰 수) = 그 범위의 숫자 · ("a", "b", ...) = 그 가운데 하나 · bool = 참/거짓
    표에 없는 종류·칸은 버린다. 범위를 벗어난 숫자도 버린다. 위치(좌표)·기기·IP는 받지도 남기지도 않는다.

저장: 종류마다 Redis 목록 하나("ev:종류"), 새것이 앞에. KEEP개를 넘으면 오래된 것부터 지운다.
    저장소 열쇠(KV_REST_API_URL·KV_REST_API_TOKEN, 또는 UPSTASH_REDIS_REST_URL·_TOKEN)가 없으면 받기만 하고 버린다.
    그래서 저장소를 연결하기 전에 배포해도 된다.

보기: GET /api/events/{종류}?limit=500 에 머리 "X-Admin-Key: <COLLECT_ADMIN_KEY>". 칸마다 요약(개수·가운데 값·10%·90%,
    또는 값마다 개수)과 최근 기록이 온다. COLLECT_ADMIN_KEY를 정하지 않았으면 보기 주소는 없는 것(404)처럼 답한다.
    curl -H "X-Admin-Key: 비밀" https://run-or-not-eight.vercel.app/api/events/judge

가짜 기록 막기 — 표(티켓, 2026-12-04): 누구나 화면 코드를 볼 수 있어 완전히 막을 수는 없다. 대신
    ① 서버가 아는 값은 서버가 적는다. 달릴지 말지 답(run-or-not·run-or-not-subway·프런티어의 버스마다)에 서명한 표를 붙여 주고
       (stamp, stamp_front), 표 안에 그때 한 말·여유 초·버스/지하철을 넣는다. 판정 기록에서 화면이 정하는 것은 "탔나" 하나뿐이다.
    ② 표 하나로 종류마다 한 번만 받는다(Redis SET NX). 표는 TICKET_SEC 뒤에 끝난다. 표가 없거나 서명이 틀리면 버린다.
    그래서 가짜를 넣으려면 먼저 진짜 길찾기를 불러야 하고, 그 주소들은 IP마다 횟수 제한(main.rate_limit)이 걸려 있다.
    서명 열쇠는 저장소 토큰에서 만든다(따로 넣을 환경 변수 없음). 저장소가 없으면 표도 붙이지 않는다.

Redis를 부르는 데 SDK를 쓰지 않는다. Upstash REST(명령을 JSON 배열로 POST)를 httpx로 직접 부른다 — 의존성이 늘지 않는다.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import math
import os
import secrets
import statistics
import time

import httpx
from fastapi import APIRouter, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)
router = APIRouter()

ANSWERS = ("walk", "run", "sprint", "tight", "unlikely", "miss")
MODES = ("bus", "subway")

# 모으는 기록의 종류와 칸. 여기만 고치면 된다.
KINDS: dict[str, dict] = {
    # 판정이 맞았나 (client/src/judge.js). 처음 한 말·마지막 한 말·여유(차가 오는 시간 − 그 걸음으로 닿는 시간)·탔나
    "judge": {"said": ANSWERS, "last": ANSWERS, "slackSec": (-900, 1800), "caught": bool, "mode": MODES},
    # 한 번 걸어간 동안 잰 내 속도의 가운데 값 (client/src/mypace.js). 기준 속도 1.2·2.2가 맞는지
    "speed": {"walk": (0.3, 3.0), "run": (1.0, 6.0), "samples": (1, 200)},
    # 건물 밖으로 나오기까지 걸린 초 (runornot.js measureExit). 처음 가는 건물의 어림 120초가 맞는지
    "exit": {"sec": (0, 900), "accuracyM": (0, 2000)},
    # "탔다"고 본 순간 정류장(역)에서 떨어진 거리. byTime은 지하철이 시간으로 본 것 (TripCard boardNow)
    "board": {"mode": MODES, "awayM": (0, 3000), "byTime": bool},
}
KEEP = 5000            # 종류마다 남기는 기록 수
TIMEOUT_SEC = 3.0
TICKET_SEC = 4 * 3600  # 표가 살아 있는 시간. 안내를 받고 타고 내릴 때까지
# 표가 정하는 칸 (화면이 보낸 값은 무시한다). "last"는 마지막에 받은 답의 표(lastTicket)에서 온다
TICKET_FIELDS = ("said", "slackSec", "mode")
CATCHABLE = ("walk", "run", "sprint", "tight")
_PACE_OF = {"walk": "walk", "run": "run", "sprint": "sprint", "tight": "sprint"}


def _store() -> tuple[str, str] | None:
    url = os.getenv("KV_REST_API_URL") or os.getenv("UPSTASH_REDIS_REST_URL")
    token = os.getenv("KV_REST_API_TOKEN") or os.getenv("UPSTASH_REDIS_REST_TOKEN")
    return (url.rstrip("/"), token) if url and token else None


# ---------------------------------------------------------------- 표 (티켓)
def _sign_key() -> bytes | None:
    store = _store()
    return hashlib.sha256(b"run-or-not ticket\0" + store[1].encode()).digest() if store else None


def sign_crossing(key: str, now: float | None = None, length_m: float | None = 0) -> str | None:
    """길 답에 실어 보내는 횡단보도 번호의 서명 "<만든 시각>.<서명>". 걸으며 잡은 기록(crossing_log)은 이 서명이 맞는
    번호만 받는다 — 서버가 실제로 길 안내에 넣어 준 횡단보도만. 저장소가 없으면 None."""
    sk = _sign_key()
    if sk is None or not key:
        return None
    made = int(time.time() if now is None else now)
    # 길 안내가 잰 횡단보도 길이(m, 반올림)도 같이 서명한다: 자료에 길이가 없는 곳은 이 값이 초록 길이를 정한다 (5차 검토 R2)
    return f"{made}.{hmac.new(sk, f'cw|{key}|{_len_text(length_m)}|{made}'.encode(), hashlib.sha256).hexdigest()[:20]}"


def _len_text(length_m) -> str:
    try:
        return str(int(round(float(length_m or 0))))
    except (TypeError, ValueError):
        return "0"


def read_crossing_sig(key: str, sig: str | None, now: float | None = None, length_m: float | None = 0) -> float | None:
    """서명이 맞고 TICKET_SEC 안에 만든 것이면 만든 시각, 아니면 None."""
    sk = _sign_key()
    if sk is None or not sig or "." not in sig:
        return None
    made_text, mac = sig.split(".", 1)
    try:
        made = int(made_text)
    except ValueError:
        return None
    want = hmac.new(sk, f"cw|{key}|{_len_text(length_m)}|{made}".encode(), hashlib.sha256).hexdigest()[:20]
    now = time.time() if now is None else now
    if not hmac.compare_digest(want, mac) or not (now - TICKET_SEC <= made <= now + 60):
        return None
    return float(made)


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def make_ticket(said: str, slack_sec: float | None, mode: str, now: float | None = None) -> str | None:
    """서명한 표. 저장소가 없으면 None."""
    key = _sign_key()
    if key is None:
        return None
    body = {"id": secrets.token_hex(8), "exp": int((time.time() if now is None else now) + TICKET_SEC), "said": said, "mode": mode}
    if slack_sec is not None:
        body["slackSec"] = round(float(slack_sec))
    raw = json.dumps(body, separators=(",", ":")).encode()
    return f"{_b64(raw)}.{_b64(hmac.new(key, raw, hashlib.sha256).digest())}"


def read_ticket(text: str | None, now: float | None = None) -> dict | None:
    """서명이 맞고 끝나지 않은 표의 내용. 아니면 None."""
    key = _sign_key()
    if key is None or not text or "." not in text:
        return None
    try:
        a, b = text.split(".", 1)
        raw = _unb64(a)
        if not hmac.compare_digest(_unb64(b), hmac.new(key, raw, hashlib.sha256).digest()):
            return None
        body = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(body, dict) or body.get("exp", 0) < (time.time() if now is None else now):
        return None
    return body


def _slack(answer: str | None, eta: float | None, my_sec: dict | None) -> float | None:
    pace = _PACE_OF.get(answer)
    if pace is None or eta is None or not my_sec or my_sec.get(pace) is None:
        return None
    return eta - my_sec[pace]


def stamp(answer: dict) -> dict:
    """달릴지 말지 답 하나에 표를 붙인다 (run-or-not, run-or-not-subway)."""
    if isinstance(answer, dict) and answer.get("answer") in ANSWERS:
        t = make_ticket(answer["answer"], _slack(answer["answer"], answer.get("busEtaSec"), answer.get("mySec")),
                        answer.get("mode") if answer.get("mode") in MODES else "bus")
        if t:
            answer["ticket"] = t
    return answer


def stamp_front(front: dict | None) -> dict | None:
    """프런티어의 버스(열차)마다 표를 붙인다. 걷는 시간은 그 버스의 first.mySec."""
    for o in (front or {}).get("options") or []:
        a = o.get("answer")
        if a in ANSWERS:
            my = (o.get("first") or {}).get("mySec")
            mode = o.get("mode") or (front or {}).get("mode")
            t = make_ticket(a, _slack(a, o.get("busEtaSec"), my), mode if mode in MODES else "bus")
            if t:
                o["ticket"] = t
    return front


def clean(kind: str, data: dict) -> dict | None:
    """표(KINDS)에 맞는 칸만 남긴다. 남는 칸이 없거나 모르는 종류면 None."""
    spec = KINDS.get(kind)
    if spec is None or not isinstance(data, dict):
        return None
    out = {}
    for name, rule in spec.items():
        v = data.get(name)
        if v is None:
            continue
        if rule is bool:
            if isinstance(v, bool):
                out[name] = v
        elif isinstance(rule[0], str):
            if v in rule:
                out[name] = v
        elif isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and rule[0] <= v <= rule[1]:
            out[name] = round(float(v), 2)
    return out or None


async def _redis(commands: list[list]) -> list | None:
    """Upstash REST pipeline. 저장소가 없거나 실패하면 None (기록은 버린다. 앱은 계속 동작한다)."""
    store = _store()
    if store is None:
        return None
    url, token = store
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SEC) as client:
            r = await client.post(f"{url}/pipeline", json=commands, headers={"Authorization": f"Bearer {token}"})
            r.raise_for_status()
            return r.json()
    except (httpx.HTTPError, ValueError) as e:
        log.warning("usage log store failed error=%s", type(e).__name__)
        return None


class Event(BaseModel):
    kind: str = Field(max_length=20)
    data: dict
    ticket: str | None = Field(default=None, max_length=600)       # 안내를 받을 때 받은 표
    lastTicket: str | None = Field(default=None, max_length=600)   # 판정: 마지막에 받은 답의 표 (걸음이 바뀌었으면)


def with_ticket(kind: str, data: dict, t: dict, last: dict | None) -> dict | None:
    """표가 정하는 칸은 표의 값으로 바꾼다. 화면이 보낸 같은 칸은 버린다."""
    spec = KINDS.get(kind) or {}
    row = clean(kind, {k: v for k, v in (data or {}).items() if k not in TICKET_FIELDS and k != "last"}) or {}
    for name in TICKET_FIELDS:
        if name in spec and name in t:
            row[name] = t[name]
    if "last" in spec:
        row["last"] = (last or t).get("said")
    return row or None


@router.post("/api/events", status_code=204)
async def take(ev: Event) -> Response:
    # 모르는 것·표가 없거나 틀린 것은 조용히 버린다 (오류를 주지 않는다 — 옛 서버에 새 화면이 보내도, 가짜에 단서를 주지 않게)
    t = read_ticket(ev.ticket)
    if t is None or ev.kind not in KINDS:
        return Response(status_code=204)
    last = read_ticket(ev.lastTicket)
    row = with_ticket(ev.kind, ev.data, t, last if last and last.get("mode") == t.get("mode") else None)
    if row is None:
        return Response(status_code=204)
    used = await _redis([["SET", f"used:{ev.kind}:{t['id']}", 1, "NX", "EX", TICKET_SEC]])
    if not used or (used[0] or {}).get("result") != "OK":
        return Response(status_code=204)   # 이 표로 이 종류는 이미 받았다
    row["t"] = int(time.time() // 60 * 60)   # 분 단위까지만
    key = f"ev:{ev.kind}"
    await _redis([["LPUSH", key, json.dumps(row, separators=(",", ":"))], ["LTRIM", key, 0, KEEP - 1]])
    return Response(status_code=204)


def summarize(kind: str, rows: list[dict]) -> dict:
    """칸마다 요약. 숫자는 개수·가장 작은·10%·가운데·90%·가장 큰, 나머지는 값마다 개수."""
    out = {}
    for name, rule in KINDS[kind].items():
        vals = [r[name] for r in rows if name in r]
        if not vals:
            continue
        if rule is bool or isinstance(rule[0], str):
            counts: dict[str, int] = {}
            for v in vals:
                counts[str(v)] = counts.get(str(v), 0) + 1
            out[name] = counts
        else:
            s = sorted(vals)
            q = statistics.quantiles(s, n=10) if len(s) >= 2 else [s[0]] * 9
            out[name] = {"n": len(s), "min": s[0], "p10": round(q[0], 2), "median": round(statistics.median(s), 2),
                         "p90": round(q[-1], 2), "max": s[-1]}
    if kind == "judge":
        # 맞음 = 탈 수 있다고 했는데 탔다 + 어렵다고 했는데 못 탔다 (judge.js isRight와 같다). 놓침 = 탈 수 있다 했는데 놓쳤다
        can = {"walk", "run", "sprint", "tight"}
        done = [r for r in rows if "last" in r and "caught" in r]
        right = sum(1 for r in done if (r["last"] in can) == r["caught"])
        missed = [r for r in done if r["last"] in can and not r["caught"]]
        out["right"] = {"n": len(done), "right": right, "rate": round(right / len(done), 3) if done else None,
                        "missed": len(missed), "missedSlackSec": sorted(r["slackSec"] for r in missed if "slackSec" in r)}
    return out


@router.get("/api/events/{kind}")
async def show(kind: str, limit: int = Query(500, ge=1, le=KEEP),
               x_admin_key: str | None = Header(default=None)) -> dict:
    secret = os.getenv("COLLECT_ADMIN_KEY")
    if not secret or not x_admin_key or not hmac.compare_digest(secret.encode(), x_admin_key.encode()):
        raise HTTPException(404, "Not Found")
    if kind not in KINDS:
        raise HTTPException(404, "Unknown kind")
    got = await _redis([["LRANGE", f"ev:{kind}", 0, limit - 1]])
    if got is None:
        raise HTTPException(503, "Store unavailable")
    rows = []
    for text in (got[0] or {}).get("result") or []:
        try:
            rows.append(json.loads(text))
        except ValueError:
            continue
    return {"kind": kind, "count": len(rows), "summary": summarize(kind, rows), "rows": rows}
