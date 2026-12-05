// 걸으며 횡단보도를 건넌 순간을 저절로 잡아 서버로 보낸다 (3단계, 2026-12-04). 사용자에게 묻지 않고, 화면에도 아무것도 띄우지 않는다.
//
// 받는 쪽은 서버의 crossing_log.py (POST /api/crossings). 그 기록으로 실시간 신호가 없는 신호등의 주기·위상을 배운다.
// 잡는 것 (횡단보도 하나에 한 번):
//   start  한쪽 끝에 STILL_SEC 이상 서 있다가 걷기 시작해 건너편에 닿았다 → 걷기 시작한 순간(초록이 켜진 조금 뒤)과 서 있던 시간
//   pass   서지 않고 건너편까지 건넜다 → 가운데를 지난 순간 (그때는 초록이었다)
// 보내는 것: 횡단보도 관리번호(cwKey)와 그 서명(cwSig, 서버가 길 안내에 넣어 준 번호라는 표시)·몇 초 전이었나·종류·서 있던 초.
// 좌표는 보내지 않는다. 달릴지 말지 답의 표가 있을 때만 보낸다.
//
// 위치(GPS)는 1초쯤마다, 오차 5~15 m로 온다. 그래서
//   - 횡단보도를 따라 잰 거리(along: 시작 끝 0 ~ 건너편 끝 길이)와 옆으로 벗어난 거리(side)로만 본다
//   - "서 있다"는 몇 초 동안 STILL_M 안에 머문 것, "걷기 시작한 순간"은 그 자리를 벗어난 첫 위치에서
//     벗어난 거리 ÷ 건너는 속도만큼 거슬러 올라간 시각이다
//   - 오차가 큰 위치(MAX_ACCURACY_M 넘음)는 쓰지 않는다
import { USE_MOCK } from "./api.js";

const MAX_ACCURACY_M = 25;
const START_ACCURACY_M = 10;  // 서 있던 동안의 위치 오차(가운데 값)가 이보다 크면 출발 기록을 보내지 않는다
const SIDE_M = 15;          // 횡단보도 선에서 옆으로 이만큼 안
const NEAR_M = 20;          // 끝에서 바깥쪽으로 이만큼 안에서 서 있어야 그 횡단보도를 기다린 것
const END_M = 3;            // 끝에서 이만큼 안쪽에 들어오면 그 끝에 닿은 것
const STILL_M = 6;          // 서 있는 동안 위치가 흔들리는 폭
const STILL_SEC = 8;        // 이만큼 서 있어야 기다린 것 (걷는 사람은 8초면 10 m쯤 가서 STILL_M을 벗어난다)
const STILL_MPS = 0.3;       // 서 있는 동안 위치가 한쪽으로 흘러가는 빠르기의 위 끝 (걷기는 1 m/s 넘음)
const KEEP_SEC = 180;       // 위치를 기억하는 시간
const MIN_MPS = 0.4;        // 건너는 속도가 이보다 느리거나
const MAX_MPS = 3.5;        // 이보다 빠르면(차·자전거) 버린다
const MIN_LEN_M = 12;       // 이보다 짧은 횡단보도는 GPS 흔들림만으로 "건넜다"가 되어 잡지 않는다 (검토 흉내: 8 m에서 미리 잡힘 8%)
const SPOT_M = 5;           // 서 있던 자리(가운데)가 시작 끝에서 바깥쪽으로 이만큼,
const SPOT_SIDE_M = 3;      // 옆으로 이만큼 안이어야 이 횡단보도를 기다린 것 (2차 검토: 옆 5 m면 6 m 옆길 L자의 23%가 잡혔다)
const ARRIVE_FIXES = 2;     // 건너편에 이만큼 잇달아 있어야 건넌 것
const CLOCK_SKEW_SEC = 10;  // 위치를 잰 시각과 폰 시계가 이보다 어긋나면 그 위치를 쓰지 않는다

function meters(a, b) {
  const dy = (b.lat - a.lat) * 110_540;
  const dx = (b.lng - a.lng) * 111_320 * Math.cos((a.lat * Math.PI) / 180);
  return [dx, dy];
}

