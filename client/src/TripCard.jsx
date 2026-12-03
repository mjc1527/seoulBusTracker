import { useEffect, useRef, useState } from "react";
import { Answer, Facts, LOOK } from "./RunOrNot.jsx";
import { placeIcon } from "./placeIcon.js";
import {
  askRunOrNot,
  canLocate,
  findPlace,
  getPosition,
  loadPlaces,
  measureExit,
  OUTSIDE_ACCURACY_M,
  OUTSIDE_MOVE_M,
  prepareToTell,
  savePlace,
  tell,
  watchPosition,
} from "./runornot.js";
import {
  ALIGHT_NOTICE_M,
  BOARDED_M,
  BUS_MPS,
  clockAfter,
  distanceTo,
  FRONTIER_REFRESH_MS,
  FRONTIER_ROUTES,
  fetchRide,
  RIDE_REFRESH_MS,
  GUIDE_MAX_MS,
  MAX_MAP_ROUTES,
  minutes,
  planTrip,
  refreshFrontier,
  searchPlaces,
  SpeechRecognizer,
  REPLAN_COOLDOWN_MS,
  STOP_REACHED_M,
  SUBWAY_BOARDED_M,
  SUBWAY_BOARD_AFTER_MS,
  SUBWAY_MPS,
  SUBWAY_NOTICE_SEC,
  SUBWAY_STATION_M,
  askRunOrNotSubway,
  fetchSubwayRide,
  isSubway,
  lineColor,
  rideName,
  shortName,
  vehicleWord,
} from "./trip.js";
import "./runornot.css";
import {
  MAX_FAVORITES,
  canLockScreen,
  disableLockScreen,
  enableLockScreen,
  favLabel,
  isFavorite,
  loadFavorites,
  lockScreenOn,
  removeFavorite,
  showLockScreen,
  takeFavParam,
  toggleFavorite,
} from "./favorites.js";
import "./favorites.css";

// 목적지 경로 카드. 지도 아래쪽에 떠 있다.
//   1) 목적지를 이름으로 찾는다
//   2) 서버가 경로 후보를 "지금 출발하면 언제 도착하나" 순서로 줄 세운다 (실시간 도착과 달릴지 말지로)
//   3) 고르지 않아도 1등 경로의 정류소에서 바로 안내한다. 그 정류소에서 탈 수 있는 버스들을 목적지에 닿는 순서로
//      늘어놓은 "프런티어"의 맨 앞 버스를 타라고 하고, 놓치면 탈 다음 버스도 같이 알려 준다
//   4) 정류소로 가는 동안·기다리는 동안 30초마다 프런티어를 다시 구한다. 맨 앞 버스를 놓치면 그때 경로를 새로 찾아
//      (다른 정류소가 더 빠를 수 있다) 새 1등으로 안내한다. 새로 찾지 못하면(잦은 호출 제한) 이 정류소의 다음 버스가 맨 앞으로
//      올라오고, 누르지 않아도 소리로 알린다. 버스에 타서 정류소를 떠나면 그만 구한다
//   5) 버스를 타고 가다 내릴 정류소에 가까워지면, 누르지 않아도 "곧 내리세요"와 갈아탈 버스의 걸으세요/뛰세요를 소리로 알린다
//      휴대폰 화면이 켜져 있어야 한다. 화면이 꺼지거나 다른 앱으로 가면 브라우저가 위치와 소리를 멈춘다.
//   다른 정류소에서 타는 경로는 "다른 경로"에 접어 두고, 누르면 그 경로로 바꿔 안내한다 (그때는 프런티어 없이 그 경로만)
//
// onPosition: 내 위치를 받을 때마다 부른다 (지도의 파란 점).
// onTripChange({ dest, candidates, chosen, legs, targetVehId, backupVehIds, missedVehIds, overlay, crossings, building, active }):
//   crossings는 가는 길목의 횡단보도 표시들(서버의 walkroute.crossing_mark), building은 처음에 건물 안이면 내 자리의 건물 표시다.
//   지도가 그릴 것이 바뀔 때 부른다. missedVehIds는 지금 가도 못 타는 버스들이다(흐리게. 카드에는 "놓친 버스").
//   legs는 지금 안내하는 경로의 구간들, targetVehId는 지금 타라고 한 버스의 차량 ID(지도에서 눈에 띄게 한다),
//   backupVehIds는 놓치면 탈 버스들의 차량 ID다(덜 눈에 띄게 한다).
const SWIPE_PX = 50; // 이만큼 넘게 아래(위)로 쓸면 카드를 접는다(편다)
const FLASH_MS = 5000; // "경로가 바뀌었어요"를 띄워 두는 시간

