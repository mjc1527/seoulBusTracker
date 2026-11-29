// 서버에서 버스 위치를 받아 오는 함수

// 보여 줄 노선 ID (9자리). client/.env의 VITE_ROUTE_ID로 바꿀 수 있다.
export const ROUTE_ID = import.meta.env.VITE_ROUTE_ID || "100100118";

// mock 모드: client/.env에 VITE_USE_MOCK=1이 있으면 서버 대신 저장해 둔 응답 파일을 읽는다.
// 개발 중에 서울시 API 호출 한도(하루 약 1,000건)를 쓰지 않기 위해서이다.
export const USE_MOCK = import.meta.env.VITE_USE_MOCK === "1";

// 몇 초마다 다시 받아 올지. 서버 캐시 시간(15초)과 같게 둔다.
export const REFRESH_MS = 15_000;

export async function fetchBuses(routeId) {
  // mock 파일은 client/public/에 있어서 "/mock-buses.json" 주소로 바로 읽힌다.
  const url = USE_MOCK ? "/mock-buses.json" : `/api/buses/${routeId}`;
  const res = await fetch(url);

  // 서버가 오류(400, 403, 404, 429, 502 등)를 돌려주면 화면에 보여 줄 수 있게 예외로 던진다.
  if (!res.ok) {
    throw new Error(`서버 응답 오류 (${res.status})`);
  }
  return res.json(); // { routeId, buses: [...], stale, ageSeconds }
}
