# 보안 장치

## 서비스 키 보호
- 키는 `.env`에서만 읽고 응답에는 절대 포함하지 않음
- `httpx`/`httpcore` 로그 레벨을 WARNING으로 올려 요청 URL(키 포함)이 로그에 남지 않게 함
- 상위 API 오류는 예외 타입만 로그에 남김 (`str(e)`에 URL이 들어갈 수 있음)
- 상위 API의 오류 메시지는 서버 로그에만 남기고 클라이언트에는 일반 메시지만 반환

## 입력 검증
- 노선 ID는 `[0-9]{9}`와 정확히 일치해야 함 (`\d`는 ASCII가 아닌 숫자도 매칭하므로 사용하지 않음)
- `ALLOWED_ROUTES`가 설정돼 있으면 목록에 없는 노선은 403

## 요청 횟수 제한 (`rate_limit`)
- 클라이언트 IP별 슬라이딩 윈도: 60초당 30회, 초과 시 429와 `Retry-After`
- 메모리 기반이며 단일 프로세스용. 추적 IP는 최대 10,000개이고, 가득 차면 오래된 항목부터 제거
- 리버스 프록시 뒤에서는 uvicorn에 `--proxy-headers --forwarded-allow-ips=<프록시 IP>`가 필요

## 네트워크 설정
- `TrustedHostMiddleware`: 허용된 Host만 처리
- `CORSMiddleware`: `GET`만 허용, 허용 출처는 `CORS_ORIGINS`
- 응답 헤더: `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`
- 운영(`ENV=prod`)에서는 `/docs`, `/openapi.json` 비활성화

## 상위 API 방어
- 응답 크기 2MB 초과 시 거부 (스트리밍으로 읽으며 검사)
- 리다이렉트 따라가지 않음, 타임아웃 5초(연결 3초)
- 상위 API 동시 호출 최대 5개 (`asyncio.Semaphore`)
- 노선당 버스 수 최대 500, 잘못된 항목은 건너뛰고 경고만 기록
- 터미널 출력 시 `clean()`으로 제어 문자/이스케이프 코드 제거
