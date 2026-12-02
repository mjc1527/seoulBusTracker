"""개발용: 지하철 실시간 응답 대신 시나리오 파일의 열차를 쓴다 (화면에서 경우마다 시험해 보려고).

server/.env에 SUBWAY_FAKE=<시나리오 JSON 경로>를 적으면 켜진다. 없거나 파일이 없으면 꺼진다(실제 API).
파일은 부를 때마다 다시 읽는다. 서버를 다시 켜지 않고 파일만 바꿔 경우를 바꾼다.
버스·걷는 길·경로 조회는 그대로 실제 API다. 지하철 도착(realtimeStationArrival)과 위치(realtimePosition) 응답만 바꾼다.

시나리오 모양:
    {"name": "뛰세요",
     "trains": [{"line": "7", "no": "7001", "dest": "장암", "updn": "0", "at": "장승배기", "status": "2",
                 "eta": {"숭실대입구": 520}}]}
    updn: "0" 상행·내선, "1" 하행·외선. status: 위치 응답의 trainSttus ("0" 진입, "1" 도착, "2" 출발, "3" 전역 출발).
    eta: 역 이름 → 남은 초. 도착 응답은 실제처럼 역마다 한 방향에 두 대까지만 만든다 (그 뒤는 위치로 어림된다).
"""

import json
import os
import time
from datetime import datetime
from pathlib import Path

import subway
import subway_data as sd
from arrivals import KST

MAX_PER_SIDE = 2   # 실제 도착 응답처럼 역마다 한 방향에 두 대까지


def scenario() -> dict | None:
    path = os.getenv("SUBWAY_FAKE")
    if not path or not Path(path).exists():
        return None
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _now_text() -> str:
    return datetime.fromtimestamp(time.time(), KST).strftime("%Y-%m-%d %H:%M:%S")


def _sub_id(line: str) -> str:
    return next((k for k, v in sd.LINE_NAMES.items() if v == line), "")


def arrival_response(sc: dict, net, station: str) -> dict:
    """그 역의 도착 응답 (realtimeStationArrival 모양)."""
    norm = sd.normalize(station)
    rows, per_side = [], {}
    trains = [t for t in sc.get("trains", []) if norm in {sd.normalize(k) for k in t.get("eta", {})}]
    trains.sort(key=lambda t: next(v for k, v in t["eta"].items() if sd.normalize(k) == norm))
    for t in trains:
        sub = _sub_id(t["line"])
        eta = next(v for k, v in t["eta"].items() if sd.normalize(k) == norm)
        nxt, _ = subway.next_and_prev(net, sub, station, t["dest"], t["updn"])
        side = (t["line"], nxt)
        if per_side.get(side, 0) >= MAX_PER_SIDE:
            continue
        per_side[side] = per_side.get(side, 0) + 1
        code = t.get("code", "99")
        rows.append({
            "subwayId": sub, "updnLine": {"0": "상행", "1": "하행"}[t["updn"]],
            "trainLineNm": f"{t['dest']}행 - {nxt}방면" if nxt else f"{t['dest']}행",
            "statnFid": "", "statnTid": "", "btrainNo": t["no"], "bstatnNm": t["dest"], "barvlDt": str(eta),
            "arvlMsg2": "도착" if code == "1" else f"{eta // 60}분 후 ({t['at']})", "arvlMsg3": t["at"], "arvlCd": code,
            "recptnDt": _now_text(), "lstcarAt": "0", "btrainSttus": "일반",
        })
    return {"realtimeArrivalList": rows}


def position_response(sc: dict, net, line: str) -> dict:
    """노선의 위치 응답 (realtimePosition 모양)."""
    rows = []
    for t in sc.get("trains", []):
        if t["line"] != line:
            continue
        sub = _sub_id(line)
        rows.append({
            "subwayId": sub, "statnId": net.id_of.get((sub, sd.normalize(t["at"])), "") if net else "",
            "statnNm": t["at"], "statnTnm": t["dest"], "updnLine": t["updn"], "trainSttus": t.get("status", "1"),
            "trainNo": t["no"], "recptnDt": _now_text(), "directAt": "0", "lstcarAt": "0",
        })
    return {"realtimePositionList": rows}
