// 달릴지 말지 (이슈 #14) — 답을 보여 주는 조각들
// 목적지 경로 카드(TripCard.jsx)가 쓴다. 계산은 서버(POST /api/run-or-not)가 하고, 여기서는 보여 주기만 한다.
// 글자의 짜임(굵은 제목 + 회색 한 줄)은 지도 앱들의 장소 카드를 참고했다. 색과 단추 모양은 이 화면의 것이다.
//
// 예전에는 이 파일에 "노선 하나의 정류소를 골라 출발"하는 카드가 있었다. 목적지 경로로 바뀌면서
// 정류소는 경로가 정하므로 그 카드는 뺐다. 답을 보여 주는 모양은 그대로다.

import { mySpeeds } from "./mypace.js";

// 서버가 주는 답의 이름 → 카드의 색(runornot.css)과 그림
// 그림은 한눈에 알아보게 하려는 것이고, 뜻은 글자에 있다. (그림은 기기마다 모양이 조금 다르다)
export const LOOK = {
  walk: { tone: "good", icon: "🚶" },
  run: { tone: "hurry", icon: "🏃" },
  sprint: { tone: "rush", icon: "💨" },
  tight: { tone: "rush", icon: "💨" },
  unlikely: { tone: "wait", icon: "🚌" },
  miss: { tone: "wait", icon: "🚌" },
  unknown: { tone: "plain", icon: "❔" },
  far: { tone: "plain", icon: "🗺️" },
};

// 갈 곳 이름이 이 글자 수보다 길면 큰 한마디 옆이 좁아 글자 사이에서 끊긴다("숭실대레지/던스홀앞"). 그때는 아래 줄에 쓴다
const GOTO_BESIDE = 11;

// 위치의 오차가 이보다 크면 답 아래에 알린다(m). 답이 틀릴 수 있어서 사용자가 알아야 한다.
const WARN_ACCURACY_M = 50;

// 답: 큰 한마디("뛰세요")와 그 아래의 한 줄("버스 3분 뒤 | 다음 버스 9분 뒤").
// 둘 다 서버가 만든 말이다. 소리로 읽는 말과 같은 말이 화면에 나온다.
// goTo: 큰 한마디 옆에 작게 적는, 지금 걸어갈 곳("숭실대입구역", "숭실대입구 정류장"). 없으면 적지 않는다.
export function Answer({ result, goTo = null }) {
  const a = result.answer;
  const look = LOOK[a.answer] ?? LOOK.unknown;
  return (
    // aria-live: 화면을 읽어 주는 도구도 답이 바뀐 것을 알린다
    <div className={`ron-answer ron-${look.tone}`} aria-live="assertive">
      <p className="ron-head">
        <span className="ron-icon" aria-hidden="true">
          {a.answer === "miss" && a.mode === "subway" ? "🚇" : look.icon}
        </span>
        <span className="ron-say">{a.headline ?? a.message /* 예전 서버는 headline을 주지 않는다 */}</span>
        {/* 갈 곳 이름만. 앞의 화살표는 뺐다 (2026-12-04 사용자). 이름이 길면 옆에 끼우지 않고 한마디 아래 한 줄로 */}
        {goTo && a.answer !== "far" && <span className={`ron-goto${goTo.length > GOTO_BESIDE ? " wide" : ""}`}>{goTo}</span>}
      </p>
      {a.detail?.length > 0 && <p className="ron-rest">{a.detail.join(" | ")}</p>}
      {/* 신호를 맞춰 고른 길(서버 runornot_api.greener)이면 문장으로 따로 한 줄 (2026-12-05 사용자: "🟢 신호 맞춘 길" 대신).
          지도의 걷는 길이 TMAP 길과 다를 수 있어서 알린다 */}
      {a.greenRoute && <p className="ron-rest">횡단보도 신호에 걸리지 않아요</p>}
      {/* 위치가 많이 틀리면 답도 틀린다. 이것만은 접어 두지 않는다. 정류소가 아주 멀 때는 뜻이 없으니 뺀다. */}
      {a.answer !== "far" && result.position.accuracy > WARN_ACCURACY_M && (
        <p className="ron-caution">내 위치가 정확하지 않아요 (약 {Math.round(result.position.accuracy)} m 오차)</p>
      )}
    </div>
  );
}

