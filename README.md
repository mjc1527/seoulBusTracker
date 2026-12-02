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
   # 아래 줄은 선택
   VITE_USE_MOCK=1           # 1이면 서버 대신 client/public/mock-buses.json을 읽는다
   ```
3. (mock 모드가 아니면) 서버를 먼저 켠다: `server/` 폴더에서 `python -m uvicorn main:app`
4. 화면을 실행한다.
   ```bash
   cd client
   npm install        # 처음 한 번만
   npm run dev        # 개발 서버 실행
   ```

브라우저에서 http://localhost:5173 을 열면 내 위치를 묻고 내 주변 지도를 보여 준다. 목적지를 찾으면 그 경로에 나오는 노선들의 버스가 지도에 보이고 갱신된다(노선 하나면 15초, 여럿이면 30초마다). 마커는 버스 그림이 든 동그란 핀이며, 핀의 뾰족한 끝이 진행 방향을 가리킨다. 색은 초록(운행 중)·빨강(정차 중)이다. 첫 보고라 아직 판정하지 못한 버스도 초록으로 그린다. 방향을 아직 모르는 버스(첫 보고)는 끝이 없는 동그라미로 보인다.

- 부드러운 이동: 새 좌표가 오면 마커가 순간이동하지 않고 15초(갱신 주기)에 걸쳐 그 자리로 옮겨 간다. 그래서 마커는 받은 좌표보다 한 주기 늦게 따라간다. 받은 좌표의 시각은 팝업의 "n초 전"에 있다.
- 노선 보기: 버스를 누르면 그 노선의 경로가 파란 선으로 그려지고, 팝업을 닫으면 사라진다. 경로는 서버의 `/api/path/{노선ID}`에서 받는다(서버가 좌표 보정에 쓰려고 받아 둔 것이라 서울시 API를 더 부르지 않는다).
- 내 위치: 지도 왼쪽 위의 과녁 모양 단추를 누르면 내 위치로 가고 파란 점이 찍힌다. 옅은 원은 오차 범위다. 위치는 브라우저 안에서만 쓴다.
화면이 `/api/...`로 보내는 요청은 개발 서버가 `http://127.0.0.1:8000`(우리 FastAPI 서버)으로 넘겨 준다(`client/vite.config.js`).

### 호출 한도 주의

화면을 열어 두면 15초마다 서버를 부르고, 서버는 캐시가 끝날 때마다 서울시 API를 1번 부른다. 시간당 약 240건이다. 버스위치 API는 운영 계정이라 하루 10,000건까지 부를 수 있고, 서버는 9,000건에서 스스로 멈춘다(`DAILY_LIMIT`). 개발 계정 키(하루 약 1,000건)로 돌릴 때는 `DAILY_LIMIT=900`으로 둔다.
화면 모양을 고칠 때는 `VITE_USE_MOCK=1`로 개발하고, 실제 API는 마지막 확인에만 쓴다. 탭이 보이지 않을 때는 화면이 서버를 부르지 않는다.

## Docker로 실행

서버와 화면을 명령 하나로 켠다. Python과 Node를 따로 설치하지 않아도 된다.
Docker와 Docker Compose가 필요하다(Windows·macOS는 Docker Desktop, Ubuntu는 Docker Engine과 compose 플러그인). `docker compose version`으로 확인한다.

```
브라우저 ──▶ web (nginx, 8080번) ──/api/...──▶ server (FastAPI) ──▶ 서울시 API
```

1. 위의 두 실행 방법에 적힌 대로 `server/.env`(인증키)와 `client/.env`(지도 키)를 만든다.
2. 저장소 맨 위 폴더에서 실행한다.
   ```bash
   docker compose up --build -d     # 이미지를 만들고 뒤에서 켠다. 처음에는 몇 분 걸린다
   ```
3. 브라우저에서 http://localhost:8080 을 연다. (개발 서버의 5173번이 아니다)
4. 끝나면 끈다.
   ```bash
   docker compose down              # 컨테이너를 끄고 지운다. 기록(bus_log.db)은 남는다
   ```

| 명령 | 하는 일 |
|---|---|
| `docker compose ps` | 켜져 있는 컨테이너 보기 |
| `docker compose logs -f server` | 서버 로그 보기 (`Ctrl+C`로 나온다. 서버는 꺼지지 않는다) |
| `docker compose up --build -d` | 코드나 `.env`를 고친 뒤 다시 만들어 켜기 |
| `docker compose down -v` | 끄면서 기록(bus_log.db)까지 지우기 |

알아 둘 것

