import { defineConfig, mergeConfig } from "vite";
import base from "./vite.config.js";

// 휴대폰으로 열어 볼 때 쓰는 설정 (npm run phone). 평소의 vite.config.js에 아래만 더한다.
//
// 휴대폰 브라우저는 HTTPS가 아니면 위치 기능을 막는다. 그래서 노트북에서 켠 화면에
// 바깥에서 들어올 수 있는 임시 HTTPS 주소(Cloudflare의 quick tunnel, *.trycloudflare.com)를 붙여서 연다.
// Vite는 모르는 주소로 들어온 요청을 막으므로, 그 주소를 받아도 된다고 알려 준다.
//
// 개발 서버(vite dev)가 아니라 빌드한 결과(vite preview)를 내보낸다.
// 개발 서버는 내 컴퓨터 안에서만 쓰라고 만든 것이라 바깥에 열어 두지 않는다.
const TUNNEL_HOSTS = [".trycloudflare.com"];

export default mergeConfig(
  base,
  defineConfig({
    preview: {
      port: 4173,
      strictPort: true, // 다른 번호로 바뀌면 터널이 엉뚱한 곳을 가리키게 된다
      allowedHosts: TUNNEL_HOSTS,
      // /api 요청을 우리 FastAPI 서버로 넘기는 것은 vite.config.js의 server.proxy를 그대로 따른다.
    },
  })
);
