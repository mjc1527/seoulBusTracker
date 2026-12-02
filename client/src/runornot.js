// 달릴지 말지 (이슈 #14) — 화면이 쓰는 함수들
// 서버에 묻기, 내 위치 받기, 건물 나오는 시간 저장하기, 소리와 알림으로 알리기.
// 화면(RunOrNot.jsx)은 이 함수들을 이어 붙이기만 한다.

import { USE_MOCK } from "./api.js";

// ---------------------------------------------------------------- 설정값
// 모두 임시 값이다. 숭실대 일대에서 시연해 보고 고친다.
export const SAME_PLACE_RADIUS_M = 30; // 출발한 위치가 저장해 둔 위치에서 이 거리 안이면 같은 장소로 본다
export const OUTSIDE_ACCURACY_M = 20; // 위치의 오차가 이보다 작으면 건물 밖이라고 본다 (건물 안에서는 오차가 크다)
export const OUTSIDE_MOVE_M = 15; // 그리고 출발한 곳에서 이만큼은 움직였어야 밖으로 나온 것으로 본다
export const EXIT_MEASURE_MAX_SEC = 300; // 이 시간이 지나도 밖으로 나왔다고 판단하지 못하면 재기를 그만둔다
export const PRECISE_TIMEOUT_MS = 6_000; // 정밀한 위치(GPS)를 이 시간 안에 못 받으면 덜 정밀한 위치로 다시 청한다
export const POSITION_TIMEOUT_MS = 10_000; // 덜 정밀한 위치도 이 시간 안에 못 받으면 실패로 본다
export const COARSE_MAX_AGE_MS = 60_000; // 덜 정밀한 위치는 1분 안에 받아 둔 것이 있으면 그것을 쓴다

// 개발용: client/.env에 VITE_FAKE_POSITION=37.4963,126.9575 처럼 적으면 그 좌표를 내 위치로 쓴다.
// 노트북에는 GPS가 없어서 위치가 수백 m씩 틀린다. 책상에서 화면을 확인할 때 쓴다.
const FAKE_POSITION = parsePosition(import.meta.env.VITE_FAKE_POSITION);

const PLACES_KEY = "runornot.places"; // 저장해 둔 장소들 (이 브라우저에만 있다. 서버로 보내지 않는다)
const STOP_KEY = "runornot.stop"; // 마지막으로 고른 정류소

function parsePosition(text) {
  const [lat, lng] = String(text ?? "").split(",").map(Number);
  return Number.isFinite(lat) && Number.isFinite(lng) ? { lat, lng, accuracy: 5 } : null;
}

// ---------------------------------------------------------------- 서버에 묻기
async function getJson(url, options) {
  const res = await fetch(url, options);
  if (!res.ok) throw new Error(`서버 응답 오류 (${res.status})`);
  return res.json();
}

// 노선의 정류소 목록. { routeId, stops: [{ seq, id, arsId, name, lat, lng, direction }] }
export function fetchStops(routeId) {
  return getJson(USE_MOCK ? "/mock-stops.json" : `/api/stops/${routeId}`);
}

// 달릴지 말지를 묻는다. 내 위치는 주소(URL)에 넣지 않고 본문으로 보낸다.
export function askRunOrNot({ routeId, stop, position, exitSec }) {
  if (USE_MOCK) return getJson("/mock-run-or-not.json");
  return getJson("/api/run-or-not", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      routeId,
      stopId: stop.id,
      seq: stop.seq,
      lat: position.lat,
      lng: position.lng,
      exitSec: exitSec ?? 0,
    }),
  });
}

// ---------------------------------------------------------------- 내 위치
export function canLocate() {
  return FAKE_POSITION != null || "geolocation" in navigator;
}

function toPosition(p) {
  return { lat: p.coords.latitude, lng: p.coords.longitude, accuracy: p.coords.accuracy };
}

