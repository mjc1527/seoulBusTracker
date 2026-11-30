import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import MapView from "./MapView.jsx";
import RunOrNot from "./RunOrNot.jsx";
import { fetchBuses, fetchPath, ROUTE_ID, USE_MOCK, REFRESH_MS } from "./api.js";
import { fetchStops, getPosition, watchPosition } from "./runornot.js";

export default function App() {
  // useQuery: fetchBuses를 부르고, REFRESH_MS(15초)마다 다시 부른다.
  // 브라우저 탭이 안 보일 때는 다시 부르지 않는다(기본값). 호출 한도를 아끼는 데 도움이 된다.
  const { data, error, isPending, dataUpdatedAt } = useQuery({
    queryKey: ["buses", ROUTE_ID],
    queryFn: () => fetchBuses(ROUTE_ID),
    refetchInterval: REFRESH_MS,
    retry: 1, // 실패하면 한 번만 다시 시도 (기본값 3번은 서버 요청 제한에 걸리기 쉽다)
  });

  const buses = data?.buses ?? [];

  // 내 위치 ({ lat, lng, accuracy }). 지도에 파란 점으로 찍는다. 이 브라우저 안에서만 쓰고 서버로 보내지 않는다.
  // 처음에는 모른다. 지도의 "내 위치" 단추나 달릴지 말지 카드가 위치를 한 번 받으면 그때부터 안다.
  const [myPosition, setMyPosition] = useState(null);
  const knowsPosition = myPosition != null;

  // 한 번 받은 뒤에는(= 사용자가 위치를 허용했다) 움직일 때마다 점을 옮긴다.
  // 화면을 열자마자 위치를 청하지는 않는다. 누르지도 않았는데 권한을 묻는 창이 뜨면 놀란다.
  useEffect(() => {
    if (!knowsPosition) return;
    return watchPosition(setMyPosition);
  }, [knowsPosition]);

  // 지도가 버스를 눌렀을 때 부른다. 노선의 경로([[위도, 경도], ...])를 돌려준다.
  // 처음 누를 때 한 번만 서버에서 받고, 그 뒤로는 받아 둔 것을 쓴다(staleTime: Infinity).
  const queryClient = useQueryClient();
  async function loadPath() {
    const data = await queryClient.fetchQuery({
      queryKey: ["path", ROUTE_ID],
      queryFn: () => fetchPath(ROUTE_ID),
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
      <header className="header">
        <h1>서울 실시간 버스 위치</h1>
        <StatusBar
          isPending={isPending}
          error={error}
          data={data}
          count={buses.length}
          updatedAt={dataUpdatedAt}
        />
      </header>
      {/* 지도 위에 달릴지 말지 카드(이슈 #14)를 띄운다. ron-stage는 둘을 함께 담는 틀이다 (runornot.css) */}
      <div className="ron-stage">
        <MapView
          buses={buses}
          receivedAt={dataUpdatedAt}
          myPosition={myPosition}
          onLocate={locate}
          loadPath={loadPath}
        />
        <RunOrNot onPosition={setMyPosition} />
      </div>
      <footer className="footer">
        버스 위치 데이터: 서울특별시 (공공데이터포털)
      </footer>
    </div>
  );
}

// 지도 위쪽 상태 줄: 노선, 버스 수, 마지막 갱신 시각, 오류와 지연 안내
function StatusBar({ isPending, error, data, count, updatedAt }) {
  const time = updatedAt ? new Date(updatedAt).toLocaleTimeString("ko-KR") : "-";
  // 사람들이 쓰는 노선 번호("753"). 달릴지 말지 카드가 받는 정류소 목록에 들어 있어서 그것을 같이 쓴다(한 번만 받는다).
  const routeName = useQuery({ queryKey: ["stops", ROUTE_ID], queryFn: () => fetchStops(ROUTE_ID), staleTime: Infinity, retry: 1 })
    .data?.routeName;

  return (
    <div className="status">
      <span>{routeName ? `${routeName}번` : `노선 ${ROUTE_ID}`}</span>
      {USE_MOCK && <span className="badge">MOCK 데이터</span>}
      {isPending && <span>불러오는 중…</span>}
      {data && (
        <span>
          버스 {count}대 · 마지막 갱신 {time}
        </span>
      )}
      {/* stale: 서울시 API가 실패해서 서버가 예전 데이터를 대신 준 경우 */}
      {data?.stale && <span className="warn">서울시 API 응답 지연 중: {data.ageSeconds}초 전 데이터</span>}
      {/* 이전 데이터가 있어도 이번 요청이 실패하면 알려 준다. 지도에는 이전 위치가 남는다. */}
      {error && <span className="warn">{error.message}</span>}
      {/* 범례: 마커 색의 뜻 (index.css의 .bus-icon 색과 같다) */}
      <span className="legend">
        <span><i style={{ background: "#16a34a" }} />운행 중</span>
        <span><i style={{ background: "#dc2626" }} />정차 중</span>
        <span><i style={{ background: "#6b7280" }} />판정 전</span>
      </span>
    </div>
  );
}