- 키는 서버 이미지에 들어가지 않는다. 켤 때 `server/.env`를 읽어 넘긴다(`compose.yaml`의 `env_file`).
- `client/.env`의 값은 화면을 빌드할 때 결과물에 들어간다. `VITE_USE_MOCK=1`이 적혀 있으면 mock 화면이 만들어지므로, 그 줄을 지우고 다시 `--build`한다.
- 서버의 8000번은 밖으로 열지 않는다. 서버는 화면을 거쳐 부른다. 예: http://localhost:8080/api/buses/100100118
- 8080번은 내 컴퓨터에서만 열린다(`127.0.0.1:8080`). 이미 쓰는 프로그램이 있으면 `compose.yaml`의 `8080`을 다른 번호로 바꾼다.
- 기록 파일은 Docker의 volume(`bus-data`)에 있다. 측정 도구(`collect.py`, `metrics.py`)는 내 컴퓨터의 `server/bus_log.db`를 읽으므로, 측정할 때는 위의 "서버 실행 방법"대로 켠다.
- 달릴지 말지의 자료 파일(`CROSSWALK_CSV`, `SIGNAL_INTERSECTIONS_CSV`, `SIGNAL_STORE`)은 컨테이너에 넣지 않았다. 답은 나오지만 신호를 모르는 횡단보도로 계산한다(한 곳에 30초).
- 화면을 열어 두면 Docker로 켰을 때도 서울시 API를 부른다. 아래 "호출 한도 주의"는 그대로다. 다 봤으면 `docker compose down`으로 끈다.

확인한 환경: Windows 11의 Docker Desktop(Docker 29.8.0, Compose v5.5.1, linux/arm64)에서 2026-11-30에 빌드하고, 화면·버스 목록·정류소 목록·달릴지 말지 응답을 확인했다. Ubuntu의 Docker Engine에서는 아직 켜 보지 않았다.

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
| Pretendard | 화면 글꼴 (CDN으로 받는다) | SIL OFL 1.1 | https://github.com/orioncactus/pretendard |
| Docker Compose | 서버와 화면을 한 번에 실행 | Apache-2.0 | https://github.com/docker/compose |
| nginx | Docker로 켤 때 화면 파일을 내보내고 `/api` 요청을 서버로 넘기기 | BSD-2-Clause | https://github.com/nginx/nginx |

## 데이터와 지도 출처

- 버스 위치·도착·노선·환승경로 데이터: 서울특별시 (공공데이터포털, 공공누리 제1유형 출처표시)
- 장소 검색: TMAP (SK open API)
- 지도: © OpenStreetMap contributors, © CARTO (CARTO Basemaps 이용 조건에 따라 키를 받아 쓴다)

각 라이선스는 2026-11-29에 해당 저장소의 LICENSE 파일(SQLite는 공식 copyright 페이지)에서 확인했다. Docker Compose와 nginx는 2026-11-30에 확인했다.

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
| `RUN_TMAP_DAILY_LIMIT` 등 | 하루에 부르는 횟수의 자체 상한. `RUN_ARRIVE_`, `RUN_STOPS_`, `RUN_TMAP_`, `RUN_TDATA_` + `DAILY_LIMIT` | 기본 9000, 9000, 800, 800 |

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
- 버스가 오는 시간은 서울시의 도착 예측을 쓴다. 버스가 내 정류소의 바로 앞 구간에 들어와 있으면(안내가 "곧 도착"이거나 "[0번째 전]", 응답의 `busInLastSection`) 도착 예측을 덜 믿는다. "탈 수 있다"는 여유를 30초 더 두고 말하고(`LAST_SECTION_EXTRA_SEC`), 못 닿을 것 같아도 단정하지 않는다. 전속력으로 버스보다 먼저 닿으면 `tight`("놓칠 수도 있어요"), 아니면 `unlikely`("이번 버스는 어려워요")로 답한다. 버스 위치로 남은 시간을 직접 계산하는 방법은 만들어서 실제 도착과 견줘 본 뒤 뺐다. 까닭은 `runornot.py`의 `decide()`에 적었다.
- 자체 상한은 서버가 켜져 있는 동안만 센다. 아래 도구로 부른 횟수는 들어가지 않으니, 도구를 쓴 날은 상한을 그만큼 낮춘다.
- T Data와 TMAP은 하루 1,000번까지 부를 수 있다. `measure_signals.py`는 교차로 하나에 60번을 쓴다.

### 화면

지도 아래쪽에 떠 있는 카드에서 정류소를 고르고 **출발**을 누르면, 무엇을 해야 하는지가 큰 글자와 소리로 나온다. 알림을 허용했으면 알림으로도 나온다.