// 위치 p를 횡단보도(끝 a → 끝 b) 기준으로: along(a에서 b 쪽으로 잰 거리), side(옆으로 벗어난 거리)
function project(p, a, b) {
  const [bx, by] = meters(a, b);
  const len = Math.hypot(bx, by);
  const [px, py] = meters(a, p);
  return { along: (px * bx + py * by) / len, side: Math.abs(px * by - py * bx) / len, len };
}

// 위치들(시각 순서)에서 이 횡단보도를 건넌 기록을 찾는다. 없으면 null.
// fixes: [{lat, lng, at(에포크 초), accuracy}], mark: {cwKey, ends: [[lat, lng], [lat, lng]]}
export function detectCrossing(fixes, mark) {
  if (!mark?.cwKey || !Array.isArray(mark.ends) || mark.ends.length < 2) return null;
  const [a, b] = mark.ends.map(([lat, lng]) => ({ lat, lng }));
  const len = Math.hypot(...meters(a, b));
  if (!(len >= MIN_LEN_M)) return null;
  const pts = fixes
    .filter((f) => f.accuracy == null || f.accuracy <= MAX_ACCURACY_M)
    .map((f) => ({ ...f, ...project(f, a, b) }))
    .filter((p) => p.side <= SIDE_M);
  // 어느 쪽에서 건넜든: 시작 끝 쪽(along ≤ END_M)에 있다가 나중에 건너편(along ≥ len − END_M)에 닿은 것. 반대 방향은 뒤집어 본다
  for (const flip of [false, true]) {
    const q = flip ? pts.map((p) => ({ ...p, along: len - p.along })) : pts;
    const over = (i) => i < q.length && q[i].along >= len - END_M;
    const arrive = q.findIndex((p, i) => {
      for (let j = 0; j < ARRIVE_FIXES; j += 1) if (!over(i + j)) return false;
      return q.slice(0, i).some((s) => s.along <= END_M && s.along >= -NEAR_M);
    });
    if (arrive < 0) continue;
    const leave = q.slice(0, arrive).findLastIndex((p) => p.along <= END_M && p.along >= -NEAR_M);
    const crossSec = q[arrive].at - q[leave].at;
    // 시작 끝에서 서 있었나: leave에서 거슬러 올라가며 STILL_M 안에 모여 있는 위치들
    // (지금까지 모은 위치들의 가운데에서 STILL_M 안이면 같은 자리로 본다. 걷는 사람은 STILL_SEC 동안 STILL_M보다 멀리 간다)
    let first = leave;
    let sumLat = q[leave].lat, sumLng = q[leave].lng;
    while (first > 0 && q[first - 1].along >= -NEAR_M) {
      const n = leave - first + 1;
      const c = { lat: sumLat / n, lng: sumLng / n };
      if (Math.hypot(...meters(q[first - 1], c)) > STILL_M) break;
      first -= 1;
      sumLat += q[first].lat;
      sumLng += q[first].lng;
    }
    const stillSec = q[leave].at - q[first].at;
    // 천천히 걸어 들어온 것도 STILL_M 안에 모일 수 있다: 마지막 두 위치(걷기 시작했을 수 있다)를 빼고
    // 움직인 빠르기(동서·남북 두 방향의 기울기, 인도를 따라 직각으로 걸어온 것도 잡는다)가 STILL_MPS보다 느려야 서 있던 것
    const body = q.slice(first, Math.max(first + 2, leave - 1));
    const xy = body.map((p) => meters(a, p));
    const mt = body.reduce((s, p) => s + p.at, 0) / body.length;
    const mx = xy.reduce((s, v) => s + v[0], 0) / body.length;
    const my = xy.reduce((s, v) => s + v[1], 0) / body.length;
    const vt = body.reduce((s, p) => s + (p.at - mt) ** 2, 0);
    const vx = vt > 0 ? body.reduce((s, p, i) => s + (p.at - mt) * (xy[i][0] - mx), 0) / vt : 0;
    const vy = vt > 0 ? body.reduce((s, p, i) => s + (p.at - mt) * (xy[i][1] - my), 0) / vt : 0;
    if (stillSec >= STILL_SEC && Math.hypot(vx, vy) <= STILL_MPS) {
      // 서 있던 자리 = 모여 있던 위치들의 가운데. (leave는 걷기 시작한 뒤 한두 걸음 간 위치일 수도 있다)
      // 걷기 시작한 순간 = 자리를 벗어난 첫 위치(leave + 1)에서, 그 자리로부터의 거리 ÷ 건너는 속도만큼 앞
      const run = q.slice(first, leave + 1);
      // 위치 오차가 크면 걷기 시작한 순간을 몇 초 안으로 못 잡는다 (흉내: 오차 12 m면 ±4초 54%) → 보내지 않는다
      const acc = run.map((p) => p.accuracy ?? 0).sort((x, y) => x - y)[Math.floor(run.length / 2)];
      if (acc > START_ACCURACY_M) return null;
      const spot = { lat: run.reduce((s, p) => s + p.lat, 0) / run.length, lng: run.reduce((s, p) => s + p.lng, 0) / run.length };
      // 서 있던 자리가 이 횡단보도의 시작 끝 가까이여야 이 신호를 기다린 것이다. 옆길을 건너려고 모퉁이에서 기다렸다가
      // 이어서 이 횡단보도를 건넌 것(L자)이면 그 출발은 옆길 신호의 것이다 → 출발로 치지 않는다
      const sp = project(spot, a, b);
      const spotAlong = flip ? len - sp.along : sp.along;
      if (spotAlong < -SPOT_M || sp.side > SPOT_SIDE_M) return null;
      const moved = q[leave + 1];
      const went = q[arrive].along - moved.along;
      const speed = went > 1 ? went / Math.max(q[arrive].at - moved.at, 0.5) : 1.3;
      if (!(speed >= MIN_MPS && speed <= MAX_MPS)) return null;
      const startAt = moved.at - Math.hypot(...meters(spot, moved)) / speed;
      return { key: mark.cwKey, kind: "start", at: Math.max(startAt, q[first].at), waitSec: Math.round(stillSec) };
    }
    const speed = (q[arrive].along - q[leave].along) / Math.max(crossSec, 1);
    if (!(speed >= MIN_MPS && speed <= MAX_MPS)) return null;
    // 서지 않고 건넜다: 가운데(len/2)를 지난 순간을 앞뒤 위치로 나눠 어림한다
    const mid = len / 2;
    for (let i = leave; i < arrive; i += 1) {
      if (q[i].along <= mid && q[i + 1].along >= mid) {
        const r = (mid - q[i].along) / Math.max(q[i + 1].along - q[i].along, 0.1);
        return { key: mark.cwKey, kind: "pass", at: q[i].at + r * (q[i + 1].at - q[i].at) };
      }
    }
    return null;
  }
  return null;
}