// 내 위치를 한 번 받는다. { lat, lng, accuracy(오차, m) }
export function getPosition() {
  if (FAKE_POSITION) return Promise.resolve(FAKE_POSITION);
  return new Promise((resolve, reject) => {
    if (!("geolocation" in navigator)) {
      reject(new Error("이 브라우저는 위치 기능을 쓸 수 없습니다."));
      return;
    }
    // 먼저 정밀한 위치(GPS)를 청한다. 노트북처럼 GPS가 없는 기기는 여기서 답이 오지 않고 시간만 간다.
    // 그때는 덜 정밀한 위치(와이파이 등)로 한 번 더 청한다. 권한이 꺼져 있으면(code 1) 다시 청하지 않는다.
    navigator.geolocation.getCurrentPosition(
      (p) => resolve(toPosition(p)),
      (first) => {
        if (first.code === 1) {
          reject(new Error(positionErrorText(first)));
          return;
        }
        navigator.geolocation.getCurrentPosition(
          (p) => resolve(toPosition(p)),
          (e) => reject(new Error(positionErrorText(e))),
          { enableHighAccuracy: false, timeout: POSITION_TIMEOUT_MS, maximumAge: COARSE_MAX_AGE_MS }
        );
      },
      { enableHighAccuracy: true, timeout: PRECISE_TIMEOUT_MS, maximumAge: 5_000 }
    );
  });
}

// 내 위치가 바뀔 때마다 onChange({ lat, lng, accuracy })를 부른다. 지도의 "내 위치" 점이 나를 따라오게 하는 데 쓴다.
// 그만두는 함수를 돌려준다. 위치는 이 브라우저 안에서만 쓰고 서버로 보내지 않는다.
export function watchPosition(onChange) {
  if (FAKE_POSITION || !("geolocation" in navigator)) return () => {};
  const watchId = navigator.geolocation.watchPosition(
    (p) => onChange(toPosition(p)),
    () => {}, // 못 받으면 다음 값을 기다린다. 점은 마지막 자리에 남는다
    { enableHighAccuracy: true, maximumAge: 5_000 }
  );
  return () => navigator.geolocation.clearWatch(watchId);
}

function positionErrorText(e) {
  if (e.code === 1) return "위치 권한이 꺼져 있습니다. 브라우저에서 위치를 허용해 주세요.";
  if (e.code === 3) return "위치를 제때 받지 못했습니다. 다시 눌러 주세요.";
  return "위치를 받지 못했습니다.";
}

// 두 좌표 사이의 거리(m). 가까운 거리에서만 쓰므로 평면으로 셈한다.
export function distanceM(a, b) {
  const dy = (a.lat - b.lat) * 110_540;
  const dx = (a.lng - b.lng) * 111_320 * Math.cos((a.lat * Math.PI) / 180);
  return Math.hypot(dx, dy);
}

export function nearestStop(stops, position) {
  let best = null;
  for (const stop of stops) {
    const d = distanceM(position, stop);
    if (!best || d < best.d) best = { stop, d };
  }
  return best?.stop ?? null;
}

// ---------------------------------------------------------------- 건물 나오는 시간 (이슈의 6번)
// 저장하는 모양: [{ lat, lng, exitSec, savedAt }]
// 내 위치와 저장한 장소는 이 브라우저의 localStorage에만 둔다.
function readJson(key, fallback) {
  try {
    const value = JSON.parse(localStorage.getItem(key));
    return value ?? fallback;
  } catch {
    return fallback; // 저장소를 못 쓰거나 내용이 망가졌으면 없는 것으로 본다
  }
}

function writeJson(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // 저장소를 못 쓰면(사생활 보호 모드 등) 저장하지 않는다. 화면은 그대로 동작한다.
  }
}

function isPlace(p) {
  return p && [p.lat, p.lng, p.exitSec].every(Number.isFinite) && p.exitSec >= 0 && p.exitSec <= 900;
}

export function loadPlaces() {
  const places = readJson(PLACES_KEY, []);
  return Array.isArray(places) ? places.filter(isPlace) : [];
}

// 출발한 위치에서 SAME_PLACE_RADIUS_M 안에 저장해 둔 장소가 있으면 가장 가까운 것을 돌려준다.
export function findPlace(places, position) {
  let best = null;
  for (const place of places) {
    const d = distanceM(position, place);
    if (d <= SAME_PLACE_RADIUS_M && (!best || d < best.d)) best = { place, d };
  }
  return best?.place ?? null;
}

