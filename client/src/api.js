// 서버에서 버스 위치를 받아 오는 함수

// mock 모드: client/.env에 VITE_USE_MOCK=1이 있으면 서버 대신 저장해 둔 응답 파일을 읽는다.
// 개발 중에 서울시 API 호출 한도(하루 약 1,000건)를 쓰지 않기 위해서이다.
export const USE_MOCK = import.meta.env.VITE_USE_MOCK === "1";

// 몇 초마다 다시 받아 올지. 서버 캐시 시간(20초)과 같게 둔다.
// 서울시는 버스마다 따로 약 20초마다 좌표를 새로 내서 더 자주 불러도 크게 빨라지지 않는다.
// 15초 → 20초로 늘려 호출을 25% 줄였다(평균 약 2.5초 늦어지는 대신). 그사이는 서버가 준 ahead로 앞당겨 움직인다.
export const REFRESH_MS = 20_000;

export async function fetchBuses(routeId) {
  // mock 파일은 client/public/에 있어서 "/mock-buses.json" 주소로 바로 읽힌다.
  const url = USE_MOCK ? "/mock-buses.json" : `/api/buses/${routeId}`;
  // no-store: 서버가 Cache-Control max-age를 붙여도 브라우저에 둔 옛 응답을 쓰지 않는다. 응답의 지금 자리(estimated·ahead)는
  // 받은 순간 기준이라, 앱으로 돌아왔을 때 옛 응답을 다시 쓰면 버스가 그만큼 뒤로 간다 (2026-12-04 버그 점검)
  const res = await fetch(url, { cache: "no-store" });

  // 서버가 오류(400, 403, 404, 429, 502 등)를 돌려주면 화면에 보여 줄 수 있게 예외로 던진다.
  if (!res.ok) {
    throw new Error(`서버 응답 오류 (${res.status})`);
  }
  return res.json(); // { routeId, buses: [...], stale, ageSeconds }
}

// 노선의 경로. 버스를 눌렀을 때 지도에 선으로 그린다. { routeId, path: [[위도, 경도], ...] }
// 서버가 좌표 보정에 쓰려고 받아 둔 것을 내주므로 서울시 API를 더 부르지 않는다.
export async function fetchPath(routeId) {
  const res = await fetch(USE_MOCK ? "/mock-path.json" : `/api/path/${routeId}`);
  if (!res.ok) {
    throw new Error(`서버 응답 오류 (${res.status})`);
  }
  return res.json();
}
