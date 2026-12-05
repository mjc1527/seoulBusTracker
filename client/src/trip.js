// 목적지 경로 — 화면이 쓰는 함수들. 서버에 묻는 것과 거리 계산뿐이다.
// 계산은 서버(GET /api/places, POST /api/trip)가 한다.

import { speedHeaders } from "./mypace.js";
import { USE_MOCK } from "./api.js";
import { distanceM } from "./runornot.js";

// ---------------------------------------------------------------- 설정값 (시연해 보고 고친다)
export const ALIGHT_NOTICE_M = 300; // 내릴 정류소가 이 거리 안에 들어오면 "곧 내리세요"와 다음 버스 안내를 한다
export const BUS_MPS = 6; // 버스의 평균 속도(m/s, 약 22 km/h). 내릴 정류소까지 남은 시간을 어림할 때 쓴다
export const MAX_MAP_ROUTES = 4; // 지도에 버스를 띄우는 노선 수의 상한. 노선마다 서울시 API를 부르므로 한도를 아낀다
export const MULTI_REFRESH_MS = 30_000; // 노선이 여럿일 때 버스 위치를 다시 받는 간격. 하나일 때(20초)보다 길게 둔다
export const SUBWAY_REFRESH_MS = 30_000; // 지도의 지하철 열차 위치를 다시 받는 간격 (서울시 지하철 실시간 API 하루 1,000번)
export const FRONTIER_REFRESH_MS = 30_000; // 첫 버스를 타기 전, 프런티어(정류소에서 탈 수 있는 버스들)를 다시 구하는 간격
// 완충 박스: 맨 앞 차가 프런티어에서 빠졌지만 아직 오고 있으면(못 탐 목록에 있다), 놓쳤다고 하기 전에 한 번 더 본다.
// 서버가 도착 예측을 20초 기억하므로 그보다 늦게 다시 묻는다. 그 전에 온 답은 같은 예측이라 "다시 봤다"로 치지 않는다.
export const BOX_RECHECK_MS = 21_000;
export const BOX_MIN_MS = 20_000;
export const STOP_REACHED_M = 60; // 첫 정류소에 이만큼 가까워지면 "정류소에 닿았다"
export const REPLAN_COOLDOWN_MS = 120_000; // 저절로 새로 찾는 것은 이 간격보다 자주 하지 않는다 (서울시 경로 조회 한도)
export const GUIDE_MAX_MS = 30 * 60_000; // 안내를 시작하고 이만큼 지나면 다시 구하기와 버스 위치 받기를 멈춘다 (켜 두고 잊은 화면이 한도를 쓰지 않게)
export const FRONTIER_ROUTES = 3; // 프런티어를 다시 구할 때 묻는 후보 수. 맨 앞과 다음 버스 두 대가 쓰는 후보만 묻는다
export const RIDE_REFRESH_MS = 60_000; // 버스를 탄 뒤 경유 정류소의 도착 시각을 다시 받는 간격
export const BOARDED_M = 150; // 정류소에 닿은 뒤 이만큼 멀어지면 버스를 탄 것으로 보고, 프런티어를 그만 구한다
// 지하철: 땅속에서는 휴대폰 위치가 거의 안 바뀐다(2026-12-02 점검). 그래서 탔는지·내릴 때를 위치만으로 보지 않고 시간으로도 본다.
export const SUBWAY_STATION_M = 250; // 역에 닿았다: 역 좌표(가운데)에서 이 안. 출입구는 가운데에서 100~200 m 떨어지기도 한다
export const SUBWAY_BOARDED_M = 500; // 역에 닿은 뒤 이만큼 멀어지면 열차를 탄 것
export const SUBWAY_BOARD_AFTER_MS = 30_000; // 역에 닿았고 탈 열차가 오기로 한 때에서 이만큼 지나면 탄 것으로 본다 (위치가 안 바뀌어도)
export const SUBWAY_NOTICE_SEC = 90; // 내릴 역에 닿기 이만큼 전에 "곧 내리세요" (역 사이 2분쯤이라 한 정거장 앞)
export const SUBWAY_MPS = 9; // 열차의 평균 속도(m/s, 약 33 km/h). 내릴 역까지 남은 시간을 어림할 때

async function getJson(url, options) {
  const res = await fetch(url, options);
  if (!res.ok) throw new Error(`서버 응답 오류 (${res.status})`);
  return res.json();
}

// 장소 이름으로 찾기. [{ name, lat, lng }]
export async function searchPlaces(word) {
  const data = await getJson(USE_MOCK ? "/mock-places.json" : `/api/places?q=${encodeURIComponent(word)}`);
  return data.places;
}

