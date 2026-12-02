// 장소의 종류별 아이콘. 종류(kind)는 서버가 TMAP 업종으로 정한다 (server/trip.py의 place_kind).
// 검색 결과 목록과 지도의 목적지 마커가 같이 쓴다. 종류를 모르면 📍. (2026-12-02 사용자 요청)
const PLACE_ICONS = {
  subway: "🚇",
  train: "🚆",
  bus: "🚌",
  airport: "✈️",
  parking: "🅿️",
  school: "🎓",
  hospital: "🏥",
  cafe: "☕",
  food: "🍴",
  shop: "🛍️",
  public: "🏛️",
  home: "🏠",
  park: "🌳",
  hotel: "🏨",
  other: "🏢",
};

export function placeIcon(kind) {
  return PLACE_ICONS[kind] ?? "📍";
}
