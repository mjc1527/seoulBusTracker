# seoulBusTracker
# seoulBusTracker

## 화면(client) 실행 방법

Ubuntu(WSL 포함) 기준이다. Node.js 20.19 이상 또는 22.12 이상이 필요하다(Vite 8 요구 사항). `node -v`로 확인한다.
Ubuntu 기본 apt의 Node 18에서는 `npm run dev`가 실행되지 않으므로 nvm으로 Node 22를 설치한다.

1. 지도 타일용 CARTO API 키를 https://carto.com/basemaps/apikey 에서 받는다(비상업 무료).
2. `client/.env` 파일을 만든다. 이 파일은 커밋하지 않는다.
   ```
   VITE_CARTO_KEY=발급받은키
   # 아래 두 줄은 선택
   VITE_ROUTE_ID=100100118   # 보여 줄 노선 ID(9자리). 없으면 100100118
   VITE_USE_MOCK=1           # 1이면 서버 대신 client/public/mock-buses.json을 읽는다
   ```
3. (mock 모드가 아니면) 서버를 먼저 켠다: `server/` 폴더에서 `python -m uvicorn main:app`
4. 화면을 실행한다.
   ```bash
   cd client
   npm install        # 처음 한 번만
   npm run dev        # 개발 서버 실행
   ```

브라우저에서 http://localhost:5173 을 열면 노선의 버스가 지도에 보이고 15초마다 갱신된다. 마커는 진행 방향으로 회전한 화살표이며, 색은 초록(운행 중)·빨강(정차 중)·회색(판정 전)이다. 방향을 아직 모르는 버스(첫 보고)는 동그라미로 보인다.
화면이 `/api/...`로 보내는 요청은 개발 서버가 `http://127.0.0.1:8000`(우리 FastAPI 서버)으로 넘겨 준다(`client/vite.config.js`).

### 호출 한도 주의

화면을 열어 두면 15초마다 서버를 부르고, 서버는 캐시가 끝날 때마다 서울시 API를 1번 부른다. 시간당 약 240건이므로 하루 한도(약 1,000건)를 4시간 남짓이면 다 쓴다.
화면 모양을 고칠 때는 `VITE_USE_MOCK=1`로 개발하고, 실제 API는 마지막 확인에만 쓴다. 탭이 보이지 않을 때는 화면이 서버를 부르지 않는다.

## 사용한 오픈소스와 라이선스

| 이름 | 용도 | 라이선스 | 출처 |
|---|---|---|---|
| React | 화면 구성 | MIT (확인 필요) | https://github.com/facebook/react |
| Vite | 화면 개발 서버·빌드 | MIT | https://github.com/vitejs/vite |
| Leaflet | 지도 표시 | BSD-2-Clause | https://github.com/Leaflet/Leaflet |
| TanStack Query | 서버 데이터를 15초마다 받아 오기 | MIT | https://github.com/TanStack/query |

## 데이터와 지도 출처

- 버스 위치 데이터: 서울특별시 (공공데이터포털)
- 지도: © OpenStreetMap contributors, © CARTO
