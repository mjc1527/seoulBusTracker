import { useEffect, useRef } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { placeIcon } from "./placeIcon.js";
import { trimWalk } from "./walkTrim.js";
import { fetchBuildingOutline, fetchSignal, fetchSubwayLine, lineColor } from "./trip.js";
import { mySpeeds } from "./mypace.js";
import { distanceM } from "./runornot.js";

// 지도를 처음 보여 줄 위치와 확대 정도 (서울시청 부근)
const SEOUL_CENTER = [37.5665, 126.978];
const START_ZOOM = 12;

// 마커의 부드러운 이동 (핵심 기능 2번: "다음 좌표까지 부드럽게 이동시킨다")
// 서버가 "지금 자리"(서울시 좌표를 노선·역 사이 시간으로 앞당긴 것)와 "앞으로 있을 자리(ahead)"를 준다.
// 새 응답이 오면 지금 보이는 자리에서 지금 자리까지 1초 동안 따라잡고, 그 뒤로는 ahead를 시간에 맞춰 따라간다.
// (2026-12-04 전에는 받은 좌표까지 갱신 주기 15초 동안 미끄러져 갔다. 그래서 늘 한 주기 뒤에 있었고,
//  기록으로 재 보니 화면 버스가 실제보다 중앙값 124 m 뒤였다. 지금 방식은 73 m — server/predict.py)
// ahead가 없는 버스(서 있거나 방향을 모르는 버스)는 받은 자리로 1초 동안 옮기고 그대로 둔다.
const MAX_GLIDE_M = 2000; // 이보다 멀리 뛰면 이동이 아니라 초기화로 보고 바로 옮긴다 (server/main.py의 MAX_JUMP_M과 같다)

// 내 위치 표시
const LOCATE_ZOOM = 16;
const FOLDED_ZOOM = 17; // 휴대폰에서 카드를 접으면 내 위치를 이만큼 확대해 보여 준다 (주변 길과 정류소가 보이는 정도) // "내 위치" 단추를 눌렀을 때 적어도 이만큼은 확대한다 (정류소와 길이 보이는 정도)
const FOLLOW_PAUSE_MS = 30_000; // 손으로 지도를 끈 뒤 이만큼은 타고 가는 동안에도 내 위치로 옮기지 않는다
const ME_COLOR = "#1e6fd9";
const ME_ICON = L.divIcon({
  className: "me-icon",
  html: '<span class="me-pulse"></span><span class="me-dot"></span>',
  iconSize: [24, 24],
  iconAnchor: [12, 12],
}); // 파랑. 버스 마커의 색(초록·빨강·회색)과 겹치지 않는다
// 버스를 눌렀을 때 그리는 노선 선. 노선 전체(가는 길과 오는 길)라서 같은 길에 두 줄로 보이기도 한다.
// 고른 경로의 선(LEG_COLORS, 굵은 실선)과 헷갈리지 않게 회색 점선으로 가늘게 그린다.
const PATH_STYLE = { color: "#6b7280", weight: 3, opacity: 0.7, dashArray: "4 6", interactive: false };
// 예측 구간(띠): 노선 위에 굵고 옅은 초록. 실제 버스가 10번 중 9번 이 안에 있다
const BAND_STYLE = { color: "#16a34a", weight: 16, opacity: 0.25, lineCap: "round", lineJoin: "round", interactive: false };
// 내가 걸어갈 길 (걷는 길 안내의 선): 회색 실선. 버스·열차가 오는 길(점선)과 나뉘게 굵은 실선으로 그린다
const WALK_STYLE = { color: "#6b7280", weight: 5, opacity: 0.85, lineCap: "round", lineJoin: "round", interactive: false };
// 지하철역 가운데(지도의 마름모) ↔ 걷는 길이 시작·끝나는 출구: 역 안(땅 밑)이라 길 모양을 모른다. 점선으로 잇는다 (2026-12-05
// 사용자: 고속터미널역에서 내려 목적지까지 걷는 길이 출구에서 시작해 역과 끊어져 보였다)
const UNDER_STYLE = { ...WALK_STYLE, weight: 4, opacity: 0.7, dashArray: "2 9" };
const BUILDING_ASK_M = 20; // 건물 밖에서 이만큼 움직이면 내 자리의 건물을 다시 묻는다
const UNDER_MIN_M = 10; // 역 가운데와 길 끝이 이보다 가까우면 잇지 않는다
const UNDER_MAX_M = 800; // 이보다 멀면 그 역의 출구가 아니다. 큰 역은 출구가 멀다 (고속터미널: 7호선 가운데 ↔ 신반포로 쪽 출구 약 450 m)
const UNDER_SAME_M = 50; // 내린 곳과 다음에 탈 곳이 이보다 가까우면 같은 역에서 갈아탄다 (걷는 길 없음)
// 고른 경로를 그리는 색. 구간(버스 한 번)마다 하나씩 차례로 쓴다.
const LEG_COLORS = ["#1e6fd9", "#9333ea", "#ea580c"];
const DEST_COLOR = "#dc2626";
// 버스가 탈 정류소까지 오는 길. 둘 다 점선이다 — 실선은 내가 걷는 길(회색)과 내가 타고 갈 구간(노선 색)뿐이다.
// 탈 버스는 굵고 진한 금빛 긴 점선, 놓치면 탈 버스는 옅은 금빛 짧은 점선 (마커의 금빛 고리와 같은 색)
const APPROACH_STYLE = {
  target: { color: "#f59e0b", weight: 6, opacity: 0.95, dashArray: "10 9", lineCap: "round", interactive: false },
  backup: { color: "#f59e0b", weight: 4, opacity: 0.6, dashArray: "2 8", lineCap: "round", interactive: false },
};

const LOCATE_NOTE_MS = 5000; // 위치를 못 받았을 때 안내를 보여 주는 시간
// 단추의 그림: 과녁 모양 (가운데 점 + 둘레 + 네 방향 눈금)
const LOCATE_SVG =
  '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">' +
  '<circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2" fill="currentColor" stroke="none"/>' +
  '<path d="M12 2v4M12 18v4M2 12h4M18 12h4"/></svg>';

// 지도 타일: 브라우저가 CARTO에서 직접 받는다. (우리 서버는 타일을 중계하지 않는다.)
// {z}/{x}/{y}는 확대 정도와 타일 위치이다.
// CARTO 키는 client/.env의 VITE_CARTO_KEY에서 읽는다. (.env는 커밋하지 않는다)
const CARTO_KEY = import.meta.env.VITE_CARTO_KEY;
// Positron(light_all): 연한 회색 지도. 노선 선과 버스 마커가 눈에 띈다. (제안서의 타일. 그전에는 voyager였다.
// 2026-12-05 Voyager로 바꿔 봤다가 사용자가 "회색이 더 보기 편하다"고 해 되돌렸다)
const TILE_URL = `https://basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png?key=${CARTO_KEY}`;

// 저작자 표시: 지우면 안 된다. (OpenStreetMap, CARTO 이용 조건)
const TILE_ATTRIBUTION =
  '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors ' +
  '&copy; <a href="https://carto.com/attributions">CARTO</a>';

// 버스 마커 모양: 버스 그림이 든 동그란 핀. 핀의 뾰족한 끝이 버스가 가는 쪽을 가리킨다. (색과 겹침은 index.css의 .bus-icon)
// 두 겹으로 그린다.
//   아래 겹(.bus-arrow): 뾰족한 끝이 달린 물방울 모양. 위쪽(북쪽)을 향하게 그려 두고 bearing(0 = 북쪽, 시계 방향)만큼 돌린다.
//   위 겹(.bus-face):   흰 동그라미와 버스 그림. 돌리지 않는다. 그래서 버스 그림은 늘 똑바로 서 있다.
// 방향을 아직 모를 때는 아래 겹의 뾰족한 끝을 감춰서 동그라미만 보인다.
// 회전은 CSS transform으로 한다. 그래서 leaflet-rotatedmarker 플러그인은 쓰지 않는다.
// 그림은 48×48 칸에 직접 그린 것이다. 가운데 (24, 24)가 버스 좌표다.
// 지도를 경로에 맞출 때, 안내 카드에 가려지는 부분을 빼고 맞춘다. 카드가 왼쪽에 있으면(넓은 화면) 왼쪽을,
// 아래에 가로로 걸쳐 있으면(휴대폰) 아래를 비운다. 남는 곳이 너무 좁으면 카드 생각 없이 맞춘다.
function cardPadding(map) {
  const base = { paddingTopLeft: [60, 60], paddingBottomRight: [60, 60] };
  const card = document.querySelector(".ron.trip");
  if (!card) return base;
  const box = map.getContainer().getBoundingClientRect();
  const c = card.getBoundingClientRect();
  if (c.width < box.width / 2) {
    const left = c.right - box.left + 30;
    return box.width - left > 220 ? { ...base, paddingTopLeft: [left, 60] } : base;
  }
  const bottom = box.bottom - c.top + 30;
  return box.height - bottom > 160 ? { ...base, paddingBottomRight: [60, bottom] } : base;
}

const BUS_ICON = L.divIcon({
  className: "bus-icon",
  html:
    // 아래 겹: 반지름 11의 원에 (24, 2)의 뾰족한 끝을 접선으로 이은 물방울, 그리고 끝이 없는 원.
    // 끝이 가운데에서 반지름의 2배만큼 떨어져 있어 끝의 각이 60°다. 더 가까우면 끝이 뭉툭해서 방향이 잘 안 읽힌다.
    '<div class="bus-arrow"><svg viewBox="0 0 48 48" width="48" height="48">' +
    '<path class="bus-pin" d="M24 2 L33.53 18.5 A11 11 0 1 1 14.47 18.5 Z" />' +
    '<circle class="bus-round" cx="24" cy="24" r="11" /></svg></div>' +
    // 위 겹: 흰 동그라미 + 앞에서 본 버스 (몸통, 앞유리, 전조등 둘, 바퀴 둘)
    '<div class="bus-face"><svg viewBox="0 0 48 48" width="48" height="48">' +
    '<circle class="bus-hole" cx="24" cy="24" r="8.3" />' +
    '<g class="face-bus">' +
    '<rect class="bus-body" x="20.1" y="27.6" width="2" height="2" rx="0.5" />' +
    '<rect class="bus-body" x="25.9" y="27.6" width="2" height="2" rx="0.5" />' +
    '<rect class="bus-body" x="19.2" y="18.4" width="9.6" height="10.2" rx="1.8" />' +
    '<rect class="bus-glass" x="20.6" y="20" width="6.8" height="3.8" rx="0.7" />' +
    '<circle class="bus-glass" cx="21.5" cy="26.2" r="0.9" />' +
    '<circle class="bus-glass" cx="26.5" cy="26.2" r="0.9" /></g>' +
    // 지하철 열차일 때 (.train): 앞에서 본 전동차 (둥근 몸통, 큰 앞창, 전조등 둘, 아래로 벌어진 다리 둘)
    '<g class="face-train">' +
    '<path class="train-leg" d="M21.4 28.2 L19.8 30.4 M26.6 28.2 L28.2 30.4" />' +
    '<rect class="bus-body" x="19.4" y="17.4" width="9.2" height="11.2" rx="2.8" />' +
    '<rect class="bus-glass" x="20.7" y="19.2" width="6.6" height="3.9" rx="1" />' +
    '<circle class="bus-glass" cx="21.9" cy="25.9" r="0.85" />' +
    '<circle class="bus-glass" cx="26.1" cy="25.9" r="0.85" /></g></svg></div>' +
    // 노선 번호 이름표. 여러 노선을 한 지도에 띄울 때 어느 노선인지 알게 한다. 비어 있으면 안 보인다 (index.css)
    '<span class="bus-label"></span>' +
    // 탈 버스일 때만 보이는 빛나는 고리 두 겹 (index.css의 .bus-icon.target)
    '<span class="bus-halo"></span><span class="bus-halo late"></span>',
  iconSize: [48, 48],
  iconAnchor: [24, 24], // 아이콘 가운데(동그라미의 가운데)가 버스 좌표에 오도록
  popupAnchor: [0, -13], // 팝업은 동그라미 바로 위에 뜬다
});

