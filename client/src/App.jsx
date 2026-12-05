import { useEffect, useMemo, useState } from "react";
import { useQueries, useQueryClient } from "@tanstack/react-query";
import MapView from "./MapView.jsx";
import TripCard from "./TripCard.jsx";
import "./theme.css"; // 겉모습. 다른 CSS 위에 덧씌우므로 맨 나중에 불러온다
import { fetchBuses, fetchPath, USE_MOCK, REFRESH_MS } from "./api.js";
import { getPosition, watchPosition } from "./runornot.js";
import { MULTI_REFRESH_MS, SUBWAY_REFRESH_MS, fetchSubwayLine, fetchTrains, tripRoutes } from "./trip.js";

const NO_BACKUPS = []; // 매번 새 빈 배열을 만들면 지도가 바뀐 줄 알고 다시 그린다

export default function App() {
  // 목적지 경로 카드가 알려 주는 것 { dest, candidates, chosen, legs, active }. 목적지를 고르기 전에는 null.
  const [trip, setTrip] = useState(null);

  // 지도에 버스를 띄울 노선들.
  //   목적지를 고르기 전: 없다. 지도는 내 주변을 보여 주고, 서울시 API도 부르지 않는다
  //   경로 후보가 나온 뒤: 후보들에 나오는 노선 전부 (고른 후보의 노선이 먼저, 많아야 MAX_MAP_ROUTES개)
  const candidates = useMemo(() => trip?.candidates ?? [], [trip?.candidates]);
  const legs = trip?.legs ?? null; // 지금 안내하는 경로의 구간들
  // 안내 중이면 카드가 정한 노선만(지금 타라고 한 노선, 갈아탈 노선, 다음 버스의 노선). 아니면 후보들의 노선(많아야 4개).
  const mapRouteIds = trip?.mapRouteIds ?? null;
  const mapRoutesKey = (mapRouteIds ?? []).join(",");
  const routes = useMemo(() => {
    const all = tripRoutes(candidates, legs);
    if (!mapRouteIds) return all;
    const names = new Map();
    for (const c of [{ legs: legs ?? [] }, ...candidates]) for (const l of c.legs) names.set(l.routeId, l.routeName);
    return mapRouteIds.map((routeId) => ({ routeId, routeName: names.get(routeId) }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [candidates, legs, mapRoutesKey]);
  const chosenRoutes = useMemo(() => (legs ? new Set(legs.map((l) => l.routeId)) : null), [legs]);

  // 노선마다 버스 위치를 받는다. 브라우저 탭이 안 보일 때는 다시 부르지 않는다(기본값).
  // 노선이 여럿이면 간격을 늘린다. 노선마다 서울시 API를 부르므로, 4개를 15초마다 부르면 하루 한도를 한 시간 안에 쓴다.
  const refreshMs = routes.length > 1 ? MULTI_REFRESH_MS : REFRESH_MS;
  const results = useQueries({
    // 지하철 노선("subway:7")은 열차 위치를 받아 버스와 같은 모양({ buses })으로 바꾼다. 지도는 둘을 같은 마커로 그린다.
    queries: routes.map((r) => ({
      queryKey: ["buses", r.routeId],
      queryFn: () =>
        r.routeId.startsWith("subway:")
          ? fetchTrains(r.routeId.slice("subway:".length)).then((buses) => ({ buses }))
          : fetchBuses(r.routeId),
      // 지하철은 30초마다. 서울시 지하철 실시간 API는 하루 1,000번이고, 서버도 노선 위치를 30초 기억한다
      refetchInterval: trip?.paused ? false : r.routeId.startsWith("subway:") ? Math.max(refreshMs, SUBWAY_REFRESH_MS) : refreshMs, // 오래 켜 두어 멈췄으면 버스 위치도 더 받지 않는다
      retry: 1, // 실패하면 한 번만 다시 시도 (기본값 3번은 서버 요청 제한에 걸리기 쉽다)
    })),
  });

  // 모든 노선의 버스를 한 목록으로. 버스마다 어느 노선인지 붙이고, 고른 경로에 없는 노선은 흐리게 한다.
  const stamp = results.map((q) => q.dataUpdatedAt).join(","); // 어느 노선이든 새로 받으면 바뀐다
  const buses = useMemo(() => {
    const all = [];
    results.forEach((q, i) => {
      const r = routes[i];
      for (const b of q.data?.buses ?? []) {
        all.push({
          ...b,
          routeId: r.routeId,
          routeName: r.routeName, // 마커의 이름표. 위쪽 줄에 노선 이름을 쓰지 않으므로 노선이 하나여도 붙인다
          // 이 노선을 받은 시각. 노선마다 받는 때가 달라서, 지도는 이 값이 바뀐 버스만 다시 움직이고
          // "n초 전"·띠도 이 값으로 센다 (2026-12-04: 다른 노선이 갱신될 때 버스가 뒤로 되돌아가던 것)
          receivedAt: q.dataUpdatedAt,
          dim: chosenRoutes != null && !chosenRoutes.has(r.routeId),
        });
      }
    });
    return all;
    // results는 렌더마다 새 배열이다. 안의 값이 바뀔 때(stamp)만 다시 만든다.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stamp, routes, chosenRoutes]);
  const receivedAt = Math.max(0, ...results.map((q) => q.dataUpdatedAt || 0));
  const error = results.find((q) => q.error)?.error ?? null;
  const stale = results.map((q) => q.data).find((d) => d?.stale);

  // 지도에 그릴 것 { dest, legs }. 목적지를 고르면 목적지를, 경로까지 고르면 그 경로도 그린다.
  // 바뀔 때만 새로 만든다(지도가 다시 그리고, 내 위치와 함께 보이게 다시 맞춘다).
  const dest = trip?.dest ?? null;
  // legAt·onBus: 지금 몇 번째 구간인가, 그 차에 타 있는가. 지도가 지나온 노선 선을 지우고 탄 구간은 지나온 만큼 자른다.
  // (2026-12-05 실제 서비스 시험: 이 둘을 넘기지 않아 선이 한 번도 잘리지 않았다)
  const legAt = trip?.legAt ?? null;
  const onBus = Boolean(trip?.onBus);
  const drawn = useMemo(() => (dest ? { dest, legs: legs ?? [], legAt, onBus } : null), [legs, dest, legAt, onBus]);

  // 내 위치 ({ lat, lng, accuracy }). 지도에 파란 점으로 찍는다. 이 브라우저 안에서만 쓰고 서버로 보내지 않는다.
  // 화면을 열면 한 번 청해서 내 주변부터 보여 준다. (처음 열 때 브라우저가 위치 권한을 묻는다)
  // 거절하거나 받지 못하면 서울시청 부근을 보여 주고, 지도의 "내 위치" 단추로 다시 청할 수 있다.
  const [myPosition, setMyPosition] = useState(null);
  const knowsPosition = myPosition != null;
  useEffect(() => {
    getPosition().then(setMyPosition).catch(() => {});
  }, []);

  // 한 번 받은 뒤에는(= 사용자가 위치를 허용했다) 움직일 때마다 점을 옮긴다.
  // 화면을 열자마자 위치를 청하지는 않는다. 누르지도 않았는데 권한을 묻는 창이 뜨면 놀란다.
  useEffect(() => {
    if (!knowsPosition) return;
    return watchPosition(setMyPosition);
  }, [knowsPosition]);

  // 노선의 경로([[위도, 경도], ...]). 버스를 누를 때와 고른 경로를 그릴 때 지도가 부른다.
  // 노선마다 처음 한 번만 서버에서 받고, 그 뒤로는 받아 둔 것을 쓴다(staleTime: Infinity).
  const queryClient = useQueryClient();
  async function loadPath(routeId) {
    // 지하철("subway:7")은 노선 전체의 역 사이 토막들([[점, 점], ...])이 온다. 지도는 둘 다 같은 점선으로 그린다.
    const subway = String(routeId).startsWith("subway:");
    const data = await queryClient.fetchQuery({
      queryKey: ["path", routeId],
      queryFn: () => (subway ? fetchSubwayLine(String(routeId).slice("subway:".length)) : fetchPath(routeId)),
      staleTime: Infinity,
    });
    return data.path;
  }

  // 지도의 "내 위치" 단추가 부른다. 받은 위치를 돌려주면 지도가 그 자리로 간다.
  async function locate() {
    const position = await getPosition();
    setMyPosition(position);
    return position;
  }

  return (
    <div className="app">
      {/* 제목·범례 판은 두지 않는다(2026-12-02 사용자 결정). 버스 위치가 틀릴 수 있을 때의 경고만, 있을 때 띄운다. */}
      {(error || stale || USE_MOCK) && (
        <header className="header">
          <StatusBar error={error} stale={stale} />
        </header>
      )}
      {/* 지도 위에 목적지 경로 카드를 띄운다. ron-stage는 둘을 함께 담는 틀이다 (runornot.css) */}
      <div className="ron-stage">
        <MapView
          buses={buses}
          receivedAt={receivedAt}
          myPosition={myPosition}
          onLocate={locate}
          loadPath={loadPath}
          moveMs={refreshMs}
          trip={drawn}
          targetVehId={trip?.targetVehId ?? null}
          backupVehIds={trip?.backupVehIds ?? NO_BACKUPS}
          missedVehIds={trip?.missedVehIds ?? NO_BACKUPS}
          showAllBuses={Boolean(trip?.showAll)}
          overlay={trip?.overlay ?? null}
          crossings={trip?.crossings ?? NO_BACKUPS}
          walkLines={trip?.walkLines ?? NO_BACKUPS}
          building={trip?.building ?? null}
          cardFolded={Boolean(trip?.cardFolded)}
        />
        <TripCard onPosition={setMyPosition} onTripChange={setTrip} />
      </div>
      <footer className="footer">
        버스 데이터: 서울특별시 (공공데이터포털) · 장소 검색: TMAP
      </footer>
    </div>
  );
}

// 지도 위쪽의 경고: 서울시 응답이 늦어 예전 위치를 보여 줄 때, 버스 위치를 받지 못했을 때. (개발 중에는 MOCK 표시)
function StatusBar({ error, stale }) {
  return (
    <div className="status">
      {USE_MOCK && <span className="badge">MOCK 데이터</span>}
      {stale && <span className="warn">서울시 응답이 늦어요: {stale.ageSeconds}초 전 위치</span>}
      {error && <span className="warn">버스 위치를 받지 못했어요</span>}
    </div>
  );
}
