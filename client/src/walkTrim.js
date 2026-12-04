// 걸어가면서 지나온 걷는 길(지도의 회색 선)을 지운다 (2026-12-04).
//
// 내 위치를 걷는 길에 수선으로 내려 "길을 따라 몇 m 왔나"(atM)를 구하고, 그 앞부분을 잘라 낸다.
// 위치(GPS)는 흔들리므로
//   - 길에서 NEAR_M(오차가 크면 그만큼, 최대 MAX_NEAR_M)보다 멀면 길을 벗어난 것으로 보고 자르지 않는다.
//     NEAR_M은 서버(walkroute.WALK_REUSE_M)와 같은 15 m다. 30 m였을 때는 20 m 길을 건너 맞은편 인도를 걸어도
//     원래 인도가 반경 안이라 건넌 뒤의 선이 지워지지 않았다
//   - 한 번 지나온 곳은 되살리지 않는다(atM은 줄지 않는다)
//   - 길을 따라가며 처음으로 NEAR_M 안에 든 구간(이어진 선분들)에서만 가장 가까운 곳을 찾는다. 좁은 길을 건너는
//     횡단보도 앞에서 GPS가 맞은편으로 흔들리면, 건넌 뒤의 맞은편 인도가 더 가까워 횡단보도 너머까지 지워졌다
//     (2026-12-04 상도로. 서버 walkroute.walk_from과 같은 규칙). 위치가 한동안 안 왔다가 멀리 앞에서 오면 그 구간이 처음이다
//   - 오차가 MAX_ACCURACY_M보다 큰 위치는 쓰지 않는다

const NEAR_M = 15;
const MAX_NEAR_M = 30;
const MAX_ACCURACY_M = 50;
const END_M = 3;   // 끝에서 이만큼 안이면 다 온 것

function meters(a, b) {
  const dy = (b[0] - a[0]) * 110_540;
  const dx = (b[1] - a[1]) * 111_320 * Math.cos((a[0] * Math.PI) / 180);
  return [dx, dy];
}

// path: [[위도, 경도], ...], me: { lat, lng, accuracy }, fromM: 이미 지나온 거리
// 돌려주는 것: { path: 남은 길(점이 2개 미만이면 다 온 것), atM }. 자를 수 없으면 null
export function trimWalk(path, me, fromM = 0) {
  if (!Array.isArray(path) || path.length < 2 || !me || me.lat == null || me.lng == null) return null;
  if (me.accuracy != null && me.accuracy > MAX_ACCURACY_M) return null;
  const near = Math.min(MAX_NEAR_M, Math.max(NEAR_M, me.accuracy ?? 0));
  const p = [me.lat, me.lng];
  let best = null;
  let cum = 0;
  let total = 0;
  for (let i = 0; i < path.length - 1; i++) total += Math.hypot(...meters(path[i], path[i + 1]));
  for (let i = 0; i < path.length - 1; i++) {
    const [bx, by] = meters(path[i], path[i + 1]);
    const len = Math.hypot(bx, by);
    const [px, py] = meters(path[i], p);
    const t = len > 0 ? Math.min(1, Math.max(0, (px * bx + py * by) / (len * len))) : 0;
    const dist = Math.hypot(px - t * bx, py - t * by);
    const start = cum;
    cum += len;
    if (cum <= fromM) continue; // 이미 지나온 선분
    // 지나온 곳보다 뒤로 내려앉으면 지나온 곳에 둔다 (지운 선을 되살리지 않는다)
    const tt = Math.max(t, len > 0 ? (fromM - start) / len : 0);
    if (dist <= near) {
      if (!best || dist < best.dist) best = { i, t: tt, dist, along: start + tt * len };
    } else if (best) {
      break; // 처음 가까이 든 구간이 끝났다. 그 뒤(횡단보도 너머 맞은편 등)는 보지 않는다
    }
  }
  if (!best) return null;
  const h = best;
  if (h.along >= total - END_M) return { path: [], atM: total }; // 끝에 닿았다: 선을 다 지운다
  const [a, b] = [path[h.i], path[h.i + 1]];
  const cut = [a[0] + (b[0] - a[0]) * h.t, a[1] + (b[1] - a[1]) * h.t];
  return { path: [cut, ...path.slice(h.i + 1)], atM: h.along };
}