// 이 위치의 "건물 나오는 시간"을 저장한다. 같은 장소가 이미 있으면 그 값을 바꾼다.
// exitSec이 null이면 그 장소를 지운다. 바뀐 목록을 돌려준다.
export function savePlace(position, exitSec) {
  const places = loadPlaces().filter((p) => distanceM(position, p) > SAME_PLACE_RADIUS_M);
  if (exitSec != null) {
    const sec = Math.min(900, Math.max(0, Math.round(exitSec)));
    places.push({ lat: position.lat, lng: position.lng, exitSec: sec, savedAt: Date.now() });
  }
  writeJson(PLACES_KEY, places);
  return places;
}

// 출발한 뒤 건물 밖으로 나올 때까지 걸린 시간을 잰다.
//   밖으로 나왔다 = 위치의 오차가 OUTSIDE_ACCURACY_M 이하이고, 출발한 곳에서 OUTSIDE_MOVE_M 넘게 움직였다
// 건물 안에서는 GPS가 잘 안 잡혀 오차가 크고, 밖으로 나오면 작아진다는 것을 쓴다. (시연에서 맞는지 확인해야 한다)
// 출발할 때 이미 오차가 작으면 밖에서 출발한 것이므로 재지 않는다.
// onDone(초)을 한 번 부른다. 재기를 그만두는 함수를 돌려준다.
export function measureExit(start, startedAt, onDone) {
  if (FAKE_POSITION || !("geolocation" in navigator)) return () => {};
  if (start.accuracy <= OUTSIDE_ACCURACY_M) return () => {};
  let finished = false;
  const stop = () => {
    if (finished) return;
    finished = true;
    navigator.geolocation.clearWatch(watchId);
    clearTimeout(timer);
  };
  const watchId = navigator.geolocation.watchPosition(
    (p) => {
      const now = toPosition(p);
      if (now.accuracy <= OUTSIDE_ACCURACY_M && distanceM(start, now) >= OUTSIDE_MOVE_M) {
        stop();
        onDone((Date.now() - startedAt) / 1000);
      }
    },
    () => {}, // 위치를 못 받으면 다음 값을 기다린다
    { enableHighAccuracy: true, maximumAge: 0 }
  );
  const timer = setTimeout(stop, EXIT_MEASURE_MAX_SEC * 1000);
  return stop;
}

// ---------------------------------------------------------------- 고른 정류소 기억하기
export function loadStopKey() {
  const key = readJson(STOP_KEY, null);
  return typeof key === "string" ? key : null;
}

export function saveStopKey(key) {
  writeJson(STOP_KEY, key);
}

// 같은 정류소 ID가 노선에 두 번 나올 수 있어서 순번을 같이 쓴다.
export function stopKey(stop) {
  return `${stop.id}:${stop.seq}`;
}

// ---------------------------------------------------------------- 알리기 (이슈의 10번)
// 브라우저는 사용자가 누른 직후가 아니면 소리를 막기도 한다. 버튼을 누른 순간에 한 번 불러 둔다.
export function prepareToTell() {
  try {
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel(); // 앞의 말이 남아 있으면 끊는다
      window.speechSynthesis.speak(new SpeechSynthesisUtterance(""));
    }
    if ("Notification" in window && Notification.permission === "default") {
      Notification.requestPermission().catch(() => {});
    }
  } catch {
    // 소리나 알림을 못 써도 화면의 글자로는 알려 준다.
  }
}

// 답을 소리로 읽고, 허용돼 있으면 알림도 띄운다.
export function tell(message) {
  try {
    if ("speechSynthesis" in window) {
      const speech = new SpeechSynthesisUtterance(message);
      speech.lang = "ko-KR";
      window.speechSynthesis.speak(speech);
    }
  } catch {
    // 소리를 못 내도 계속한다.
  }
  try {
    if ("Notification" in window && Notification.permission === "granted") {
      new Notification("달릴지 말지", { body: message, tag: "run-or-not" }); // tag: 앞의 알림을 새것으로 바꾼다
    }
  } catch {
    // 안드로이드 크롬처럼 이 방식의 알림을 막는 브라우저가 있다. 그때는 소리와 화면으로만 알린다.
  }
}
