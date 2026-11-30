import { useEffect, useRef } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { REFRESH_MS } from "./api.js";

// 지도를 처음 보여 줄 위치와 확대 정도 (서울시청 부근)
const SEOUL_CENTER = [37.5665, 126.978];
const START_ZOOM = 12;

// 마커의 부드러운 이동 (핵심 기능 2번: "다음 좌표까지 부드럽게 이동시킨다")
// 새 좌표가 오면 그 자리로 순간이동하지 않고, MOVE_MS 동안 조금씩 옮긴다.
// MOVE_MS는 갱신 주기(15초)와 같게 둔다. 그래야 도착할 때쯤 다음 좌표가 와서 멈추지 않고 이어서 움직인다.
// (짧게 잡으면 잠깐 움직이고 나머지 시간은 서 있는 것처럼 보인다.)
// 대신 마커는 받은 좌표보다 늘 한 주기만큼 뒤를 따라간다. 받은 그대로의 시각은 팝업의 "n초 전"에 있다.
const MOVE_MS = REFRESH_MS;
const MAX_GLIDE_M = 2000; // 이보다 멀리 뛰면 이동이 아니라 초기화로 보고 바로 옮긴다 (server/main.py의 MAX_JUMP_M과 같다)
const MIN_GLIDE_M = 1; // 이보다 적게 움직였으면 그냥 옮긴다

// 내 위치 표시
const LOCATE_ZOOM = 16; // "내 위치" 단추를 눌렀을 때 적어도 이만큼은 확대한다 (정류소와 길이 보이는 정도)
const ME_COLOR = "#1e6fd9"; // 파랑. 버스 마커의 색(초록·빨강·회색)과 겹치지 않는다
// 버스를 눌렀을 때 그리는 노선 선. 버스 마커(초록·빨강·회색)가 그 위에서 잘 보이게 옅은 파랑으로 한다.
const PATH_STYLE = { color: "#1e6fd9", weight: 5, opacity: 0.55, interactive: false };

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
const TILE_URL = `https://basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}.png?key=${CARTO_KEY}`;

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
    '<rect class="bus-body" x="20.1" y="27.6" width="2" height="2" rx="0.5" />' +
    '<rect class="bus-body" x="25.9" y="27.6" width="2" height="2" rx="0.5" />' +
    '<rect class="bus-body" x="19.2" y="18.4" width="9.6" height="10.2" rx="1.8" />' +
    '<rect class="bus-glass" x="20.6" y="20" width="6.8" height="3.8" rx="0.7" />' +
    '<circle class="bus-glass" cx="21.5" cy="26.2" r="0.9" />' +
    '<circle class="bus-glass" cx="26.5" cy="26.2" r="0.9" /></svg></div>',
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

const STATE_TEXT = { moving: "운행 중", stopped: "정차 중", unknown: "판정 전" };