export default function TripCard({ onPosition, onTripChange }) {
  const [word, setWord] = useState("");
  const [places, setPlaces] = useState(null); // 찾은 장소들. 아직 안 찾았으면 null
  const [dest, setDest] = useState(null); // 고른 목적지 { name, lat, lng }
  const [plan, setPlan] = useState(null); // { candidates, plannedAt(ms) }
  const [chosen, setChosen] = useState(null); // "다른 경로"에서 고른 후보의 번호. 프런티어로 안내할 때는 null
  const [guide, setGuide] = useState(null); // 지금 안내하는 경로 (후보 또는 프런티어의 버스 하나. 모양은 같다)
  const [front, setFront] = useState(null); // { stop, options, at(ms) } 1등 경로의 정류소의 프런티어. 없으면 null
  const [ride, setRide] = useState(null); // 안내 중 { legIndex, answer, position, exitSec, askedAt, done }
  const [busy, setBusyState] = useState(null); // 하는 중인 일의 이름. "찾는 중…" 등
  const [error, setError] = useState(null);
  const [note, setNote] = useState(null); // 건물 나오는 시간 저장 같은 안내
  const [showMore, setShowMore] = useState(false);
  const [showOthers, setShowOthers] = useState(false); // "다른 경로"를 펼쳤는가
  const stopMeasureRef = useRef(() => {});
  const noticedRef = useRef(new Set()); // 이미 "곧 내리세요"를 알린 구간 번호
  const lastPosRef = useRef(null); // 마지막으로 받은 내 위치
  const nearStopRef = useRef(false); // 첫 정류소에 닿았는가
  const boardedRef = useRef(false); // 첫 정류소에 닿은 뒤 멀어졌는가 (= 버스를 탔다)
  const onBoardRef = useRef(null); // onBoard와 같다. 위치를 받는 함수가 지금 값을 보도록 ref에도 둔다
  const lastReplanRef = useRef(0); // 마지막으로 저절로 새로 찾은 시각(ms)
  const guideStartRef = useRef(0); // 안내를 시작한(또는 ↻를 누른) 시각(ms). GUIDE_MAX_MS가 지나면 멈춘다
  const [paused, setPaused] = useState(false); // 오래 켜 두어서 다시 구하기를 멈췄는가
  // 휴대폰에서 카드를 아래로 쓸면 답 상자(빨강·초록 판)만 남기고 접는다. 위로 쓸거나 손잡이·답 상자를 누르면 다시 편다
  const [mini, setMini] = useState(false);
  const swipeRef = useRef(null); // { y, top } 손가락을 댄 자리와 그때 카드가 넘어가 있던 정도
  function onTouchStart(e) {
    swipeRef.current = { y: e.touches[0].clientY, top: e.currentTarget.scrollTop };
  }
  function onTouchEnd(e) {
    const s = swipeRef.current;
    swipeRef.current = null;
    if (!s || !ride) return;
    const dy = e.changedTouches[0].clientY - s.y;
    // 카드 안을 넘겨 보는 중(맨 위가 아니다)이면 접지 않는다. 그때의 아래로 쓸기는 카드 안 내용을 올리는 것이다
    if (!mini && dy > SWIPE_PX && s.top <= 0) setMini(true);
    else if (mini && dy < -SWIPE_PX) setMini(false);
  }
  // 손잡이 끌기: 손가락을 따라 카드가 내려가고(올라가고), 놓았을 때 많이 끌었으면 접는다(편다). 그냥 누르면 접고 편다.
  // 카드 안의 스크롤과 겹치지 않게 손잡이 띠에서만 받는다 (theme.css의 .trip-grip: touch-action none)
  const dragRef = useRef(null); // { y, moved }
  const [dragY, setDragY] = useState(0);
  function onGripDown(e) {
    dragRef.current = { y: e.clientY, moved: false };
    e.currentTarget.setPointerCapture?.(e.pointerId);
  }
  function onGripMove(e) {
    const d = dragRef.current;
    if (!d) return;
    const dy = e.clientY - d.y;
    if (Math.abs(dy) > 4) d.moved = true;
    setDragY(mini ? Math.min(0, dy) : Math.max(0, dy));
  }
  function onGripUp(e) {
    const d = dragRef.current;
    dragRef.current = null;
    setDragY(0);
    if (!d) return;
    const dy = e.clientY - d.y;
    if (!d.moved) setMini(!mini);
    else if (!mini && dy > SWIPE_PX) setMini(true);
    else if (mini && dy < -SWIPE_PX) setMini(false);
  }
  // 저절로 경로나 탈 버스가 바뀌었을 때 카드 위에 잠깐(FLASH_MS) 띄우는 한 줄. { text, at }
  const [flash, setFlash] = useState(null);

  // 즐겨찾기 목적지 (최대 3개, favorites.js). 첫 화면에 카드로, 도착 줄의 별로 넣고 뺀다. 잠금화면 알림에서 바로 연다.
  const [favs, setFavs] = useState(loadFavorites);
  const [editFavs, setEditFavs] = useState(false);
  const [lockOn, setLockOn] = useState(lockScreenOn);
  const goFavRef = useRef(null);
  goFavRef.current = (n) => {
    const f = loadFavorites()[n - 1];
    if (!f) return;
    reset();
    choosePlace(f);
  };
  useEffect(() => {
    showLockScreen(loadFavorites()).catch(() => {}); // 켜 두었으면 앱을 열 때마다 알림을 다시 띄운다
    const n = takeFavParam(); // 잠금화면 알림으로 열렸다: /?fav=N
    if (n) goFavRef.current(n);
    if (!("serviceWorker" in navigator)) return;
    const onMessage = (e) => e.data?.type === "ron-fav" && goFavRef.current(e.data.fav); // 이미 열려 있을 때
    navigator.serviceWorker.addEventListener("message", onMessage);
    return () => navigator.serviceWorker.removeEventListener("message", onMessage);
  }, []);
  function changeFavs(next) {
    setFavs(next);
    if (!next.length) setEditFavs(false);
    showLockScreen(next).catch(() => {});
  }
  function starDest() {
    const next = toggleFavorite(favs, dest);
    if (next == null) setFlash({ text: `즐겨찾기는 ${MAX_FAVORITES}개까지예요. 첫 화면에서 하나를 빼 주세요.`, at: Date.now() });
    else changeFavs(next);
  }
  async function toggleLock() {
    if (lockOn) {
      await disableLockScreen();
      setLockOn(false);
      return;
    }
    const ok = await enableLockScreen(favs).catch(() => false);
    setLockOn(ok);
    if (!ok) setFlash({ text: "알림을 허락해야 잠금화면에 띄울 수 있어요.", at: Date.now() });
  }
  useEffect(() => {
    if (!flash) return;
    const timer = setTimeout(() => setFlash(null), FLASH_MS);
    return () => clearTimeout(timer);
  }, [flash]);
  // 버스를 탔다: { legIndex, vehId }. 탄 뒤에는 지도에 버스를 띄우지 않고 경유 정류소와 도착 시각을 보여 준다.
  const [onBoard, setOnBoard] = useState(null);
  const [rideStops, setRideStops] = useState(null); // { alightSeq, stops, at } 경유 정류소
  // 건물 표시: 안내를 처음 시작할 때 내 위치가 건물 안이면 { lat, lng, accuracy, exitSec }. 밖으로 나오면 null
  const [building, setBuilding] = useState(null);
  const buildingRef = useRef(null);
  buildingRef.current = building;
  // 30초마다 도는 다시 구하기는 시작할 때의 함수를 계속 쓴다. 그 안에서 busy를 보면 오래된 값이라, 언제나 지금 값을 보도록 ref에 둔다.
  const busyRef = useRef(null);
  // 안내 한 번마다 번호를 붙인다. 끝내기(✕)·새로 찾기·다른 경로로 바꾸면 번호가 바뀐다.
  // 기다리던 답(경로·프런티어·달릴지 말지)이 늦게 오면, 그사이 번호가 바뀌었으면 버린다. 끝낸 안내가 화면에 다시 살아나지 않게.
  const sessionRef = useRef(0);
  const stale = (s) => s !== sessionRef.current;
  function setBusy(value) {
    busyRef.current = value;
    setBusyState(value);
  }

  const candidates = plan?.candidates ?? [];

  // 지금 타라고 한 버스. 프런티어로 안내 중이면 맨 앞 버스, 아니면 달릴지 말지 답의 버스
  // (탈 수 있다는 답이면 이번 버스, 놓친다는 답이면 다음 버스). 다 내렸으면 없다.
  const riding = ride != null && !ride.done && onBoard != null && onBoard.legIndex === ride.legIndex;
  const targetVehId = !ride || ride.done || riding
    ? null
    : front && ride.legIndex === 0
      ? guide?.vehId ?? null
      : CATCH.has(ride.answer?.answer)
        ? ride.answer?.busVehId ?? null
        : ride.answer?.nextBusVehId ?? null;
  // 놓치면 탈 버스들. 프런티어면 그다음 두 대, 아니면 이번 버스를 탈 때의 다음 버스. 지도에서 덜 화려하게 표시한다.
  const backupVehIds = !ride || ride.done || riding
    ? []
    : front && ride.legIndex === 0
      ? front.options.slice(1, 3).map((o) => o.vehId)
      : CATCH.has(ride.answer?.answer) && ride.answer?.nextBusVehId
        ? [ride.answer.nextBusVehId]
        : [];
  const backupKey = backupVehIds.join(",");
  // 못 타는 버스: 정류소에 오고 있지만 지금 가도 늦는 버스. 카드에 "놓친 버스"로 알리고 지도에서 흐리게 그린다.
  //   프런티어면 서버가 준 missed, 아니면 달릴지 말지가 놓친다고 한 이번 버스
  const missed = !ride || ride.done || riding
    ? []
    : front && ride.legIndex === 0
      ? front.missed ?? []
      : !CATCH.has(ride.answer?.answer) && ride.answer?.busVehId
        ? [{
            vehId: ride.answer.busVehId,
            routeName: guide?.legs[ride.legIndex]?.routeName,
            mode: guide?.legs[ride.legIndex]?.mode,
            toward: ride.answer.toward ?? guide?.legs[ride.legIndex]?.toward,
            busEtaSec: ride.answer.busEtaSec,
          }]
        : [];
  const missedVehIds = missed.map((m) => m.vehId);
  const missedKey = missedVehIds.join(",");
  const targetRef = useRef(targetVehId); // 탔다고 알아챈 순간, 그때 타라고 한 버스를 탄 버스로 본다
  targetRef.current = targetVehId;
  // 탈 차가 오기로 한 시각(ms). 지하철은 땅속에서 위치가 안 바뀌어, 역에 닿았고 이 시각이 지나면 탄 것으로 본다
  const targetEtaAt = !targetVehId
    ? null
    : front && ride.legIndex === 0
      ? (guide?.busEtaSec != null ? front.at + guide.busEtaSec * 1000 : null)
      : (() => {
          const sec = CATCH.has(ride.answer?.answer) ? ride.answer?.busEtaSec : ride.answer?.nextBusSec;
          return sec != null ? ride.askedAt + sec * 1000 : null;
        })();
  const targetEtaRef = useRef(targetEtaAt);
  targetEtaRef.current = targetEtaAt;

  // 지도에 버스를 띄울 노선 (호출을 아끼려고 꼭 필요한 것만): 지금 타라고 한 노선, 갈아탈 다음 노선, 다음 버스의 노선
  const mapRouteIds = (() => {
    if (!ride || ride.done || !guide) return null;
    if (riding) return []; // 탄 뒤에는 버스를 띄우지 않는다 (호출을 아낀다). 갈아탈 때 다시 띄운다
    const ids = [guide.legs[ride.legIndex]?.routeId, guide.legs[ride.legIndex + 1]?.routeId];
    if (front && ride.legIndex === 0) {
      ids.push(...front.options.slice(1, 3).map((o) => o.legs[0].routeId));
      ids.push(...(front.missed ?? []).slice(0, 2).map((m) => m.routeId)); // 카드의 "놓친 버스"도 지도에 보이게
    }
    return [...new Set(ids.filter(Boolean))].slice(0, MAX_MAP_ROUTES);
  })();
  const mapRoutesKey = (mapRouteIds ?? []).join(",");

  // 지도에 덧그릴 것: 버스가 지금 있는 곳에서 탈 정류소까지 오는 길. 탈 버스(target)와 놓치면 탈 버스(backup)
  // (놓치면 탈 버스가 정류소에서 목적지 쪽으로 가는 길은 그리지 않는다. 놓치면 그 버스가 맨 앞으로 올라와 그때 그려진다)
  const overlay = (() => {
    if (!ride || ride.done || !guide || riding) return null;
    const legOf = (c, i) => c.legs[i];
    const approaches = [];
    const here = legOf(guide, ride.legIndex);
    if (targetVehId) approaches.push({ vehId: targetVehId, routeId: here.routeId, stop: here.board, kind: "target" });
    if (front && ride.legIndex === 0) {
      for (const o of front.options.slice(1, 3)) {
        approaches.push({ vehId: o.vehId, routeId: o.legs[0].routeId, stop: o.legs[0].board, kind: "backup" });
      }
    } else {
      for (const v of backupVehIds) approaches.push({ vehId: v, routeId: here.routeId, stop: here.board, kind: "backup" });
    }
    return { approaches };
  })();
  const overlayKey = JSON.stringify(overlay);

  // 가는 길목의 횡단보도 표시 (지도의 아이콘). 지금 걷는 길과 앞으로 걸을 길만:
  //   첫 정류소까지(첫 구간을 타기 전), 갈아타러 걷는 길(지금 구간부터), 마지막 정류소 → 목적지.
  //   첫 길은 달릴지 말지 답(서버 build_answer)의 crossings, 나머지는 경로 계산(trip.plan)이 미리 구해 둔 것이다.
  const walkMarks = (() => {
    if (!ride || ride.done || !guide) return [];
    const out = [];
    if (ride.legIndex === 0) out.push(...(ride.answer?.crossings ?? guide.first?.crossings ?? []));
    guide.legs.forEach((l, j) => {
      if (j < 1 || j < ride.legIndex) return;
      out.push(...((j === ride.legIndex ? ride.answer?.crossings : null) ?? l.walkCrossings ?? []));
    });
    out.push(...(guide.endCrossings ?? []));
    return out;
  })();
  const marksKey = walkMarks.map((m) => `${m.lat},${m.lng},${m.kind},${m.source}`).join("|");

  // 걸어갈 길의 선들 (지도의 회색 선). 횡단보도 표시와 같은 구간들: 첫 정류소까지, 갈아타러 걷는 길, 마지막 → 목적지.
  // 첫 길은 달릴지 말지 답의 walkPath(지금 위치에서 다시 구한 것), 나머지는 경로 계산이 미리 구해 둔 것이다.
  const walkLines = (() => {
    if (!ride || ride.done || !guide) return [];
    const out = [];
    if (ride.legIndex === 0) out.push(ride.answer?.walkPath ?? guide.first?.walkPath);
    guide.legs.forEach((l, j) => {
      if (j < 1 || j < ride.legIndex) return;
      out.push((j === ride.legIndex ? ride.answer?.walkPath : null) ?? l.walkPath);
    });
    out.push(guide.endPath);
    return out.filter((p) => Array.isArray(p) && p.length >= 2);
  })();
  const linesKey = walkLines.map((p) => `${p.length}:${p[0]}:${p[p.length - 1]}`).join("|");

  // 지도에 알린다.
  useEffect(() => {
    onTripChange?.({
      dest,
      candidates,
      chosen,
      legs: guide?.legs ?? null,
      targetVehId,
      backupVehIds,
      missedVehIds,
      overlay,
      crossings: walkMarks,
      walkLines,
      building,
      mapRouteIds,
      paused,
      active: ride != null,
      showAll: showMore, // 자세히 보기를 펼치면 지도에 숨겨 둔 버스도 보여 준다
      cardFolded: mini && ride != null, // 카드를 접었는가. 접고 펼 때 지도를 카드가 가리지 않는 곳에 다시 맞춘다
    });
    // onTripChange는 App이 매번 새로 만드는 함수라 넣지 않는다. 값이 바뀔 때만 알린다.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dest, plan, chosen, guide, targetVehId, backupKey, missedKey, overlayKey, mapRoutesKey, paused, ride != null, showMore,
      marksKey, linesKey, building, mini]);

  useEffect(() => () => stopMeasureRef.current(), []);

  // 안내 중: 위치를 계속 보다가 내릴 정류소에 가까워지면 저절로 알린다.
  const rideRef = useRef(ride);
  rideRef.current = ride;

  // 위치 오차가 작아도 건물 안일 수 있다 (2026-12-03 화면). 서버가 "걷는 길이 내 자리에서 멀리 시작한다"로 건물 안을
  // 어림하면(answer.insideGuess) 내 자리에 건물 아이콘을 둔다. 새 답이 길 위라고 하면(어림하지 않았으면) 치운다.
  const rideAnswer = ride?.legIndex === 0 ? ride.answer : null;
  useEffect(() => {
    const r = rideRef.current;
    if (!rideAnswer || !r?.position) return;
    const b = buildingRef.current;
    if (rideAnswer.insideGuess && !b) {
      setBuilding({
        lat: r.position.lat,
        lng: r.position.lng,
        accuracy: Math.round(r.position.accuracy ?? 0),
        exitSec: null,
        guessSec: rideAnswer.exitSec ?? INSIDE_GUESS_SEC,
        byRoute: true, // 걷는 길로 어림한 건물: 나온 것도 다음 답(insideGuess가 꺼짐)으로 안다
      });
    } else if (!rideAnswer.insideGuess && b?.byRoute) {
      setBuilding(null);
    }
  }, [rideAnswer]);
  const guideRef = useRef(guide);
  guideRef.current = guide;
  const frontRef = useRef(front);
  frontRef.current = front;
  const active = ride != null && !ride.done;
  useEffect(() => {
    if (!active) return;
    return watchPosition((p) => {
      lastPosRef.current = p;
      onPosition?.(p);
      approach(p);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active]);

  // 프런티어로 안내하는 동안(첫 버스를 타기 전) 30초마다 다시 구한다. 호출을 아끼려고
  //   탭(휴대폰 화면)이 안 보이면 건너뛰고, 다시 보이면 바로 한 번 구한다. (화면이 꺼지면 어차피 소리도 안 난다)
  //   안내를 시작하고 GUIDE_MAX_MS가 지나면 멈추고 ↻를 누르라고 한다. 켜 두고 잊은 화면이 하루 한도를 쓰지 않게.
  const waiting = active && front != null && ride.legIndex === 0 && !paused;
  useEffect(() => {
    if (!waiting) return;
    const tick = () => {
      if (boardedRef.current || document.hidden) return;
      // 지하철: 역에 닿았고 탈 열차가 올 때가 지났으면 탄 것이다. 다시 구하면 떠난 열차가 빠져 "놓쳤습니다"라고 하게 된다
      if (isSubway(guideRef.current?.legs[0]) && nearStopRef.current && targetEtaRef.current != null
          && Date.now() > targetEtaRef.current) {
        boardNow(0);
        return;
      }
      if (Date.now() - guideStartRef.current > GUIDE_MAX_MS) {
        setPaused(true);
        return;
      }
      updateFront(false).then((lead) => {
        if (lead) replan(dest, lead); // 맨 앞 버스를 놓쳤거나 이 정류소에 탈 버스가 없다
      });
    };
    const timer = setInterval(tick, FRONTIER_REFRESH_MS);
    const onShow = () => {
      if (!document.hidden) tick();
    };
    document.addEventListener("visibilitychange", onShow);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onShow);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [waiting]);

  useEffect(() => {
    if (!riding || !guide || !onBoard.vehId) {
      setRideStops(null);
      return;
    }
    const leg = guide.legs[onBoard.legIndex];
    let stopped = false;
    const load = () => {
      if (document.hidden) return;
      (isSubway(leg)
        ? fetchSubwayRide({ leg, trainNo: onBoard.vehId, sinceBoardSec: (Date.now() - onBoard.at) / 1000 })
        : fetchRide({ routeId: leg.routeId, vehId: onBoard.vehId, boardSeq: leg.board.seq, alightId: leg.alight.id }))
        .then((data) => {
          if (!stopped) setRideStops({ ...data, at: Date.now() });
        })
        .catch(() => {}); // 못 받으면 지난 값을 그대로 둔다
    };
    load();
    const timer = setInterval(load, RIDE_REFRESH_MS);
    document.addEventListener("visibilitychange", load);
    return () => {
      stopped = true;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", load);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [riding, onBoard?.vehId, onBoard?.legIndex]);

  // 지하철: 땅속에서는 위치가 거의 안 바뀐다. 그래서
  //   탔는지 — 역에 닿았고(SUBWAY_STATION_M 안) 탈 열차가 오기로 한 때에서 SUBWAY_BOARD_AFTER_MS가 지나면 탄 것으로 본다.
  //   내릴 때 — 탄 뒤에는 내릴 역에 닿을 시간(경유 역의 시간, 없으면 경로의 타는 시간) SUBWAY_NOTICE_SEC 전에 알린다.
  // 위치로 알아채는 것(approach)도 그대로 둔다. 먼저 일어나는 쪽이 한다.
  const subwayWaiting = active && !riding && isSubway(guide?.legs[ride?.legIndex]);
  useEffect(() => {
    if (!subwayWaiting) return;
    const timer = setInterval(() => {
      const i = rideRef.current?.legIndex;
      const at = targetEtaRef.current;
      if (i == null || onBoardRef.current?.legIndex === i) return;
      if (nearStopRef.current && at != null && Date.now() > at + SUBWAY_BOARD_AFTER_MS) boardNow(i);
    }, 5000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [subwayWaiting]);

  useEffect(() => {
    if (!riding || !guide) return;
    const i = onBoard.legIndex;
    const leg = guide.legs[i];
    if (!isSubway(leg) || noticedRef.current.has(i)) return;
    const last = rideStops?.stops?.[rideStops.stops.length - 1];
    let leftMs;
    if (last?.etaSec != null) leftMs = rideStops.at + last.etaSec * 1000 - Date.now();
    else if (leg.alightInSec != null && leg.boardInSec != null) leftMs = onBoard.at + (leg.alightInSec - leg.boardInSec) * 1000 - Date.now();
    else return;
    const timer = setTimeout(() => noticeAlight(i, SUBWAY_NOTICE_SEC), Math.max(0, leftMs - SUBWAY_NOTICE_SEC * 1000));
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [riding, onBoard?.legIndex, rideStops]);

  // 말로 찾기: 마이크 단추를 누르면 듣고, 들은 말로 바로 찾는다
  const [listening, setListening] = useState(false);
  function listen() {
    if (!SpeechRecognizer || listening) return;
    const r = new SpeechRecognizer();
    r.lang = "ko-KR";
    r.interimResults = false;
    r.maxAlternatives = 1;
    r.onresult = (e) => {
      const text = (e.results?.[0]?.[0]?.transcript ?? "").replace(/[.?!]$/, "").trim();
      if (text) {
        setWord(text);
        find(text);
      }
    };
    r.onerror = () => setListening(false);
    r.onend = () => setListening(false);
    setListening(true);
    try {
      r.start();
    } catch {
      setListening(false);
    }
  }

  async function find(said) {
    const w = (said ?? word).trim();
    if (!w || busy) return;
    setBusy("찾는 중…");
    setError(null);
    try {
      setPlaces(await searchPlaces(w));
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(null);
    }
  }

  // 목적지를 고르면 바로 경로를 찾고 안내한다.
  async function choosePlace(place) {
    prepareToTell(); // 소리는 사용자가 누른 순간에 준비해야 한다. 경로를 찾은 뒤 바로 안내하므로 여기서 한다
    setDest(place);
    setPlaces(null);
    await replan(place);
  }

  // lead: 안내를 시작할 때 소리 맨 앞에 붙일 말 (저절로 새로 찾을 때 "750A번 버스는 놓쳤습니다.")
  async function replan(target = dest, lead = "") {
    if (!target || busyRef.current) return;
    setBusy("경로를 찾는 중…");
    setError(null);
    endRide();
    const s = sessionRef.current;
    try {
      const position = await getPosition();
      if (stale(s)) return;
      lastPosRef.current = position;
      onPosition?.(position);
      const exitSec = exitFor(position);
      const data = await planTrip(position, target, exitSec);
      if (stale(s)) return;
      setPlan({ candidates: data.candidates, plannedAt: Date.now() });
      if (data.walkSec != null) {
        // 목적지가 가깝다. 버스를 찾지 않는다
        const say = `목적지가 가까워요. 걸어서 약 ${minutes(data.walkSec)} 걸려요.`;
        setNote(say);
        tell(say);
        return;
      }
      if (data.candidates.length === 0) {
        setError("버스로 가는 경로를 찾지 못했어요.");
        return;
      }
      if (data.frontier?.options?.length > 0) {
        // 1등 경로의 정류소에서, 목적지에 가장 빨리 닿는 버스부터 안내한다.
        const f = { ...data.frontier, at: Date.now() }; // { stop, options, missed, at }
        setFront(f);
        startFront(f, position, exitSec, null, lead);
      } else {
        // 프런티어가 없다(1등 경로의 정류소에 지금 탈 수 있는 버스가 없다). 1등 후보 하나로 프런티어를 다시 구해 본다.
        const best = Math.max(0, data.candidates.findIndex((c) => c.totalSec != null));
        setChosen(best);
        const ok = await startFrontFor(data.candidates[best], position, lead);
        if (!ok && !stale(s)) await startRide(data.candidates[best], position);
      }
    } catch (e) {
      if (!stale(s)) setError(e.message);
    } finally {
      if (!stale(s)) setBusy(null);
    }
  }

  function reset() {
    endRide();
    setBusy(null); // 기다리던 일이 있어도 끝낸다. 늦게 온 답은 번호가 달라 버려진다
    setDest(null);
    setPlan(null);
    setPlaces(null);
    setError(null);
  }

  function endRide() {
    sessionRef.current += 1;
    stopMeasureRef.current();
    noticedRef.current = new Set();
    nearStopRef.current = false;
    boardedRef.current = false;
    setRide(null);
    setGuide(null);
    setFront(null);
    setChosen(null);
    setShowMore(false);
    setShowOthers(false);
    setNote(null);
    setPaused(false);
    onBoardRef.current = null;
    setOnBoard(null);
    setRideStops(null);
    setBuilding(null);
    setMini(false);
  }

  // 안내를 처음 시작할 때 내 위치가 건물 안인지 본다. 건물 안 = 위치 오차가 크다(GPS가 잘 안 잡힌다), 또는 이 장소에
  // 잰 "건물 나오는 시간"이 있다. 그러면 지도의 내 자리에 건물 아이콘을 두고, 누르면 나오는 시간을 보여 준다.
  function startBuilding(position) {
    const place = findPlace(loadPlaces(), position);
    const inside = (position.accuracy ?? 0) > OUTSIDE_ACCURACY_M || (place?.exitSec ?? 0) > 0;
    setBuilding(
      inside
        ? {
            lat: position.lat,
            lng: position.lng,
            accuracy: Math.round(position.accuracy ?? 0),
            exitSec: place?.exitSec ?? null,
            guessSec: place ? null : INSIDE_GUESS_SEC, // 아직 잰 적 없는 건물: 어림한 나오는 시간 (exitFor)
          }
        : null
    );
  }

  // 프런티어의 맨 앞 버스로 안내한다. before는 바로 전까지 맨 앞이던 버스(처음이면 null)다.
  // 맨 앞이 바뀌었거나 처음이면 소리로 알리고 true를 돌려준다.
  function startFront(f, position, exitSec, before, lead = "") {
    const head = f.options[0];
    const next = f.options[1];
    const answer = frontAnswer(head, next);
    setGuide(head);
    setRide({ legIndex: 0, answer, position, exitSec, askedAt: Date.now(), done: false });
    const name = (o) => rideName({ ...o.legs[0], toward: o.toward ?? o.legs[0].toward });
    let say;
    if (!before) {
      guideStartRef.current = Date.now();
      setPaused(false);
      say = `${lead ? lead + " " : ""}${f.stop.name}에서 ${name(head)}를 타세요. ${answer.message}`;
      // 건물 나오는 시간은 처음 안내할 때만 잰다.
      stopMeasureRef.current();
      const askedAt = Date.now();
      stopMeasureRef.current = measureExit(position, askedAt, (sec) => {
        savePlace(position, sec);
        setNote(`건물 나오는 시간 ${Math.round(sec)}초를 이 장소에 저장했습니다.`);
        setBuilding(null);
        setRide((r) => (r ? { ...r, exitSec: 0 } : r)); // 밖으로 나왔다. 다시 구할 때 나오는 시간을 더하지 않는다
      });
      startBuilding(position);
    } else if (!f.options.some((o) => o.vehId === before.vehId)) {
      say = `${name(before)}는 놓쳤습니다. ${name(head)}를 타세요. ${answer.message}`;
    } else if (head.vehId !== before.vehId) {
      say = `${name(head)}가 더 빨리 갑니다. ${name(head)}를 타세요. ${answer.message}`;
    }
    if (say) tell(say);
    // 사용자가 누르지 않았는데 바뀌었으면 화면에도 잠깐 알린다.
    // lead가 있으면 저절로 경로를 새로 찾은 것이고(맨 앞 버스를 놓쳤다 등), before가 있으면 같은 정류소에서 탈 버스가 바뀐 것이다.
    if (!before && lead) setFlash({ text: "경로가 바뀌었어요.", at: Date.now() });
    else if (before && say) setFlash({ text: "탈 버스가 바뀌었어요.", at: Date.now() });
    return Boolean(say);
  }

  // 프런티어를 다시 구한다. fresh가 참이면 지금 위치를 새로 받는다(다시 확인), 아니면 마지막으로 받은 위치를 쓴다.
  async function updateFront(fresh) {
    const f = frontRef.current;
    const r = rideRef.current;
    if (!f || !r || r.legIndex !== 0 || !dest) return;
    const s = sessionRef.current;
    try {
      let position = lastPosRef.current;
      if (fresh || !position) {
        position = await getPosition();
        if (stale(s)) return null;
        lastPosRef.current = position;
        onPosition?.(position);
      }
      // 맨 앞과 다음 버스 두 대가 쓰는 후보만 돌려보낸다(많아야 FRONTIER_ROUTES개). 묻는 노선이 적을수록 도착 예측 호출이 준다.
      // 그 밖의 노선은 다시 구할 때 보지 않는다. 맨 앞을 놓치면 경로를 새로 찾으므로 그때 다시 들어온다.
      const sent = [];
      const key = (legs) => legs.map((l) => `${l.routeId}:${l.alight.id}`).join("|");
      for (const c of f.only ?? f.options.slice(0, FRONTIER_ROUTES)) {
        if (c.legs[0].board.id !== f.stop.id || sent.some((s) => key(s.legs) === key(c.legs))) continue;
        sent.push({ legs: c.legs, apiMinutes: c.apiMinutes ?? 0, distanceM: c.distanceM ?? 0 });
      }
      const data = await refreshFrontier(position, dest, f.stop.id, sent.slice(0, FRONTIER_ROUTES), r.exitSec ?? 0);
      if (stale(s) || rideRef.current?.legIndex !== 0) return null; // 그사이 끝냈거나 바꿨거나 갈아탔다
      if (!data.options?.length) {
        // 이 정류소에서 지금 탈 수 있는 버스가 없다. 다른 정류소까지 넣어 새로 찾는다.
        const subwayStop = isSubway(f.options[0]?.legs?.[0]);
        const lead = wantReplan(subwayStop ? "이 역에는 탈 열차가 없습니다." : "이 정류소에는 탈 버스가 없습니다.");
        if (lead) return lead;
        setNote(subwayStop ? "지금 이 역에서 탈 수 있는 열차가 없어요. 새로 찾기를 눌러 주세요."
          : "지금 이 정류소에서 탈 수 있는 버스가 없어요. 새로 찾기를 눌러 주세요.");
        return null;
      }
      const nf = { stop: data.stop ?? f.stop, options: data.options, missed: data.missed ?? [], at: Date.now(), only: f.only };
      // 맨 앞 버스를 놓쳤으면(새 프런티어에 그 버스가 없다), 이 정류소의 다음 버스로 올리기 전에 경로를 새로 찾는다.
      // 놓친 지금은 다른 정류소에서 타는 경로가 더 빠를 수 있기 때문이다. 새로 찾은 1등이 다음 안내가 된다.
      // 서울시 경로 조회는 이때(그리고 이 정류소에 탈 버스가 없을 때)만 부른다.
      const head = f.options[0];
      if (!nf.options.some((o) => o.vehId === head.vehId)) {
        const lead = wantReplan(`${rideName({ ...head.legs[0], toward: head.toward ?? head.legs[0].toward })}는 놓쳤습니다.`);
        if (lead) return lead;
      }
      setFront(nf);
      const said = startFront(nf, position, r.exitSec ?? 0, f.options[0]);
      if (fresh && !said) tell(frontAnswer(nf.options[0], nf.options[1]).message); // 바뀐 것이 없어도 "다시 확인"이면 읽어 준다
    } catch (e) {
      if (fresh && !stale(s)) setError(e.message);
    }
  }

  // 저절로 새로 찾아도 되는가. 너무 자주 하지 않게 REPLAN_COOLDOWN_MS를 지킨다. 되면 소리 앞에 붙일 말을, 안 되면 null을 돌려준다.
  // 새로 찾기는 부른 쪽이 지금 하는 일(다시 확인)을 마친 뒤에 한다 (updateFront가 이 말을 돌려준다).
  function wantReplan(lead) {
    if (Date.now() - lastReplanRef.current < REPLAN_COOLDOWN_MS) return null;
    lastReplanRef.current = Date.now();
    return lead;
  }

  // i번째 구간의 탈 정류소에 대해 달릴지 말지를 묻는다.
  function askLeg(c, i, position, exitSec) {
    const leg = c.legs[i];
    // 지하철: 역까지 + 역 안 + 그 방향의 열차. 지하철에서 갈아타면 앞 구간을 넘긴다 (같은 역이면 역 안 환승 거리로)
    if (isSubway(leg)) return askRunOrNotSubway({ leg, position, exitSec, from: i > 0 ? c.legs[i - 1] : null });
    return askRunOrNot({ routeId: leg.routeId, stop: { id: leg.board.id, seq: leg.board.seq }, position, exitSec });
  }

  // 경로 c로 안내를 시작한다(프런티어 없이): 첫 버스에 대해 묻고 알린다.
  // position을 주면 그 위치로(경로를 찾을 때 받은 위치), 안 주면 새로 받는다.
  async function startRide(c, position) {
    stopMeasureRef.current();
    noticedRef.current = new Set();
    setError(null);
    setNote(null);
    const askedAt = Date.now();
    const s = sessionRef.current;
    try {
      if (!position) {
        position = await getPosition();
        if (stale(s)) return;
        lastPosRef.current = position;
        onPosition?.(position);
      }
      const exitSec = exitFor(position);
      const answer = await askLeg(c, 0, position, exitSec);
      if (stale(s)) return;
      setGuide(c);
      setRide({ legIndex: 0, answer, position, exitSec, askedAt, done: false });
      tell(`${c.legs[0].board.name}에서 ${rideName(c.legs[0])}를 타세요. ${answer.message}`);
      stopMeasureRef.current = measureExit(position, askedAt, (sec) => {
        savePlace(position, sec);
        setNote(`건물 나오는 시간 ${Math.round(sec)}초를 이 장소에 저장했습니다.`);
        setBuilding(null);
        setRide((r) => (r ? { ...r, exitSec: 0 } : r)); // 밖으로 나왔다. 다시 구할 때 나오는 시간을 더하지 않는다
      });
      startBuilding(position);
    } catch (e) {
      if (!stale(s)) setError(e.message);
    }
  }

  // "다른 경로"에서 하나를 누르면 그 경로로 바꿔 안내한다. 프런티어는 쓰지 않는다.
  async function switchTo(i) {
    if (busy) return;
    prepareToTell();
    endRide();
    setChosen(i);
    setBusy("확인 중…");
    const s = sessionRef.current;
    try {
      // 고른 경로의 정류소에서, 그 경로의 버스들로만 프런티어를 만든다(이번 버스·다음 버스·놓친 버스).
      // 그래야 1등으로 안내할 때와 같은 모양(다음 버스, 놓친 버스, 30초마다 다시 구하기)으로 안내된다.
      const ok = await startFrontFor(candidates[i]);
      if (!ok && !stale(s)) await startRide(candidates[i]);
    } finally {
      if (!stale(s)) setBusy(null);
    }
  }

  // 경로 c 하나로 프런티어를 구해 안내를 시작한다. 탈 수 있는 버스가 없으면 false.
  // only: 다시 구할 때도 이 경로의 버스들만 본다 (사용자가 고른 경로를 같은 정류소의 다른 노선으로 바꾸지 않는다).
  async function startFrontFor(c, position, lead = "") {
    const s = sessionRef.current;
    try {
      if (!position) {
        position = await getPosition();
        if (stale(s)) return true; // 끝낸 안내다. true를 돌려 부른 쪽이 다른 방법으로 시작하지 않게 한다
        lastPosRef.current = position;
        onPosition?.(position);
      }
      const exitSec = exitFor(position);
      const one = [{ legs: c.legs, apiMinutes: c.apiMinutes ?? 0, distanceM: c.distanceM ?? 0 }];
      const data = await refreshFrontier(position, dest, c.legs[0].board.id, one, exitSec);
      if (stale(s)) return true;
      if (!data.options?.length) return false;
      const f = { stop: data.stop ?? c.legs[0].board, options: data.options, missed: data.missed ?? [], at: Date.now(), only: one };
      setFront(f);
      startFront(f, position, exitSec, null, lead);
      return true;
    } catch {
      return false;
    }
  }

  // "다시 확인": 첫 버스를 타기 전이고 프런티어로 안내 중이면 프런티어를 다시 구한다. 아니면 지금 구간을 다시 묻는다.
  async function recheck() {
    if (!ride || busy) return;
    guideStartRef.current = Date.now(); // ↻를 누르면 30분을 다시 센다
    setPaused(false);
    setBusy("확인 중…");
    setError(null);
    let lead = null;
    const s = sessionRef.current;
    try {
      if (front && ride.legIndex === 0) {
        lead = await updateFront(true);
        return;
      }
      const position = await getPosition();
      lastPosRef.current = position;
      onPosition?.(position);
      const answer = await askLeg(guide, ride.legIndex, position, 0);
      if (stale(s) || rideRef.current?.legIndex !== ride.legIndex) return; // 그사이 끝냈거나 갈아탔다
      setRide({ ...ride, answer, position, exitSec: 0, askedAt: Date.now() });
      tell(answer.message);
    } catch (e) {
      if (!stale(s)) setError(e.message);
    } finally {
      if (!stale(s)) {
        setBusy(null);
        if (lead) replan(dest, lead);
      }
    }
  }

  // 위치가 바뀔 때마다.
  //   첫 정류소: 닿았다가(STOP_REACHED_M 안) 멀어지면(BOARDED_M 밖) 버스를 탄 것으로 보고 프런티어를 그만 구한다.
  //   내릴 정류소: 가까워졌으면 한 번 알린다.
  async function approach(position) {
    const now = rideRef.current;
    const g = guideRef.current;
    if (!now || now.done || !g) return;
    // 건물 밖으로 나왔으면(오차가 작아지고 조금 움직였다) 건물 아이콘을 치운다. measureExit과 같은 기준이다.
    const b = buildingRef.current;
    // 걷는 길로 어림한 건물(byRoute)은 오차가 작은 채로 건물 안을 걸을 수 있어서 이 기준을 쓰지 않는다 (위의 효과가 치운다)
    if (b && !b.byRoute && (position.accuracy ?? Infinity) <= OUTSIDE_ACCURACY_M && distanceTo(position, b) >= OUTSIDE_MOVE_M) {
      setBuilding(null);
      setRide((r) => (r ? { ...r, exitSec: 0 } : r)); // 밖으로 나왔다. 다시 구할 때 나오는 시간을 더하지 않는다
    } else if (b && distanceTo(position, b) >= BUILDING_FOLLOW_M) {
      // 아직 건물 안이면 건물 표시는 지금 위치에 둔다. 처음 받은 위치가 오차가 커서 엉뚱한 곳일 수 있다
      // (2026-12-03 화면: 처음 위치의 건물 아이콘이 사당로 쪽에 남고, 지금 위치는 250 m 떨어진 건물이었다)
      setBuilding({ ...b, lat: position.lat, lng: position.lng, accuracy: Math.round(position.accuracy ?? 0) });
    }
    const i = now.legIndex;
    const leg = g.legs[i];
    // 탔는지: 탈 정류소에 닿았다가(STOP_REACHED_M 안) 멀어지면(BOARDED_M 밖) 탔다고 본다. 구간마다 따로 본다.
    // 그때 타라고 한 버스를 탄 버스로 기억한다. 경유 정류소의 도착 시각을 그 버스로 구한다.
    if (!(onBoardRef.current && onBoardRef.current.legIndex === i)) {
      const toStop = distanceTo(position, leg.board);
      const sub = isSubway(leg);
      if (toStop <= (sub ? SUBWAY_STATION_M : STOP_REACHED_M)) nearStopRef.current = true;
      else if (nearStopRef.current && toStop > (sub ? SUBWAY_BOARDED_M : BOARDED_M)) boardNow(i);
    }
    const away = distanceTo(position, leg.alight);
    if (away > ALIGHT_NOTICE_M) return;
    // 남은 시간을 "건물 나오는 시간" 자리에 넣는다. 지하철에서 내려 버스로 갈아타면 승강장에서 올라오는 시간도 더한다
    noticeAlight(i, away / (isSubway(leg) ? SUBWAY_MPS : BUS_MPS));
  }

  // 탔다. 그때 타라고 한 차를 탄 차로 기억한다. at: 탄 시각 (지하철 경유 역 시간을 어림할 때 쓴다)
  function boardNow(i) {
    if (i === 0) boardedRef.current = true;
    const boarded = { legIndex: i, vehId: targetRef.current, at: Date.now() };
    onBoardRef.current = boarded;
    setOnBoard(boarded);
  }

  // "곧 내리세요"와 다음 구간 안내. 구간마다 한 번. leftSec: 내릴 곳까지 남은 초
  async function noticeAlight(i, leftSec) {
    const now = rideRef.current;
    const g = guideRef.current;
    if (!now || now.done || !g || now.legIndex !== i || noticedRef.current.has(i)) return;
    const leg = g.legs[i];
    noticedRef.current.add(i);
    boardedRef.current = true; // 내릴 곳 가까이 왔으면 탄 것이다

    if (i === g.legs.length - 1) {
      const walk = g.endWalkSec != null ? ` 목적지까지 걸어서 약 ${minutes(g.endWalkSec)} 걸립니다.` : "";
      tell(`곧 ${leg.alight.name}에서 내리세요.${walk}`);
      setRide({ ...now, done: true });
      return;
    }
    // 갈아탈 버스: 내릴 정류소에서 출발한다고 보고, 거기까지 버스로 남은 시간을 "건물 나오는 시간" 자리에 넣는다.
    const next = g.legs[i + 1];
    const from = { lat: leg.alight.lat, lng: leg.alight.lng, accuracy: 0 };
    // 지하철 → 버스: 승강장에서 땅 위로 올라오는 시간(경로 계산의 exitSec)을 더한다.
    // 지하철 → 지하철: 서버가 같은 역이면 역 안 환승 거리로, 다른 역이면 올라오는 시간까지 센다 (askLeg가 앞 구간을 넘긴다)
    const up = isSubway(leg) && !isSubway(next) ? leg.exitSec ?? 0 : 0;
    const exitSec = Math.min(900, leftSec + up);
    // 갈아탄다: 다음 구간은 다시 원래처럼(탈 버스, 다음 버스, 지도의 버스). 다음 정류소에 닿는 것부터 새로 본다.
    // 같은 역 안에서 지하철끼리 갈아타면 이미 역 안에 있다 (땅속이라 위치로는 "역에 닿았다"를 알 수 없다)
    nearStopRef.current = isSubway(leg) && isSubway(next) && leg.alight.name === next.board.name;
    onBoardRef.current = null;
    setOnBoard(null);
    const s = sessionRef.current;
    try {
      const answer = await askLeg(g, i + 1, from, exitSec);
      if (stale(s)) return;
      setRide({ legIndex: i + 1, answer, position: from, exitSec, askedAt: Date.now(), done: false });
      tell(`곧 ${leg.alight.name}에서 내리세요. ${rideName(next)}로 갈아타세요. ${answer.message}`);
    } catch (e) {
      if (stale(s)) return;
      setRide({ ...now, legIndex: i + 1, answer: null });
      tell(`곧 ${leg.alight.name}에서 내리세요. ${rideName(next)}로 갈아타세요.`);
      setError(e.message);
    }
  }

  // ---------------------------------------------------------------- 화면
  const plannedAt = front?.at ?? plan?.plannedAt ?? Date.now();
  const routeKey = (c) => c.legs.map((l) => l.routeName).join(">");
  const others = sameWay(candidates.map((c, i) => ({ c, i })).filter(({ c }) => !guide || routeKey(c) !== routeKey(guide)));
  const backups = front && ride?.legIndex === 0 && !riding ? front.options.slice(1, 3) : []; // 탄 뒤에는 보이지 않는다
  return (
    <section
      className={`ron trip${mini && ride ? " mini" : ""}${dest ? "" : " searching"}${!dest && places ? " has-results" : ""}${dragY ? " dragging" : ""}`}
      style={dragY ? { transform: `translateY(${dragY}px)` } : undefined}
      aria-label="목적지 경로"
      onTouchStart={onTouchStart}
      onTouchEnd={onTouchEnd}
    >
      {ride && (
        // 휴대폰에서만 보이는 손잡이 (theme.css). 눌러도 접고 편다
        <div
          className="trip-grip"
          role="button"
          tabIndex={0}
          aria-label={mini ? "카드 펼치기" : "카드 접기"}
          onPointerDown={onGripDown}
          onPointerMove={onGripMove}
          onPointerUp={onGripUp}
          onPointerCancel={() => {
            dragRef.current = null;
            setDragY(0);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              setMini(!mini);
            }
          }}
        >
          <span className="trip-grip-bar" />
        </div>
      )}
      {!dest && (
        <form
          className="trip-search"
          onSubmit={(e) => {
            e.preventDefault();
            // 키보드의 돋보기(검색)를 누르면 입력창에서 손을 떼게 해 키보드를 내린다. 그래야 결과 목록이 다 보인다
            e.currentTarget.querySelector("input")?.blur();
            find();
          }}
        >
          <input
            type="search"
            enterKeyHint="search"
            className="trip-input"
            placeholder={listening ? "듣고 있어요…" : "목적지"}
            aria-label="목적지 검색"
            value={word}
            onChange={(e) => setWord(e.target.value)}
            maxLength={40}
          />
          {/* 오른쪽 단추 하나: 글자를 넣으면 찾기(→), 비어 있으면 말로 찾기(🎤). 키보드의 돋보기·Enter로도 찾는다 */}
          {word.trim() || !SpeechRecognizer ? (
            <button type="submit" className="trip-side trip-go-arrow" aria-label="찾기" disabled={!word.trim() || busy != null}>
              <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
                <path d="M5 12h13M13 6l6 6-6 6" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
          ) : (
            <button
              type="button"
              className={`trip-side trip-mic${listening ? " on" : ""}`}
              aria-label="말로 찾기"
              onClick={listen}
              disabled={busy != null}
            >
              <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
                <rect x="9" y="3" width="6" height="11" rx="3" fill="currentColor" />
                <path d="M6 11a6 6 0 0 0 12 0M12 17v4" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
              </svg>
            </button>
          )}
        </form>
      )}


      {!dest && !places && (
        <FavoriteCards
          favs={favs}
          editing={editFavs}
          busy={busy != null}
          lockOn={lockOn}
          onGo={(i) => goFavRef.current(i + 1)}
          onEdit={() => setEditFavs(!editFavs)}
          onRemove={(i) => changeFavs(removeFavorite(favs, i))}
          onLock={toggleLock}
        />
      )}

      {places && (
        <ul className="trip-list" aria-label="찾은 장소">
          {places.length === 0 && <li className="ron-note">찾은 장소가 없어요.</li>}
          {places.map((p) => (
            <li key={`${p.name}|${p.lat}|${p.lng}`}>
              <button type="button" className="trip-row" onClick={() => choosePlace(p)}>
                <span className="cand-head">{placeIcon(p.kind)} {p.name}</span>
                {p.addr && <span className="cand-sub">{p.addr}</span>}
              </button>
            </li>
          ))}
        </ul>
      )}

      {dest && (
        <div className="trip-dest">
          <span className="ron-route">도착</span>
          <span className="trip-dest-name">{dest.name}</span>
          <button
            type="button"
            className={`trip-icon fav-star${isFavorite(favs, dest) ? " on" : ""}`}
            title={isFavorite(favs, dest) ? "즐겨찾기에서 빼기" : "즐겨찾기에 넣기"}
            aria-label={isFavorite(favs, dest) ? "즐겨찾기에서 빼기" : "즐겨찾기에 넣기"}
            aria-pressed={isFavorite(favs, dest)}
            onClick={starDest}
          >
            <svg viewBox="0 0 24 24" width="18" height="18" strokeWidth="2" strokeLinejoin="round" aria-hidden="true">
              <path d="M12 3.5l2.6 5.3 5.9.9-4.3 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z" />
            </svg>
          </button>
          {/* 단추는 그림 두 개뿐이다. ↻ 지금 다시 확인(안내 중) 또는 다시 찾기, ✕ 안내를 끝내고 목적지를 다시 고른다 */}
          {plan && (
            <button
              type="button"
              className="trip-icon"
              title="다시 확인"
              aria-label="다시 확인"
              disabled={busy != null}
              onClick={() => {
                prepareToTell();
                if (ride && !ride.done) recheck();
                else replan();
              }}
            >
              <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M20 12a8 8 0 1 1-2.34-5.66" />
                <path d="M20 4v5h-5" />
              </svg>
            </button>
          )}
          <button type="button" className="trip-icon" title="끝내기" aria-label="안내 끝내기" onClick={reset}>
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden="true">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>
      )}

      {!canLocate() && <p className="ron-warn">이 브라우저는 위치 기능을 쓸 수 없습니다.</p>}
      {error && <p className="ron-warn">{error}</p>}
      {flash && (
        <p key={flash.at} className="trip-flash" role="status">
          {flash.text}
        </p>
      )}
      {busy && <p className="ron-note">{busy}</p>}
      {!ride && note && <p className="ron-note">{note}</p>}
      {paused && <p className="ron-note">30분이 지나 자동 확인을 멈췄어요. ↻를 누르면 다시 시작해요.</p>}

      {/* 안내 중: 추천 경로, 구간 목록, 지금 구간의 답, 놓치면 탈 버스 */}
      {ride && guide && (
        <>
          <p className="trip-pick">
            <span className="ron-route">추천</span>{" "}
            {guide.totalSec != null
              ? `${clockAfter(plannedAt, guide.totalSec)} 도착 (${minutes(guide.totalSec)})`
              : `서울시 예상 ${guide.apiMinutes}분`}
          </p>
          <ol className="trip-legs">
            {guide.legs.map((leg, i) => (
              <li key={i} className={i === ride.legIndex ? "now" : i < ride.legIndex ? "past" : ""}>
                <LegName leg={leg} /> {leg.board.name} → {leg.alight.name}
              </li>
            ))}
          </ol>
          {ride.done ? (
            <p className="ron-head">🏁 곧 내려요</p>
          ) : riding ? (
            <RideStops leg={guide.legs[ride.legIndex]} data={rideStops} />
          ) : (
            ride.answer && (
              // 답 판을 누르면 자세히(걸리는 시간, 정류소까지 거리, 건물 나오는 시간)를 펼친다. 따로 단추를 두지 않는다.
              <div
                className={`trip-answer${showMore ? " open" : ""}`}
                role="button"
                tabIndex={0}
                aria-expanded={showMore}
                aria-label="자세히 보기"
                onClick={() => (mini ? setMini(false) : setShowMore(!showMore))}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    setShowMore(!showMore);
                  }
                }}
              >
                <Answer result={ride} />
              </div>
            )
          )}
          {missed.length > 0 && (
            <div className="trip-missed">
              <span className="trip-missed-title">놓친 {missed.some((m) => m.mode === "subway") ? "열차" : "버스"}</span>
              {missed.map((m) => (
                <span key={m.vehId} className="trip-missed-row">
                  <b>{m.mode === "subway" ? `${m.routeName} ${m.toward ?? ""}`.trim() : `${m.routeName}번`}</b>{" "}
                  {m.mode === "subway" ? "열차" : "버스"} {when(m.busEtaSec)}
                </span>
              ))}
            </div>
          )}
          {backups.length > 0 && (
            <div className="trip-backup">
              <span className="trip-backup-title">다음 {backups.some((o) => o.mode === "subway") ? "열차" : "버스"}</span>
              {backups.map((o) => (
                <span key={o.vehId} className="trip-backup-row">
                  {/* 도착 시각은 쓰지 않는다. 이 버스가 맨 앞으로 올라오면 그때 안내에서 보인다 */}
                  <b>{o.mode === "subway" ? `${o.routeName} ${o.toward ?? ""}`.trim() : `${o.routeName}번`}</b>{" "}
                  {o.mode === "subway" ? "열차" : "버스"} {when(o.busEtaSec)}
                </span>
              ))}
            </div>
          )}
        </>
      )}

      {/* 안내를 시작하지 못했을 때(위치를 못 받았거나 서버 오류): 후보를 눌러 다시 시작할 수 있다 */}
      {plan && !ride && !busy && candidates.length > 0 && (
        <ul className="trip-list" aria-label="경로 후보">
          {candidates.map((c, i) => (
            <li key={i}>
              <Candidate c={c} at={plan.plannedAt} picked={i === chosen} onPick={() => switchTo(i)} />
            </li>
          ))}
        </ul>
      )}

      {ride?.answer && showMore && !ride.done && (
        <div className="ron-more">
          <Facts result={ride} />
          {note && <p className="ron-note">{note}</p>}
        </div>
      )}

      {/* 다른 경로: 접어 둔다. 누르면 그 경로로 바꿔 안내한다 */}
      {/* 다른 경로: 지금 안내하는 경로와 노선이 같은 것은 뺀다(같은 경로가 두 번 보이지 않게).
          걸으세요/뛰세요와 도착 시각은 처음 찾을 때의 값이라 시간이 지나면 맞지 않는다. 그래서 노선·타는 곳·걸리는 시간만 보여 주고,
          누르면 그때 다시 계산해서 안내한다. */}
      {ride && others.length > 0 && (
        <div className="trip-others">
          <button type="button" className="trip-link" onClick={() => setShowOthers(!showOthers)} aria-expanded={showOthers}>
            {showOthers ? "다른 경로 접기" : `다른 경로 ${others.length}개`}
          </button>
          {showOthers && (
            <ul className="trip-list" aria-label="다른 경로">
              {others.map(({ c, i, names }) => (
                <li key={i}>
                  <OtherRoute c={c} names={names} at={plan.plannedAt} onPick={() => switchTo(i)} />
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}

// 건물 안인데(위치 오차가 크다) 이 자리에서 "건물 나오는 시간"을 잰 적이 없으면 이만큼 걸린다고 본다.
// 예전에는 0초로 봐서 강의실 안에서 "뛰세요, 버스 1분 뒤"가 나왔다 (2026-12-03 휴대폰 화면). 한 번 나가 보면 잰 시간으로 바뀐다.
const INSIDE_GUESS_SEC = 120;

// 이 위치에서 출발할 때 더할 "건물 나오는 시간"(초): 잰 것이 있으면 그것, 없고 건물 안이면 INSIDE_GUESS_SEC, 밖이면 0
function exitFor(position) {
  const place = findPlace(loadPlaces(), position);
  if (place) return place.exitSec;
  return (position.accuracy ?? 0) > OUTSIDE_ACCURACY_M ? INSIDE_GUESS_SEC : 0;
}

const BUILDING_FOLLOW_M = 5; // 건물 안에서 위치가 이만큼 바뀌면 건물 표시를 옮긴다 (작게 흔들릴 때마다 다시 그리지 않게)

// 첫 화면의 즐겨찾기 카드 세 칸. 채운 칸은 누르면 바로 그 목적지로 판정하고, 빈 칸은 넣는 법을 알려 준다.
// 편집을 누르면 칸마다 ✕가 나온다. 아래 줄은 잠금화면 알림 켜기·끄기 (안드로이드 크롬에서만 보인다).
const FAV_TONES = ["indigo", "emerald", "amber", "rose", "sky"];

function FavoriteCards({ favs, editing, busy, lockOn, onGo, onEdit, onRemove, onLock }) {
  const slots = Array.from({ length: MAX_FAVORITES }, (_, i) => favs[i] ?? null);
  // 한 줄: 즐겨찾기 아이콘 세 칸, 오른쪽 끝에 편집(연필)과 잠금화면 알림(종) 작은 아이콘. 제목 글자는 두지 않는다 (빈 칸의 ☆가 알려 준다)
  return (
    <div className="fav fav-row">
      <ul className="fav-grid" aria-label="즐겨찾기 목적지">
        {slots.map((f, i) =>
          f ? (
            <li key={`${f.lat},${f.lng}`} className={`fav-card tone-${FAV_TONES[i]}`}>
              {/* 칸에는 장소 종류 아이콘만 둔다 (이름은 title·읽어 주기용으로만) */}
              <button
                type="button"
                className="fav-go"
                disabled={busy || editing}
                onClick={() => onGo(i)}
                title={favLabel(f)}
                aria-label={`${favLabel(f)}로 안내`}
              >
                <span className="fav-icon" aria-hidden="true">
                  {placeIcon(f.kind)}
                </span>
              </button>
              {editing && (
                <button type="button" className="fav-remove" aria-label={`${f.name} 빼기`} onClick={() => onRemove(i)}>
                  ✕
                </button>
              )}
            </li>
          ) : (
            // 빈 칸은 별 하나만. 목적지를 고른 뒤 도착 줄의 ☆를 누르면 여기에 들어온다
            <li key={`empty${i}`} className="fav-card empty" title="목적지에서 ☆를 누르면 여기에 들어와요">
              <span className="fav-plus" aria-hidden="true">
                ☆
              </span>
            </li>
          )
        )}
      </ul>
      <div className="fav-tools">
        {favs.length > 0 && (
          <button
            type="button"
            className={`fav-tool${editing ? " on" : ""}`}
            onClick={onEdit}
            aria-pressed={editing}
            aria-label={editing ? "편집 끝내기" : "즐겨찾기 편집"}
            title={editing ? "완료" : "편집"}
          >
            {editing ? (
              <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
                <path d="M5 12.5l4.5 4.5L19 7.5" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            ) : (
              <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
                <path d="M4 20h4L19 9l-4-4L4 16zM13.5 6.5l4 4" fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" />
              </svg>
            )}
          </button>
        )}
        {canLockScreen() && favs.length > 0 && (
          <button
            type="button"
            className={`fav-tool${lockOn ? " on" : ""}`}
            onClick={onLock}
            aria-pressed={lockOn}
            aria-label={lockOn ? "잠금화면 알림 끄기" : "잠금화면 알림 켜기"}
            title={lockOn ? "잠금화면 알림 켜짐" : "잠금화면 알림"}
          >
            {/* 잠금화면 알림(즐겨찾기 바로 열기). 켜면 색이 들어온다 */}
            <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
              <path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z" fill={lockOn ? "currentColor" : "none"} stroke="currentColor" strokeWidth="2" strokeLinejoin="round" />
              <path d="M10 20.5a2 2 0 0 0 4 0" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
            </svg>
          </button>
        )}
      </div>
    </div>
  );
}

// 이 답이면 이번 버스를 탄다 (서버의 trip.CATCHES와 같다)
const CATCH = new Set(["walk", "run", "sprint", "tight"]);

// 프런티어의 버스 하나를 달릴지 말지 답의 모양으로. 화면(Answer)과 소리에 쓴다.
// next는 놓치면 탈 버스다. 소리는 문장으로 말한다:
//   "뛰세요. 버스는 4분 뒤 도착합니다. 다음 버스는 506번이며, 6분 뒤 도착합니다."
function frontAnswer(head, next) {
  const sub = head.mode === "subway";
  const word = sub ? "열차" : "버스";
  const detail = [`${word} ${when(head.busEtaSec)}`];
  const nextName = next ? (next.mode === "subway" ? `${next.routeName} ${next.toward ?? ""}`.trim() : `${next.routeName}번`) : "";
  const tail = next ? ` ${arrivesSentence(next.busEtaSec, `다음 ${next.mode === "subway" ? "열차" : "버스"}는 ${nextName}이며,`)}` : "";
  const subject = sub && head.toward ? `${head.toward} 열차는` : `${word}는`;
  return {
    ...(head.first ?? {}),
    answer: head.answer,
    headline: head.headline,
    detail,
    message: `${head.headline}. ${arrivesSentence(head.busEtaSec, subject)}${tail}`,
    busEtaSec: head.busEtaSec,
    nextBusSec: next ? next.busEtaSec : null,
    busVehId: head.vehId,
    nextBusVehId: next ? next.vehId : null,
    busInLastSection: false,
  };
}

// 소리로 말할 문장. "버스는 4분 뒤 도착합니다." 1분이 안 되면 "버스가 곧 도착합니다." (서버의 runornot.arrives와 같다)
// subject는 말의 첫머리. "버스는" 또는 "다음 버스는 506번이며,"
function arrivesSentence(sec, subject) {
  const w = when(sec);
  if (w === "곧 도착") {
    return subject.endsWith("는") ? `${subject.slice(0, -1)}가 곧 도착합니다.` : `${subject} 곧 도착합니다.`;
  }
  return `${subject} ${w} 도착합니다.`;
}

// 초 → "4분 뒤", 1분이 안 되면 "곧 도착" (서버의 runornot._when과 같은 기준)
function when(sec) {
  const m = Math.floor(Math.max(0, sec) / 60);
  return m < 1 ? "곧 도착" : `${m}분 뒤`;
}

// "다른 경로"의 한 줄: "501 숭실대입구역 | 13:51 도착 (53분)". 누르면 그 경로로 다시 계산해서 안내한다.
// 도착 시각은 처음 찾을 때(at) 구한 시각이고, 괄호 안의 분은 지금부터 그 시각까지 남은 시간이다.
// 도착 시각을 구하지 못한 경로는 서울시가 준 소요 시간을 쓴다.
// 다른 경로 한 줄: 도착 시각 · 타는 것들 · 걸리는 시간. "11:10  5511 → 9호선  49분"
// 눈이 먼저 가는 도착 시각을 맨 앞에, 걸리는 시간을 맨 끝에 두고, 가운데(노선)만 길면 줄인다.
// 타는 정류소 이름은 빼고 title에 둔다 (누르면 안내에 나온다). 계산하지 못한 경로는 흐리게, 서울시 예상 시간으로.
// 같은 길(구간마다 타는 곳·내리는 곳이 같은 것)은 한 줄로 합친다. 가장 일찍 닿는 것을 대표로 두고(누르면 그것으로 안내),
// 구간마다 다른 번호를 "6019·753"처럼 잇는다. 서버의 trip.path_shape와 같은 기준이다.
function sameWay(rows) {
  const wayKey = (c) => c.legs.map((l) => `${l.mode}:${l.board.id}>${l.alight.id}`).join("|");
  const groups = new Map();
  for (const row of rows) {
    const k = wayKey(row.c);
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(row);
  }
  const at = (c) => (c.totalSec == null ? Infinity : c.totalSec);
  return [...groups.values()]
    .map((g) => {
      const best = g.reduce((a, b) => (at(b.c) < at(a.c) ? b : a));
      // 시간을 구한 경로가 있으면 그 번호들만 잇는다 (정보가 없는 버스를 탈 수 있는 것처럼 보이지 않게)
      const known = best.c.totalSec == null ? g : g.filter((r) => r.c.totalSec != null);
      const names = best.c.legs.map((_, k) => [...new Set(known.map((r) => r.c.legs[k].routeName))].join("·"));
      return { ...best, names };
    })
    .sort((a, b) => at(a.c) - at(b.c) || a.i - b.i);
}

function OtherRoute({ c, names, at, onPick }) {
  const known = c.totalSec != null;
  const left = known ? Math.max(0, (at + c.totalSec * 1000 - Date.now()) / 1000) : null;
  return (
    <button
      type="button"
      className={`trip-row trip-other${known ? "" : " unknown"}`}
      onClick={onPick}
      title={[`${c.legs[0].board.name}에서 탑니다`, c.problem].filter(Boolean).join(" · ")}
    >
      <span className="oth-time">{known ? clockAfter(at, c.totalSec) : "—"}</span>
      <span className="oth-legs">
        <LegChain legs={names ? c.legs.map((l, k) => ({ ...l, routeName: names[k] })) : c.legs} />
      </span>
      <span className="oth-dur">{known ? minutes(left) : `약 ${c.apiMinutes}분`}</span>
    </button>
  );
}

// 경로 후보 한 줄: "🏃 뛰세요 · 14:32 도착 (38분)" / "506 → 360 · 숭실대입구역에서 타요"
function Candidate({ c, at, picked, onPick }) {
  const first = c.first;
  const look = LOOK[first?.answer] ?? LOOK.unknown;
  const legs = <LegChain legs={c.legs} />;
  return (
    <button type="button" className={`trip-row cand ron-${look.tone}${picked ? " picked" : ""}`} onClick={onPick} aria-pressed={picked}>
      <span className="cand-head">
        <span aria-hidden="true">{first?.answer === "miss" && isSubway(c.legs[0]) ? "🚇" : look.icon}</span> {first?.headline ?? `${vehicleWord(c.legs[0])} 정보가 없어요`}
        {c.totalSec != null ? (
          <span className="cand-time">
            {" "}
            · {clockAfter(at, c.totalSec)} 도착 ({minutes(c.totalSec)})
          </span>
        ) : (
          <span className="cand-time"> · 서울시 예상 {c.apiMinutes}분</span>
        )}
      </span>
      <span className="cand-sub">
        {legs} · {c.legs[0].board.name}에서 타요
        {c.legs.length > 1 ? ` · ${c.legs.length - 1}번 갈아타요` : ""}
      </span>
      {c.problem && <span className="cand-sub cand-problem">{c.problem}</span>}
    </button>
  );
}

// 구간 이름: 버스 "753", 지하철은 노선 색 띠 + "7호선" (+ 방면). 후보 줄은 짧게, 안내 중 목록은 방면까지
function LegName({ leg, brief = false }) {
  if (!isSubway(leg)) return <b>{brief ? leg.routeName : shortName(leg)}</b>;
  return (
    <b className="trip-line" style={{ "--line": lineColor(leg.line) }}>
      {leg.routeName}
      {!brief && leg.toward ? ` ${leg.toward}` : ""}
    </b>
  );
}

// "752 → 7호선" (버스는 번호만, 지하철은 노선 색 띠)
function LegChain({ legs }) {
  return legs.map((l, i) => (
    <span key={i}>
      {i > 0 && " → "}
      <LegName leg={l} brief />
    </span>
  ));
}

// 탄 뒤: 내릴 정류소까지 지나는 정류소와 정류소마다 닿기까지 남은 시간 (지도 앱의 "경유 정류소"처럼)
// 시간은 받은 때부터 흘러간 만큼 빼서 보여 준다. 늘려 잡은 시간은 "약"을 붙인다.

function RideStops({ leg, data }) {
  const passed = data ? (Date.now() - data.at) / 1000 : 0;
  return (
    <div className="trip-ride">
      <p className="trip-ride-title">
        <LegName leg={leg} /> 탑승 중
      </p>
      {!data ? (
        <p className="ron-note">{isSubway(leg) ? "역을" : "정류소를"} 불러오는 중…</p>
      ) : (
        <ol className="trip-ride-stops">
          {data.stops.map((s) => {
            const left = s.etaSec == null ? null : Math.max(0, s.etaSec - passed);
            const off = s.seq === data.alightSeq;
            return (
              <li key={s.seq} className={off ? "off" : ""}>
                <span className="trip-ride-name">{s.name}</span>
                {off && <span className="trip-ride-tag">내림</span>}
                <span className="trip-ride-time">
                  {left == null ? "-" : left < 60 ? "곧" : `${s.estimated ? "약 " : ""}${Math.round(left / 60)}분`}
                </span>
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}