// 안내하는 동안 위치마다 부른다: watch = crossingWatch(() => 지금 걷는 길의 횡단보도 표시들, () => 표); watch(position)
export function crossingWatch(getMarks, getTicket) {
  const fixes = [];
  const done = new Set();
  return (position) => {
    if (USE_MOCK || !position) return;
    if (position.at == null || Math.abs(Date.now() - position.at) > CLOCK_SKEW_SEC * 1000) return;
    const at = position.at / 1000;
    fixes.push({ lat: position.lat, lng: position.lng, accuracy: position.accuracy, at });
    while (fixes.length && fixes[0].at < at - KEEP_SEC) fixes.shift();
    for (const mark of getMarks() ?? []) {
      if (!mark?.cwKey || done.has(mark.cwKey)) continue;
      const got = detectCrossing(fixes, mark);
      if (!got) continue;
      done.add(mark.cwKey);
      const ticket = getTicket();
      if (!ticket) continue;
      // 시각은 "몇 초 전"으로 보낸다: 서버가 받은 시각에서 뺀다 (폰 시계가 틀려도 차이는 맞다). 1초 단위로 충분하다
      const { at: when, ...rest } = got;
      const ageSec = Math.max(0, Math.round(Date.now() / 1000 - when));
      try {
        fetch("/api/crossings", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          // lengthM: 길 안내가 잰 횡단보도 길이. 자료에 길이가 없는 곳(서울 신호등 횡단보도의 84%)의 초록 길이 어림에 쓴다
          body: JSON.stringify({ ticket, events: [{ ...rest, ageSec, sig: mark.cwSig ?? null, lengthM: mark.lengthM ?? null }] }),
          keepalive: true,
        }).catch(() => {});
      } catch {
        // 못 보내면 그만이다
      }
    }
  };
}
