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

## 달릴지 말지 (이슈 #14)

정류소까지 걸어도 되는지, 뛰어야 하는지, 못 타는지를 알려 주는 기능이다. 서버에 주소 하나가 더 있다.

```
POST /api/run-or-not
{"routeId": "100100118", "stopId": "119000076", "lat": 37.4963, "lng": 126.9575}
```

`routeId`는 노선 ID, `stopId`는 정류소 ID, `lat`·`lng`는 지금 있는 곳이다. 위치는 계산에만 쓰고 기록하지 않는다.
걷는 길을 구할 때 출발 위치가 TMAP(SK)으로 전달된다.

### 설정 (`server/.env`)

`SEOUL_BUS_KEY`만 꼭 있어야 한다. 나머지는 없어도 서버가 켜지고, 없는 것은 그만큼 덜 정확하게 계산한다.

| 이름 | 무엇인가 | 없으면 |
|---|---|---|
| `SEOUL_BUS_KEY` | 공공데이터포털 키. 이 키로 "서울특별시_버스도착정보조회 서비스"도 활용신청을 해야 한다 | 서버가 켜지지 않는다 |
| `TMAP_APP_KEY` | TMAP 앱키 (SK open API, 보행자 경로 안내) | 걷는 길 대신 남북 거리 + 동서 거리로 계산한다. 횡단보도에서 기다리는 시간이 빠진다 |
| `TDATA_API_KEY` | 서울 T Data 키 (실시간 보행 신호) | 실시간 신호 없이 계산한다 |
| `CROSSWALK_CSV` | 전국횡단보도표준데이터 CSV 파일의 경로 (공공데이터포털에서 받는다) | 횡단보도 자료 없이 계산한다 |
| `SIGNAL_INTERSECTIONS_CSV` | 신호 교차로 목록 파일의 경로 (아래 도구로 만든다) | 실시간 신호를 받을 교차로를 찾지 못한다 |
| `SIGNAL_STORE` | 재 둔 신호 모양 파일의 경로. 기본 `signal_patterns.json` | 실시간 신호를 받아도 닿는 순간의 신호를 계산하지 못한다 |
| `ALLOWED_ROUTES` | 쉼표로 나눈 노선 ID. 적으면 그 노선만 받는다 | 모든 노선을 받는다 |
| `RUN_TMAP_DAILY_LIMIT` 등 | 하루에 부르는 횟수의 자체 상한. `RUN_ARRIVE_`, `RUN_STOPS_`, `RUN_TMAP_`, `RUN_TDATA_` + `DAILY_LIMIT` | 기본 800, 50, 800, 800 |

이름이 비슷한 "국토교통부_(TAGO)_버스도착정보"는 서울을 다루지 않는다. 서울특별시의 것을 신청한다.
키와 위 파일들은 저장소에 올리지 않는다.

### 준비하는 도구 (`server` 폴더에서)

```bash
python fetch_intersections.py        # 신호 교차로 목록을 받아 signal_intersections.csv 에 쓴다
python measure_signals.py 2589       # 교차로 하나의 보행 신호를 5분 동안 받아, 되풀이되는 모양을 재 둔다
```

- 신호 교차로 목록은 한 번에 1,000곳씩만 받을 수 있다. 몇 시간 뒤에 다시 실행하면 이어서 받는다. (어디까지 받았는지는 옆의 `.next` 파일에 적힌다)
- 두 도구가 쓰는 파일의 자리는 `.env`의 `SIGNAL_INTERSECTIONS_CSV`, `SIGNAL_STORE`를 따른다. 서버가 읽는 자리와 같아야 한다.
- 신호의 모양은 시간대(평일/주말 × 새벽·아침·낮·저녁·밤)마다 다르다. 쓸 시간대에 미리 재 둔다.
- 횡단보도에서 기다리는 시간은 있는 자료에 따라 이렇게 계산한다.
  - 재 둔 모양과 실시간 신호가 있다: 닿는 순간의 신호를 계산한다.
  - 재 둔 모양만 있다: "0초 ~ 그 모양의 가장 긴 빨강"으로 계산한다.
  - 횡단보도 자료만 있다: "0초 ~ 자료의 빨강 시간"으로 계산한다. 자료의 빨강 시간은 실제보다 짧은 곳이 있었다.
  - 아무것도 없다: 그 횡단보도 한 곳마다 30초를 기다린다고 보고 더한다 (`runornot.py`의 `UNKNOWN_SIGNAL_WAIT_SEC`). 응답의 `unknownSignals`에 그 횡단보도의 수가, `unknownWaitSec`에 더한 시간이 들어간다.
- 버스가 오는 시간은 서울시의 도착 예측을 쓴다. 버스가 내 정류소의 바로 앞 구간에 들어와 있으면(안내가 "곧 도착"이거나 "[0번째 전]", 응답의 `busInLastSection`) 도착 예측을 덜 믿는다. "탈 수 있다"는 여유를 30초 더 두고 말하고(`LAST_SECTION_EXTRA_SEC`), 못 닿을 것 같아도 "못 탑니다"라고 단정하지 않는다. 전속력으로 버스보다 먼저 닿으면 `tight`("빠듯합니다. 전속력으로 뛰면 탈 수도 있습니다."), 아니면 `unlikely`("타기 어렵습니다.")로 답한다. 버스 위치로 남은 시간을 직접 계산하는 방법은 만들어서 실제 도착과 견줘 본 뒤 뺐다. 까닭은 `runornot.py`의 `decide()`에 적었다.
- 자체 상한은 서버가 켜져 있는 동안만 센다. 아래 도구로 부른 횟수는 들어가지 않으니, 도구를 쓴 날은 상한을 그만큼 낮춘다.
- T Data와 TMAP은 하루 1,000번까지 부를 수 있다. `measure_signals.py`는 교차로 하나에 60번을 쓴다.

### 테스트

```bash
cd server
pip install -r requirements-dev.txt
pytest
```
