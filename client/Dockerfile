# 화면(React) 이미지. 저장소 맨 위 폴더에서 `docker compose up --build`로 만든다. (compose.yaml)
# 두 단계로 나눈다. 1단계에서 빌드하고, 2단계에는 빌드한 결과(dist)만 옮긴다.
# 그래서 마지막 이미지에는 Node와 node_modules가 들어가지 않는다.

# ---- 1단계: 빌드 (Vite 8은 Node 20.19 이상 또는 22.12 이상이 필요하다)
FROM node:22-alpine AS build
WORKDIR /app

# 라이브러리 목록만 먼저 복사한다. 코드만 고쳤을 때는 npm ci를 다시 하지 않는다.
COPY package.json package-lock.json ./
RUN npm ci

# client/.env가 있으면 같이 복사되고, Vite가 빌드하면서 VITE_로 시작하는 값을 읽어 결과물에 넣는다.
COPY . .
RUN npm run build

# ---- 2단계: 내보내기 (nginx)
FROM nginx:stable-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