// 서버가 준 stopped 값 → 상태 이름 (CSS 색과 팝업 글자에 쓴다)
// stopped는 서버가 연속한 두 보고 사이 이동 거리로 판정한 값이다. 첫 보고에는 null이다.
function busState(bus) {
  if (bus.stopped === true) return "stopped";
  if (bus.stopped === false) return "moving";
  return "unknown";
}

// 판정 전(첫 보고라 아직 모른다)은 사용자에게 따로 알리지 않는다. 운행 중인 버스이므로 "운행 중"으로 보여 준다.
// 다음 보고(약 15~20초 뒤)부터 운행 중·정차 중이 정해진다.
const STATE_TEXT = { moving: "운행 중", stopped: "정차 중", unknown: "운행 중" };

// 마커의 색(상태)과 회전(방향)을 버스 값에 맞춘다.
function applyBusStyle(marker, bus) {
  const el = marker.getElement(); // 지도에 그려진 마커의 HTML 요소
  if (!el) return;
  el.dataset.state = busState(bus); // CSS의 [data-state="..."]가 색을 정한다.
  el.querySelector(".bus-label").textContent = bus.routeName ?? "";
  el.classList.toggle("dim", Boolean(bus.dim)); // 고른 경로에 없는 노선의 버스는 흐리게
  // 지하철 열차: 노선 색으로 그린다 (index.css의 .bus-icon.train)
  el.classList.toggle("train", bus.mode === "subway");
  if (bus.mode === "subway") el.style.setProperty("--line", lineColor(bus.line));

  const arrow = el.querySelector(".bus-arrow");
  if (bus.bearing == null) {
    el.classList.add("no-bearing"); // 방향을 모르면 뾰족한 끝 없이 동그라미만 보인다.
    arrow.style.transform = "";
  } else {
    el.classList.remove("no-bearing");
    // 350°에서 10°로 바뀔 때 340° 거꾸로 돌지 않고 20°만 돌도록, 짧은 쪽 차이(-180~180)를 더한다.
    const prev = marker.rotationDeg ?? bus.bearing;
    const delta = ((bus.bearing - prev + 540) % 360) - 180;
    marker.rotationDeg = prev + delta;
    arrow.style.transform = `rotate(${marker.rotationDeg}deg)`;
  }
}

// 서버가 "지금 자리(to)"와 "앞으로 있을 자리(ahead: [[지금부터 초, 위도, 경도], ...])"를 준다 (버스·열차 같음).
// 지금 보이는 자리에서 to까지 CATCH_UP_MS 동안 따라잡은 뒤, ahead를 시간에 맞춰 따라간다.
// 그래서 다음 응답을 기다리는 동안에도 노선·역 사이를 달린다. ahead가 비었으면 to에서 멈춘다.
// 플러그인(Leaflet.MovingMarker) 없이 브라우저의 requestAnimationFrame으로 한다. (회전을 CSS로 하는 것과 같은 이유)
// 바로 옮기는 때: 너무 멀리 뛰었을 때, 탭이 안 보일 때(브라우저가 그리기를 멈춘다),
//               사용자가 기기에서 "움직임 줄이기"를 켜 두었을 때.
const CATCH_UP_MS = 1000;
function glideAlong(marker, to, ahead) {
  stopGlide(marker);
  const from = marker.getLatLng();
  const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  if (still || document.hidden || from.distanceTo(to) > MAX_GLIDE_M) {
    marker.setLatLng(to);
    return;
  }
  const pts = [[0, from.lat, from.lng], [CATCH_UP_MS, to[0], to[1]]];
  for (const [sec, lat, lng] of ahead) {
    const ms = sec * 1000;
    if (ms > pts[pts.length - 1][0]) pts.push([ms, lat, lng]);
  }
  const startedAt = performance.now();
  const step = (now) => {
    const t = now - startedAt;
    let i = 0;
    while (i < pts.length - 2 && t >= pts[i + 1][0]) i += 1;
    const [t0, la0, lo0] = pts[i];
    const [t1, la1, lo1] = pts[i + 1];
    const f = Math.min(1, (t - t0) / (t1 - t0));
    marker.setLatLng([la0 + (la1 - la0) * f, lo0 + (lo1 - lo0) * f]);
    marker.glideFrame = t < pts[pts.length - 1][0] ? requestAnimationFrame(step) : null;
  };
  marker.glideFrame = requestAnimationFrame(step);
}

function stopGlide(marker) {
  if (marker.glideFrame) cancelAnimationFrame(marker.glideFrame);
  marker.glideFrame = null;
}

// 혼잡도 코드 → 글자 (server/main.py의 CONGESTION과 같은 기준)
const CONGESTION = { 0: "정보 없음", 3: "여유", 4: "보통", 5: "혼잡", 6: "매우 혼잡" };

// 팝업 내용. 서버에서 온 글자는 escape해서 넣는다(HTML로 해석되지 않게).
// 이 버스의 노선을 서버에서 받은 뒤 지난 초. 노선마다 받는 때가 달라 버스마다 센다 (bus.receivedAt, App.jsx)
function passedOf(bus) {
  return bus?.receivedAt ? Math.max(0, (Date.now() - bus.receivedAt) / 1000) : 0;
}

// passedSec: 서버에서 받은 뒤 지난 초. 받은 순간의 dataAgeSec에 더해 "지금 기준 몇 초 전"을 만든다.
// 위치 줄: 마커가 어떤 자리인지 그대로 말한다.
//   앞당긴 자리(ahead가 있음) → "지금 자리 예측 (n초 전 좌표에서)"   받은 자리 그대로 → "n초 전 자리"
function whereText(bus, passedSec) {
  if (bus.dataAgeSec == null) return "-";
  const age = bus.dataAgeSec + passedSec;
  return bus.ahead?.length ? `지금 자리 예측 (${age}초 전 좌표에서)` : `${age}초 전 자리`;
}

function popupHtml(bus, passedSec = 0) {
  if (bus.mode === "subway") {
    // 열차: 노선 · 방면(다음 역) · 종착역 · 지금 있는 역 · 급행/막차
    const tags = [bus.express ? "급행" : "", bus.last ? "막차" : ""].filter(Boolean).join(" · ");
    return (
      `<b>${escapeHtml(bus.routeName ?? "")} ${escapeHtml(bus.toward ?? "")}</b>` +
      `<br>${escapeHtml(bus.dest ?? "")}행 · 열차 ${escapeHtml(bus.plate ?? "")}${tags ? ` · ${tags}` : ""}` +
      `<br>보고된 역: ${escapeHtml(bus.station ?? "-")}<br>위치:${whereText(bus, passedSec)}`
    );
  }
  const plate = escapeHtml(bus.plate);
  const load = CONGESTION[bus.congestion] ?? "정보 없음";
  const state = STATE_TEXT[busState(bus)];
  const heading = bus.bearing == null ? "-" : `${Math.round(bus.bearing)}°`;
  const route = bus.routeName ? `${escapeHtml(bus.routeName)}번 · ` : "";
  return (
    `<b>${route}${plate}</b><br>상태: ${state}<br>방향: ${heading}` +
    `<br>혼잡도: ${load}<br>위치: ${whereText(bus, passedSec)}`
  );
}

// ---------------------------------------------------------------- 가는 길목의 횡단보도, 건물
// 횡단보도는 걷는 길 선 위에, 실제로 건너는 구간을 굵은 줄무늬 선으로 칠한다. 선이 길을 따라가니 방향·길이가 지도와 맞는다
// (2026-12-05 사용자: 지도답게. 처음엔 돌린 네모 아이콘이었는데 "안 예뻐" — 길과 어긋나 보이고 옆 횡단보도와 겹쳤다).
//   실시간(API)으로 받은 불 = 빨강·초록 줄무늬 + 남은 초 · 우리가 계산한 불(신호 시계·배운 신호) = 옅은 빨강·초록 + 남은 초
//   신호등은 있는데 지금 불을 모름 = 회색 줄무늬
//   신호등 없이 차도를 건너는 곳(신호등 없는 횡단보도, 횡단보도 없는 골목) = 걷는 길을 그 자리만 비우고 양쪽 끝에 짧은 턱 선.
//   (주황 점선이었는데 탈 버스가 오는 금빛 점선과 헷갈려 2026-12-05 사용자가 고른 "길 끊기"(안 4)로 바꿨다)
//   (2026-12-05 사용자: "신호 없는 횡단보도는 (즉, 차도로 건너는 길) 달리 표기해". 처음엔 신호등 없는 횡단보도를 흰 줄무늬로
//   따로 두었더니 "두 표기가 헷갈린다" — 걷는 사람에겐 둘 다 신호 없이 차를 보고 건너는 곳이다)
// 멀리 볼 때(FAR_ZOOM 아래)는 줄무늬 대신 작은 점: 실시간 = 꽉 찬 점, 계산값 = 옅은 점 + 점선 테두리, 모름 = 회색 점,
// 신호 없음·차도 건넘 = 점 없음. 누르면 지금 불과 남은 시간이 나온다. 건물은 아이콘 없이 그 건물을 칠한다(2026-12-05)
const FAR_ZOOM = 17; // 16에서는 줄무늬가 실제 크기라 몇 px뿐이었다 (11 m 횡단보도 = 6 px)
const RED = "#dc2626";
const GREEN = "#16a34a";
const CROSS_LOOK = {
  // bar: 줄무늬 색, under: 줄무늬 사이(바탕) 색, w: 굵기(px), op: 줄무늬 불투명도, text: 남은 초 글자 색
  red: { bar: RED, under: "#fff", w: 11, op: 1, text: "#991b1b" },
  green: { bar: GREEN, under: "#fff", w: 11, op: 1, text: "#166534" },
  "red-calc": { bar: RED, under: "#fff", w: 11, op: 0.5, text: "#991b1b" },
  "green-calc": { bar: GREEN, under: "#fff", w: 11, op: 0.5, text: "#166534" },
  unknown: { bar: "#9ca3af", under: "#fff", w: 11, op: 1 },
  // dash·cap: 끊는 모양 (기본 "3 3"·butt = 줄무늬). 둥근 끝 + 아주 짧은 칸 = 점선
  // thin: 줄무늬 대신 걷는 길을 가는 점선으로 잇는다 (2026-12-05 안 A — 끊긴 틈 + 턱 선은 "안 이쁘다").
  // under: 걷는 길 실선을 덮는 옅은 회색(길 굵기 정도), bar: 점선 색, w: 점선 굵기
  road: { thin: true, under: "#e5e7eb", bar: "#6b7280", w: 3 },
};
CROSS_LOOK.free = CROSS_LOOK.road; // 신호등 없는 횡단보도도 같은 모양
const NO_DOT = new Set(["free", "road"]); // 멀리 볼 때 점을 그리지 않는 것
const CROSS_MAX_M = 14; // 그리는 줄무늬는 횡단보도 점에서 양쪽으로 이만큼까지 (긴 걷는 길 선분이 통째로 칠해지지 않게)
const CROSS_MIN_M = 4; // 걷는 길 선분이 짧아도 양쪽으로 이만큼은 그린다
const ROAD_MIN_M = 6; // 차도 건넘은 비운 자리가 짧으면 안 보인다: 양쪽으로 이만큼은