| 답 (`answer`) | 큰 글자 (`headline`) | 그 아래 (`detail`) |
|---|---|---|
| `walk` | 걸으세요 | 버스 15분 뒤 |
| `run` | 뛰세요 | 버스 3분 뒤 · 다음 버스 9분 뒤 |
| `sprint` | 전속력으로 달리세요 | 버스 2분 뒤 · 다음 버스 9분 뒤 |
| `tight` | 전속력으로 달리세요 | 버스 곧 도착 · 놓칠 수도 있어요 · 다음 버스 9분 뒤 |
| `unlikely` | 다음 버스를 타세요 | 버스 곧 도착 · 이번 버스는 어려워요 · 다음 버스 9분 뒤 |
| `miss` | 다음 버스를 타세요 | 다음 버스 9분 뒤 |
| `unknown` | 버스 정보가 없어요 | 잠시 뒤에 다시 눌러 주세요 |
| `far` | 정류소가 너무 멀어요 | 약 12 km 떨어져 있어요 (정류소가 3 km보다 멀 때. 걷는 길과 신호를 부르지 않는다) |

말은 서버가 만든다(`runornot.py`의 `ANSWERS`, `NOTES`). 소리로 읽는 말(`message`)은 같은 내용을 문장으로 말한다(`SPOKEN_NOTES`, `arrives`). 예: "뛰세요. 버스는 3분 뒤 도착합니다. 다음 버스는 9분 뒤 도착합니다."

- 화면 코드는 `client/src/RunOrNot.jsx`(패널), `runornot.js`(서버에 묻기·위치·저장·알리기), `runornot.css`에 있다. `App.jsx`에는 지도와 카드를 함께 담는 틀(`ron-stage`)만 넣었다.
- 정류소 목록은 서버의 `GET /api/stops/{노선 ID}`에서 받는다.
- 카드의 모양은 Material Design 3의 bottom sheet를 따랐다. 라이브러리는 쓰지 않고 CSS로 짰다. 어떻게 계산했는지와 건물 나오는 시간은 "자세히"를 눌러야 보인다.
- 정류소 목록의 맨 위 "가장 가까운 정류소 찾기"를 고르면 지금 있는 곳에서 가장 가까운 정류소가 골라진다.
- **건물 나오는 시간**: 출발한 뒤 위치의 오차가 20 m 아래로 줄고 15 m 넘게 움직이면 밖으로 나온 것으로 보고, 그때까지 걸린 시간을 그 장소에 저장한다. 다음에 그 장소(30 m 안)에서 출발하면 더한다. 답 아래의 칸에서 손으로 고치거나 지울 수 있다. 이 기준은 시연으로 확인해야 한다.
- 내 위치와 저장한 장소는 이 브라우저(localStorage)에만 둔다. 서버에 저장하지 않는다.
- 브라우저의 위치 기능은 `localhost`나 HTTPS에서만 켜진다. 휴대폰으로 여는 방법은 아래 "휴대폰으로 열기"에 있다.
- 책상에서 확인할 때는 `client/.env`에 `VITE_FAKE_POSITION=37.4961,126.9571`처럼 적으면 그 좌표를 내 위치로 쓴다. 노트북의 위치는 수백 m씩 틀리기 때문이다. 시연할 때는 지운다.
- `VITE_USE_MOCK=1`이면 장소·경로·답도 `client/public/`의 `mock-places.json`, `mock-trip.json`, `mock-run-or-not.json`에서 읽는다. 모두 지어낸 값이다.

### 휴대폰으로 열기 (안드로이드, 아이폰)

휴대폰 브라우저는 HTTPS가 아니면 위치 기능을 막는다. 노트북에서 켠 화면에 임시 HTTPS 주소를 붙여서 연다.
Cloudflare의 quick tunnel을 쓴다. 가입이 필요 없고, 켤 때마다 `https://<무작위 이름>.trycloudflare.com` 주소가 새로 나온다.
노트북은 인터넷에 이어진 채로 켜 두고, 휴대폰은 와이파이든 이동통신이든 상관없다. 그래서 휴대폰만 들고 밖에서 걸어 볼 수 있다.

처음 한 번: 노트북에 `cloudflared`를 설치한다. (Windows는 `winget install --id Cloudflare.cloudflared`, 그 밖은 Cloudflare의 설치 안내를 따른다)

터미널 세 개를 쓴다.

```bash
# 1) 서버 (server 폴더)
python -m uvicorn main:app

# 2) 화면 (client 폴더). 빌드한 뒤 4173번으로 내보낸다
npm run phone

# 3) 임시 HTTPS 주소 붙이기 (아무 폴더)
cloudflared tunnel --url http://localhost:4173
```

3)이 찍어 주는 `https://....trycloudflare.com` 주소를 휴대폰에서 연다. 안드로이드는 Chrome, 아이폰은 Safari로 열고, 위치를 물으면 허용한다.