// 마커의 색(상태)과 회전(방향)을 버스 값에 맞춘다.
function applyBusStyle(marker, bus) {
  const el = marker.getElement(); // 지도에 그려진 마커의 HTML 요소
  if (!el) return;
  el.dataset.state = busState(bus); // CSS의 [data-state="..."]가 색을 정한다.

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

// 마커를 지금 보이는 자리에서 to([위도, 경도])까지 MOVE_MS 동안 곧은 선을 따라 옮긴다.
// 플러그인(Leaflet.MovingMarker) 없이 브라우저의 requestAnimationFrame으로 한다. (회전을 CSS로 하는 것과 같은 이유)
// 바로 옮기는 때: 너무 멀리 뛰었을 때, 거의 안 움직였을 때, 탭이 안 보일 때(브라우저가 그리기를 멈춘다),
//               사용자가 기기에서 "움직임 줄이기"를 켜 두었을 때.
function glideTo(marker, to) {
  stopGlide(marker); // 앞의 이동이 덜 끝났으면 멈추고, 지금 보이는 자리에서 새로 시작한다
  const from = marker.getLatLng();
  const dist = from.distanceTo(to);
  const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  if (still || document.hidden || dist > MAX_GLIDE_M || dist < MIN_GLIDE_M) {
    marker.setLatLng(to);
    return;
  }
  const startedAt = performance.now();
  const step = (now) => {
    const t = Math.min(1, (now - startedAt) / MOVE_MS); // 0(출발) ~ 1(도착)
    marker.setLatLng([from.lat + (to[0] - from.lat) * t, from.lng + (to[1] - from.lng) * t]);
    marker.glideFrame = t < 1 ? requestAnimationFrame(step) : null;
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
// passedSec: 서버에서 받은 뒤 지난 초. 받은 순간의 dataAgeSec에 더해 "지금 기준 몇 초 전"을 만든다.
function popupHtml(bus, passedSec = 0) {
  const plate = escapeHtml(bus.plate);
  const load = CONGESTION[bus.congestion] ?? "정보 없음";
  const age = bus.dataAgeSec == null ? "-" : `${bus.dataAgeSec + passedSec}초 전`;
  const state = STATE_TEXT[busState(bus)];
  const heading = bus.bearing == null ? "-" : `${Math.round(bus.bearing)}°`;
  return (
    `<b>${plate}</b><br>상태: ${state}<br>방향: ${heading}` +
    `<br>혼잡도: ${load}<br>위치 시각: ${age}`
  );
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}

// myPosition: 내 위치({ lat, lng, accuracy }). 모르면 null이고, 그때는 점을 그리지 않는다.
// onLocate: "내 위치" 단추를 누르면 부른다. 위치를 받아서 돌려주는 함수 (App.jsx).
// loadPath: 버스를 누르면 부른다. 노선의 경로([[위도, 경도], ...])를 받아서 돌려주는 함수 (App.jsx).
export default function MapView({ buses, receivedAt, myPosition, onLocate, loadPath }) {
  // useRef: 화면이 다시 그려져도 값이 유지되는 상자
  const containerRef = useRef(null); // 지도가 들어갈 <div>
  const mapRef = useRef(null); // 만든 Leaflet 지도 객체
  const markersRef = useRef(new Map()); // 차량 ID(vehId) → 그 버스의 마커
  const busesRef = useRef(new Map()); // 차량 ID(vehId) → 마지막으로 받은 그 버스의 정보
  const fittedRef = useRef(false); // 처음 데이터가 왔을 때 한 번만 버스들에 맞춰 확대하기 위한 표시
  const meRef = useRef(null); // 내 위치 표시: { dot(파란 점), ring(오차 범위) }
  const onLocateRef = useRef(onLocate); // 단추는 지도를 만들 때 한 번만 만든다. 누를 때는 가장 새 함수를 부른다
  onLocateRef.current = onLocate;
  const loadPathRef = useRef(loadPath);
  loadPathRef.current = loadPath;
  const pathRef = useRef(null); // 지도에 그려 둔 노선 선. 안 그렸으면 null
  const wantPathRef = useRef(false); // 지금 버스가 골라져 있는가 (팝업이 열려 있는가)

  // 1) 지도 만들기: 화면에 <div>가 생긴 뒤에 한 번 실행된다.
  useEffect(() => {
    if (mapRef.current) return; // 이미 지도를 만들었으면 또 만들지 않는다.

    const map = L.map(containerRef.current).setView(SEOUL_CENTER, START_ZOOM);
    L.tileLayer(TILE_URL, {
      attribution: TILE_ATTRIBUTION,
      maxZoom: 20,
    }).addTo(map);
    mapRef.current = map;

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

    // 버스를 누르면(팝업이 열리면) 그 버스가 다니는 노선을 선으로 그리고, 팝업을 닫으면 지운다.
    // 팝업은 버스 마커에만 달려 있으므로, 지도에서 팝업이 열렸다 = 버스를 골랐다.
    map.on("popupopen", async () => {
      wantPathRef.current = true;
      if (pathRef.current || !loadPathRef.current) return; // 이미 그려져 있다 (다른 버스로 옮겨 눌렀을 때)
      try {
        const points = await loadPathRef.current();
        // 받는 사이에 팝업을 닫았거나, 지도가 없어졌거나, 다른 누름이 먼저 그렸으면 그리지 않는다.
        if (!wantPathRef.current || mapRef.current !== map || pathRef.current) return;
        pathRef.current = L.polyline(points, PATH_STYLE).addTo(map);
      } catch {
        // 경로를 못 받으면 선만 그리지 않는다. 버스와 팝업은 그대로 보인다.
      }
    });
    map.on("popupclose", () => {
      wantPathRef.current = false;
      // 다른 버스를 누르면 닫힘 → 열림이 잇달아 온다. 잠깐 기다렸다가, 그래도 닫혀 있을 때만 지운다(깜빡이지 않게).
      setTimeout(() => {
        if (wantPathRef.current || !pathRef.current) return;
        pathRef.current.remove();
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
      wantPathRef.current = false;
      fittedRef.current = false;
    };
  }, []);

  // 2) 버스 마커 갱신: buses가 바뀔 때마다(15초마다) 실행된다.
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
        glideTo(marker, pos); // 새 자리까지 부드럽게 옮긴다. 열려 있는 팝업도 따라간다
        marker.setPopupContent(popupHtml(bus));
        applyBusStyle(marker, bus);
      } else {
        // 처음 보는 버스: 마커를 새로 만든다.
        const m = L.marker(pos, { icon: BUS_ICON }).bindPopup(popupHtml(bus)).addTo(map);
        applyBusStyle(m, bus); // addTo(map) 뒤에야 마커 HTML 요소가 생긴다.
        markers.set(bus.vehId, m);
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

    // 처음 버스가 들어왔을 때 한 번만, 모든 버스가 보이게 지도를 맞춘다.
    if (!fittedRef.current && buses.length > 0) {
      map.fitBounds(buses.map((b) => [b.lat, b.lng]), { padding: [40, 40] });
      fittedRef.current = true;
    }
  }, [buses]);

  // 내 위치: 파란 점과, 그 둘레의 옅은 원(오차 범위 — 실제 위치는 이 원 안 어딘가이다).
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !myPosition) return;
    const at = [myPosition.lat, myPosition.lng];
    const radius = Math.max(0, myPosition.accuracy || 0); // m
    if (meRef.current) {
      meRef.current.ring.setLatLng(at).setRadius(radius);
      meRef.current.dot.setLatLng(at);
      return;
    }
    // interactive: false — 눌러도 반응하지 않는다. 점 아래에 있는 버스를 누를 수 있어야 한다.
    const ring = L.circle(at, { radius, color: ME_COLOR, weight: 1, fillColor: ME_COLOR, fillOpacity: 0.12, interactive: false });
    const dot = L.circleMarker(at, { radius: 7, color: "#fff", weight: 2, fillColor: ME_COLOR, fillOpacity: 1, interactive: false });
    ring.addTo(map);
    dot.addTo(map);
    meRef.current = { dot, ring };
  }, [myPosition]);

  // 3) 열려 있는 팝업의 "n초 전"을 1초마다 다시 쓴다.
  //    받은 순간의 값(dataAgeSec)만 쓰면 다음 갱신(15초)까지 숫자가 멈춰 있기 때문이다.
  useEffect(() => {
    if (!receivedAt) return;
    const timer = setInterval(() => {
      const passedSec = Math.round((Date.now() - receivedAt) / 1000);
      for (const [vehId, marker] of markersRef.current) {
        const bus = busesRef.current.get(vehId);
        if (bus && marker.isPopupOpen()) marker.setPopupContent(popupHtml(bus, passedSec));
      }
    }, 1000);
    return () => clearInterval(timer); // 새 데이터가 오면 타이머를 새로 건다
  }, [receivedAt]);

  return <div ref={containerRef} className="map" />;
}