// 멀리 볼 때의 점. 신호 없는 횡단보도는 그리지 않는다
function dotIcon(key) {
  const look = CROSS_LOOK[key];
  const calc = key.endsWith("-calc");
  const fill = calc ? (key.startsWith("red") ? "#fee2e2" : "#dcfce7") : look.bar;
  const stroke = calc ? look.bar : "#fff";
  const dash = calc ? ' stroke-dasharray="3 2"' : "";
  const html = `<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><circle cx="8" cy="8" r="6" fill="${fill}" stroke="${stroke}" stroke-width="2"${dash}/></svg>`;
  return L.divIcon({ className: "mark-icon cross far", html, iconSize: [16, 16], iconAnchor: [8, 8], popupAnchor: [0, -8] });
}
// 가까이 볼 때: 줄무늬는 선으로 그리고, 표시(누르면 팝업이 뜨는 자리)에는 남은 초 글자만 둔다
// 남은 초는 거리의 보행 신호등 잔여시간 표시기처럼: 검은 상자에 불빛 하나 + 숫자 (2026-12-05 사용자, 안 D).
// 계산한 값(-calc)은 불빛을 속 빈 고리로 그린다 (팝업의 점선 칩과 같은 뜻)
function secIcon(key, sec) {
  const look = CROSS_LOOK[key];
  const tone = key.startsWith("green") ? "green" : "red";
  const html =
    sec == null || !look.text
      ? ""
      : `<span class="cross-sec ${tone}${key.endsWith("-calc") ? " calc" : ""}"><i class="lamp"></i><b class="n">${sec}</b></span>`;
  return L.divIcon({ className: "mark-icon cross", html, iconSize: [0, 0], iconAnchor: [0, 0], popupAnchor: [0, -8] });
}
const NO_ICON = L.divIcon({ className: "mark-icon cross", html: "", iconSize: [0, 0] });

// 횡단보도 점에서 가장 가까운 걷는 길 선분 위의, 점 양쪽 CROSS_MAX_M까지의 구간 [[위도, 경도], [위도, 경도]].
// 30 m 안에 걷는 길이 없으면 null
function crossingSegment(c, lines) {
  const M = 111320;
  const k = Math.cos((c.lat * Math.PI) / 180);
  // 서버가 건너는 길의 처음과 끝(ends)을 주면 그대로 쓴다. 걷는 길 선은 토막이 잘아 가까운 토막 하나로는 몇 m만 칠해졌다
  // (2026-12-05 실제 경로: 큰길 횡단보도가 6 px). 너무 짧으면 가운데를 두고 양쪽으로 CROSS_MIN_M까지 늘린다
  if (c.ends?.length === 2) {
    const [[ay, ax], [by, bx]] = c.ends;
    const dx = (bx - ax) * k * M;
    const dy = (by - ay) * M;
    const len = Math.hypot(dx, dy);
    const min = c.kind === "road" || c.kind === "free" ? ROAD_MIN_M : CROSS_MIN_M;
    if (len >= 2 * min) return c.ends;
    if (len > 0.5) {
      const my = (ay + by) / 2;
      const mx = (ax + bx) / 2;
      const s = min / len;
      return [
        [my - (dy * s) / M, mx - (dx * s) / (k * M)],
        [my + (dy * s) / M, mx + (dx * s) / (k * M)],
      ];
    }
  }
  let best = null;
  for (const p of lines) {
    for (let i = 1; i < p.length; i++) {
      const [ay, ax] = p[i - 1];
      const [by, bx] = p[i];
      // 횡단보도 점을 원점으로 둔 m 좌표
      const a = [(ax - c.lng) * k * M, (ay - c.lat) * M];
      const b = [(bx - c.lng) * k * M, (by - c.lat) * M];
      const dx = b[0] - a[0];
      const dy = b[1] - a[1];
      const len = Math.hypot(dx, dy);
      if (!len) continue;
      const t = Math.max(0, Math.min(len, -(a[0] * dx + a[1] * dy) / len)); // 점을 선분에 내린 자리(a에서 m)
      const foot = [a[0] + (dx / len) * t, a[1] + (dy / len) * t];
      const d = Math.hypot(foot[0], foot[1]);
      if (!best || d < best.d) best = { d, a, dx: dx / len, dy: dy / len, t, len };
    }
  }
  if (!best || best.d > 30) return null;
  const { a, dx, dy, t, len } = best;
  const from = Math.min(t - CROSS_MIN_M, Math.max(0, t - CROSS_MAX_M));
  const to = Math.max(t + CROSS_MIN_M, Math.min(len, t + CROSS_MAX_M));
  const at = (s) => [c.lat + (a[1] + dy * s) / M, c.lng + (a[0] + dx * s) / (k * M)];
  return [at(from), at(to)];
}

const divIcon = (className, html, w, h) =>
  L.divIcon({ className, html, iconSize: [w, h], iconAnchor: [w / 2, h / 2], popupAnchor: [0, -h / 2] });

// 타는 곳·내리는 곳. 버스 정류소 = 둥근 네모, 지하철역 = 마름모. 안에 흰 버스·열차 그림, 바탕은 그 구간의 색
const STOP_GLYPH = {
  bus:
    '<g fill="#fff"><rect x="8.4" y="7.4" width="9.2" height="10" rx="1.8"/><rect x="9.2" y="17" width="1.8" height="1.8" rx="0.4"/>' +
    '<rect x="15" y="17" width="1.8" height="1.8" rx="0.4"/></g>' +
    '<rect x="9.7" y="9" width="6.6" height="3.6" rx="0.6" fill="COLOR"/>' +
    '<circle cx="10.6" cy="15" r="0.9" fill="COLOR"/><circle cx="15.4" cy="15" r="0.9" fill="COLOR"/>',
  subway:
    '<g fill="#fff"><rect x="8.6" y="7" width="8.8" height="10.4" rx="2.6"/>' +
    '<path d="M10.4 17 L9 19.2 M15.6 17 L17 19.2" stroke="#fff" stroke-width="1.3" stroke-linecap="round"/></g>' +
    '<rect x="9.9" y="8.7" width="6.2" height="3.6" rx="0.9" fill="COLOR"/>' +
    '<circle cx="10.9" cy="14.7" r="0.85" fill="COLOR"/><circle cx="15.1" cy="14.7" r="0.85" fill="COLOR"/>',
};
function stopIcon(mode, color) {
  const shape =
    mode === "subway"
      ? `<path d="M13 1.5 L24.5 13 L13 24.5 L1.5 13 Z" fill="${color}" stroke="#fff" stroke-width="2.4" stroke-linejoin="round"/>`
      : `<rect x="2.2" y="2.2" width="21.6" height="21.6" rx="5" fill="${color}" stroke="#fff" stroke-width="2.4"/>`;
  const html = `<svg viewBox="0 0 26 26" width="26" height="26" aria-hidden="true">${shape}${STOP_GLYPH[mode === "subway" ? "subway" : "bus"].replaceAll("COLOR", color)}</svg>`;
  return divIcon("stop-mark", html, 26, 26);
}
// 팝업에는 걷는 사람에게 필요한 것만 둔다: 지금 불과 남은 시간 (2026-12-04 사용자: "빨간불인지 초록불인지만 중요").
// 지금 불을 모르면 짧게 한 줄. 신호 주기·자료 숫자는 보여 주지 않는다.
function crossingText(c) {
  if (c.kind === "free" || c.kind === "road") return '<div class="mark-live wait">신호등 없이 차도를 건너요. 차를 조심하세요.</div>';
  return '<div class="mark-live wait">지금 신호를 알 수 없어요.</div>';
}

// 팝업: 지금 신호의 색·남은 초는 지도의 신호등 표시기(secIcon)에만 있다. 팝업에는 그 값이 어디서 왔는지만
// (2026-12-05 사용자: 초가 두 번 보여 별로 → "빨간불" 칩도 없앰). 실시간이면 "실시간", 계산이면 시간표 칸 태그. 모르면 null
function liveText(state) {
  if (!state) return '<div class="mark-live wait">신호를 받고 있습니다.</div>';
  if (!state.live) return null;
  return `<div class="mark-live">${slotText(state) || '<span class="sig-slot ok">실시간</span>'}</div>`;
}

// 계산한 신호가 어느 시간표로 나왔는지, 작은 태그로 "19:55–22:00 계산" (2026-12-05 사용자: 긴 한 줄은 "이쁘지 않다" → 안 B,
// 시간표 칸은 남김). 신호가 바뀔 때 실시간과 맞았으면 ✓와 초록, 걸은 기록으로 배운 것(learned)은 "추정". 실시간이면 없음
function slotText(state) {
  if (state.source !== "clock" && state.source !== "learned") return "";
  const span = state.slot ? `${state.slot.from}–${state.slot.to} ` : "";
  if (state.source === "learned") return `<span class="sig-slot guess">${span}추정</span>`;
  return `<span class="sig-slot${state.check ? " ok" : ""}">${span}계산${state.check ? " ✓" : ""}</span>`;
}

// ---------------------------------------------------------------- 팝업의 신호 시계 (2026-12-05 사용자, 안 E2)
// "내가 닿을 때 몇 번 불인가"를 둥근 시계로: 고리 한 바퀴 = 앞으로 2~4분, 맨 위가 지금, 고리 위에 내 걸음(🚶·🏃·💨)이 닿는 자리.
// 가운데 보행 신호등은 내가 닿을 때의 불. 글은 나를 주어로: 걸어가도 → 뛰면 → 전속력이면 건널 수 있는지, 아니면 기다릴 시간.
// 앞으로의 불은 서버가 시간표로 계산해 준 ahead다. 모르면(시간표 없음, 너무 멂) 시계 없이 출처 태그만 둔다.
const PACE_MPS = { walk: 1.2, run: 2.2, sprint: 3.5 }; // 기준 속도. 서버 runornot.SPEEDS_MPS·RunOrNot.jsx와 같다
const PACE_ICON = { walk: "🚶", run: "🏃", sprint: "💨" }; // 답 카드(RunOrNot.jsx LOOK)와 같은 그림
const CLOCK_DETOUR = 1.2; // 곧은 거리 → 걷는 거리 어림
const CLOCK_MAX_M = 1500; // 이보다 멀면 닿을 때의 불을 말하지 않는다 (시간표가 그만큼 앞을 맞히기 어렵다)
const CLOCK_R = 60;

function paceSpeeds() {
  const my = mySpeeds();
  return {
    walk: my.walk ?? PACE_MPS.walk,
    run: my.run ?? PACE_MPS.run,
    sprint: my.run != null ? Math.max(PACE_MPS.sprint, my.run * 1.25) : PACE_MPS.sprint,
  };
}

// 초를 "45초", "1분 22초"로
function secWords(value) {
  const s = Math.max(0, Math.round(value));
  if (s < 60) return `${s}초`;
  return s % 60 === 0 ? `${s / 60}분` : `${Math.floor(s / 60)}분 ${s % 60}초`;
}

