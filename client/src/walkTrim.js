// 걸어가면서 지나온 걷는 길(지도의 회색 선)을 지운다 (2026-12-04).
//
// 내 위치를 걷는 길에 수선으로 내려 "길을 따라 몇 m 왔나"(atM)를 구하고, 그 앞부분을 잘라 낸다.
// 위치(GPS)는 흔들리므로
//   - 길에서 NEAR_M(오차가 크면 그만큼, 최대 MAX_NEAR_M)보다 멀면 길을 벗어난 것으로 보고 자르지 않는다
//   - 한 번 지나온 곳은 되살리지 않는다(atM은 줄지 않는다)
//   - 길이 꺾여 돌아와 나란히 지나가는 곳에서 멀리 앞으로 건너뛰지 않게, 먼저 지금 자리에서 JUMP_M 안의 길만 본다.
//     거기서 못 찾으면(위치가 한동안 안 왔다) 남은 길 전체에서 가장 가까운 곳을 쓴다
//   - 오차가 MAX_ACCURACY_M보다 큰 위치는 쓰지 않는다

const NEAR_M = 30;
const MAX_NEAR_M = 50;
const MAX_ACCURACY_M = 50;
const JUMP_M = 200;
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
  const hits = [];
  let cum = 0;
  for (let i = 0; i < path.length - 1; i++) {
    const [bx, by] = meters(path[i], path[i + 1]);
    const len = Math.hypot(bx, by);
    const [px, py] = meters(path[i], p);
    const t = len > 0 ? Math.min(1, Math.max(0, (px * bx + py * by) / (len * len))) : 0;
    const dist = Math.hypot(px - t * bx, py - t * by);
    const along = cum + t * len;
    if (dist <= near && along >= fromM) hits.push({ i, t, dist, along });
    cum += len;
  }
  if (hits.length === 0) return null;
  const closest = (list) => list.reduce((a, b) => (b.dist < a.dist ? b : a));
  const inReach = hits.filter((h) => h.along <= fromM + JUMP_M);
  const h = closest(inReach.length ? inReach : hits);
  if (h.along >= cum - END_M) return { path: [], atM: cum }; // 끝에 닿았다: 선을 다 지운다
  const [a, b] = [path[h.i], path[h.i + 1]];
  const cut = [a[0] + (b[0] - a[0]) * h.t, a[1] + (b[1] - a[1]) * h.t];
  return { path: [cut, ...path.slice(h.i + 1)], atM: h.along };
}