// "자세히" 안: 정류소까지 거리와, 버스가 오는 시간 대 걸어서·뛰어서·전속력으로 걸리는 시간. 숫자는 서버가 준 값 그대로다.
export function Facts({ result }) {
  const a = result.answer;
  if (!a.mySec) return null;
  // 버스가 오는 시간과 내가 걸리는 시간을 같은 눈금의 막대로 견준다. 막대가 버스 선 안에 들면 탄다.
  // 지금 답에 맞는 걸음(걸으세요 → 걷기, 뛰세요 → 뛰기, 전속력·빠듯 → 전속력)의 막대만 답의 색으로 칠한다.
  // 건물 나오는 시간: 보낸 값, 또는 서버가 걷는 길로 건물 안을 어림해 더한 값 (insideGuess)
  const exitSec = a.insideGuess ? a.exitSec : result.exitSec;
  const pace = a.answer === "walk" ? "walk" : a.answer === "run" ? "run" : ["sprint", "tight"].includes(a.answer) ? "sprint" : null;
  const tone = (LOOK[a.answer] ?? LOOK.unknown).tone;
  const bus = a.busEtaSec;
  const scale = Math.max(bus ?? 0, a.mySec.walk, a.mySec.run, a.mySec.sprint) * 1.08 || 1;
  const ratio = (s) => Math.min(1, Math.max(0, s) / scale);
  const pct = (s) => `${ratio(s) * 100}%`;
  // 막대마다 쓴 속도: 걸어 다니며 잰 내 속도(mypace.js), 아직 덜 쟀으면 기준 속도 (서버 runornot.SPEEDS_MPS와 같다)
  const my = mySpeeds();
  const mine = { walk: my.walk != null, run: my.run != null, sprint: my.run != null };
  const speeds = {
    walk: my.walk ?? BASE_MPS.walk,
    run: my.run ?? BASE_MPS.run,
    sprint: my.run != null ? Math.max(BASE_MPS.sprint, my.run * 1.25) : BASE_MPS.sprint,
  };
  const paces = [
    ["walk", "걷기"],
    ["run", "뛰기"],
    ["sprint", "전속력"],
  ];
  return (
    <div className={`ron-facts2 tone-${tone}`}>
      <p className="facts-stop">
        {a.stop?.name}
        {a.exit?.ref && ` ${a.exit.ref}번 출구`}까지 <b>{a.walkM} m</b>
        {exitSec > 0 && (
          <span className="facts-exit facts-exit-pill">
            <span aria-hidden="true">🏢</span> 건물 나오는 시간 <b>{exitSec}초</b>
          </span>
        )}
      </p>
      <div className="facts-bars">
        {bus != null && (
          // 막대 칸은 이름 칸(44px)과 간격(8px) 뒤에서 시작해 시간 칸(62px)과 간격 앞에서 끝난다. 그 안에서 버스 시간의 자리
          <div className="facts-bus" style={{ left: `calc(64px + (100% - 134px) * ${ratio(bus)})` }}>
            <span>{a.mode === "subway" ? "열차" : "버스"} {sec(bus)}</span>
          </div>
        )}
        {paces.map(([key, label]) => (
          <div key={key} className={`facts-row${key === pace ? " on" : ""}`}>
            <span className="facts-label" title={mine[key] ? "걸어 다니며 잰 내 속도" : "기준 속도 (아직 덜 쟀어요)"}>
              {label}
              <span className="facts-speed">{speeds[key].toFixed(1)} m/s</span>
            </span>
            <span className="facts-track">
              <span className="facts-fill" style={{ width: pct(a.mySec[key]) }} />
            </span>
            <span className="facts-time">{sec(a.mySec[key])}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

// 기준 속도(m/s). 서버 runornot.SPEEDS_MPS와 같다. 전속력은 내 뛰기의 1.25배 이상(runornot.MY_SPRINT_OVER_RUN)
const BASE_MPS = { walk: 1.2, run: 2.2, sprint: 3.5 };


// 초를 "2분 10초"처럼 쓴다.
function sec(value) {
  const s = Math.max(0, Math.round(value));
  if (s < 60) return `${s}초`;
  return s % 60 === 0 ? `${s / 60}분` : `${Math.floor(s / 60)}분 ${s % 60}초`;
}