// 내 위치 → 목적지의 경로 후보와 프런티어. { candidates(도착이 빠른 순서), frontier: { stop, options } | null }
// 위치는 주소(URL)에 넣지 않고 본문으로 보낸다. exitSec은 건물 나오는 시간이다.
export async function planTrip(position, dest, exitSec = 0) {
  if (USE_MOCK) return getJson("/mock-trip.json");
  return getJson("/api/trip", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...speedHeaders() }, // 내 걸음 속도 (mypace.js)
    body: JSON.stringify({ lat: position.lat, lng: position.lng, destLat: dest.lat, destLng: dest.lng, exitSec }),
  });
}

// 내 자리가 든 건물의 테두리 [[위도, 경도], ...]. 건물 밖이면 null. 위치는 본문으로 보낸다
export async function fetchBuildingOutline(position) {
  if (USE_MOCK) return null;
  const data = await getJson("/api/building", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ lat: position.lat, lng: position.lng }),
  });
  return data.outline;
}

// 프런티어를 다시 구한다. candidates는 그 정류소에서 타는 후보들({ legs, apiMinutes, distanceM })이다.
// 경로 조회를 다시 부르지 않으려고, 처음 받은 후보를 그대로 돌려보낸다. { stop, options }
// insideSec: 지하철 역에 닿은 뒤 지난 초. 서버가 승강장까지 남은 시간에서 뺀다
export async function refreshFrontier(position, dest, stopId, candidates, exitSec = 0, insideSec = 0) {
  if (USE_MOCK) return (await getJson("/mock-trip.json")).frontier;
  return getJson("/api/frontier", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...speedHeaders() }, // 내 걸음 속도 (mypace.js)
    body: JSON.stringify({
      lat: position.lat,
      lng: position.lng,
      destLat: dest.lat,
      destLng: dest.lng,
      exitSec,
      stopId,
      candidates,
      insideSec: Math.min(1800, Math.max(0, Math.round(insideSec))),
    }),
  });
}

// 탄 버스가 내릴 정류소까지 지나는 정류소와 정류소마다 닿는 시간. { alightSeq, stops: [{ seq, id, name, etaSec, estimated }], prev }
// prev: 버스가 마지막으로 지난 정류소 { seq, id, name } (모르면 null). 화면이 "지금 prev와 stops[0] 사이"를 띄운다.
// 내 위치는 보내지 않는다 (그래서 주소에 넣어도 된다).
let mockRideStart = null; // 목 모드: 처음 경유 정류소를 물은 때
// alightName은 목 모드만 쓴다 (내릴 곳에서 목록을 끊는다. 서버는 alightId로 끊는다)
export async function fetchRide({ routeId, vehId, boardSeq, alightId, alightName }) {
  if (USE_MOCK) {
    // 서버처럼: 처음 물은 때부터 시간이 흐르면 버스가 정류소를 지나 간다 (지난 것은 빼고 마지막으로 지난 것이 prev)
    const line = ["숭실대중문앞", "숭실대입구역", "상도역", "장승배기", "노량진역", "한강대교남단", "용산역", "서울역버스환승센터"];
    const end = line.indexOf(alightName);
    const names = end > 0 ? line.slice(0, end + 1) : line;
    mockRideStart ??= Date.now();
    const t = (Date.now() - mockRideStart) / 1000;
    const all = names.map((name, k) => ({ seq: boardSeq + k, id: `m${k}`, name, etaSec: k === 0 ? -1 : 90 + (k - 1) * 120 - t,
      estimated: k > 3 }));
    const ahead = all.filter((x) => x.etaSec >= 0 || x.seq === boardSeq + names.length - 1);
    const gone = all.filter((x) => !ahead.includes(x));
    const last = gone[gone.length - 1];
    return {
      alightSeq: boardSeq + names.length - 1,
      prev: last ? { seq: last.seq, id: last.id, name: last.name } : null,
      stops: ahead.map((x) => ({ ...x, etaSec: Math.max(0, Math.round(x.etaSec)) })),
    };
  }
  const q = new URLSearchParams({ routeId, vehId, boardSeq: String(boardSeq), alightId });
  return getJson(`/api/ride?${q}`);
}

