// 익명 사용 기록 보내기 (2026-12-04). 받는 쪽은 서버의 usage_log.py (POST /api/events), 저장소는 Upstash Redis.
//
// report("종류", { 칸: 값 }, 표)만 부르면 된다. 어떤 종류·칸을 받는지는 서버의 KINDS 표가 정한다 — 표에 없는 것은 서버가 버린다.
// 표(ticket): 서버가 달릴지 말지 답에 붙여 준 것(answer.ticket). 표가 없으면 서버가 버리므로 보내지 않는다 (가짜 막기, usage_log.py).
// 위치(좌표)는 절대 넣지 않는다. 숫자·고르는 값만. 보내다 실패해도 앱은 그대로 동작한다(기다리지도 않는다).
import { USE_MOCK } from "./api.js";

export function report(kind, data, ticket, lastTicket = null) {
  if (USE_MOCK || !ticket) return;
  try {
    fetch("/api/events", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind, data, ticket, lastTicket }),
      keepalive: true, // 화면을 닫는 순간에 보내도 끝까지 간다
    }).catch(() => {});
  } catch {
    // 못 보내면 그만이다.
  }
}
