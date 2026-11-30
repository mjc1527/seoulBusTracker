import { useEffect, useRef } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

// 지도를 처음 보여 줄 위치와 확대 정도 (서울시청 부근)
const SEOUL_CENTER = [37.5665, 126.978];
const START_ZOOM = 12;

// 마커의 부드러운 이동 (핵심 기능 2번: "다음 좌표까지 부드럽게 이동시킨다")
// 새 좌표가 오면 그 자리로 순간이동하지 않고, MOVE_MS 동안 조금씩 옮긴다.
const MOVE_MS = 4000; // 옮기는 데 쓰는 시간. 갱신 주기(15초)보다 짧아야 다음 좌표가 오기 전에 끝난다
const MAX_GLIDE_M = 2000; // 이보다 멀리 뛰면 이동이 아니라 초기화로 보고 바로 옮긴다 (server/main.py의 MAX_JUMP_M과 같다)
const MIN_GLIDE_M = 1; // 이보다 적게 움직였으면 그냥 옮긴다

// 지도 타일: 브라우저가 CARTO에서 직접 받는다. (우리 서버는 타일을 중계하지 않는다.)
// {z}/{x}/{y}는 확대 정도와 타일 위치이다.
// CARTO 키는 client/.env의 VITE_CARTO_KEY에서 읽는다. (.env는 커밋하지 않는다)
const CARTO_KEY = import.meta.env.VITE_CARTO_KEY;
const TILE_URL = `https://basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}.png?key=${CARTO_KEY}`;

// 저작자 표시: 지우면 안 된다. (OpenStreetMap, CARTO 이용 조건)
const TILE_ATTRIBUTION =
  '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors ' +
  '&copy; <a href="https://carto.com/attributions">CARTO</a>';

// 버스 마커 모양: 화살표(진행 방향이 있을 때)와 동그라미(아직 방향을 모를 때)를 함께 넣고,
// CSS로 둘 중 하나만 보이게 한다. (index.css의 .bus-icon)
// 화살표는 위쪽(북쪽)을 향하게 그려 두고, bearing(0 = 북쪽, 시계 방향)만큼 돌린다.
// 회전은 CSS transform으로 한다. 그래서 leaflet-rotatedmarker 플러그인은 쓰지 않는다.
const BUS_ICON = L.divIcon({
  className: "bus-icon",
  html:
    '<div class="bus-arrow"><svg viewBox="0 0 24 24" width="24" height="24">' +
    '<path d="M12 2 L20 21 L12 16 L4 21 Z" /></svg></div>' +
    '<div class="bus-dot"></div>',
  iconSize: [24, 24],
  iconAnchor: [12, 12], // 아이콘 가운데가 버스 좌표에 오도록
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
    el.classList.add("no-bearing"); // 방향을 모르면 동그라미로 보인다.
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

export default function MapView({ buses, receivedAt }) {
  // useRef: 화면이 다시 그려져도 값이 유지되는 상자
  const containerRef = useRef(null); // 지도가 들어갈 <div>
  const mapRef = useRef(null); // 만든 Leaflet 지도 객체
  const markersRef = useRef(new Map()); // 차량 ID(vehId) → 그 버스의 마커
  const busesRef = useRef(new Map()); // 차량 ID(vehId) → 마지막으로 받은 그 버스의 정보
  const fittedRef = useRef(false); // 처음 데이터가 왔을 때 한 번만 버스들에 맞춰 확대하기 위한 표시

  // 1) 지도 만들기: 화면에 <div>가 생긴 뒤에 한 번 실행된다.
  useEffect(() => {
    if (mapRef.current) return; // 이미 지도를 만들었으면 또 만들지 않는다.

    const map = L.map(containerRef.current).setView(SEOUL_CENTER, START_ZOOM);
    L.tileLayer(TILE_URL, {
      attribution: TILE_ATTRIBUTION,
      maxZoom: 20,
    }).addTo(map);
    mapRef.current = map;

    // 화면에서 사라질 때 지도를 정리한다.
    // (개발 모드의 StrictMode는 일부러 한 번 만들고 지웠다가 다시 만든다. 이 정리가 없으면 오류가 난다.)
    return () => {
      for (const marker of markersRef.current.values()) stopGlide(marker);
      map.remove();
      mapRef.current = null;
      markersRef.current.clear();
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