// 내가 닿을 때의 불로 정한 시계 한 판. 그릴 수 없으면 null
// phases: [{ green, from, to }] (지금 = 0초), me: 내 위치, c: 횡단보도 표시
function clockPlan(phases, me, c) {
  if (!me || !phases.length) return null;
  const spots = c.ends?.length === 2 ? c.ends.map(([lat, lng]) => ({ lat, lng })) : [{ lat: c.lat, lng: c.lng }];
  const far = Math.min(...spots.map((p) => distanceM(me, p))) * CLOCK_DETOUR;
  if (far > CLOCK_MAX_M) return null;
  const speeds = paceSpeeds();
  const known = phases[phases.length - 1].to;
  const at = (t) => phases.find((p) => t >= p.from && t < p.to) ?? null;
  const arrive = {};
  for (const k of ["walk", "run", "sprint"]) arrive[k] = far < 8 ? 0 : far / speeds[k];
  if (arrive.walk >= known) return null; // 걸어서 닿을 때의 불을 모른다
  // 건널 수 있다 = 닿을 때 초록이고, 건너는 동안(걷는 속도) 초록이 남는다
  const need = Math.max(3, (c.lengthM ?? 10) / PACE_MPS.walk);
  const can = (k) => {
    const p = at(arrive[k]);
    return p?.green && p.to - arrive[k] >= need ? p : null;
  };
  const pace = ["walk", "run", "sprint"].find((k) => can(k));
  if (pace) {
    const p = can(pace);
    return { pace, ok: true, left: p.to - arrive[pace], arrive, known, green: true };
  }
  // 걸어서 닿으면 기다린다: 다음 초록(건널 만큼 긴 것)이 켜질 때까지
  const p = at(arrive.walk);
  const next = phases.find((q) => q.green && q.from > arrive.walk && q.to - q.from >= need);
  return { pace: "walk", ok: false, green: p.green, wait: next ? next.from - arrive.walk : null, arrive, known };
}

function clockSvg(phases, plan) {
  const shown = [plan.arrive.walk, ...(plan.pace === "walk" ? [] : [plan.arrive[plan.pace]])];
  const span = Math.min(plan.known, Math.max(120, Math.ceil((Math.max(...shown) + 20) / 60) * 60), 240);
  const C = 2 * Math.PI * CLOCK_R;
  const arcs = phases
    .filter((p) => p.from < span)
    .map((p) => {
      const len = ((Math.min(p.to, span) - p.from) / span) * C;
      return `<circle r="${CLOCK_R}" fill="none" stroke="${p.green ? "#22c55e" : "#fecaca"}" stroke-width="12" stroke-dasharray="${len.toFixed(2)} ${C.toFixed(2)}" stroke-dashoffset="${(-(p.from / span) * C).toFixed(2)}" transform="rotate(-90)"/>`;
    })
    .join("");
  const spot = (t) => {
    const a = (Math.min(t, span) / span) * 2 * Math.PI;
    return [(CLOCK_R * Math.sin(a)).toFixed(1), (-CLOCK_R * Math.cos(a)).toFixed(1)];
  };
  // 느린 걸음은 흐리게 (뛰면 잡을 때 걸으면 어디쯤인지)
  const order = ["walk", "run", "sprint"];
  const ghosts = plan.ok ? order.slice(0, order.indexOf(plan.pace)) : [];
  const ghost = ghosts
    .map((k) => {
      const [x, y] = spot(plan.arrive[k]);
      return `<circle cx="${x}" cy="${y}" r="9" fill="#fff" stroke="#d1d5db" stroke-width="2"/><text x="${x}" y="${+y + 4}" font-size="10" text-anchor="middle" opacity=".5">${PACE_ICON[k]}</text>`;
    })
    .join("");
  const [mx, my] = spot(plan.arrive[plan.pace]);
  const ring = !plan.ok ? "#dc2626" : plan.pace === "sprint" ? "#f59e0b" : "#16a34a";
  const head = plan.green
    ? '<circle cx="0" cy="-12" r="9" fill="#3a1d1d"/><circle cx="0" cy="12" r="9" fill="#22c55e"/><g fill="#fff"><circle cx="0" cy="6" r="2"/><path d="M-1 9 L2 9 L5 17 L3 18 L0 12 L-3 18 L-5 17 Z"/></g>'
    : '<circle cx="0" cy="-12" r="9" fill="#ef4444"/><circle cx="0" cy="12" r="9" fill="#13301e"/><g fill="#fff"><circle cx="0" cy="-18" r="2"/><rect x="-2" y="-15" width="4" height="10" rx="1"/></g>';
  return (
    `<svg class="sc-ring" viewBox="0 0 220 160" width="220" height="160" aria-hidden="true"><g transform="translate(110 82)">` +
    `<circle r="${CLOCK_R}" fill="none" stroke="#e5e7eb" stroke-width="12"/>${arcs}` +
    `<path d="M0 -70 L-5 -78 L5 -78 Z" fill="#111827"/>` +
    `<rect x="-15" y="-26" width="30" height="52" rx="7" fill="#1f2937"/>${head}${ghost}` +
    `<circle cx="${mx}" cy="${my}" r="13" fill="#fff" stroke="${ring}" stroke-width="3"/>` +
    `<text x="${mx}" y="${+my + 5}" font-size="14" text-anchor="middle">${PACE_ICON[plan.pace]}</text>` +
    `</g></svg>`
  );
}

const CAN_SAY = { walk: "걸어가도 건널 수 있어요", run: "뛰면 건널 수 있어요", sprint: "전속력이면 건널 수 있어요" };

// 팝업 전체. 시계를 그릴 수 없으면 null (그때는 liveText)
function clockText(state, left, me, c) {
  if (!state?.live || !state.ahead?.length || left <= 0) return null;
  const phases = [{ green: state.green, from: 0, to: left }];
  for (const [green, sec] of state.ahead) {
    const from = phases[phases.length - 1].to;
    phases.push({ green, from, to: from + sec });
  }
  const plan = clockPlan(phases, me, c);
  if (!plan) return null;
  let big;
  let sub;
  if (plan.ok) {
    big = `<div class="sc-big go">${CAN_SAY[plan.pace]}</div>`;
    sub = `도착하면 초록불 ${secWords(plan.left)} 남아요`; // "빠듯해요 ·"는 뺐다 (2026-12-05 사용자)
  } else {
    big = `<div class="sc-big stop">${plan.green ? "도착하면 초록불이 끝나 가요" : "도착하면 빨간불이에요"}</div>`;
    sub = plan.wait == null ? "" : `${secWords(plan.wait)} 기다리면 ${plan.green ? "다음 " : ""}초록불`;
  }
  const tag = slotText(state) || '<span class="sig-slot ok">실시간</span>';
  return `<div class="sig-clock">${clockSvg(phases, plan)}${big}${sub ? `<div class="sc-sub">${sub}</div>` : ""}<div class="mark-live">${tag}</div></div>`;
}

// 신호등 횡단보도: 지도에 그리자마자 지금 신호를 받아 아이콘을 빨강·초록으로 칠한다 (2026-12-04 사용자 요청).
// 서버는 바뀐 뒤의 색을 어림하지 않으므로, 남은 시간이 0이 되면(색이 바뀐다) 그때 한 번 다시 받는다.
// 그사이 0~1초는 회색. 못 받았으면 회색으로 두고 1분 뒤 다시 묻는다. 앱이 뒤로 가 있으면 묻지 않는다.
// 같은 구의 교차로는 서버가 5초 동안 한 번에 묶어 받는다(tdata-sgg). 실시간이 없는 곳(learned·clock)은 T Data를 부르지 않는다.
// 팝업을 열면 1초마다 남은 시간을 줄여 보여 준다. 지도에서 지우면 stop()으로 멈춘다.
// look(key, sec): 줄무늬 색(CROSS_LOOK의 열쇠)과 남은 초를 지도에 그린다. 1초마다 불린다
// where(): 지금 내 위치 { lat, lng } (모르면 null). 팝업의 신호 시계가 닿을 때를 셈한다
function liveSignal(marker, c, look, where = () => null) {
  let state = null;
  let asking = false;
  let stopped = false;
  let timer = null;
  let tick = null;
  const left = () => state.remainSec - (Date.now() - state.at) / 1000;
  const light = () => (!state?.live ? "unknown" : left() > 0 ? (state.green ? "green" : "red") : "unknown");
  const paint = () => {
    const now = light();
    const key = now !== "unknown" && state.source && state.source !== "live" ? `${now}-calc` : now;
    look(key, now === "unknown" ? null : Math.ceil(left()));
  };
  const render = () => {
    if (!marker.isPopupOpen()) return;
    const clock = state?.live ? clockText(state, left(), where(), c) : null;
    marker.setPopupContent(clock ?? liveText(state) ?? crossingText(c)); // 지금 신호를 모르면 주기만
  };
  const later = (ms) => {
    clearTimeout(timer);
    timer = setTimeout(() => (document.hidden ? later(5000) : ask()), ms);
  };
  const ask = async () => {
    if (asking || stopped) return;
    asking = true;
    try {
      state = { ...(await fetchSignal(c)), at: Date.now() };
    } catch {
      state = { live: false, at: Date.now() };
    }
    asking = false;
    if (stopped) return;
    paint();
    render();
    // 남은 시간을 주지 않는 교차로(no-countdown, 예: 숭실대입구역)는 다시 물어도 같으니 그만 묻는다. 받지 못한 것만 1분 뒤 다시
    // 색이 바뀌는 순간이라 못 고른 것(changing)은 3초 뒤 다시 (2026-12-05 숭실대후문: 그 순간에 받으면 계속 회색일 수 있었다)
    if (state.live) later(Math.max(3, left()) * 1000 + 300);
    else if (state.reason === "changing") later(3_000);
    else if (state.reason !== "no-countdown") later(60_000);
  };
  marker.on("popupopen", () => {
    render();
    tick = setInterval(() => {
      paint();
      render();
    }, 1000);
  });
  marker.on("popupclose", () => {
    clearInterval(tick);
    tick = null;
  });
  // 색이 0초에 바뀌는 순간 회색으로 (팝업이 닫혀 있어도)
  const painter = setInterval(paint, 1000);
  ask();
  return () => {
    stopped = true;
    clearTimeout(timer);
    clearInterval(tick);
    clearInterval(painter);
  };
}

// (lat, lng)가 테두리 [[위도, 경도], ...] 안인가 (반직선으로 변을 세기)
function inRing(lat, lng, ring) {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [ya, xa] = ring[i];
    const [yb, xb] = ring[j];
    if (ya > lat !== yb > lat && lng < ((xb - xa) * (lat - ya)) / (yb - ya) + xa) inside = !inside;
  }
  return inside;
}

function buildingText(b) {
  if (b.exitSec != null) return `<div class="mark-live wait">건물에서 나오는 데 약 ${b.exitSec}초 걸립니다.</div>`;
  return '<div class="mark-live wait">건물에서 나오는 시간을 재고 있습니다.</div>';
}

// 열차가 탈 역까지 오는 길: [열차 자리, 다음 역들..., 탈 역]. 열차가 있는 역(station)을 모르거나 길을 못 받으면 null
// 길은 (노선, 있는 역, 탈 역)으로만 정해지므로 한 번 받은 것을 다시 쓴다. 열차 위치가 15~30초마다 와도 서버를 다시 부르지 않는다
const approachCache = new Map();
async function trainApproach(train, a) {
  if (!train.station || !train.line) return null;
  const key = `${train.line}|${train.station}|${a.stop.name}`;
  if (!approachCache.has(key)) {
    approachCache.set(key, fetchSubwayLine(train.line, train.station, a.stop.name).catch(() => (approachCache.delete(key), null)));
  }
  const got = await approachCache.get(key);
  const pts = got?.path ?? [];
  if (pts.length < 2) return null;
  return [[train.lat, train.lng], ...pts.slice(1)];
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}