// ---------------------------------------------------------------- 지하철 (2026-12-02)
// 구간(leg)은 버스와 지하철이 같은 모양이다. 지하철은 mode "subway", routeId "subway:7", routeName "7호선",
// line "7", toward "남성 방면"(승강장 안내처럼 다음 역), path(지나는 역들의 좌표), stations(역 이름들)를 더 갖는다.
// 노선 색 (서울 지하철 노선도의 색). 열차 마커·지하철 구간 선·이름표에 쓴다
export const LINE_COLORS = {
  1: "#0052A4", 2: "#00A84D", 3: "#EF7C1C", 4: "#00A5DE", 5: "#996CAC", 6: "#CD7C2F", 7: "#747F00", 8: "#E6186C",
  9: "#BDB092", 경의중앙: "#77C4A3", 수인분당: "#F5A200", 신분당: "#D4003B", 공항철도: "#0090D2", 경춘: "#0C8E72",
  우이신설: "#B0CE18", 경강: "#003DA5", 서해: "#81A914", "GTX-A": "#9A6292",
};
export const lineColor = (line) => LINE_COLORS[line] ?? "#475569";

export const isSubway = (leg) => leg?.mode === "subway" || String(leg?.routeId ?? "").startsWith("subway:");

// 말과 화면에 쓰는 탈것 이름. 버스 "753번 버스", 지하철 "7호선 남성 방면 열차"
export function rideName(leg) {
  if (isSubway(leg)) return `${leg.routeName}${leg.toward ? ` ${leg.toward}` : ""} 열차`;
  return `${leg.routeName}번 버스`;
}
// 짧은 이름. 버스 "753번", 지하철 "7호선"
export function shortName(leg) {
  return isSubway(leg) ? leg.routeName : `${leg.routeName}번`;
}
// "버스" 또는 "열차"
export function vehicleWord(leg) {
  return isSubway(leg) ? "열차" : "버스";
}

// 지하철 구간의 달릴지 말지. 버스의 askRunOrNot과 같은 모양의 답이 온다 (busVehId 자리에 열차 번호).
// from: 지하철에서 내려 갈아탈 때의 앞 구간. 같은 역이면 서버가 역 안 환승 거리로 센다 (땅 위로 나가지 않는다).
export async function askRunOrNotSubway({ leg, position, exitSec, from }) {
  if (USE_MOCK) {
    const c = (await getJson("/mock-trip.json")).candidates.find((x) => isSubway(x.legs[0]));
    return { ...c.first, stop: { id: leg.board.id, seq: null, name: leg.board.name } };
  }
  const st = (s) => ({ id: s.id, name: s.name, lat: s.lat, lng: s.lng });
  const via = isSubway(from) ? { fromLine: from.line, fromStation: from.alight.name } : {};
  return getJson("/api/run-or-not-subway", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...speedHeaders() }, // 내 걸음 속도 (mypace.js)
    body: JSON.stringify({
      lat: position.lat, lng: position.lng, exitSec: exitSec ?? 0, line: leg.line, board: st(leg.board), alight: st(leg.alight),
      ...via,
    }),
  });
}

// 탄 열차가 내릴 역까지 지나는 역과 역마다 닿는 시간. 버스의 fetchRide와 같은 모양으로 바꿔 돌려준다.
// sinceBoardSec: 탄 뒤 지난 초. 서버가 탄 열차를 위치 응답에서 못 찾으면 이것으로 어림한다.
let mockTrainStart = null; // 목 모드: 처음 탄 열차의 역을 물은 때
export async function fetchSubwayRide({ leg, trainNo, sinceBoardSec }) {
  if (USE_MOCK) {
    // 서버처럼: 시간이 흐르면 열차가 역을 지나 간다. 역 사이 100초
    mockTrainStart ??= Date.now();
    const t = (Date.now() - mockTrainStart) / 1000;
    const names = leg.stations?.length ? leg.stations : [leg.board.name, leg.alight.name];
    const at = Math.min(names.length - 2, Math.floor(t / 100));
    const stops = names.slice(at + 1).map((name, k) => ({
      name, seq: k + 1, id: name, etaSec: Math.max(0, Math.round((at + 1 + k) * 100 - t)), estimated: true,
    }));
    return { alightSeq: stops.length || null, stops, trainAt: names[at], prev: { name: names[at] } };
  }
  const q = new URLSearchParams({ line: leg.line, trainNo: trainNo ?? "0", board: leg.board.name, alight: leg.alight.name });
  if (sinceBoardSec != null) q.set("sinceBoard", String(Math.min(7200, Math.max(0, Math.round(sinceBoardSec)))));
  const data = await getJson(`/api/subway-ride?${q}`);
  const stops = (data.stops ?? []).map((s, i) => ({ ...s, seq: i + 1, id: s.name }));
  // 열차가 있는 역 = 마지막으로 지난(닿은) 역. 화면이 "지금 그 역과 다음 역 사이"를 띄운다
  return { alightSeq: stops.length || null, stops, trainAt: data.trainAt, prev: data.trainAt ? { name: data.trainAt } : null };
}

