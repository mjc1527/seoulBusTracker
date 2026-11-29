# seoulBusTracker

서울시 버스위치 API가 약 15초마다 주는 좌표를 받아, 노선 하나의 버스를 지도에 실시간으로 보여 주는 웹 서비스이다.
서버(FastAPI)가 공공 API를 대신 호출하고 15초 동안 캐시하며, 진행 방향과 정차 여부를 계산해 붙인다.
화면(React + Leaflet)은 우리 서버만 부른다.

```
브라우저(client) ──/api/buses/{노선ID}──▶ 우리 서버(server) ──▶ 서울시 버스위치 API
       └──────── 지도 타일 ────────▶ CARTO
```

## 서버(server) 실행 방법

Ubuntu(WSL 포함) 기준이다. Python 3.10 이상이 필요하다. `python3 --version`으로 확인한다.

1. 공공데이터포털(data.go.kr)에서 "서울특별시_버스위치정보조회 서비스"를 활용 신청하고, 인증키(Decoding)를 받는다.
   Encoding 키를 쓰면 두 번 인코딩되어 오류가 난다.
2. `server/.env` 파일을 만든다. 이 파일은 커밋하지 않는다.
   ```
   SEOUL_BUS_KEY=발급받은Decoding키
   ```
3. 가상환경을 만들고 라이브러리를 설치한다(처음 한 번만). 저장소 맨 위 폴더에서 실행한다.
   ```bash
   python3 -m venv .venv            # 오류가 나면 sudo apt install python3-venv 후 다시
   source .venv/bin/activate        # 터미널 앞에 (.venv)가 붙는다
   pip install -r server/requirements.txt
   ```
4. 서버를 켠다. 터미널을 새로 열었다면 `source .venv/bin/activate`부터 다시 한다.
   ```bash
   cd server
   python -m uvicorn main:app
   ```
   `Uvicorn running on http://127.0.0.1:8000`이 보이면 된다. http://127.0.0.1:8000/api/buses/100100118 을 열면 버스 목록(JSON)이 나온다.
   (`http://127.0.0.1:8000/`만 열면 `{"detail":"Not Found"}`가 나온다. 그 주소는 만들지 않았기 때문이며 정상이다.)

자주 만나는 오류

| 메시지 | 원인과 해결 |
|---|---|
| `SEOUL_BUS_KEY is not set` | `server/.env`가 없거나 키가 비어 있다. 2번을 확인한다 |
| `ModuleNotFoundError` | 가상환경이 꺼져 있다. `source .venv/bin/activate` |
| 화면에 `서버 응답 오류 (502)`, Vite 터미널에 `ECONNREFUSED 127.0.0.1:8000` | 서버가 꺼져 있다. 서버와 화면은 터미널을 하나씩 따로 켜 둔다 |

테스트: `pip install -r server/requirements-dev.txt` 후 `server/` 폴더에서 `pytest`

측정: 서버를 켠 채 다른 터미널의 `server/` 폴더에서 `python collect.py 100100118`(사용법은 `server/collect.py` 맨 위 설명). 결과는 `results/`에 있다.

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
| FastAPI | 서버(API 주소 만들기) | MIT | https://github.com/fastapi/fastapi |
| Uvicorn | 서버 실행 | BSD-3-Clause | https://github.com/encode/uvicorn |
| HTTPX | 서버가 서울시 API 호출 | BSD-3-Clause | https://github.com/encode/httpx |
| python-dotenv | `server/.env`에서 키 읽기 | BSD-3-Clause | https://github.com/theskumar/python-dotenv |
| Shapely | 좌표를 노선 경로 위로 보정 | BSD-3-Clause | https://github.com/shapely/shapely |
| SQLite | 관측·호출 기록 저장 | 퍼블릭 도메인 | https://sqlite.org/copyright.html |
| React | 화면 구성 | MIT | https://github.com/facebook/react |
| Vite | 화면 개발 서버·빌드 | MIT | https://github.com/vitejs/vite |
| Leaflet | 지도 표시 | BSD-2-Clause | https://github.com/Leaflet/Leaflet |
| TanStack Query | 서버 데이터를 15초마다 받아 오기 | MIT | https://github.com/TanStack/query |

## 데이터와 지도 출처

- 버스 위치 데이터: 서울특별시 (공공데이터포털)
- 지도: © OpenStreetMap contributors, © CARTO (CARTO Basemaps 이용 조건에 따라 키를 받아 쓴다)

각 라이선스는 2026-11-29에 해당 저장소의 LICENSE 파일(SQLite는 공식 copyright 페이지)에서 확인했다.