- 주소를 아는 사람은 누구나 들어올 수 있다. 시연이 끝나면 3)을 `Ctrl + C`로 끈다. 주소는 남에게 알리지 않는다.
- `client/.env`에 `VITE_FAKE_POSITION`이나 `VITE_USE_MOCK`이 있으면 그 값이 빌드에 들어간다. 걸어 볼 때는 지우고 `npm run phone`을 다시 한다.
- 코드를 고치면 2)를 껐다 켜야 휴대폰에 반영된다. (개발 서버가 아니라 빌드한 결과를 내보내기 때문이다. 개발 서버는 바깥에 열어 두지 않는다)
- 알림은 휴대폰에서 뜨지 않을 수 있다. 안드로이드 Chrome과 아이폰 Safari는 이 방식의 알림을 막는다. 답은 화면과 소리로 나온다.
- 아이폰은 무음 스위치가 켜져 있으면 소리가 나지 않을 수 있다.

### 테스트

```bash
cd server
pip install -r requirements-dev.txt
pytest
```

## 목적지 경로

목적지를 이름으로 찾으면, 버스로 가는 경로 후보를 "지금 출발하면 언제 도착하나" 순서로 줄 세우고 고르지 않아도 1등 경로로 바로 안내한다. 1등 경로의 정류소에서 탈 수 있는 버스들(그 정류소에서 타는 모든 후보의 이번 버스·다음 버스)을 목적지에 닿는 순서로 늘어놓은 "프런티어"의 맨 앞 버스를 타라고 하고, 놓치면 탈 다음 버스도 같이 알려 준다. 정류소로 가는 동안·기다리는 동안 30초마다 프런티어를 다시 구해(`POST /api/frontier`), 맨 앞 버스를 놓치면 다음 버스를 맨 앞으로 올리고 소리로 알린다("506번은 놓쳤어요. 501번을 타세요…"). 정류소에 닿았다가 150 m 넘게 멀어지면 버스를 탄 것으로 보고 그만 구한다. 다른 정류소에서 타는 경로는 "다른 경로"에 접어 둔다. 버스를 타고 가다 내릴 정류소에 가까워지면 누르지 않아도 "곧 내리세요"와 갈아탈 버스의 걸으세요/뛰세요를 소리로 알린다. 지도에는 후보들에 나오는 노선의 버스를 모두 띄우고(고른 경로에 없는 노선은 흐리게), 고른 경로의 탈 곳·갈아탈 곳·내릴 곳과 그 사이의 노선 선, 목적지를 그린다.

- 목적지는 TMAP 장소 검색(`/tmap/pois`, 걷는 길과 같은 `TMAP_APP_KEY`)으로 찾는다. 건물·학교·역·가게·주소를 찾고, TMAP이 안 되면 서울시 장소 검색(정류소·역 위주)으로 찾는다. 찾은 결과는 6시간만 기억한다(TMAP 자료는 24시간 넘게 둘 수 없다).
- 경로 후보는 서울시 "대중교통환승경로 조회 서비스"(getPathInfoByBus)에서 받는다. 공공데이터포털에서 따로 활용신청해야 한다(같은 `SEOUL_BUS_KEY`).
- 서울시의 소요 시간은 "버스가 바로 온다"고 본 값이다. 서버(`server/trip.py`)가 후보마다 다시 계산한다: 첫 정류소까지 걸리는 시간과 실시간 도착으로 탈 수 있는 버스를 고르고(달릴지 말지와 같은 계산), 그 버스가 내릴 정류소에 닿는 시각, 환승 정류소에서 기다리는 시간, 목적지까지 걷는 시간을 더해 도착이 빠른 순서로 줄 세운다. 도착 예측에 그 버스가 없으면 노선의 "정류소 하나 지나는 시간"으로 늘려 잡고 "예상"이라고 표시한다.
- 주소: `GET /api/places?q=이름`, `POST /api/trip`(본문 `lat, lng, destLat, destLng`). 갈아탈 버스의 안내는 기존 `POST /api/run-or-not`을 쓴다.
- 자동 안내는 휴대폰 화면이 켜져 있어야 한다. 화면이 꺼지거나 다른 앱으로 가면 브라우저가 위치와 소리를 멈춘다.
- 호출 한도: 검색 한 번에 경로 조회 1번, 후보에 나오는 노선마다 도착정보 1번(20초 기억), 첫 정류소마다 TMAP 1번을 부른다. 지도는 노선이 여럿이면 버스 위치를 30초마다(노선 하나면 15초) 받고, 노선은 많아야 4개만 띄운다(`client/src/trip.js`의 `MAX_MAP_ROUTES`, `MULTI_REFRESH_MS`).
- 설정(`server/.env`, 모두 선택): `RUN_PATH_DAILY_LIMIT`·`RUN_PLACE_DAILY_LIMIT`·`RUN_POI_DAILY_LIMIT`(하루 자체 상한, 기본 9000 · 9000 · 300), `BUS_PATHINFO_API_BASE`.
- 버스만 다룬다. 지하철이 섞인 경로는 빼고, 버스만으로 된 후보만 보여 준다.
