// 소리로 알리는 말 (2026-12-04 사용자 중심으로 다시 씀)
//
// 원칙: 화면을 보기 힘든 순간에만, "어디로" + "달릴지 말지"만 말한다.
//   버스 번호·열차 방면·몇 분 뒤·다음 차는 말하지 않는다. 화면에 있고, 걷거나 뛰는 중에는 갈 곳과 걸음만 알면 된다
//   (2026-12-04 "버스 번호나 열차 방면도 빼도 될 걸, 중요한 건 달릴지 말지랑 목적지").
//   안내 시작      누른 뒤 휴대폰을 넣고 걷기 시작하는 순간
//   걸어가는 중    걸음을 바꿔야 할 때, 탈 차를 놓쳤을 때, 길이 바뀌었을 때
//   정류장에서     탈 차가 곧 올 때 (두리번거리는 중)
//   타고 가는 중   곧 내릴 때, 갈아타러 어디로 어떻게 갈지
// 말하지 않는 것: 목적지가 가까움·정보 없음·정류소가 멂(누른 직후라 화면을 본다), "다시 확인"의 답(누른 사람이 화면을 본다).
//
// 이 파일은 글만 만든다(소리를 내는 것은 runornot.js의 tell). 갈 곳 이름과 탈 것("버스"·"열차")은 부르는 쪽이 넘긴다.
// "차"라고 뭉뚱그리지 않고 버스·열차라고 말한다 (2026-12-04). 둘 다 받침이 없어 조사(를·가·는)가 같다.

// 탈 수 있는 답 → 할 일
const PACE = { walk: "걸으세요", run: "뛰세요", sprint: "전속력으로 달리세요", tight: "전속력으로 달리세요" };
// 걸음의 세기. 걸음이 바뀌었는지 볼 때 쓴다 (tight는 전속력과 같다, unlikely는 못 탐과 같다)
const PACE_RANK = { walk: 0, run: 1, sprint: 2, tight: 2, unlikely: 3, miss: 3 };

export function canCatch(answer) {
  return answer in PACE;
}

// "으로"/"로": 받침이 없거나 ㄹ 받침이면 "로" ("출구로"), 아니면 "으로" ("정류장으로", "역으로"). 한글이 아니면 "으로"
export function ro(word) {
  const c = String(word ?? "").trim().slice(-1).charCodeAt(0);
  if (c >= 0xac00 && c <= 0xd7a3) {
    const jong = (c - 0xac00) % 28;
    return jong === 0 || jong === 8 ? "로" : "으로";
  }
  return "으로";
}

// 갈 곳: 지하철 출구가 있으면 "숭실대입구역 3번 출구"
function gate(answer, place) {
  return place && answer?.exit?.ref ? `${place} ${answer.exit.ref}번 출구` : place;
}

// 안내의 한 줄: 어디로 + 어떻게.
//   탈 수 있으면 "숭실대중문앞 정류장으로 뛰세요." (전속력은 "…까지 전속력으로 달리세요." — "으로 전속력으로"가 겹쳐서)
//   이번 버스를 못 타도 그 정류장에서 다음 버스를 타니 "숭실대중문앞 정류장으로 걸으세요. 다음 버스를 타요."
//   정보가 없으면 null (말하지 않는다. 화면에 "버스 정보가 없어요"가 있다)
export function goLine(answer, place, word = "버스") {
  const a = answer?.answer;
  const to = gate(answer, place);
  if (canCatch(a)) {
    const verb = PACE[a];
    if (!to) return `${verb}.`;
    return verb.startsWith("전속력") ? `${to}까지 ${verb}.` : `${to}${ro(to)} ${verb}.`;
  }
  if (a === "miss" || a === "unlikely") return to ? `${to}${ro(to)} 걸으세요. 다음 ${word}를 타요.` : `다음 ${word}를 타요.`;
  return null;
}

// 안내를 시작할 때. lead: 저절로 새로 찾은 까닭("놓쳤어요.") — 있으면 "길을 바꿨어요."를 붙인다
export function startSay(answer, place, word = "버스", lead = "") {
  const line = goLine(answer, place, word);
  if (lead) return `${lead} 길을 바꿨어요.${line ? ` ${line}` : ""}`;
  return line;
}

// 같은 정류장에서 탈 차를 놓쳐 다음 차로 바뀌었을 때
export function missedSay(answer, place, word = "버스") {
  const line = goLine(answer, place, word);
  return `놓쳤어요.${line ? ` ${line}` : ""}`;
}

// 걸음이 바뀌었을 때만 말한다(같은 차든, 더 빠른 차로 바뀌었든). 바뀌지 않았으면 null.
//   더 서둘러야 하면 "이제 뛰세요."  /  늦춰도 되면 "걸어도 돼요."  /  못 타게 됐으면 "이번 버스는 어려워요. 다음 버스를 타요."
export function paceSay(before, answer, word = "버스") {
  const b = PACE_RANK[before];
  const a = PACE_RANK[answer?.answer];
  if (b == null || a == null || a === b) return null;
  if (!canCatch(answer.answer)) return `이번 ${word}는 어려워요. 다음 ${word}를 타요.`;
  if (a > b) return `이제 ${PACE[answer.answer]}.`;
  return answer.answer === "walk" ? "걸어도 돼요." : `${PACE[answer.answer]}.`;
}

// 정류장(역)에서 기다릴 때, 탈 차가 곧 온다
export function arrivingSay(word = "버스") {
  return `${word}가 곧 와요.`;
}

// 곧 내릴 때. 마지막이면 내릴 곳 이름만, 갈아타면 갈아탈 곳으로 어떻게 갈지
//   "곧 서울역버스환승센터에서 내리세요."
//   "곧 청화병원에서 내리세요. 청화병원 정류장으로 걸으세요."
//   갈아탈 차 정보를 못 받으면 "곧 이수역에서 내리세요. 이수역에서 갈아타요."
export function alightSay(alightName, next = null) {
  if (!next) return `곧 ${alightName}에서 내리세요.`;
  const line = goLine(next.answer, next.place, next.word);
  return `곧 ${alightName}에서 내리세요. ${line ?? `${next.place}에서 갈아타요.`}`;
}

// ---------------------------------------------------------------- 진동 (2026-12-04)
// 주머니 속에서도 걸음을 알 수 있게, 말과 함께 떤다. 짧게 한 번 = 걸으세요, 짧게 두 번 = 뛰세요, 길게 한 번 = 전속력.
// 못 타게 됐으면 짧게 세 번, 내릴 때·차가 곧 올 때는 길게 두 번. (밀리초: 떨기, 쉬기, 떨기 …)
// 아이폰 사파리는 진동을 못 쓴다 — 소리와 알림만 간다.
export const BUZZ = {
  walk: [200],
  run: [200, 150, 200],
  sprint: [800],
  tight: [800],
  miss: [120, 100, 120, 100, 120],
  unlikely: [120, 100, 120, 100, 120],
  notice: [400, 200, 400], // 곧 내리세요 · 버스가 곧 와요
};

// 답에 맞는 진동. 정보가 없으면 null (떨지 않는다)
export function buzzFor(answer) {
  return BUZZ[answer?.answer] ?? null;
}
