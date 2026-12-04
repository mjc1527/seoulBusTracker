# SQLite 로그, 터미널 출력, API 응답

## SQLite 로그 (`DB_PATH`, 기본 `bus_log.db`)
API 신뢰도(갱신 주기, 지연, 오류율)를 나중에 측정하기 위한 기록입니다. 파일은 `.gitignore`에 추가돼 있습니다.

| 테이블 | 기록 시점 | 용도 |
|---|---|---|
| `fetch_log` | 상위 API 호출 1회당 1행 (`ts`, `route_id`, `kind`, `ok`, `latency_ms`, `error`) | 오류율, 응답 지연 |
| `observations` | 버스의 새 보고(`data_ts` 변경)당 1행 (`ts`, `route_id`, `veh_id`, `data_ts`, `lng`, `lat`, `off_line_m`, `stopped`) | 차량별 갱신 주기, 데이터 지연(`ts - data_ts`) |

`kind`는 `pos`(버스 위치) 또는 `path`(노선 좌표열)입니다. 기록은 작업 스레드(`run_in_executor`)에서 하므로 디스크 때문에 이벤트 루프가 멈추지 않고, 쓰기 실패는 로그만 남깁니다.

## 터미널 출력
- `PRINT_BUSES=1`: 요청마다 버스 표 출력 (번호판, 좌표, 상태, 이동 여부, 방위각, 다음 정류장, 혼잡도, 시각)
- `COUNTDOWN=1`: 마지막 요청 노선의 "다음 API 호출까지 N초"를 매초 한 줄로 갱신
- 캐시가 만료돼도 다음 요청이 올 때까지 API를 호출하지 않음
- 팁: uvicorn을 `--no-access-log`로 실행하면 카운트다운 줄에 로그가 섞이지 않음

## API
### `GET /api/buses/{route_id}`
```json
{
  "routeId": "100100118",
  "buses": [
    {
      "vehId": "...", "plate": "...", "lat": 37.5, "lng": 127.0,
      "rawLat": 37.5, "rawLng": 127.0, "snapped": true,
      "bearing": 90.0, "stopped": false, "stopFlag": 0,
      "sectOrd": 3, "nextStId": "...", "congestion": "3",
      "isRunning": true, "busType": 1, "dataTm": "20261121103000",
      "dataAgeSec": 12
    }
  ],
  "stale": false,
  "ageSeconds": 5
}
```
- `dataAgeSec`: 버스 데이터가 몇 초 전 것인지 ("n초 전 위치" 표시용)
- `ageSeconds`: 프록시가 상위 API에서 마지막으로 가져온 지 몇 초 지났는지
- `stale=true`: 상위 API 실패로 오래된 캐시를 대신 제공 중
- `Cache-Control: public, max-age=<캐시 남은 시간>` 헤더로 브라우저 캐시도 맞춤

### 오류 코드
`400` 잘못된 노선 ID, `403` 허용되지 않은 노선, `404` 없는 노선, `429` 요청 과다, `502` 상위 API 오류, `503` 데이터 일시 불가 또는 일일 상한 도달

### `GET /favicon.ico`
204를 반환합니다.
