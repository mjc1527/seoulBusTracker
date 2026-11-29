import { useEffect, useRef } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

// 지도를 처음 보여 줄 위치와 확대 정도 (서울시청 부근)
const SEOUL_CENTER = [37.5665, 126.978];
const START_ZOOM = 12;

// 지도 타일: 브라우저가 CARTO에서 직접 받는다. (우리 서버는 타일을 중계하지 않는다.)
// {z}/{x}/{y}는 확대 정도와 타일 위치이다.
// CARTO 키는 client/.env의 VITE_CARTO_KEY에서 읽는다. (.env는 커밋하지 않는다)
const CARTO_KEY = import.meta.env.VITE_CARTO_KEY;
const TILE_URL = `https://basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}.png?key=${CARTO_KEY}`;

// 저작자 표시: 지우면 안 된다. (OpenStreetMap, CARTO 이용 조건)
const TILE_ATTRIBUTION =
  '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors ' +
  '&copy; <a href="https://carto.com/attributions">CARTO</a>';

// 버스 마커 모양: 이미지 대신 CSS로 그린 동그라미(index.css의 .bus-icon)
// divIcon을 쓰면 다음 작업(진행 방향 회전)에서 같은 마커를 그대로 돌릴 수 있다.
const BUS_ICON = L.divIcon({
  className: "bus-icon",
  iconSize: [16, 16],
  iconAnchor: [8, 8], // 동그라미 가운데가 버스 좌표에 오도록
});

// 혼잡도 코드 → 글자 (server/main.py의 CONGESTION과 같은 기준)
const CONGESTION = { 0: "정보 없음", 3: "여유", 4: "보통", 5: "혼잡", 6: "매우 혼잡" };

// 팝업 내용. 서버에서 온 글자는 escape해서 넣는다(HTML로 해석되지 않게).
// passedSec: 서버에서 받은 뒤 지난 초. 받은 순간의 dataAgeSec에 더해 "지금 기준 몇 초 전"을 만든다.
function popupHtml(bus, passedSec = 0) {
  const plate = escapeHtml(bus.plate);
  const load = CONGESTION[bus.congestion] ?? "정보 없음";
  const age = bus.dataAgeSec == null ? "-" : `${bus.dataAgeSec + passedSec}초 전`;
  return `<b>${plate}</b><br>혼잡도: ${load}<br>위치 시각: ${age}`;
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
        marker.setLatLng(pos);
        marker.setPopupContent(popupHtml(bus));
      } else {
        // 처음 보는 버스: 마커를 새로 만든다.
        const m = L.marker(pos, { icon: BUS_ICON }).bindPopup(popupHtml(bus)).addTo(map);
        markers.set(bus.vehId, m);
      }
    }

    // 이번 응답에 없는 버스(운행 종료 등)는 지도에서 지운다.
    for (const [vehId, marker] of markers) {
      if (!seen.has(vehId)) {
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
