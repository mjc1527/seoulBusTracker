// 판정이 맞았는지 스스로 기록하기 (2026-12-04)
//
// 첫 버스(열차)에 대해 "걸으세요/뛰세요/전속력/어려워요"라고 한 뒤, 실제로 그 차를 탔는지 놓쳤는지를 이 브라우저에 남긴다.
//   탔다   = 정류장에 닿았다가 멀어졌다(TripCard의 boardNow). 그때 타라고 한 차가 처음 말한 차와 같으면 "탔다".
//   놓쳤다 = 다시 구했더니 그 차가 이 정류장 목록에서 빠졌다(TripCard의 updateFront).
//   안내를 도중에 끝내면 기록하지 않는다(모른다).
// 남기는 것: 처음 말한 걸음, 마지막에 말한 걸음, 여유(차가 오는 시간 − 그 걸음으로 닿는 시간, 초), 탔나. 위치는 남기지 않는다.
// 여유가 얼마일 때 놓쳤는지가 쌓이면 서버의 여유값(runornot.py)을 다시 맞출 근거가 된다.

import { report } from "./report.js";

const KEY = "runornot.judged";
const KEEP = 300;
const CATCH = new Set(["walk", "run", "sprint", "tight"]);
const PACE_OF = { walk: "walk", run: "run", sprint: "sprint", tight: "sprint" };

export function loadJudged() {
  try {
    const v = JSON.parse(localStorage.getItem(KEY));
    return Array.isArray(v) ? v : [];
  } catch {
    return [];
  }
}

// 판정을 하나 연다. answer: 달릴지 말지 답(answer, busEtaSec, mySec), vehId: 그 차, mode: "bus" | "subway"
export function openJudge(answer, vehId, mode) {
  if (!answer?.answer || vehId == null) return null;
  // ticket: 서버가 이 답에 붙인 표. 서버로 보낼 때 한 말·여유·버스/지하철은 표의 값을 쓴다 (usage_log.py)
  return { said: answer.answer, last: answer.answer, slackSec: slack(answer), vehId, mode, at: Date.now(),
    ticket: answer.ticket ?? null, lastTicket: null };
}

// 같은 차에 대해 걸음을 다시 말했다
export function updateJudge(j, answer) {
  if (!j || !answer?.answer) return j;
  return { ...j, last: answer.answer, lastTicket: answer.ticket ?? j.lastTicket };
}

function slack(a) {
  const pace = PACE_OF[a.answer];
  if (!pace || a.busEtaSec == null || a.mySec?.[pace] == null) return null;
  return Math.round(a.busEtaSec - a.mySec[pace]);
}

// 맞았나: 탈 수 있다고 했는데 탔다, 또는 어렵다고 했는데 못 탔다
export function isRight(r) {
  return CATCH.has(r.last) === r.caught;
}

// 판정을 닫는다. caught: 그 차를 탔나. 맞았으면 true를 돌려준다 (화면이 "+1"을 띄운다)
export function closeJudge(j, caught) {
  if (!j) return false;
  const list = loadJudged();
  const { ticket, lastTicket, ...kept } = j; // 표는 이 브라우저에 남기지 않는다
  list.push({ ...kept, caught, endedAt: Date.now() });
  if (list.length > KEEP) list.splice(0, list.length - KEEP);
  try {
    localStorage.setItem(KEY, JSON.stringify(list));
  } catch {
    // 저장소를 못 쓰면 기록하지 않는다.
  }
  // 서버로도 보낸다 (익명, usage_log.py "judge"). 화면이 정하는 것은 "탔나"뿐, 나머지는 서버가 표에서 읽는다
  report("judge", { caught }, ticket, lastTicket);
  return isRight({ ...j, caught });
}

// 모아 보기. 맞음 = 탈 수 있다고 했는데 탔다 + 어렵다고 했는데 못 탔다
//   놓침 = 탈 수 있다고 했는데 놓쳤다 (가장 아픈 틀림), 괜히 = 어렵다고 했는데 탔다
export function judgeStats(list = loadJudged()) {
  let right = 0, missed = 0, needless = 0;
  for (const r of list) {
    if (isRight(r)) right += 1;
    else if (CATCH.has(r.last)) missed += 1;
    else needless += 1;
  }
  return { total: list.length, right, missed, needless };
}
