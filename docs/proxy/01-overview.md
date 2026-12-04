# 프록시 서버 개요

`server/main.py`는 서울시 버스 위치 API(`ws.bus.go.kr`)를 대신 호출하는 FastAPI 프록시입니다.

## 왜 프록시가 필요한가
- 서비스 키(`SEOUL_BUS_KEY`)가 브라우저에 노출되지 않음
- 서울시 API의 일일 호출 제한(개발 계정 약 1,000회)을 캐시로 절약
- 원본 GPS 좌표를 노선 위로 보정하고 방위각/정차 여부를 계산
- API 신뢰도(갱신 주기, 지연, 오류율)를 SQLite에 기록

## 요청 흐름
1. 클라이언트가 `GET /api/buses/{route_id}` 호출
2. 노선 ID 검증 (9자리 숫자, `ALLOWED_ROUTES` 허용 목록) 및 IP별 요청 제한
3. 캐시가 신선하면(TTL 15초) 바로 응답
4. 만료됐으면 상위 API 호출: `getBusPosByRtid`(버스 위치), `getRoutePath`(노선 좌표열)
5. `enrich()`로 위치 보정, 방위각, 정차 판정 후 캐시에 저장
6. JSON 응답 (`routeId`, `buses`, `stale`, `ageSeconds`)

## 환경 변수 (`server/.env`)
| 이름 | 기본값 | 설명 |
|---|---|---|
| `SEOUL_BUS_KEY` | (필수) | 서울시 API 서비스 키. 없으면 서버가 시작되지 않음 |
| `ALLOWED_ROUTES` | 비어 있음 | 허용할 노선 ID 목록(쉼표 구분). 운영에서는 반드시 설정 |
| `CORS_ORIGINS` | localhost:5173, 3000 | 허용할 프론트엔드 출처 |
| `ALLOWED_HOSTS` | localhost, 127.0.0.1 | 허용할 Host 헤더 |
| `ENV` | dev | `prod`이면 `/docs`, `/openapi.json` 비활성화 |
| `PRINT_BUSES` | 1 | 요청마다 터미널에 버스 표 출력 |
| `COUNTDOWN` | 1 | 터미널에 다음 API 호출까지 남은 시간 표시 |
| `BUS_API_BASE`, `BUS_PATH_API_BASE` | http://ws.bus.go.kr/... | 상위 API 주소 (https 지원 시 변경 권장) |
| `DAILY_LIMIT` | 900 | 자체 일일 호출 상한 (0이면 제한 없음) |
| `SNAP_MAX_M` | 60 | 노선에서 이 거리보다 멀면 보정하지 않음 |
| `STOP_THRESHOLD_M` | 15 | 두 보고 사이 이동이 이보다 작으면 정차 |
| `DB_PATH` | bus_log.db | SQLite 로그 파일 (비우면 기록 안 함) |

## 실행
```bash
cd server
uvicorn main:app --no-access-log
```
