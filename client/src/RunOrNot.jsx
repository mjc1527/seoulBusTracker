import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ROUTE_ID } from "./api.js";
import {
  askRunOrNot,
  canLocate,
  fetchStops,
  findPlace,
  getPosition,
  loadPlaces,
  loadStopKey,
  measureExit,
  nearestStop,
  prepareToTell,
  savePlace,
  saveStopKey,
  stopKey,
  tell,
} from "./runornot.js";
import "./runornot.css";

// 달릴지 말지 (이슈 #14)
// 지도 아래쪽에 떠 있는 카드 하나다. 정류소를 골라 두고 "출발"을 누르면,
// 무엇을 해야 하는지("뛰세요")를 큰 글자·소리·알림으로 알려 준다.
// 글자의 짜임(굵은 제목 + 회색 한 줄)은 지도 앱들의 장소 카드를 참고했다. 색과 단추 모양은 이 화면의 것이다.
// 계산은 서버(POST /api/run-or-not)가 한다. 여기서는 묻고, 보여 주고, 건물 나오는 시간을 기억한다.
//
// 화면에는 핵심만 둔다: 정류소, 단추 하나, 답 한마디, 버스가 언제 오는지.
// 어떻게 계산했는지와 건물 나오는 시간은 "자세히"를 눌러야 보인다.

// 서버가 주는 답의 이름 → 카드의 색(runornot.css)과 그림
// 그림은 한눈에 알아보게 하려는 것이고, 뜻은 글자에 있다. (그림은 기기마다 모양이 조금 다르다)
const LOOK = {
  walk: { tone: "good", icon: "🚶" },
  run: { tone: "hurry", icon: "🏃" },
  sprint: { tone: "rush", icon: "💨" },
  tight: { tone: "rush", icon: "💨" },
  unlikely: { tone: "wait", icon: "🚌" },
  miss: { tone: "wait", icon: "🚌" },
  unknown: { tone: "plain", icon: "❔" },
  far: { tone: "plain", icon: "🗺️" },
};

const NEAREST = "__nearest__"; // 정류소 목록의 맨 위 "가장 가까운 정류소 찾기"

// 위치의 오차가 이보다 크면 답 아래에 알린다(m). 답이 틀릴 수 있어서 사용자가 알아야 한다.
const WARN_ACCURACY_M = 50;

