// 목적지 경로 — 화면이 쓰는 함수들. 서버에 묻는 것과 거리 계산뿐이다.
// 계산은 서버(GET /api/places, POST /api/trip)가 한다.

import { USE_MOCK } from "./api.js";
import { distanceM } from "./runornot.js";

// ---------------------------------------------------------------- 설정값 (시연해 보고 고친다)
export const ALIGHT_NOTICE_M = 300; // 내릴 정류소가 이 거리 안에 들어오면 "곧 내리세요"와 다음 버스 안내를 한다
export const BUS_MPS = 6; // 버스의 평균 속도(m/s, 약 22 km/h). 내릴 정류소까지 남은 시간을 어림할 때 쓴다
export const MAX_MAP_ROUTES = 4; // 지도에 버스를 띄우는 노선 수의 상한. 노선마다 서울시 API를 부르므로 한도를 아낀다
export const MULTI_REFRESH_MS = 30_000; // 노선이 여럿일 때 버스 위치를 다시 받는 간격. 하나일 때(15초)보다 길게 둔다
export const FRONTIER_REFRESH_MS = 30_000; // 첫 버스를 타기 전, 프런티어(정류소에서 탈 수 있는 버스들)를 다시 구하는 간격
export const STOP_REACHED_M = 60; // 첫 정류소에 이만큼 가까워지면 "정류소에 닿았다"
export const REPLAN_COOLDOWN_MS = 120_000; // 저절로 새로 찾는 것은 이 간격보다 자주 하지 않는다 (서울시 경로 조회 한도)
export const GUIDE_MAX_MS = 30 * 60_000; // 안내를 시작하고 이만큼 지나면 다시 구하기와 버스 위치 받기를 멈춘다 (켜 두고 잊은 화면이 한도를 쓰지 않게)
export const FRONTIER_ROUTES = 3; // 프런티어를 다시 구할 때 묻는 후보 수. 맨 앞과 다음 버스 두 대가 쓰는 후보만 묻는다
export const RIDE_REFRESH_MS = 60_000; // 버스를 탄 뒤 경유 정류소의 도착 시각을 다시 받는 간격
export const BOARDED_M = 150; // 정류소에 닿은 뒤 이만큼 멀어지면 버스를 탄 것으로 보고, 프런티어를 그만 구한다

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
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ lat: position.lat, lng: position.lng, destLat: dest.lat, destLng: dest.lng, exitSec }),
  });
}

// 프런티어를 다시 구한다. candidates는 그 정류소에서 타는 후보들({ legs, apiMinutes, distanceM })이다.
// 경로 조회를 다시 부르지 않으려고, 처음 받은 후보를 그대로 돌려보낸다. { stop, options }
export async function refreshFrontier(position, dest, stopId, candidates, exitSec = 0) {
  if (USE_MOCK) return (await getJson("/mock-trip.json")).frontier;
  return getJson("/api/frontier", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      lat: position.lat,
      lng: position.lng,
      destLat: dest.lat,
      destLng: dest.lng,
      exitSec,
      stopId,
      candidates,
    }),
  });
}

// 탄 버스가 내릴 정류소까지 지나는 정류소와 정류소마다 닿는 시간. { alightSeq, stops: [{ seq, id, name, etaSec, estimated }] }
// 내 위치는 보내지 않는다 (그래서 주소에 넣어도 된다).
export async function fetchRide({ routeId, vehId, boardSeq, alightId }) {
  if (USE_MOCK) return { alightSeq: null, stops: [] };
  const q = new URLSearchParams({ routeId, vehId, boardSeq: String(boardSeq), alightId });
  return getJson(`/api/ride?${q}`);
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