// 노선 전체의 선 (열차를 누르면 점선으로 그린다). { path: [[[위도, 경도], [위도, 경도]], ...] } — 이웃한 두 역마다 한 토막
// at·to(역 이름)를 주면 at역 → to역의 길 { path: [[위도, 경도], ...] } (열차가 탈 역까지 오는 길)
export async function fetchSubwayLine(line, at, to) {
  if (USE_MOCK) return { path: [] };
  const q = new URLSearchParams({ line });
  if (at && to) {
    q.set("at", at);
    q.set("to", to);
  }
  return getJson(`/api/subway-line?${q}`);
}

// 노선의 열차 위치를 지도에 놓을 수 있는 모양(버스와 같은 칸)으로. [{ vehId, lat, lng, bearing, ... }]
export async function fetchTrains(line) {
  if (USE_MOCK) return [{ vehId: "7352", plate: "7352", lat: 37.4962, lng: 126.9545, bearing: 120, stopped: false }];
  const data = await getJson(`/api/trains?line=${encodeURIComponent(line)}`);
  return (data.trains ?? []).map((t) => ({
    vehId: t.trainNo,
    plate: t.trainNo,
    lat: t.lat,
    lng: t.lng,
    bearing: t.bearing,
    stopped: t.status === "1", // 역에 도착해 서 있다
    dataAgeSec: t.ageSec,
    mode: "subway",
    line: t.line,
    toward: t.toward,
    dest: t.dest,
    station: t.station,
    express: t.express,
    last: t.last,
    ahead: t.ahead ?? [], // [[지금부터 초, 위도, 경도], ...] 다음 응답까지 마커가 따라갈 길
    band: t.band ?? [], // [[지금부터 초, [[위도, 경도], ...]], ...] 열차가 있을 만한 노선 위 범위 (버스의 띠와 같다)
  }));
}

// 후보들에 나오는 노선을 지도에 띄울 순서로. 지금 안내하는 경로(legs)의 노선이 먼저다. [{ routeId, routeName }]
export function tripRoutes(candidates, legs) {
  const ordered = legs ? [{ legs }, ...candidates] : candidates;
  const seen = new Map();
  for (const c of ordered) {
    for (const leg of c?.legs ?? []) {
      if (!seen.has(leg.routeId)) seen.set(leg.routeId, leg.routeName);
    }
  }
  return [...seen].slice(0, MAX_MAP_ROUTES).map(([routeId, routeName]) => ({ routeId, routeName }));
}

export function distanceTo(position, stop) {
  return distanceM(position, stop);
}

// 초를 "38분" 또는 "1시간 5분"으로
export function minutes(sec) {
  const m = Math.max(0, Math.round(sec / 60));
  return m < 60 ? `${m}분` : `${Math.floor(m / 60)}시간 ${m % 60}분`;
}

// 지금부터 sec초 뒤의 시각 "14:32"
export function clockAfter(fromMs, sec) {
  return new Date(fromMs + sec * 1000).toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", hour12: false });
}

// 지도에서 누른 신호등 횡단보도의 지금 신호. { live, green, remainSec, pattern } (live가 false면 못 받았다)
// mark는 서버가 준 횡단보도 표시다 (itstId, ends 또는 learnedKey). 내 위치는 보내지 않는다.
// learnedKey는 실시간이 없어 직접 재서 배운 신호등이다: 서버가 계산만 한다 (source "learned")
export async function fetchSignal(mark) {
  if (USE_MOCK) return { live: false };
  if (mark.learnedKey) return getJson(`/api/signal-learned?${new URLSearchParams({ key: mark.learnedKey })}`);
  if (!mark.itstId) return { live: false };
  const [[aLat, aLng], [bLat, bLng]] = mark.ends;
  const q = new URLSearchParams({ itst: mark.itstId, aLat, aLng, bLat, bLng });
  return getJson(`/api/signal?${q}`);
}

// 말로 찾기: 브라우저의 음성 인식(크롬·삼성 인터넷·사파리). 없으면 null
export const SpeechRecognizer =
  typeof window !== "undefined" ? window.SpeechRecognition || window.webkitSpeechRecognition || null : null;