// myPosition: 내 위치({ lat, lng, accuracy }). 모르면 null이고, 그때는 점을 그리지 않는다.
// onLocate: "내 위치" 단추를 누르면 부른다. 위치를 받아서 돌려주는 함수 (App.jsx).
// loadPath(노선ID): 노선의 경로([[위도, 경도], ...])를 받아서 돌려주는 함수 (App.jsx). 버스를 누를 때와 경로를 그릴 때 쓴다.
// targetVehId: 지금 타라고 한 버스의 차량 ID. 그 버스의 마커를 크게, 빛나게, 맨 위에 그린다. 없으면 null.
// backupVehIds: 놓치면 탈 버스들의 차량 ID. 탈 버스보다 덜 눈에 띄게(조금 크게, 옅은 고리, 퍼지지 않음) 그린다.
// missedVehIds: 지금 가도 못 타는 버스들의 차량 ID. 흐리게 그린다. (이름표는 다른 버스처럼 노선 번호만)
//   안내 중인 경로의 노선이면서 탈 버스·놓치면 탈 버스·못 타는 버스가 아닌 버스(지나간 버스, 반대 방향, 한참 뒤)도 흐리게 그린다.
// showAllBuses: 안내 중에는 탈 버스·놓치면 탈 버스·못 타는 버스만 보이고 나머지(다른 노선, 지나간·반대 방향·한참 뒤)는 숨긴다.
//   카드의 자세히 보기를 펼치면 true가 되어 숨긴 버스도 흐리게 보여 준다. (2026-12-02 사용자 결정)
// overlay: { approaches } 덧그릴 길 (TripCard.jsx). 버스가 정류소까지 오는 길.
// trip: 고른 경로({ dest: {name, lat, lng}, legs: [...] }). 있으면 탈 곳·갈아탈 곳·내릴 곳과 그 사이의 노선 선,
//       목적지를 그리고 그 둘레로 지도를 맞춘다. 없으면 null. legs의 모양은 서버의 POST /api/trip 응답이다.
export default function MapView({
  buses,
  receivedAt,
  myPosition,
  onLocate,
  loadPath,
  trip = null,
  targetVehId = null,
  backupVehIds = [],
  missedVehIds = [],
  showAllBuses = false,
  overlay = null,
  crossings = [],
  walkLines = [],
  building = null,
  cardFolded = false,
}) {
  // useRef: 화면이 다시 그려져도 값이 유지되는 상자
  const containerRef = useRef(null); // 지도가 들어갈 <div>
  const mapRef = useRef(null); // 만든 Leaflet 지도 객체
  const markersRef = useRef(new Map()); // 차량 ID(vehId) → 그 버스의 마커
  const busesRef = useRef(new Map()); // 차량 ID(vehId) → 마지막으로 받은 그 버스의 정보
  const centeredRef = useRef(false); // 내 위치로 한 번 옮겼는가. 처음 받았을 때 한 번만 옮긴다
  const myPositionRef = useRef(myPosition);
  myPositionRef.current = myPosition;
  const meRef = useRef(null); // 내 위치 표시: { dot(파란 점), ring(오차 범위) }
  const onLocateRef = useRef(onLocate); // 단추는 지도를 만들 때 한 번만 만든다. 누를 때는 가장 새 함수를 부른다
  onLocateRef.current = onLocate;
  const loadPathRef = useRef(loadPath);
  loadPathRef.current = loadPath;
  const pathRef = useRef(null); // 버스를 눌러서 그린 노선 선 { routeId, line }. 안 그렸으면 null
  const tripLayerRef = useRef(null); // 고른 경로를 그린 것들을 담는 묶음
  const tripRoutesRef = useRef(new Set()); // 고른 경로에 들어 있는 노선 ID들
  const overlayLayerRef = useRef(null); // 덧그린 길(버스가 정류소까지 오는 길)을 담는 묶음
  const walkLayerRef = useRef(null); // 걸어갈 길의 회색 선들
  const walkTrimRef = useRef(null); // 첫 회색 선을 걸어온 만큼 지우기: { line(그 선), path(받은 길), atM(지나온 거리) }
  const routeTrimRef = useRef([]); // 고른 경로의 노선 선들: [{ i(구간), line, path, atM }]. 지나온 구간은 지우고 탄 구간은 지나온 만큼 자른다
  const marksLayerRef = useRef(null); // 가는 길목의 횡단보도·신호등 아이콘과 건물 아이콘을 담는 묶음
  const lastFitRef = useRef(null); // 마지막으로 경로에 맞춘 점들. 카드를 접고 펼 때 다시 맞춘다
  const fitKeyRef = useRef(""); // 마지막으로 맞춘 경로(목적지 + 구간마다 노선·탈 곳·내릴 곳). 같으면 다시 맞추지 않는다
  // 사용자가 손으로 확대·축소했는가 (두 손가락, 휠, 두 번 누르기, +/− 단추). 새 경로에 맞추면 다시 false.
  // 그랬으면 카드를 접을 때 배율을 바꾸지 않는다 (2026-12-03 폰: 확대해 둔 지도를 접을 때 또 확대했다)
  const userZoomedRef = useRef(false);
  const userMovedAtRef = useRef(0); // 사용자가 손으로 지도를 끈 때(ms). 그 뒤 잠깐은 지도를 내 위치로 옮기지 않는다
  const tripRef = useRef(trip);
  tripRef.current = trip;
  // 차에 타 있는 동안 내 위치가 보이는 곳(카드가 가리지 않는 곳) 밖으로 나가면 지도를 옮겨 따라간다 (2026-12-05 실제 서비스 시험).
  // 화면 안에 있으면 옮기지 않는다(지도가 계속 흔들리지 않게). 손으로 지도를 끌었으면 FOLLOW_PAUSE_MS 동안은 두고 본다
  function keepMeInView(map, at) {
    if (!tripRef.current?.onBus || Date.now() - userMovedAtRef.current < FOLLOW_PAUSE_MS) return;
    const pad = cardPadding(map);
    const size = map.getSize();
    const p = map.latLngToContainerPoint(at);
    const [left, top] = pad.paddingTopLeft;
    const [right, bottom] = pad.paddingBottomRight;
    if (p.x >= left && p.y >= top && p.x <= size.x - right && p.y <= size.y - bottom) return;
    // 보이는 칸의 가운데로 옮긴다: 지도 가운데에서 보이는 칸 가운데까지 어긋난 만큼 더해 준다
    const dx = (left - right) / 2;
    const dy = (top - bottom) / 2;
    const center = map.containerPointToLatLng(p.subtract(L.point(dx, dy)));
    map.panTo(center, { animate: !document.hidden });
  }
  const wantPathRef = useRef(false); // 지금 버스가 골라져 있는가 (팝업이 열려 있는가)
  const targetVehIdRef = useRef(targetVehId);
  targetVehIdRef.current = targetVehId;
  const missedVehIdsRef = useRef(missedVehIds);
  missedVehIdsRef.current = missedVehIds;
  const bandLayerRef = useRef(null); // 예측 구간(띠)들을 담는 묶음
  // 예측 구간(띠): 실제 버스가 10번 중 9번 들어오는 노선 위 범위 (server/predict.py BAND_*).
  // 모든 버스에 그리면 지도가 복잡하니 누른 버스(팝업이 열린 버스)와 탈 버스, 놓친 버스에만 그린다.
  // 놓친 버스도 그리는 것은 "정말 지나갔나"를 지도에서 보려는 것이다 (2026-12-04 사용자)
  // 서버가 0·10·20·30초 뒤의 띠를 주므로, 받은 뒤 지난 시간에 맞는 것을 고른다(1초마다 다시 그린다).
  const drawBandsRef = useRef(() => {});
  drawBandsRef.current = () => {
    const map = mapRef.current;
    if (!map) return;
    if (!bandLayerRef.current) bandLayerRef.current = L.layerGroup().addTo(map);
    const layer = bandLayerRef.current;
    layer.clearLayers();
    for (const [vehId, marker] of markersRef.current) {
      if (vehId !== targetVehIdRef.current && !missedVehIdsRef.current.includes(vehId) && !marker.isPopupOpen()) continue;
      const bus = busesRef.current.get(vehId);
      const passedSec = passedOf(bus);
      const bands = bus?.band ?? [];
      let pick = null;
      for (const [sec, points] of bands) if (sec <= passedSec) pick = points;
      if (pick?.length > 1) L.polyline(pick, BAND_STYLE).addTo(layer);
    }
  };

  // 1) 지도 만들기: 화면에 <div>가 생긴 뒤에 한 번 실행된다.
  useEffect(() => {
    if (mapRef.current) return; // 이미 지도를 만들었으면 또 만들지 않는다.

    const map = L.map(containerRef.current).setView(SEOUL_CENTER, START_ZOOM);
    // 내 위치 점은 버스·정류소·아이콘(마커 칸, 600)보다 위, 팝업(700)보다는 아래의 자기 칸에 둔다. 늘 맨 위에 보이게
    map.createPane("me");
    map.getPane("me").style.zIndex = 650;
    map.getPane("me").style.pointerEvents = "none";
    L.tileLayer(TILE_URL, {
      attribution: TILE_ATTRIBUTION,
      maxZoom: 20,
    }).addTo(map);
    mapRef.current = map;
    const touched = () => (userZoomedRef.current = true);
    const box = map.getContainer();
    box.addEventListener("wheel", touched, { passive: true });
    box.addEventListener("dblclick", touched);
    box.addEventListener("touchstart", (e) => e.touches.length >= 2 && touched(), { passive: true });
    box.querySelector(".leaflet-control-zoom")?.addEventListener("click", touched);
    map.on("dragstart", () => (userMovedAtRef.current = Date.now()));

    // 앱으로 돌아오면 지도를 한 번 다시 그린다 (2026-12-03 폰: 잠금화면·다른 앱에서 돌아오니 선이 아주 굵고 지도가 흐렸다).
    // 뒤에 있는 동안은 화면 그리기(requestAnimationFrame)가 멈춰서, 확대 애니메이션이 중간에 멈춘 채 선과 타일을
    // CSS로 크게 키운 모습이 남을 수 있다. 멈춘 것을 끝내고, 지금 자리·배율 그대로 애니메이션 없이 다시 맞춘다.
    const settle = () => {
      if (document.hidden || mapRef.current !== map) return;
      if (map._animatingZoom) map._onZoomTransitionEnd(); // Leaflet 안쪽 함수: 멈춘 확대 애니메이션을 끝낸다
      map.stop();
      map.invalidateSize({ animate: false });
      map.setView(map.getCenter(), Math.round(map.getZoom()), { animate: false });
    };
    document.addEventListener("visibilitychange", settle);
    window.addEventListener("pageshow", settle);

    // "내 위치" 단추: 확대·축소 단추 아래에 둔다. 누르면 위치를 받아 그 자리로 간다.
    const LocateControl = L.Control.extend({
      options: { position: "topleft" },
      onAdd() {
        const box = L.DomUtil.create("div", "leaflet-bar locate");
        const button = L.DomUtil.create("button", "locate-btn", box);
        const note = L.DomUtil.create("span", "locate-note", box); // 못 받았을 때의 안내
        button.type = "button";
        button.title = "내 위치로";
        button.setAttribute("aria-label", "내 위치로 이동");
        button.innerHTML = LOCATE_SVG;
        note.setAttribute("role", "status");
        L.DomEvent.disableClickPropagation(box); // 단추를 눌러도 지도가 눌린 것으로 치지 않는다
        let noteTimer = null;
        L.DomEvent.on(button, "click", async () => {
          button.disabled = true;
          clearTimeout(noteTimer);
          note.textContent = "";
          try {
            const p = await onLocateRef.current();
            if (mapRef.current) map.setView([p.lat, p.lng], Math.max(map.getZoom(), LOCATE_ZOOM));
          } catch (e) {
            note.textContent = e.message;
            noteTimer = setTimeout(() => (note.textContent = ""), LOCATE_NOTE_MS);
          } finally {
            button.disabled = false;
          }
        });
        return box;
      },
    });
    map.addControl(new LocateControl());

    // 버스·열차를 누르면(팝업이 열리면) 그 노선을 점선으로 그리고, 팝업을 닫으면 지운다.
    // 팝업은 버스 마커에만 달려 있으므로, 지도에서 팝업이 열렸다 = 버스를 골랐다. 노선은 마커에 적어 둔 routeId다.
    map.on("popupopen", async (e) => {
      wantPathRef.current = true;
      drawBandsRef.current(); // 누른 버스의 예측 구간(띠)
      const routeId = e.popup._source?.routeId;
      if (!routeId || !loadPathRef.current) return; // 열차도 노선 전체를 점선으로 (역 사이 토막들)
      // 고른 경로에 이미 그려진 노선이면 다시 그리지 않는다. 같은 길에 선이 겹쳐 헷갈린다.
      if (tripRoutesRef.current.has(routeId)) {
        pathRef.current?.line.remove();
        pathRef.current = null;
        return;
      }
      if (pathRef.current?.routeId === routeId) return; // 이미 그려져 있다 (같은 노선의 다른 버스로 옮겨 눌렀을 때)
      pathRef.current?.line.remove(); // 다른 노선의 선이 남아 있으면 지운다
      pathRef.current = null;
      try {
        const points = await loadPathRef.current(routeId);
        // 받는 사이에 팝업을 닫았거나, 지도가 없어졌거나, 다른 누름이 먼저 그렸으면 그리지 않는다.
        if (!wantPathRef.current || mapRef.current !== map || pathRef.current) return;
        pathRef.current = { routeId, line: L.polyline(points, PATH_STYLE).addTo(map) };
      } catch {
        // 경로를 못 받으면 선만 그리지 않는다. 버스와 팝업은 그대로 보인다.
      }
    });
    map.on("popupclose", () => {
      wantPathRef.current = false;
      // 다른 버스를 누르면 닫힘 → 열림이 잇달아 온다. 잠깐 기다렸다가, 그래도 닫혀 있을 때만 지운다(깜빡이지 않게).
      setTimeout(() => {
        drawBandsRef.current();
        if (wantPathRef.current || !pathRef.current) return;
        pathRef.current.line.remove();
        pathRef.current = null;
      }, 0);
    });

    // 화면에서 사라질 때 지도를 정리한다.
    // (개발 모드의 StrictMode는 일부러 한 번 만들고 지웠다가 다시 만든다. 이 정리가 없으면 오류가 난다.)
    return () => {
      for (const marker of markersRef.current.values()) stopGlide(marker);
      map.remove();
      mapRef.current = null;
      markersRef.current.clear();
      meRef.current = null;
      pathRef.current = null;
      tripLayerRef.current = null;
      overlayLayerRef.current = null;
      bandLayerRef.current = null;
      wantPathRef.current = false;
      centeredRef.current = false;
    };
  }, []);

  // 2) 버스 마커 갱신: buses가 바뀔 때마다(20초마다, 여러 노선·지하철이면 30초마다) 실행된다.
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const markers = markersRef.current;
    const seen = new Set();

    busesRef.current = new Map(buses.map((b) => [b.vehId, b]));
    for (const bus of buses) {
      seen.add(bus.vehId);
      const pos = [bus.lat, bus.lng];
      const marker = markers.get(bus.vehId);
      if (marker) {
        // 이미 있는 버스: 위치와 팝업만 바꾼다. (마커를 새로 만들면 열어 둔 팝업이 닫힌다.)
        // 다른 노선만 새로 받았을 때는 이 버스의 자료가 그대로라 다시 움직이지 않는다(옛 자리로 되돌아가지 않게)
        if (marker.receivedAt !== bus.receivedAt) {
          glideAlong(marker, pos, bus.ahead ?? []); // 지금 자리로 따라잡고 ahead를 따라 계속 달린다. 열린 팝업도 따라간다
          marker.receivedAt = bus.receivedAt;
        }
        marker.routeId = bus.routeId;
        marker.setPopupContent(popupHtml(bus, passedOf(bus)));
        applyBusStyle(marker, bus);
      } else {
        // 처음 보는 버스: 마커를 새로 만든다.
        const m = L.marker(pos, { icon: BUS_ICON }).bindPopup(popupHtml(bus)).addTo(map);
        m.routeId = bus.routeId; // 누르면 이 노선의 선을 그린다
        m.receivedAt = bus.receivedAt;
        applyBusStyle(m, bus); // addTo(map) 뒤에야 마커 HTML 요소가 생긴다.
        markers.set(bus.vehId, m);
        if (bus.ahead?.length) glideAlong(m, pos, bus.ahead); // 처음부터 앞날의 자리를 따라 달린다
      }
    }

    // 이번 응답에 없는 버스(운행 종료 등)는 지도에서 지운다.
    for (const [vehId, marker] of markers) {
      if (!seen.has(vehId)) {
        stopGlide(marker);
        marker.remove();
        markers.delete(vehId);
      }
    }

    // 지도를 버스들에 맞추지는 않는다. 버스는 노선 전체에 흩어져 있어서 서울 전체로 빠진다.
    // 지도는 내 위치(처음)와 목적지·고른 경로(trip)에 맞춘다.
  }, [buses]);

  // 탈 버스: 그 마커만 .target을 붙이고 다른 마커들보다 위에 그린다. 버스 목록이 바뀔 때(새 마커가 생길 때)도 다시 붙인다.
  useEffect(() => {
    const backups = new Set(backupVehIds);
    const missed = new Set(missedVehIds);
    // 안내 중인가: 탈 버스나 놓치면 탈 버스나 못 타는 버스가 하나라도 있으면
    const guiding = targetVehId != null || backups.size > 0 || missed.size > 0;
    for (const [vehId, marker] of markersRef.current) {
      const on = targetVehId != null && vehId === targetVehId;
      const backup = !on && backups.has(vehId);
      const miss = !on && !backup && missed.has(vehId);
      // 안내 중인 경로의 노선인데 지금 이 정류소에 탈 버스가 아니다: 지나간 버스, 반대 방향, 한참 뒤에 올 버스
      const routeId = busesRef.current.get(vehId)?.routeId;
      const away = targetVehId != null && !on && !backup && !miss && tripRoutesRef.current.has(routeId);
      // 안내 중에 사용자가 알 필요 없는 버스(다른 노선, 지나간·반대 방향·한참 뒤)는 숨긴다. 자세히 보기를 펼치면 보인다.
      const hide = guiding && !showAllBuses && !on && !backup && !miss;
      const el = marker.getElement();
      el?.classList.toggle("hidden-bus", hide);
      el?.classList.toggle("target", on);
      el?.classList.toggle("backup", backup);
      el?.classList.toggle("missed", miss);
      el?.classList.toggle("away", away);
      marker.setZIndexOffset(on ? 1000 : backup ? 500 : 0);
    }
    drawBandsRef.current(); // 새 응답·탈 버스가 바뀌면 띠도 다시
  }, [targetVehId, backupVehIds, missedVehIds, showAllBuses, buses, trip]);

  // 덧그리는 길. 버스가 움직이므로 버스 위치가 새로 올 때마다 다시 그린다.
  //   오는 길: 노선 경로에서 그 버스의 자리부터 탈 정류소까지 (탈 버스는 금빛 실선, 놓치면 탈 버스는 옅은 금빛 점선)
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    let cancelled = false;
    const layer = L.layerGroup();
    const draw = async () => {
      const lines = [];
      // 놓치면 탈 버스를 먼저, 탈 버스를 나중에 그려서 탈 버스의 길이 위에 오게 한다.
      const ordered = [...(overlay?.approaches ?? [])].sort((a, b) => (a.kind === "target") - (b.kind === "target"));
      for (const a of ordered) {
        const bus = busesRef.current.get(a.vehId);
        if (!bus) continue; // 지도에 없는 버스(아직 버스 위치를 안 받은 노선)
        // 열차: 지금 있는 역 → 탈 역을 노선의 역 순서대로 (서버가 준다). 열차 자리에서 시작한다
        const part = String(a.routeId).startsWith("subway:")
          ? await trainApproach(bus, a)
          : await loadPathRef.current?.(a.routeId)
              .catch(() => null)
              .then((path) => path && slicePath(path, [bus.lat, bus.lng], [a.stop.lat, a.stop.lng]));
        if (part) lines.push(L.polyline(part, APPROACH_STYLE[a.kind]));
      }
      if (cancelled) return;
      overlayLayerRef.current?.remove();
      for (const line of lines) line.addTo(layer);
      layer.addTo(map);
      overlayLayerRef.current = layer;
    };
    if (overlay) draw();
    else {
      overlayLayerRef.current?.remove();
      overlayLayerRef.current = null;
    }
    return () => {
      cancelled = true;
    };
  }, [overlay, buses]);

  // 고른 경로: 구간마다 탈 곳에서 내릴 곳까지의 노선 선, 정류소 점, 목적지. 바뀌면 지우고 새로 그린다.
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    tripLayerRef.current?.remove();
    tripLayerRef.current = null;
    tripRoutesRef.current = new Set(trip ? trip.legs.map((l) => l.routeId) : []);
    if (trip && pathRef.current && tripRoutesRef.current.has(pathRef.current.routeId)) {
      pathRef.current.line.remove(); // 버스를 눌러 그려 둔 선이 고른 경로와 겹치면 지운다
      pathRef.current = null;
    }
    if (!trip) {
      fitKeyRef.current = ""; // 안내를 끝냈다. 같은 경로를 다시 고르면 다시 맞춘다
      return;
    }
    const layer = L.layerGroup().addTo(map);
    tripLayerRef.current = layer;
    let cancelled = false;
    routeTrimRef.current = [];
    // 노선 선을 기억해 두고, 지금 구간·내 위치에 맞게 바로 자른다
    const keep = (i, line, path) => {
      const r = { i, line, path, atM: 0 };
      routeTrimRef.current.push(r);
      trimRoute(r, myPositionRef.current, trip);
    };

    const points = [[trip.dest.lat, trip.dest.lng]];
    const me = myPositionRef.current;
    if (me) points.push([me.lat, me.lng]);
    // 탈 버스도 화면 안에 들어오게 한다. (정류소에 오고 있는 버스가 지도 밖에 있으면 어디 있는지 모른다)
    const target = targetVehId != null ? markersRef.current.get(targetVehId) : null;
    if (target) points.push(target.getLatLng());
    // 목적지: 장소 종류의 아이콘을 담은 빨간 물방울 핀, 그 아래 늘 떠 있는 이름표 (index.css의 .dest-icon·.dest-label).
    // 목적지가 든 건물은 빨갛게 칠한다 (2026-12-05 사용자: 지도답게. 그전엔 빨간 테두리 동그라미 + 누르면 이름)
    const destIcon = L.divIcon({
      className: "dest-icon",
      html: `<span style="background:${DEST_COLOR}"><b>${placeIcon(trip.dest.kind)}</b></span>`,
      iconSize: [34, 42],
      iconAnchor: [17, 42], // 핀 끝이 목적지
    });
    L.marker([trip.dest.lat, trip.dest.lng], { icon: destIcon, zIndexOffset: 800, keyboard: false })
      .bindTooltip(escapeHtml(trip.dest.name), { permanent: true, direction: "bottom", offset: [0, 0], className: "dest-label" })
      .addTo(layer);
    const destKey = `${trip.dest.lat},${trip.dest.lng}`;
    const paintDest = (ring) => {
      if (cancelled || !ring || ring.length < 3) return;
      const shape = L.polygon(ring, { color: DEST_COLOR, weight: 2, fillColor: "#ef4444", fillOpacity: 0.25, interactive: false });
      shape.addTo(layer).bringToBack(); // 걷는 길 선 아래
    };
    // 30초마다 경로를 새로 받아도 목적지는 같다. 테두리는 목적지마다 한 번만 묻는다
    if (destOutlineRef.current.key === destKey) paintDest(destOutlineRef.current.ring);
    else
      fetchBuildingOutline(trip.dest)
        .then((ring) => {
          destOutlineRef.current = { key: destKey, ring };
          paintDest(ring);
        })
        .catch(() => {}); // 못 받으면 칠하지 않는다 (핀과 이름표는 그대로)
    trip.legs.forEach((leg, i) => {
      const subwayLeg = leg.mode === "subway";
      const color = subwayLeg ? lineColor(leg.line) : LEG_COLORS[i % LEG_COLORS.length];
      const board = [leg.board.lat, leg.board.lng];
      const alight = [leg.alight.lat, leg.alight.lng];
      points.push(board, alight);
      const name = subwayLeg ? `${leg.routeName} ${leg.toward ?? ""}`.trim() : `${leg.routeName}번`;
      stopDot(board, color, `${escapeHtml(leg.board.name)} (${escapeHtml(name)})`, leg.mode).addTo(layer);
      stopDot(alight, color, escapeHtml(leg.alight.name), leg.mode).addTo(layer);
      if (subwayLeg) {
        // 지하철: 서버가 준 지나는 역들의 좌표를 이어 그린다 (노선 색)
        const line = (leg.path?.length ?? 0) >= 2 ? leg.path : [board, alight];
        keep(i, L.polyline(line, { color, weight: 6, opacity: 0.85, interactive: false }).addTo(layer), line);
        for (const p of line.slice(1, -1)) {
          L.circleMarker(p, { radius: 3, color: "#fff", weight: 1.5, fillColor: color, fillOpacity: 1, interactive: false }).addTo(layer);
        }
        return;
      }
      // 노선 선은 받아 와야 한다. 오기 전에는 두 정류소를 잇는 점선을 그려 둔다.
      // 점선도 지나온 구간이면 지우고 탄 구간이면 지나온 만큼 자른다 (노선 선을 끝내 못 받으면 이것이 그 구간의 선이다)
      const guess = L.polyline([board, alight], { color, weight: 3, opacity: 0.6, dashArray: "6 6", interactive: false }).addTo(layer);
      keep(i, guess, [board, alight]);
      loadPathRef.current?.(leg.routeId)
        .then((path) => {
          if (cancelled) return;
          const part = slicePath(path, board, alight);
          if (!part) return; // 경로에서 두 정류소를 찾지 못했다. 점선을 그대로 둔다
          guess.remove();
          routeTrimRef.current = routeTrimRef.current.filter((r) => r.line !== guess);
          keep(i, L.polyline(part, { color, weight: 6, opacity: 0.8, interactive: false }).addTo(layer), part);
        })
        .catch(() => {}); // 경로를 못 받으면 점선을 그대로 둔다
    });
    lastFitRef.current = points;
    // 30초마다 다시 구할 때도 경로가 새 값으로 온다. 같은 경로면 지도를 다시 맞추지 않는다 (손으로 확대해 둔 배율이 풀렸다)
    const fitKey = [trip.dest?.lat, trip.dest?.lng, ...trip.legs.map((l) => `${l.routeId}:${l.board?.id}:${l.alight?.id}`)].join("|");
    if (fitKey !== fitKeyRef.current) {
      fitKeyRef.current = fitKey;
      userZoomedRef.current = false;
      map.fitBounds(points, { ...cardPadding(map), maxZoom: 16, animate: !document.hidden });
    }
    centeredRef.current = true; // 목적지에 맞췄으니 내 위치를 처음 받아도 옮기지 않는다
    return () => {
      cancelled = true;
    };
  }, [trip, targetVehId]);

  // 내 위치: 파란 점과, 그 둘레의 옅은 원(오차 범위 — 실제 위치는 이 원 안 어딘가이다).
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !myPosition) return;
    const at = [myPosition.lat, myPosition.lng];
    const radius = Math.max(0, myPosition.accuracy || 0); // m
    // 처음 받았을 때 한 번만 내 주변으로 옮긴다. 그 뒤로는 사용자가 움직인 지도를 따라 옮기지 않는다.
    if (!centeredRef.current) {
      centeredRef.current = true;
      map.setView(at, Math.max(map.getZoom(), LOCATE_ZOOM));
    }
    keepMeInView(map, at);
    if (meRef.current) {
      meRef.current.ring.setLatLng(at).setRadius(radius);
      meRef.current.dot.setLatLng(at);
      return;
    }
    // interactive: false — 눌러도 반응하지 않는다. 점 아래에 있는 버스를 누를 수 있어야 한다.
    // 점은 "me" 칸(맨 위)에 크게, 퍼져 나가는 고리와 함께 그려 어디 있는지 바로 보이게 한다 (theme.css의 .me-icon)
    const ring = L.circle(at, { radius, color: ME_COLOR, weight: 1, fillColor: ME_COLOR, fillOpacity: 0.12, interactive: false });
    const dot = L.marker(at, { icon: ME_ICON, pane: "me", interactive: false, keyboard: false });
    ring.addTo(map);
    dot.addTo(map);
    meRef.current = { dot, ring };
  }, [myPosition]);

  // 3) 열려 있는 팝업의 "n초 전"을 1초마다 다시 쓴다.
  //    받은 순간의 값(dataAgeSec)만 쓰면 다음 갱신(20초)까지 숫자가 멈춰 있기 때문이다.
  useEffect(() => {
    if (!receivedAt) return;
    const timer = setInterval(() => {
      for (const [vehId, marker] of markersRef.current) {
        const bus = busesRef.current.get(vehId);
        if (bus && marker.isPopupOpen()) marker.setPopupContent(popupHtml(bus, Math.round(passedOf(bus))));
      }
      drawBandsRef.current(); // 띠는 시간이 지나면 앞으로 옮겨지고 길어진다
    }, 1000);
    return () => clearInterval(timer); // 새 데이터가 오면 타이머를 새로 건다
  }, [receivedAt]);

  // 가는 길목의 횡단보도·신호등 아이콘. 누르면 계산에 쓴 값이 나온다.
  // 건물 아이콘은 아래에서 따로 그린다. 건물 안에서 GPS가 흔들려 아이콘이 옮겨질 때마다 이 묶음을 다시 만들면
  // 신호등마다 신호를 새로 물어 요청 제한(분당 30번)에 걸렸다 (2026-12-04 점검)
  // 줄무늬 방향은 걷는 길에서 구하므로 걷는 길이 바뀌어도 다시 그린다 (길이 바뀌면 횡단보도도 함께 바뀐다)
  const marksKey =
    crossings.map((c) => `${c.lat},${c.lng},${c.kind},${c.source}`).join("|") +
    "#" +
    walkLines.map((p) => `${p.length}:${p[0]}:${p[p.length - 1]}`).join("|");
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    marksLayerRef.current?.remove();
    marksLayerRef.current = null;
    if (!crossings.length) return;
    const layer = L.layerGroup();
    const stops = [];
    const drawn = []; // { marker, seg, lines, key, sec }
    const isFar = () => map.getZoom() < FAR_ZOOM;
    // 가까이: 걷는 길 위에 줄무늬 선(바탕 선 + 끊어 그린 색 선 = 줄무늬) + 표시에는 남은 초만. 멀리: 점만
    // 걷는 길을 못 찾은 횡단보도(seg 없음)는 가까이서도 점으로 둔다
    const redraw = (d) => {
      d.lines?.remove();
      d.lines = null;
      const look = CROSS_LOOK[d.key];
      if (isFar() || !d.seg) {
        d.marker.setIcon(NO_DOT.has(d.key) ? NO_ICON : dotIcon(d.key));
        return;
      }
      const open = () => d.marker.openPopup();
      // "cross" 칸: 걷는 길 선(overlayPane)보다 위, 마커보다 아래. 걷는 길을 나중에 다시 그려도 줄무늬를 덮지 않는다
      if (!map.getPane("cross")) map.createPane("cross").style.zIndex = 450;
      d.lines = L.layerGroup(
        look.thin
          ? [
              L.polyline(d.seg, { pane: "cross", color: look.under, weight: 6, opacity: 1, lineCap: "butt" }),
              L.polyline(d.seg, { pane: "cross", color: look.bar, weight: look.w, opacity: 1, lineCap: "butt", dashArray: "4 5" }),
            ]
          : [
              L.polyline(d.seg, { pane: "cross", color: look.under, weight: look.w + 2, opacity: 1, lineCap: "butt" }),
              L.polyline(d.seg, { pane: "cross", color: look.bar, weight: look.w, opacity: look.op, lineCap: "butt", dashArray: "3 3" }),
            ],
      );
      d.lines.eachLayer((l) => l.on("click", open));
      d.lines.addTo(layer);
      d.marker.setIcon(secIcon(d.key, d.sec));
    };
    for (const c of crossings) {
      const road = c.kind === "road";
      const hasSignal = !road && (c.kind === "signal" || c.itstId);
      // 신호등이 있는 곳(자료에 있거나, 곁에 신호 교차로가 있다)은 처음엔 회색 줄무늬, 신호등 없는 곳은 주황 점선
      const d = { seg: crossingSegment(c, walkLines), key: road ? "road" : hasSignal ? "unknown" : "free", sec: null, lines: null };
      d.marker = L.marker([c.lat, c.lng], { icon: NO_ICON, zIndexOffset: 300 }).bindPopup(crossingText(c));
      drawn.push(d);
      // 지금 신호를 알 수 있는 곳(교차로 번호나 배운 신호가 있다)만 빨강·초록으로 칠한다.
      // 색이 바뀌면 아이콘을 새로 만들고, 초만 바뀌면 글자만 고친다 (1초마다 아이콘을 새로 만들면 누르기가 끊긴다)
      const look = (key, sec) => {
        if (key !== d.key) {
          d.key = key;
          d.sec = sec;
          redraw(d);
        } else if (sec !== d.sec) {
          d.sec = sec;
          const el = d.marker.getElement()?.querySelector(".cross-sec .n");
          if (el) el.textContent = `${sec}`;
          else if (!isFar()) redraw(d);
        }
      };
      if (c.kind !== "free" && !road && (c.itstId || c.learnedKey)) stops.push(liveSignal(d.marker, c, look, () => myPositionRef.current));
      d.marker.addTo(layer);
      redraw(d);
    }
    // 멀리 보다가 가까이 보면(또는 반대로) 줄무늬 ↔ 점을 바꾼다
    let wasFar = isFar();
    const onZoom = () => {
      if (isFar() === wasFar) return;
      wasFar = isFar();
      drawn.forEach(redraw);
    };
    map.on("zoomend", onZoom);
    layer.addTo(map);
    marksLayerRef.current = layer;
    return () => {
      map.off("zoomend", onZoom);
      stops.forEach((stop) => stop()); // 다음 길이 오거나 지도가 닫히면 신호 받기를 멈춘다
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [marksKey]);

  // 내 자리(파란 점)가 지도 자료의 건물 안이면 그 건물을 파랗게 칠한다 (2026-12-05, 건물 아이콘 대신).
  // 처음엔 "건물 안이라고 볼 때"(GPS 오차가 크다·잰 나오는 시간·서버 어림 = building)만 칠했는데, 오차가 작으면 건물 안에서도
  // 칠하지 않았다 (2026-12-05 사용자: "건물 안인데 왜 파란색 안 해줘"). 이제 오차와 상관없이 점이 건물 테두리 안이면 칠한다.
  // building이 있으면 그 자리를 쓰고 누르면 나오는 시간이 뜬다. 칠한 건물 안에서 점이 움직이면 묻지 않고,
  // 건물 밖(지도 자료에 없는 곳 포함)이면 BUILDING_ASK_M 넘게 움직였을 때만 다시 묻는다 (걸을 때 서버를 덜 부르게)
  const buildingRef = useRef(null); // { shape: L.polygon, ring: [[위도, 경도], ...] }
  const askedRef = useRef(null); // 마지막으로 물어본 자리 {lat, lng}
  const destOutlineRef = useRef({ key: "", ring: null }); // 목적지가 든 건물의 테두리 (위 안내 그리기에서 씀)
  const spot = building ?? myPosition;
  const buildingKey =
    (building ? `${building.lat},${building.lng},${building.exitSec}` : "") +
    "#" +
    (spot ? `${spot.lat.toFixed(5)},${spot.lng.toFixed(5)}` : "");
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const clear = () => {
      buildingRef.current?.shape.remove();
      buildingRef.current = null;
    };
    if (!spot) return clear();
    const now = buildingRef.current;
    if (now && inRing(spot.lat, spot.lng, now.ring)) {
      if (building) now.shape.bindPopup(buildingText(building)).setPopupContent(buildingText(building));
      else now.shape.unbindPopup();
      return;
    }
    const asked = askedRef.current;
    if (!now && asked && L.latLng(asked.lat, asked.lng).distanceTo([spot.lat, spot.lng]) < BUILDING_ASK_M) return;
    clear();
    askedRef.current = { lat: spot.lat, lng: spot.lng };
    let live = true;
    fetchBuildingOutline(spot)
      .then((ring) => {
        if (!live || !ring || ring.length < 3) return;
        clear();
        const shape = L.polygon(ring, { color: "#2563eb", weight: 2, fillColor: "#3b82f6", fillOpacity: 0.25 }).addTo(map);
        if (building) shape.bindPopup(buildingText(building));
        shape.bringToBack(); // 걷는 길 선 아래
        buildingRef.current = { shape, ring };
      })
      .catch(() => {}); // 못 받으면 칠하지 않는다 (안내에는 영향 없음)
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [buildingKey]);
  useEffect(() => () => buildingRef.current?.shape.remove(), []);

  // 걸어갈 길의 회색 선들 (첫 정류소까지, 갈아타러 걷는 길, 마지막 → 목적지). 횡단보도 아이콘 아래에 깔린다.
  // 걷는 길이 붙는 지하철역 가운데 (출구에서 끝나는 걷는 길을 점선으로 잇는다). 같은 역에서 지하철끼리 갈아타면 걷는 길이
  // 없으니 뺀다: 타는 역은 첫 구간이거나 앞 구간에서 내린 곳과 떨어져 있을 때, 내리는 역은 끝 구간이거나 다음 구간 타는 곳과 떨어져 있을 때
  const legsNow = trip?.legs ?? [];
  const apart = (a, b) => !a || !b || L.latLng(a.lat, a.lng).distanceTo([b.lat, b.lng]) > UNDER_SAME_M;
  const stations = legsNow.flatMap((l, i) => {
    if (l.mode !== "subway") return [];
    const out = [];
    if (apart(legsNow[i - 1]?.alight, l.board)) out.push(L.latLng(l.board.lat, l.board.lng));
    if (apart(l.alight, legsNow[i + 1]?.board)) out.push(L.latLng(l.alight.lat, l.alight.lng));
    return out;
  });
  const stationsKey = stations.map((p) => `${p.lat},${p.lng}`).join("|");
  const linesKey = walkLines.map((p) => `${p.length}:${p[0]}:${p[p.length - 1]}`).join("|");
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    walkLayerRef.current?.remove();
    walkLayerRef.current = null;
    walkTrimRef.current = null;
    if (!walkLines.length) return;
    const lines = walkLines.map((p) => L.polyline(p, WALK_STYLE));
    const layer = L.layerGroup(lines);
    // 역(타는 역·내리는 역)마다 걷는 길은 많아야 하나 붙는다: 모든 길의 끝 가운데 그 역에 가장 가까운 끝 하나만 잇는다
    const ends = walkLines.flatMap((p) => [L.latLng(p[0]), L.latLng(p[p.length - 1])]);
    for (const st of stations) {
      let best = null;
      for (const e of ends) {
        const d = e.distanceTo(st);
        if (!best || d < best.d) best = { e, d };
      }
      if (best && best.d >= UNDER_MIN_M && best.d < UNDER_MAX_M) L.polyline([st, best.e], UNDER_STYLE).addTo(layer);
    }
    layer.addTo(map);
    walkLayerRef.current = layer;
    // 지금 걷고 있는 길은 맨 앞 선이다 (걸어서 가는 길, 또는 첫 정류소·갈아타러 걷는 길). 그것만 걸어온 만큼 지운다
    walkTrimRef.current = { line: lines[0], path: walkLines[0], atM: 0 };
    trimWalked(myPositionRef.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [linesKey, stationsKey]);

  // 걸어가면서 지나온 회색 선을 지운다 (2026-12-04 사용자: 걸어가도 선이 그대로 남았다). walkTrim.js
  function trimWalked(me) {
    const w = walkTrimRef.current;
    if (!w) return;
    const cut = trimWalk(w.path, me, w.atM);
    if (!cut) return;
    w.atM = cut.atM;
    w.line.setLatLngs(cut.path);
  }
  useEffect(() => {
    trimWalked(myPosition);
    for (const r of routeTrimRef.current) trimRoute(r, myPosition, trip);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [myPosition]);

  // 노선 선 하나를 지금에 맞춘다: 이미 지나온 구간이면 지우고, 타고 있는 구간이면 지나온 만큼 잘라 낸다 (walkTrim.js, 걷는 길과 같은 방식).
  // 타기 전에는 자르지 않는다 (정류소로 걸어가는 길이 노선과 나란하면 선이 먹힌다)
  function trimRoute(r, me, t) {
    if (t?.legAt == null) return;
    if (r.i < t.legAt) {
      r.line.setLatLngs([]);
      return;
    }
    if (r.i !== t.legAt || !t.onBus) return;
    const cut = trimWalk(r.path, me, r.atM);
    if (!cut) return;
    r.atM = cut.atM;
    r.line.setLatLngs(cut.path);
  }

  // 휴대폰에서 카드를 끝까지 내려 접으면 내 위치로 확대하고(지금 어디 있는지가 가장 궁금할 때다),
  // 다시 펴면 경로 전체를 카드가 가리지 않는 자리에 맞춘다
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const timer = setTimeout(() => {
      const me = myPositionRef.current;
      if (cardFolded && me) {
        // 이미 더 확대해 두었으면 그 배율 그대로 내 위치로만 옮긴다 (2026-12-03 폰: 확대해 둔 지도를 다시 맞춰 이상해 보였다)
        // 손으로 확대·축소해 두었으면 그 배율 그대로 내 위치로만 옮긴다.
        // flyTo는 쓰지 않는다: 화면 그리기마다 조금씩 움직이는 애니메이션이라 앱이 뒤로 가면 중간에 멈춘다 (위의 settle)
        const zoom = userZoomedRef.current ? map.getZoom() : Math.max(map.getZoom(), FOLDED_ZOOM);
        map.setView([me.lat, me.lng], zoom, { animate: !document.hidden });
      } else if (lastFitRef.current) {
        map.fitBounds(lastFitRef.current, { ...cardPadding(map), maxZoom: 16, animate: !document.hidden });
        // 경로 전체에 다시 맞췄으니 손으로 맞춘 배율은 없어졌다. 다음에 접을 때는 다시 확대한다
        // (2026-12-04 버그 점검: 한 번 손으로 확대하면 그 뒤로 접기 확대가 계속 꺼졌다)
        userZoomedRef.current = false;
      }
    }, 60);
    return () => clearTimeout(timer);
  }, [cardFolded]);

  return <div ref={containerRef} className="map" />;
}

