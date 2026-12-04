// 내 걸음 속도 배우기 (2026-12-04)
//
// 기준 속도(걷기 1.2 · 뛰기 2.2 m/s)는 사람마다 맞지 않는다. 정류장(역)까지 걸어가는 동안 GPS 위치로 내 속도를 재고,
// 모이면 서버에 묻을 때 요청 머리 "X-My-Speeds: walk=1.35,run=2.60"으로 보낸다. 서버는 그 요청에만 쓰고 저장하지 않는다.
// 잰 값은 이 브라우저(localStorage)에만 둔다.
//
// 재는 법: 위치 오차가 ACCURACY_MAX_M 이하인 점만 쓰고, 앞 점에서 WINDOW_SEC 이상 지나면 그 사이 평균 속도 하나를 얻는다.
//   STILL_MPS보다 느리면 신호를 기다렸거나 서 있던 것이라 버리고, RUN_FROM_MPS 넘으면 뛰기, 아니면 걷기로 센다.
//   버스·지하철을 탄 뒤에는 재지 않는다 (부르는 쪽이 첫 정류장에 닿기 전까지만 넘긴다).
// 쓰는 값: 최근 KEEP개의 가운데 값(평균은 GPS가 튄 값에 끌려간다). MIN_SAMPLES개가 모여야 쓴다.

import { report } from "./report.js";

const KEY = "runornot.mypace";
export const ACCURACY_MAX_M = 20;
export const WINDOW_SEC = 15;
export const STILL_MPS = 0.6;
export const RUN_FROM_MPS = 1.9;
export const TOP_MPS = 5.0; // 이보다 빠르면 GPS가 튄 것이거나 탈것이다
export const KEEP = 40;
export const MIN_SAMPLES = 5;

function load() {
  try {
    const v = JSON.parse(localStorage.getItem(KEY));
    return { walk: Array.isArray(v?.walk) ? v.walk : [], run: Array.isArray(v?.run) ? v.run : [] };
  } catch {
    return { walk: [], run: [] };
  }
}

function save(v) {
  try {
    localStorage.setItem(KEY, JSON.stringify(v));
  } catch {
    // 저장소를 못 쓰면 기준 속도를 쓴다.
  }
}

function median(xs) {
  if (xs.length < MIN_SAMPLES) return null;
  const s = [...xs].sort((a, b) => a - b);
  const m = s.length >> 1;
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

// 지금 쓸 내 속도 { walk, run } (모자라면 그 값은 null)
export function mySpeeds() {
  const v = load();
  return { walk: median(v.walk), run: median(v.run), walkCount: v.walk.length, runCount: v.run.length };
}

// 서버에 붙일 요청 머리. 잰 값이 없으면 빈 객체
export function speedHeaders() {
  const { walk, run } = mySpeeds();
  const parts = [];
  if (walk != null) parts.push(`walk=${walk.toFixed(2)}`);
  if (run != null) parts.push(`run=${run.toFixed(2)}`);
  return parts.length ? { "X-My-Speeds": parts.join(",") } : {};
}

// 한 번 잰 속도를 넣는다 (시험에서도 쓴다)
export function addSample(mps) {
  if (!(mps >= STILL_MPS && mps <= TOP_MPS)) return;
  const v = load();
  const list = mps > RUN_FROM_MPS ? v.run : v.walk;
  list.push(Math.round(mps * 100) / 100);
  if (list.length > KEEP) list.splice(0, list.length - KEEP);
  save(v);
}

export function forgetSpeeds() {
  save({ walk: [], run: [] });
}

// 걷는 동안 위치를 넣는 재개. feed({lat,lng,accuracy}, ms)를 부르면 된다. 처음부터 다시 재려면 새로 만든다.
// 다 걸었으면 feed.finish()를 부른다: 이번에 잰 값의 가운데 값을 서버로 보낸다 (익명, usage_log.py "speed")
// ticket: 이 안내의 표 (서버가 답에 붙여 준 것)
export function paceMeter(distanceM, ticket = null) {
  let anchor = null;
  const got = [];
  function feed(p, at = Date.now()) {
    if (!p || !(p.accuracy <= ACCURACY_MAX_M)) return;
    if (!anchor) {
      anchor = { p, at };
      return;
    }
    const sec = (at - anchor.at) / 1000;
    if (sec < WINDOW_SEC) return;
    const mps = distanceM(anchor.p, p) / sec;
    addSample(mps);
    if (mps >= STILL_MPS && mps <= TOP_MPS) got.push(mps);
    anchor = { p, at };
  }
  feed.finish = () => {
    if (got.length < 2) return;
    const mid = (xs) => {
      if (!xs.length) return null;
      const s = [...xs].sort((a, b) => a - b);
      return s[s.length >> 1];
    };
    report("speed", {
      walk: mid(got.filter((v) => v <= RUN_FROM_MPS)),
      run: mid(got.filter((v) => v > RUN_FROM_MPS)),
      samples: got.length,
    }, ticket);
    got.length = 0;
  };
  return feed;
}