// onPosition: 내 위치를 받을 때마다 부른다. 지도에 "내 위치" 점을 찍는 데 쓴다 (App.jsx).
export default function RunOrNot({ onPosition }) {
  // 정류소 목록은 거의 바뀌지 않으므로 한 번만 받는다.
  const stopsQuery = useQuery({
    queryKey: ["stops", ROUTE_ID],
    queryFn: () => fetchStops(ROUTE_ID),
    staleTime: Infinity,
    retry: 1,
  });
  const stops = stopsQuery.data?.stops ?? [];
  const routeName = stopsQuery.data?.routeName; // 사람들이 쓰는 노선 번호 ("753")
  const label = stopLabeler(stops);

  const [selected, setSelected] = useState(loadStopKey); // 고른 정류소 ("정류소ID:순번")
  const [busy, setBusy] = useState(false); // 묻는 중
  const [result, setResult] = useState(null); // { answer(서버의 답), position, exitSec, askedAt }
  const [error, setError] = useState(null);
  const [exitInput, setExitInput] = useState(""); // 건물 나오는 시간을 손으로 고칠 때의 입력
  const [exitNote, setExitNote] = useState(null); // "42초를 저장했습니다" 같은 안내
  const stopMeasureRef = useRef(() => {}); // 건물 나오는 시간 재기를 그만두는 함수
  const [showMore, setShowMore] = useState(false); // "자세히"를 펼쳤는가

  const stop = stops.find((s) => stopKey(s) === selected) ?? null;

  // 화면에서 사라질 때 위치 지켜보기를 끝낸다.
  useEffect(() => () => stopMeasureRef.current(), []);

  function choose(key) {
    setSelected(key);
    saveStopKey(key);
    setResult(null);
    setError(null);
  }

  // 지금 있는 곳에서 가장 가까운 정류소를 고른다.
  async function chooseNearest() {
    setError(null);
    try {
      const position = await getPosition();
      onPosition?.(position);
      const near = nearestStop(stops, position);
      if (near) choose(stopKey(near));
    } catch (e) {
      setError(e.message);
    }
  }

  function onPick(value) {
    if (value === NEAREST) chooseNearest();
    else choose(value);
  }

  async function depart() {
    if (!stop || busy) return;
    prepareToTell(); // 소리와 알림은 단추를 누른 순간에 준비해야 한다
    stopMeasureRef.current();
    setBusy(true);
    setError(null);
    setExitNote(null);
    const askedAt = Date.now();
    try {
      const position = await getPosition();
      onPosition?.(position);
      const place = findPlace(loadPlaces(), position); // 이 근처에서 저장해 둔 "건물 나오는 시간"
      const exitSec = place?.exitSec ?? 0;
      const answer = await askRunOrNot({ routeId: ROUTE_ID, stop, position, exitSec });
      setResult({ answer, position, exitSec, askedAt });
      setExitInput(String(exitSec));
      tell(answer.message);
      // 건물 밖으로 나올 때까지 걸린 시간을 재서, 다음에 여기서 출발할 때 쓴다.
      stopMeasureRef.current = measureExit(position, askedAt, (sec) => {
        savePlace(position, sec);
        setExitInput(String(Math.round(sec)));
        setExitNote(`건물 나오는 시간 ${Math.round(sec)}초를 이 장소에 저장했습니다.`);
      });
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  function saveExit() {
    const sec = Number(exitInput);
    if (!result || exitInput === "" || !Number.isFinite(sec) || sec < 0 || sec > 900) {
      setExitNote("0에서 900 사이의 초를 넣어 주세요.");
      return;
    }
    savePlace(result.position, sec);
    setExitNote(`${Math.round(sec)}초를 저장했습니다. 다음에 여기서 출발하면 더합니다.`);
  }

  function clearExit() {
    if (!result) return;
    savePlace(result.position, null);
    setExitInput("0");
    setExitNote("이 장소에 저장한 시간을 지웠습니다.");
  }

  const cannotAsk = !stop || busy || !canLocate();

  return (
    <section className="ron" aria-label="달릴지 말지">
      <div className="ron-where">
        {routeName && <span className="ron-route">{routeName}번</span>}
      <select
        className="ron-stop"
        aria-label="탈 정류소"
        value={selected ?? ""}
        onChange={(e) => onPick(e.target.value)}
        disabled={stops.length === 0}
      >
        <option value="" disabled>
          {stopsQuery.isPending ? "정류소를 불러오는 중…" : "탈 정류소를 고르세요"}
        </option>
        {canLocate() && <option value={NEAREST}>가장 가까운 정류소 찾기</option>}
        {stops.map((s) => (
          <option key={stopKey(s)} value={stopKey(s)}>
            {label(s)}
          </option>
        ))}
      </select>
      </div>

      {stopsQuery.error && <p className="ron-warn">정류소 목록을 받지 못했습니다. 잠시 뒤에 다시 열어 주세요.</p>}
      {!canLocate() && <p className="ron-warn">이 브라우저는 위치 기능을 쓸 수 없습니다.</p>}
      {error && <p className="ron-warn">{error}</p>}

      {result && <Answer result={result} />}

      {/* 단추 줄: 강조하는 단추는 하나뿐이다. 답이 나온 뒤에는 "다시 확인"으로 바뀌고 옆에 "자세히"가 생긴다. */}
      <div className="ron-actions">
        <button type="button" className="ron-pill ron-primary" onClick={depart} disabled={cannotAsk}>
          {busy ? "확인 중…" : result ? "다시 확인" : "출발"}
        </button>
        {result && (
          <button type="button" className="ron-pill" onClick={() => setShowMore(!showMore)} aria-expanded={showMore}>
            {showMore ? "접기" : "자세히"}
          </button>
        )}
      </div>

      {result && showMore && (
        <div className="ron-more">
          <Facts result={result} />
          <div className="ron-exit">
            <label htmlFor="ron-exit">여기서 건물을 나오는 데</label>
            <input
              id="ron-exit"
              type="number"
              min="0"
              max="900"
              inputMode="numeric"
              value={exitInput}
              onChange={(e) => setExitInput(e.target.value)}
            />
            <span>초</span>
            <button type="button" onClick={saveExit}>
              저장
            </button>
            <button type="button" onClick={clearExit}>
              지우기
            </button>
          </div>
          {exitNote && <p className="ron-note">{exitNote}</p>}
        </div>
      )}
    </section>
  );
}

// 답: 큰 한마디("뛰세요")와 그 아래의 한 줄("버스 3분 뒤 | 다음 버스 9분 뒤").
// 둘 다 서버가 만든 말이다. 소리로 읽는 말과 같은 말이 화면에 나온다.
function Answer({ result }) {
  const a = result.answer;
  const look = LOOK[a.answer] ?? LOOK.unknown;
  return (
    // aria-live: 화면을 읽어 주는 도구도 답이 바뀐 것을 알린다
    <div className={`ron-answer ron-${look.tone}`} aria-live="assertive">
      <p className="ron-head">
        <span className="ron-icon" aria-hidden="true">
          {look.icon}
        </span>
        {a.headline ?? a.message /* 예전 서버는 headline을 주지 않는다 */}
      </p>
      {a.detail?.length > 0 && <p className="ron-rest">{a.detail.join(" | ")}</p>}
      {/* 위치가 많이 틀리면 답도 틀린다. 이것만은 접어 두지 않는다. 정류소가 아주 멀 때는 뜻이 없으니 뺀다. */}
      {a.answer !== "far" && result.position.accuracy > WARN_ACCURACY_M && (
        <p className="ron-caution">내 위치가 정확하지 않아요 (약 {Math.round(result.position.accuracy)} m 오차)</p>
      )}
    </div>
  );
}

// "자세히" 안: 무엇으로 그렇게 답했는지. 숫자는 서버가 준 값 그대로다.
function Facts({ result }) {
  const a = result.answer;
  const rows = [];
  if (a.busEtaSec != null) rows.push(["버스", `${sec(a.busEtaSec)} 뒤 도착`]);
  if (a.nextBusSec != null) rows.push(["다음 버스", `${sec(a.nextBusSec)} 뒤`]);
  if (a.mySec) rows.push(["내가 걸리는 시간", `걸으면 ${sec(a.mySec.walk)} | 뛰면 ${sec(a.mySec.run)} | 전속력 ${sec(a.mySec.sprint)}`]);
  if (a.walkM != null) rows.push(["정류소까지", `${a.walkM} m`]);
  if (result.exitSec > 0) rows.push(["건물 나오는 시간", `${result.exitSec}초를 더함`]);

  // 답이 덜 정확할 수 있는 까닭. 화면의 핵심은 아니지만 숨기지는 않는다.
  const notes = [];
  if (a.walkSource === "straight") notes.push("걷는 길을 받지 못해 직선에 가까운 거리로 계산했습니다. 횡단보도에서 기다리는 시간이 빠져 있습니다.");
  if (a.unknownSignals > 0) notes.push(`신호를 알 수 없는 횡단보도 ${a.unknownSignals}곳에 ${a.unknownWaitSec}초를 더했습니다.`);
  if (a.busInLastSection) notes.push("버스가 바로 앞 정류소를 지났습니다. 도착 시간이 수십 초 달라질 수 있습니다.");

  return (
    <>
      <dl className="ron-facts">
        {rows.map(([name, value]) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {notes.map((note) => (
        <p key={note} className="ron-note">
          {note}
        </p>
      ))}
      <p className="ron-note">
        {a.stop?.name} | {new Date(result.askedAt).toLocaleTimeString("ko-KR")}에 확인
      </p>
    </>
  );
}

// 목록에 쓸 정류소의 이름을 만드는 함수를 돌려준다. "숭실대중문앞 (상도동 방면)"
// 이름과 방면이 같은 정류소가 둘 있으면(회차하는 곳에서 그렇다) 정류소 번호를 붙여 가린다.
// 정류소 번호는 정류소 표지판에 적혀 있어서, 서 있는 곳이 어느 쪽인지 보고 고를 수 있다.
function stopLabeler(stops) {
  const count = new Map();
  for (const s of stops) {
    const key = `${s.name}|${s.direction}`;
    count.set(key, (count.get(key) ?? 0) + 1);
  }
  return (s) => {
    const same = count.get(`${s.name}|${s.direction}`) > 1;
    return same ? `${s.name} (${s.direction} 방면, ${s.arsId})` : `${s.name} (${s.direction} 방면)`;
  };
}

// 초를 "2분 10초"처럼 쓴다.
function sec(value) {
  const s = Math.max(0, Math.round(value));
  if (s < 60) return `${s}초`;
  return s % 60 === 0 ? `${s / 60}분` : `${Math.floor(s / 60)}분 ${s % 60}초`;
}