// 타는 곳·내리는 곳. 버스 정류소는 둥근 네모, 지하철역은 마름모 (stopIcon). 마우스를 올리면 이름이 보인다.
function stopDot(at, color, label, mode) {
  return L.marker(at, { icon: stopIcon(mode, color), zIndexOffset: 500, keyboard: false })
    .bindTooltip(label, { direction: "top", offset: [0, -10] });
}

// 노선 경로([[위도, 경도], ...])에서 탈 곳부터 내릴 곳까지만 잘라 낸다. 못 찾으면 null.
// 경로는 운행 순서다. 같은 길을 가고 오는 노선은 한 정류소 곁을 두 번 지난다(길 양쪽).
// 그래서 탈 곳·내릴 곳 곁을 지나는 곳을 모두 찾고, 그 가운데 "탈 곳에서 앞으로 가서 내릴 곳에 닿는 길이"가 가장 짧은 짝을 쓴다.
// (예전에는 탈 곳에 가장 가까운 점 하나만 잡아서, 길 건너편을 잡으면 노선을 한 바퀴 돌아오는 선이 그려졌다)
// 순환 노선(예: 040번)은 경로의 끝이 처음으로 이어진다. 내릴 곳이 탈 곳보다 앞에 있으면 끝에서 처음으로 이어서 잰다.
// 버스가 정류소까지 오는 길(버스 위치 → 탈 곳)도 이 함수로 자른다.
function slicePath(path, board, alight) {
  if (!Array.isArray(path) || path.length < 2) return null;
  const pts = path.map((p) => L.latLng(p));
  const along = [0]; // 경로의 처음부터 그 점까지의 길이(m)
  for (let i = 1; i < pts.length; i++) along.push(along[i - 1] + pts[i - 1].distanceTo(pts[i]));
  const total = along[along.length - 1];

  // 점 p의 곁을 지나는 곳마다(SLICE_MAX_M 안에 드는 연속한 구간마다) 가장 가까운 점 하나씩
  const passes = (p) => {
    const found = [];
    let best = -1;
    let bestD = Infinity;
    for (let i = 0; i < pts.length; i++) {
      const d = pts[i].distanceTo(p);
      if (d <= SLICE_MAX_M) {
        if (d < bestD) {
          best = i;
          bestD = d;
        }
      } else if (best >= 0) {
        found.push(best);
        best = -1;
        bestD = Infinity;
      }
    }
    if (best >= 0) found.push(best);
    return found;
  };
  const froms = passes(board);
  const tos = passes(alight);
  let pick = null;
  for (const a of froms) {
    for (const b of tos) {
      const wrap = b <= a;
      const length = wrap ? total - along[a] + along[b] : along[b] - along[a];
      if (!pick || length < pick.length) pick = { a, b, wrap, length };
    }
  }
  if (!pick) return null;
  // 정류소는 보도 위에 있고 노선 선은 차도 위에 있다. 둘을 잇는 짧은 꺾임이 생기지 않게 선은 노선 위의 점만 쓴다.
  return pick.wrap ? [...path.slice(pick.a), ...path.slice(0, pick.b + 1)] : path.slice(pick.a, pick.b + 1);
}

const SLICE_MAX_M = 150; // 정류소가 경로에서 이보다 멀면 찾지 못한 것으로 본다
