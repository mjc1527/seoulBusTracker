# 서버(FastAPI) 이미지. 저장소 맨 위 폴더에서 `docker compose up --build`로 만든다. (compose.yaml)
FROM python:3.12-slim

# .pyc 파일을 만들지 않고, 로그를 모아 두지 않고 바로 내보낸다.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# 라이브러리 목록만 먼저 복사한다. 코드만 고쳤을 때는 이 설치 단계를 다시 하지 않는다.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 코드. 키(.env), 기록 파일, 테스트는 .dockerignore가 빼 준다.
COPY . .

# 관리자(root)가 아닌 사용자로 실행한다. /data는 기록 파일(bus_log.db)을 두는 자리다.
RUN useradd --create-home app && mkdir /data && chown app /data
USER app

EXPOSE 8000
# 0.0.0.0: 컨테이너 밖(화면 컨테이너)에서 들어오는 요청을 받는다. 127.0.0.1이면 컨테이너 안에서만 받는다.
CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
