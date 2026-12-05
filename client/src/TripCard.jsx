import { Fragment, useEffect, useRef, useState } from "react";
import { Answer, Facts, LOOK } from "./RunOrNot.jsx";
import { placeIcon } from "./placeIcon.js";
import {
  askRunOrNot,
  canLocate,
  clearGuideNote,
  distanceM,
  findPlace,
  getPosition,
  loadPlaces,
  measureExit,
  OUTSIDE_ACCURACY_M,
  OUTSIDE_MOVE_M,
  prepareToTell,
  savePlace,
  speakAgainOnFirstTouch,
  tell,
  watchPosition,
} from "./runornot.js";
import { alightSay, arrivingSay, BUZZ, buzzFor, missedSay, paceSay, startSay } from "./voice.js";
import { closeJudge, judgeStats, openJudge, updateJudge } from "./judge.js";
import { paceMeter } from "./mypace.js";
import { report } from "./report.js";
import { crossingWatch } from "./crossingWatch.js";
import { trimWalk } from "./walkTrim.js";
import { fetchBuses } from "./api.js";
import {
  ALIGHT_NOTICE_M,
  BOARDED_M,
  BUS_MPS,
  clockAfter,
  distanceTo,
  BOX_MIN_MS,
  BOX_RECHECK_MS,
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
const RIDE_CHECK_MS = 5 * 60_000; // 탄 뒤 이만큼 동안 "정말 그 버스를 탔나"를 버스 위치로 확인한다
const RIDE_CHECK_EVERY_MS = 20_000;
const RIDE_NEAR_M = 200;          // 탄 버스는 내 위치에서 이만큼 안에 있다 (버스 위치는 20초쯤 늦게 온다)
const RIDE_GAP_M = 150;           // 다른 후보가 이만큼 더 가까우면 그 버스를 탄 것으로 바꾼다
// 정류장을 못 거쳐도 탄 것을 알아채기 (2026-12-05 사용자: "GPS 보고 지금 무슨 버스를 타고 있는지 판단해서 탑승 모드로").
// 탈 정류장에 닿았다가 멀어진 것으로만 탔다고 봐서, 위치가 정류장을 건너뛰면(버스 안에서 처음 잡힘·오차) 계속 걸어가는 안내였다.
// SNIFF_EVERY_MS마다 내 위치가 버스처럼 빨리 움직이고(SNIFF_MPS 넘게) 탈 후보 버스 하나가 내 곁(RIDE_NEAR_M)에 있기를
// SNIFF_TIMES번 잇달아 보면 그 버스를 탔다고 본다. 서서 기다리다 곁에 선 버스나 뛰어가는 나를 탄 것으로 보지 않게 빠르기를 같이 본다
const SNIFF_EVERY_MS = 12_000;
const SNIFF_MPS = 4.5;            // 16 km/h. 뛰는 사람보다 빠르다
const SNIFF_TIMES = 2;
const ARRIVED_M = 40;             // 목적지에서 이만큼 안이면 도착이다
const ARRIVED_STAY_MS = 15_000;   // 탄 채로(아직 안 내렸다고 아는 채로) 닿았으면 이만큼 머물러야 도착 (지나가는 버스에서 끝내지 않게)
const OFF_AT_M = 40;              // 마지막 구간: 내릴 곳에서 이만큼 안에 들면 "내려서 걸으세요"로 바꾼다 (2026-12-05 실제 서비스 시험:
                                  // 내려서 걷는 내내 "다음에 내려요, 1정거장 남았어요"였다)
const ARRIVED_SHOW_MS = 120_000;  // 도착 판을 이만큼 띄워 두고 첫 화면으로 돌아간다
const LOST_AT_STOP_MS = 40_000; // 정류장에서 맨 앞 버스가 목록에서 빠져도 이만큼은 "놓쳤어요"라고 하지 않는다 (30초 확인 두 번째에 판단)

export default function TripCard({ onPosition, onTripChange }) {
  const [word, setWord] = useState("");
  const searchRef = useRef(null); // 목적지 입력창. 즐겨찾기 빈 칸(+)을 누르면 여기로 간다
  const [places, setPlaces] = useState(null); // 찾은 장소들. 아직 안 찾았으면 null
  const [dest, setDest] = useState(null); // 고른 목적지 { name, lat, lng }
  const [plan, setPlan] = useState(null); // { candidates, plannedAt(ms) }
  const [chosen, setChosen] = useState(null); // "다른 경로"에서 고른 후보의 번호. 프런티어로 안내할 때는 null
  const [guide, setGuide] = useState(null); // 지금 안내하는 경로 (후보 또는 프런티어의 버스 하나. 모양은 같다)
  const [front, setFront] = useState(null); // { stop, options, at(ms) } 1등 경로의 정류소의 프런티어. 없으면 null
  const [ride, setRide] = useState(null); // 안내 중 { legIndex, answer, position, exitSec, askedAt, done }
  // 걸어서만 가는 길을 안내 중인가 (2026-12-04). 길은 plan.walk (서버 trip_api._walk_only: 실제 걷는 길 + 횡단보도 신호 대기)
  const [walking, setWalking] = useState(false);
  const [walkLeftM, setWalkLeftM] = useState(null); // 걸어서만 갈 때 목적지까지 남은 거리(걷는 길 따라, 10 m 단위)
  const walkAtMRef = useRef(0); // 걷는 길에서 지나온 거리 (trimWalk가 뒤로 돌아가지 않게)
  const [busy, setBusyState] = useState(null); // 하는 중인 일의 이름. "찾는 중…" 등
  const [error, setError] = useState(null);
  const [note, setNote] = useState(null); // 건물 나오는 시간 저장 같은 안내
  const [showMore, setShowMore] = useState(false);
  const [showOthers, setShowOthers] = useState(false); // "다른 경로"를 펼쳤는가
  const stopMeasureRef = useRef(() => {});
  const noticedRef = useRef(new Set()); // 이미 "곧 내리세요"를 알린 구간 번호
  const lastPosRef = useRef(null); // 마지막으로 받은 내 위치
  const nearStopRef = useRef(false); // 첫 정류소에 닿았는가
  const nearStopAtRef = useRef(null); // 첫 지하철 역에 닿은 시각(ms). 다시 물을 때 역 안에서 지난 시간을 보낸다
  const boardedRef = useRef(false); // 첫 정류소에 닿은 뒤 멀어졌는가 (= 버스를 탔다)
  const boardFrontRef = useRef(null); // 첫 버스를 탈 때의 프런티어 — 탄 버스의 후보들 (아래 "탄 버스 확인")
  const lostAtStopRef = useRef(null); // 정류장에서 맨 앞 버스가 목록에서 빠진 때 { vehId, at } (탔을 수 있어 잠깐 기다린다)
  const arrivedRef = useRef(new Set()); // "곧 와요"를 이미 알린 차 (차마다 한 번)
  const judgeRef = useRef(null); // 첫 차에 대한 판정 (judge.js). 탔거나 놓치면 기록한다
  // 완충 박스: 방금 프런티어 맨 앞에서 빠졌지만 아직 오고 있는 차 { vehId, head, at, etaSec, seenAt } (updateFront)
  const [boxed, setBoxed] = useState(null);
  const boxRef = useRef(null);
  const meterRef = useRef(null); // 첫 정류장까지 걷는 동안 내 속도를 잰다 (mypace.js)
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
  // 목적지에 도착했다: { name }. 안내를 끝내고 처음 찾은 경로 목록 대신 이 판을 띄운다 (2026-12-05 실제 서비스 시험:
  // 남성역에 닿았는데 숭실대에서 찾았던 "742 숭실대중문앞에서 타요" 목록이 다시 나왔다)
  const [arrived, setArrived] = useState(null);
  // 마지막 구간에서 내린 뒤 목적지까지 남은 거리(m). 내리기 전이면 null
  const [endLeftM, setEndLeftM] = useState(null);
  const offRef = useRef(false); // 마지막 구간에서 내릴 곳에 닿았는가 (위치를 받는 함수가 처음 렌더의 값을 쥐고 있어 ref로)
  const offAtMRef = useRef(0); // 내린 뒤 걷는 길을 따라 지나온 거리

  // 즐겨찾기 목적지 (최대 5개, favorites.js의 MAX_FAVORITES). 첫 화면에 카드로, 도착 줄의 별로 넣고 뺀다. 잠금화면 알림에서 바로 연다.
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
    if (n) {
      speakAgainOnFirstTouch(); // 누르지 않고 열려 소리가 막힌다. 첫 터치에 다시 읽는다
      goFavRef.current(n);
    }
    if (!("serviceWorker" in navigator)) return;
    const onMessage = (e) => {
      if (e.data?.type !== "ron-fav") return; // 이미 열려 있을 때
      speakAgainOnFirstTouch();
      goFavRef.current(e.data.fav);
    };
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
  useEffect(() => {
    if (!arrived) return;
    const timer = setTimeout(() => setArrived(null), ARRIVED_SHOW_MS);
    return () => clearTimeout(timer);
  }, [arrived]);
  useEffect(() => {
    if (dest) setArrived(null); // 새 목적지를 고르면 도착 판을 치운다
  }, [dest]);
  // 버스를 탔다: { legIndex, vehId }. 탄 뒤에는 지도에 버스를 띄우지 않고 경유 정류소와 도착 시각을 보여 준다.
  const [onBoard, setOnBoard] = useState(null);
  const [rideStops, setRideStops] = useState(null); // { alightSeq, stops, at } 경유 정류소
  const lastStopsRef = useRef(null); // 마지막으로 받은 경유 정류소 + 구간. 내릴 때가 되면 rideStops는 비지만, 남은 정거장 수를 세는 데 쓴다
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
  const frontReqRef = useRef(0); // 프런티어 다시 구하기(updateFront) 요청 번호. 마지막 요청의 답만 쓴다
  const lastFrontAtRef = useRef(0); // 마지막으로 프런티어를 다시 구한 시각(ms)
  // 갈아타려고 경로를 새로 찾은 뒤, 아직 앞 차에 타고 있는 동안 { position: 내릴 곳, until: 내릴 시각(ms), alightName }.
  // 그동안 다시 구할 때는 버스 안의 GPS 대신 내릴 곳 + 남은 시간으로 묻는다 (transferNow)
  const transferRef = useRef(null);
  const lastTransferRef = useRef(null); // 마지막으로 갈아타려고 새로 찾은 곳 { key: 내린 곳, at }. 같은 곳에서 거듭 찾지 않게
  // 아슬아슬한 차가 떠 있는 동안 정류장 쪽으로 다가가는지 { vehId, dist: 마지막으로 다시 구한 때 정류장까지(m), movedAt: 마지막으로 다가간 시각 }
  const closerRef = useRef(null);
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
  // 처음 띄울 때·다시 구할 때도 "아슬아슬해요" (2026-12-04 사용자 요청: 전속력 2분 29초인데 놓친 버스가 2분 뒤).
  // 놓친 버스 가운데 전속력으로 NEAR_MISS_SEC 안쪽 차이로 못 타는 차가 있으면 완충 박스와 같은 꼴로 위에 띄운다.
  // 완충 박스(boxed)가 있으면 그것이 먼저다. 화면에만 띄우고 말·진동은 하지 않는다
  const nearMiss = (() => {
    if (boxed || !ride || ride.done || riding || !missed.length) return null;
    const sprint = ride.answer?.mySec?.sprint;
    if (sprint == null) return null;
    const seenAt = front && ride.legIndex === 0 ? front.at : ride.askedAt;
    const close = missed
      .filter((m) => m.busEtaSec != null && m.busEtaSec > 0 && sprint - m.busEtaSec <= NEAR_MISS_SEC)
      .sort((a, b) => b.busEtaSec - a.busEtaSec)[0]; // 가장 늦게 오는 차가 가장 아슬아슬하다
    if (!close) return null;
    // still: 딱지의 "N분 뒤"를 아래 "놓친 버스" 줄과 같은 값으로 둔다 (둘 다 다시 구할 때 바뀐다. 따로 세면 1분씩 어긋났다)
    const box = { vehId: close.vehId, head: { routeName: close.routeName, legs: [{ mode: close.mode }] },
                  etaSec: close.busEtaSec, seenAt: seenAt ?? Date.now(), still: true };
    return box;
  })();
  const topBox = boxed ?? nearMiss;
  const topBoxRef = useRef(null); // 위치를 받는 함수(approach)가 지금 값을 보도록
  topBoxRef.current = topBox;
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
    if (walking) return []; // 걸어서 갈 때는 버스를 띄우지 않는다 (탈 버스가 없다. 호출도 아낀다)
    if (ride?.done) return []; // 내릴 때가 됐다. 버스를 더 받지 않는다 (null이면 지도가 후보 노선을 다 받는다)
    if (!ride || !guide) return null;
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

  // 지금 구간의 걷는 길. 답이 곧은 거리(walkSource "straight": 정류소 곁이거나 걷는 길을 못 받았다)로 오면 길과 횡단보도가
  // 비어 있다. 그때는 이 구간에서 앞서 받은 걷는 길을 계속 쓴다 — 지나온 부분은 지도가 지운다 (2026-12-04 상도역:
  // 정류소 앞에서 회색 길과 건널 횡단보도가 사라졌다)
  const realWalkRef = useRef(null); // { session, legIndex, path, crossings }
  const walkOf = (a) => {
    if (!a) return null;
    if (a.walkSource === "straight" || !((a.walkPath?.length ?? 0) >= 2)) {
      const k = realWalkRef.current;
      return k && k.session === sessionRef.current && k.legIndex === ride?.legIndex ? k : null;
    }
    if (ride && !ride.done) {
      realWalkRef.current = { session: sessionRef.current, legIndex: ride.legIndex, path: a.walkPath, crossings: a.crossings ?? [] };
    }
    return { path: a.walkPath, crossings: a.crossings ?? [] };
  };
  const nowWalk = ride && !ride.done
    ? (ride.legIndex === 0 ? walkOf(ride.answer) ?? walkOf(guide?.first) : walkOf(ride.answer))
    : null;

  // 가는 길목의 횡단보도 표시 (지도의 아이콘). 지금 걷는 길과 앞으로 걸을 길만:
  //   첫 정류소까지(첫 구간을 타기 전), 갈아타러 걷는 길(지금 구간부터), 마지막 정류소 → 목적지.
  //   첫 길은 달릴지 말지 답(서버 build_answer)의 crossings, 나머지는 경로 계산(trip.plan)이 미리 구해 둔 것이다.
  const walkMarks = (() => {
    if (walking && plan?.walk) return plan.walk.crossings ?? [];
    if (!ride || !guide) return [];
    if (ride.done) return guide.endCrossings ?? []; // 내릴 때가 됐으면 남은 것은 목적지까지 걷는 길이다
    const out = [];
    if (ride.legIndex === 0) out.push(...(nowWalk?.crossings ?? []));
    guide.legs.forEach((l, j) => {
      if (j < 1 || j < ride.legIndex) return;
      out.push(...((j === ride.legIndex ? nowWalk?.crossings : null) ?? l.walkCrossings ?? []));
    });
    out.push(...(guide.endCrossings ?? []));
    return out;
  })();
  const marksKey = walkMarks.map((m) => `${m.lat},${m.lng},${m.kind},${m.source}`).join("|");

  // 걸어갈 길의 선들 (지도의 회색 선). 횡단보도 표시와 같은 구간들: 첫 정류소까지, 갈아타러 걷는 길, 마지막 → 목적지.
  // 첫 길은 달릴지 말지 답의 walkPath(지금 위치에서 다시 구한 것), 나머지는 경로 계산이 미리 구해 둔 것이다.
  const walkLines = (() => {
    if (walking && plan?.walk) return (plan.walk.path?.length ?? 0) >= 2 ? [plan.walk.path] : [];
    if (!ride || !guide) return [];
    // 내릴 때가 됐으면 목적지까지 걷는 길만 남긴다 (2026-12-04 사용자: "곧 내려요"에서 노선 선만 남았다)
    if (ride.done) return (guide.endPath?.length ?? 0) >= 2 ? [guide.endPath] : [];
    const out = [];
    if (ride.legIndex === 0) out.push(nowWalk?.path);
    guide.legs.forEach((l, j) => {
      if (j < 1 || j < ride.legIndex) return;
      out.push((j === ride.legIndex ? nowWalk?.path : null) ?? l.walkPath);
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
      // 지금 몇 번째 구간인가, 그 구간의 차에 타 있는가. 지도가 지나온 구간의 노선 선을 지우고, 탄 구간은 지나온 만큼 자른다 (2026-12-04 사용자)
      legAt: ride?.legIndex ?? null,
      onBus: Boolean(riding || ride?.done),
      showAll: showMore, // 자세히 보기를 펼치면 지도에 숨겨 둔 버스도 보여 준다
      cardFolded: mini && ride != null, // 카드를 접었는가. 접고 펼 때 지도를 카드가 가리지 않는 곳에 다시 맞춘다
    });
    // onTripChange는 App이 매번 새로 만드는 함수라 넣지 않는다. 값이 바뀔 때만 알린다.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dest, plan, chosen, guide, targetVehId, backupKey, missedKey, overlayKey, mapRoutesKey, paused, ride != null, showMore,
      ride?.legIndex, riding, ride?.done,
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
  // 내린 뒤 목적지까지 걷는 동안에도 위치를 본다: 도착하면 안내를 끝낸다 (2026-12-04 사용자: 도착했는데 안 끝났다)
  const tracking = ride != null;
  const arriveSinceRef = useRef(null);
  const destRef = useRef(dest); // 위치를 따라가는 효과는 처음 렌더의 값을 쥐고 있어서 목적지는 ref로 읽는다
  destRef.current = dest;
  // 걸으며 건넌 횡단보도의 출발·건넘 순간을 저절로 잡아 보낸다 (crossingWatch.js, 3단계). 화면에는 아무것도 띄우지 않는다
  const walkMarksRef = useRef([]);
  walkMarksRef.current = walkMarks;
  useEffect(() => {
    if (!tracking) return;
    const crossed = crossingWatch(() => walkMarksRef.current, () => rideRef.current?.answer?.ticket ?? null);
    return watchPosition((p) => {
      lastPosRef.current = p;
      onPosition?.(p);
      approach(p);
      crossed(p);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tracking]);

  // 걸어서만 가는 동안에도 위치를 따라간다 (2026-12-04): 건넌 횡단보도 기록(표는 서버 _walk_only의 ticket)과 내 걸음 속도.
  // 걸음 속도는 이 폰에만 쌓는다. 서버로 보내는 속도 기록은 버스 답의 표가 있어야 해서 보내지 않는다
  const walkingPlan = walking ? plan?.walk ?? null : null;
  useEffect(() => {
    if (!walkingPlan) return;
    const ticket = walkingPlan.ticket ?? null;
    const crossed = crossingWatch(() => walkMarksRef.current, () => ticket);
    const meter = paceMeter(distanceTo);
    walkAtMRef.current = 0;
    setWalkLeftM(null);
    return watchPosition((p) => {
      lastPosRef.current = p;
      onPosition?.(p);
      meter(p);
      crossed(p);
      // 목적지에 닿았으면 끝낸다. 전에는 걸어서만 갈 때 도착을 보지 않아 다 와서도 "2분"에 멈춰 있었다
      // (2026-12-05 실제 서비스 시험, 숭실대 → 스타벅스 숭실대입구역점)
      const d = destRef.current;
      if (d && (p.accuracy ?? Infinity) <= 50 && distanceTo(p, d) <= ARRIVED_M) {
        tell(`${d.name}에 도착했어요.`, BUZZ.notice);
        reset();
        setWord("");
        setArrived({ name: d.name });
        return;
      }
      // 남은 거리: 걷는 길을 따라 잰다(지도의 회색 선을 지우는 것과 같은 방식). 길에서 벗어났으면 곧은 거리
      const path = walkingPlan.path;
      const cut = (path?.length ?? 0) >= 2 ? trimWalk(path, p, walkAtMRef.current) : null;
      let left = null;
      if (cut) {
        walkAtMRef.current = cut.atM;
        left = 0;
        for (let k = 1; k < cut.path.length; k++) {
          left += distanceTo({ lat: cut.path[k - 1][0], lng: cut.path[k - 1][1] }, { lat: cut.path[k][0], lng: cut.path[k][1] });
        }
      } else if (d) {
        left = distanceTo(p, d);
      }
      if (left != null) setWalkLeftM(Math.round(left / 10) * 10);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [walkingPlan]);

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
        boardNow(0, null);
        return;
      }
      if (Date.now() - guideStartRef.current > GUIDE_MAX_MS) {
        setPaused(true);
        return;
      }
      // ↻ 다시 확인이 도는 중이면 건너뛴다. 둘이 겹치면 같은 안내를 두 번 말한다 (2026-12-04 버그 점검)
      if (busyRef.current) return;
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

  // 완충 박스에 차를 넣으면 BOX_RECHECK_MS 뒤에 한 번 더 본다 (30초마다 도는 다시 구하기를 기다리지 않는다)
  useEffect(() => {
    if (!boxed) return;
    const timer = setTimeout(() => {
      if (!boxRef.current || boardedRef.current || busyRef.current || document.hidden) return;
      updateFront(false).then((lead) => {
        if (lead) replan(dest, lead);
      });
    }, BOX_RECHECK_MS);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [boxed?.at]);

  // 정류장(역)에 닿아 기다리는 중: 탈 차가 곧 오면(ARRIVING_SEC 안) 한 번 알린다. 두리번거리느라 화면을 보기 어렵다 (voice.js)
  // 프런티어를 받을 때마다 그 차가 올 때에 맞춰 한 번 보고, 정류장에 닿는 순간(approach)에도 본다.
  function maybeArriving() {
    const f = frontRef.current;
    const head = f?.options?.[0];
    if (!head || boardedRef.current || !nearStopRef.current || rideRef.current?.legIndex !== 0) return;
    if (head.vehId == null || head.busEtaSec == null || arrivedRef.current.has(head.vehId)) return;
    const left = head.busEtaSec - (Date.now() - f.at) / 1000;
    if (left > ARRIVING_SEC || left < -ARRIVING_SEC) return; // 아직 멀다 / 이미 왔다 갔다
    arrivedRef.current.add(head.vehId);
    tell(arrivingSay(vehicleWord(head.legs[0])), BUZZ.notice);
  }
  useEffect(() => {
    const head = front?.options?.[0];
    if (!waiting || head?.busEtaSec == null) return;
    const timer = setTimeout(maybeArriving, Math.max(0, front.at + (head.busEtaSec - ARRIVING_SEC) * 1000 - Date.now()));
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [waiting, front]);

  useEffect(() => {
    const leg = riding && guide ? guide.legs[onBoard.legIndex] : null;
    // 지하철은 열차 번호를 몰라도 탄 뒤 지난 시간으로 역을 어림한다 (fetchSubwayRide의 sinceBoard)
    if (!leg || (!onBoard.vehId && !isSubway(leg))) {
      setRideStops(null);
      return;
    }
    let stopped = false;
    const load = () => {
      if (document.hidden) return;
      (isSubway(leg)
        ? fetchSubwayRide({ leg, trainNo: onBoard.vehId, sinceBoardSec: (Date.now() - onBoard.at) / 1000 })
        : fetchRide({ routeId: leg.routeId, vehId: onBoard.vehId, boardSeq: leg.board.seq, alightId: leg.alight.id,
            alightName: leg.alight.name }))
        .then((data) => {
          if (stopped) return;
          const got = { ...data, at: Date.now() };
          setRideStops(got);
          lastStopsRef.current = { ...got, legIndex: onBoard.legIndex };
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

  // 탄 버스 확인 (2026-12-04 사용자: 752를 탔는데 753 탑승 중으로 안내했다). "탔다"는 정류소에서 멀어진 것으로만 알아서,
  // 그때 타라고 한 버스를 탄 버스로 정했다. 탄 뒤 RIDE_CHECK_MS 동안 탈 때의 후보 버스들(프런티어의 버스와 놓친 버스)의
  // 위치를 받아, 나와 함께 가는 버스가 다른 버스면 그 버스로 바꾼다. 정한 버스가 두 번 내 곁에 있으면 그만 본다.
  const checkingBus = riding && onBoard?.legIndex === 0 && !isSubway(guide?.legs?.[0]);
  useEffect(() => {
    if (!checkingBus) return;
    const cands = frontCands(boardFrontRef.current);
    if (cands.size < 2) return;
    let stopped = false;
    let sure = 0;
    const started = Date.now();
    const check = async () => {
      if (stopped || document.hidden || Date.now() - started > RIDE_CHECK_MS) return;
      const me = lastPosRef.current;
      if (!me || !(me.accuracy <= 50)) return;
      const routes = [...new Set([...cands.values()].map((c) => c.routeId))];
      const got = await Promise.all(routes.map((r) => fetchBuses(r).catch(() => null)));
      if (stopped) return;
      const away = new Map();
      for (const g of got) for (const b of g?.buses ?? []) if (cands.has(b.vehId)) away.set(b.vehId, distanceM(me, b));
      const nowId = onBoardRef.current?.vehId;
      const mine = away.get(nowId) ?? Infinity;
      if (mine <= RIDE_NEAR_M) {
        sure += 1;
        if (sure >= 2) stopped = true;
        return;
      }
      let best = null;
      for (const [id, d] of away) if (!best || d < best.d) best = { id, d };
      if (!best || best.id === nowId || best.d > RIDE_NEAR_M || mine <= best.d + RIDE_GAP_M) return;
      const c = cands.get(best.id);
      const b = { ...onBoardRef.current, vehId: best.id };
      onBoardRef.current = b;
      setOnBoard(b);
      setGuide(c.option);
      setFlash({ text: `${c.option.routeName ?? c.option.legs[0].routeName}번에 탄 것으로 바꿨어요.`, at: Date.now() });
      sure = 0;
    };
    check();
    const timer = setInterval(check, RIDE_CHECK_EVERY_MS);
    return () => {
      stopped = true;
      clearInterval(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [checkingBus]);

  // 정류장을 못 거쳐도 탄 것을 알아챈다 (SNIFF_*). 버스 구간을 기다리거나 걸어가는 동안만 본다.
  // 첫 구간은 프런티어의 버스·놓친 버스 가운데, 그 뒤 구간은 그 노선의 아무 버스나 후보로 본다
  const sniffLeg = active && !riding && !isSubway(guide?.legs?.[ride?.legIndex]) ? ride.legIndex : null;
  useEffect(() => {
    if (sniffLeg == null) return;
    let stopped = false;
    let last = null; // 지난번 확인 { at, lat, lng }
    let seen = { vehId: null, times: 0 };
    const check = async () => {
      if (stopped || document.hidden) return;
      const me = lastPosRef.current;
      const i = rideRef.current?.legIndex;
      const g = guideRef.current;
      if (!me || !(me.accuracy <= 50) || i !== sniffLeg || !g || onBoardRef.current?.legIndex === i) return;
      const prev = last;
      last = { at: Date.now(), lat: me.lat, lng: me.lng };
      const fast = prev && distanceTo(prev, me) / ((last.at - prev.at) / 1000) >= SNIFF_MPS;
      if (!fast) {
        seen = { vehId: null, times: 0 };
        return;
      }
      const leg = g.legs[i];
      const cands = i === 0 ? frontCands(frontRef.current) : new Map();
      const routes = new Set([leg.routeId, ...[...cands.values()].map((c) => c.routeId)]);
      const got = await Promise.all([...routes].map((r) => fetchBuses(r).catch(() => null)));
      if (stopped || onBoardRef.current?.legIndex === i) return;
      let best = null;
      got.forEach((res, k) => {
        const routeId = [...routes][k];
        for (const b of res?.buses ?? []) {
          // 첫 구간: 후보에 있는 차(또는 이 구간 노선의 차). 뒤 구간: 이 구간 노선의 차
          if (i === 0 && !cands.has(b.vehId) && routeId !== leg.routeId) continue;
          const d = distanceM(me, b);
          if (d <= RIDE_NEAR_M && (!best || d < best.d)) best = { vehId: b.vehId, d, routeId };
        }
      });
      if (!best) {
        seen = { vehId: null, times: 0 };
        return;
      }
      seen = seen.vehId === best.vehId ? { vehId: best.vehId, times: seen.times + 1 } : { vehId: best.vehId, times: 1 };
      if (seen.times < SNIFF_TIMES) return;
      stopped = true;
      const c = cands.get(best.vehId);
      boardNow(i, Math.round(distanceTo(me, leg.board)), { vehId: best.vehId, option: c?.option ?? null });
      const name = c?.option?.routeName ?? c?.option?.legs?.[0]?.routeName ?? leg.routeName;
      tell(`${name}번 버스에 탄 것 같아요. 탑승 안내로 바꿀게요.`, BUZZ.notice);
      setFlash({ text: `${name}번에 탄 것으로 보고 탑승 안내로 바꿨어요.`, at: Date.now() });
    };
    const timer = setInterval(check, SNIFF_EVERY_MS);
    check();
    return () => {
      stopped = true;
      clearInterval(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sniffLeg]);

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
      if (nearStopRef.current && at != null && Date.now() > at + SUBWAY_BOARD_AFTER_MS) boardNow(i, null);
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
  const recognizerRef = useRef(null); // 듣는 중인 인식기. 목적지를 고르거나 화면을 닫으면 멈춘다(늦게 온 결과가 안내를 덮지 않게)
  useEffect(() => () => recognizerRef.current?.abort(), []);
  function listen() {
    if (!SpeechRecognizer || listening) return;
    const r = new SpeechRecognizer();
    recognizerRef.current = r;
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
    r.onend = () => {
      setListening(false);
      if (recognizerRef.current === r) recognizerRef.current = null;
    };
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
    recognizerRef.current?.abort();
    setDest(place);
    setPlaces(null);
    await replan(place);
  }

  // lead: 안내를 시작할 때 소리 맨 앞에 붙일 말 (저절로 새로 찾을 때 "750A번 버스는 놓쳤습니다.")
  // at: 갈아탈 때(noticeAlight) { position: 내릴 곳, exitSec: 아직 타고 갈 시간, alightName }. 지금 위치 대신 그 자리에서 찾는다.
  // 안내를 시작했으면(또는 걸어서 가는 길을 띄웠으면) true
  async function replan(target = dest, lead = "", at = null) {
    if (!target || busyRef.current) return false;
    setBusy("경로를 찾는 중…");
    setError(null);
    endRide();
    transferRef.current = at ? { position: at.position, until: Date.now() + at.exitSec * 1000, alightName: at.alightName } : null;
    const s = sessionRef.current;
    try {
      let position = at?.position;
      if (!position) {
        position = await getPosition();
        if (stale(s)) return false;
        lastPosRef.current = position;
        onPosition?.(position);
      }
      const exitSec = at ? at.exitSec : exitFor(position);
      const data = await planTrip(position, target, exitSec);
      if (stale(s)) return false;
      setPlan({ candidates: data.candidates, walk: data.walk ?? null, plannedAt: Date.now() });
      // 걸어서 가는 게 가장 빠른 버스·지하철보다 늦지 않으면(또는 목적지가 가까워 버스를 찾지 않았으면) 걷는 길을 안내한다.
      // 걷는 시간에는 실제 걷는 길과 횡단보도 신호 대기가 들어 있다. 버스는 "다른 경로"에 남는다
      const bestBus = data.candidates.find((c) => c.totalSec != null);
      if (data.walk && (!bestBus || data.walk.totalSec <= bestBus.totalSec)) {
        setWalking(true);
        return true;
      }
      if (data.candidates.length === 0) {
        if (!at) setError("버스로 가는 경로를 찾지 못했어요.");
        return false;
      }
      if (data.frontier?.options?.length > 0) {
        // 1등 경로의 정류소에서, 목적지에 가장 빨리 닿는 버스부터 안내한다.
        const f = { ...data.frontier, at: Date.now() }; // { stop, options, missed, at }
        setFront(f);
        startFront(f, position, exitSec, null, lead);
        return true;
      } else {
        // 프런티어가 없다(1등 경로의 정류소에 지금 탈 수 있는 버스가 없다). 1등 후보 하나로 프런티어를 다시 구해 본다.
        const best = Math.max(0, data.candidates.findIndex((c) => c.totalSec != null));
        setChosen(best);
        const ok = await startFrontFor(data.candidates[best], position, lead, target);
        if (!ok && !stale(s)) await startRide(data.candidates[best], position);
        return !stale(s);
      }
    } catch (e) {
      if (!stale(s) && !at) setError(e.message); // 갈아탈 때는 부른 쪽이 원래 안내로 돌아간다
      return false;
    } finally {
      if (!stale(s)) setBusy(null);
    }
  }

  // 갈아타려고 새로 찾은 경로의 앞 차에 아직 타고 있으면 { position: 내릴 곳, exitSec: 남은 시간(초) }, 아니면 null
  function transferNow() {
    const t = transferRef.current;
    if (!t) return null;
    const left = (t.until - Date.now()) / 1000;
    if (left <= 0) {
      transferRef.current = null;
      return null;
    }
    return { position: t.position, exitSec: Math.min(900, left), alightName: t.alightName };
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
    clearGuideNote();
    stopMeasureRef.current();
    noticedRef.current = new Set();
    nearStopRef.current = false;
    nearStopAtRef.current = null;
    boardedRef.current = false;
    lostAtStopRef.current = null;
    arriveSinceRef.current = null;
    arrivedRef.current = new Set();
    judgeRef.current = null; // 도중에 끝냈으면 탔는지 모른다. 기록하지 않는다
    clearBox();
    endMeter();
    setRide(null);
    transferRef.current = null;
    setWalking(false);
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
    lastStopsRef.current = null;
    setBuilding(null);
    setMini(false);
    setEndLeftM(null);
    offRef.current = false;
    offAtMRef.current = 0;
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
  // quiet: 완충 박스에 차를 넣어 둔 동안. 화면만 바꾸고 말·진동·판정은 건드리지 않는다 (판정은 박스의 차에 그대로 있다)
  function startFront(f, position, exitSec, before, lead = "", quiet = false) {
    const head = f.options[0];
    const next = f.options[1];
    const answer = frontAnswer(head, next);
    setGuide(head);
    setRide({ legIndex: 0, answer, position, exitSec, askedAt: Date.now(), done: false });
    if (quiet) return false;
    if (!before) clearBox();
    const place = voicePlace(head.legs[0]);
    const prevPace = rideRef.current?.answer?.answer; // 바로 전까지의 걸음 (setRide 전이라 옛 값이다)
    let say;
    if (!before) {
      guideStartRef.current = Date.now();
      setPaused(false);
      const t = transferNow();
      // 갈아탈 때: "곧 ○○에서 내리세요. (다음 차 답)"으로 말한다. 아직 타고 있으니 걸음 속도·건물 나오는 시간은 재지 않는다
      say = t ? alightSay(t.alightName, { answer, place, word: vehicleWord(head.legs[0]) })
        : startSay(answer, place, vehicleWord(head.legs[0]), lead);
      judgeRef.current = openJudge(answer, head.vehId, head.mode);
      meterRef.current = t ? null : paceMeter(distanceTo, answer?.ticket);
      stopMeasureRef.current();
      stopMeasureRef.current = () => {};
      if (!t) {
        // 건물 나오는 시간은 처음 안내할 때만 잰다.
        const askedAt = Date.now();
        stopMeasureRef.current = measureExit(position, askedAt, (sec) => {
          report("exit", { sec, accuracyM: position.accuracy }, answer?.ticket); // 익명, 위치는 보내지 않는다
          savePlace(position, sec);
          setNote(`건물 나오는 시간 ${Math.round(sec)}초를 이 장소에 저장했습니다.`);
          setBuilding(null);
          setRide((r) => (r ? { ...r, exitSec: 0 } : r)); // 밖으로 나왔다. 다시 구할 때 나오는 시간을 더하지 않는다
        });
        startBuilding(position);
      }
    } else if (!f.options.some((o) => o.vehId === before.vehId)) {
      say = missedSay(answer, place, vehicleWord(head.legs[0]));
      judgeRef.current = openJudge(answer, head.vehId, head.mode); // 놓친 기록은 updateFront가 남겼다
    } else {
      // 같은 버스든 더 빠른 버스로 바뀌었든, 걸음이 바뀌었을 때만 말한다(걸으세요 → 뛰세요, 뛰세요 → 걸어도 돼요).
      // 어느 버스인지는 소리로 말하지 않는다. 걷는 중에는 갈 곳과 걸음만 알면 되고, 번호는 정류장에서 화면을 본다 (voice.js)
      say = paceSay(prevPace, answer, vehicleWord(head.legs[0]));
      // 더 빠른 차로 바뀌었으면 판정도 그 차로 새로 연다 (앞 차를 놓친 것이 아니다)
      judgeRef.current = head.vehId === before.vehId ? updateJudge(judgeRef.current, answer) : openJudge(answer, head.vehId, head.mode);
    }
    if (say) tell(say, buzzFor(answer));
    // 사용자가 누르지 않았는데 바뀌었으면 화면에도 잠깐 알린다.
    // lead가 있으면 저절로 경로를 새로 찾은 것이고(맨 앞 버스를 놓쳤다 등), before가 있으면 같은 정류소에서 탈 버스가 바뀐 것이다.
    const changed = before != null && head.vehId !== before.vehId;
    if (!before && lead) setFlash({ text: "경로가 바뀌었어요.", at: Date.now() });
    else if (changed) setFlash({ text: "탈 버스가 바뀌었어요.", at: Date.now() });
    return Boolean(say) || changed;
  }

  // 프런티어를 다시 구한다. fresh가 참이면 지금 위치를 새로 받는다(다시 확인), 아니면 마지막으로 받은 위치를 쓴다.
  async function updateFront(fresh) {
    const f = frontRef.current;
    const r = rideRef.current;
    if (!f || !r || r.legIndex !== 0 || !dest || boardedRef.current) return; // 탄 뒤에는 정류소 버스를 다시 구하지 않는다
    const s = sessionRef.current;
    // 요청 번호. 같은 안내 안에서 두 번 겹쳐 물었을 때, 늦게 돌아온 옛 답이 새 답을 덮지 않게 마지막 것만 쓴다
    const req = ++frontReqRef.current;
    lastFrontAtRef.current = Date.now();
    try {
      let position = lastPosRef.current;
      if (fresh || !position) {
        position = await getPosition();
        if (stale(s)) return null;
        lastPosRef.current = position;
        onPosition?.(position);
      }
      // 갈아타려고 새로 찾은 경로의 앞 차에 아직 타고 있으면 버스 안의 GPS 대신 내릴 곳 + 남은 시간으로 묻는다
      const t = transferNow();
      if (t) position = t.position;
      const askExit = t ? t.exitSec : r.exitSec ?? 0;
      // 맨 앞과 다음 버스 두 대가 쓰는 후보만 돌려보낸다(많아야 FRONTIER_ROUTES개). 묻는 노선이 적을수록 도착 예측 호출이 준다.
      // 그 밖의 노선은 다시 구할 때 보지 않는다. 맨 앞을 놓치면 경로를 새로 찾으므로 그때 다시 들어온다.
      const sent = [];
      const key = (legs) => legs.map((l) => `${l.routeId}:${l.alight.id}`).join("|");
      for (const c of f.only ?? f.options.slice(0, FRONTIER_ROUTES)) {
        if (c.legs[0].board.id !== f.stop.id || sent.some((s) => key(s.legs) === key(c.legs))) continue;
        sent.push({ legs: c.legs, apiMinutes: c.apiMinutes ?? 0, distanceM: c.distanceM ?? 0 });
      }
      // 지하철 역에 닿은 뒤면 그동안 역 안으로 들어간 시간을 보낸다. 안 보내면 30초마다 입구→승강장 시간을 처음부터 더해
      // 탈 열차가 계속 다음 열차로 밀리고 "탔다"가 되지 않았다 (2026-12-05 실제 서비스 시험, 숭실대입구 7호선)
      const inside = !t && nearStopAtRef.current != null ? (Date.now() - nearStopAtRef.current) / 1000 : 0;
      const data = await refreshFrontier(position, dest, f.stop.id, sent.slice(0, FRONTIER_ROUTES), askExit, inside);
      if (stale(s) || rideRef.current?.legIndex !== 0) return null; // 그사이 끝냈거나 바꿨거나 갈아탔다
      if (req !== frontReqRef.current) return null; // 더 나중에 보낸 요청이 있다
      const nf = { stop: data.stop ?? f.stop, options: data.options ?? [], missed: data.missed ?? [], at: Date.now(), only: f.only };
      const exitSec = askExit;
      const has = (id) => nf.options.some((o) => o.vehId === id);
      const coming = (id) => nf.missed.find((m) => m.vehId === id);
      // 완충 박스. 맨 앞 차가 빠졌는데 아직 오고 있으면(못 탐 목록에 있다) 바로 "놓쳤어요"라고 하지 않는다.
      // 도착 예측이 몇 초만 흔들려도 빠졌다 돌아오기 때문이다. 박스에 넣고 BOX_RECHECK_MS 뒤에 한 번 더 본다.
      //   돌아왔다 → 아무 일 없던 것처럼 그 차로 안내한다
      //   다시 봐도 빠졌다(또는 정류소를 지나 목록에서 사라졌다) → 그때 놓친 것으로 한다: 판정 기록·"놓쳤어요"·경로 새로 찾기
      // 박스에 있는 동안 화면은 다음 차를 맨 앞에 두고, 빠진 차는 "아슬아슬, 탈지는 직접 판단하세요"로 따로 보여 준다. 말·진동은 하지 않는다.
      let before = f.options[0];
      let lost = has(before.vehId) ? null : before;
      const box = boxRef.current;
      if (box) {
        if (has(box.vehId)) {
          clearBox();
          before = box.head;
          lost = null;
        } else if (coming(box.vehId) && (Date.now() - box.at < BOX_MIN_MS || stillCloser(box.vehId))) {
          // 정류장 쪽으로 다가가는 중이면(closerCheck) 20초가 지나도 놓쳤다고 하지 않고 계속 다시 본다 (2026-12-04)
          keepBox(coming(box.vehId)); // 아직 다시 보지 않았다 (같은 예측에서 나온 답)
          if (nf.options.length) {
            setFront(nf);
            startFront(nf, position, exitSec, before, "", true);
          }
          return null;
        } else {
          clearBox();
          before = box.head;
          lost = box.head;
        }
      } else if (lost && coming(lost.vehId)) {
        openBox(lost, coming(lost.vehId));
        if (nf.options.length) {
          setFront(nf);
          startFront(nf, position, exitSec, before, "", true);
        }
        return null;
      }
      if (!nf.options.length) {
        // 이 정류소에서 지금 탈 수 있는 버스가 없다. 다른 정류소까지 넣어 새로 찾는다.
        const subwayStop = isSubway(f.options[0]?.legs?.[0]);
        const lead = wantReplan(subwayStop ? "이 역엔 탈 열차가 없어요." : "이 정류장엔 탈 버스가 없어요.");
        if (lead) return lead;
        setNote(subwayStop ? "지금 이 역에서 탈 수 있는 열차가 없어요. 새로 찾기를 눌러 주세요."
          : "지금 이 정류소에서 탈 수 있는 버스가 없어요. 새로 찾기를 눌러 주세요.");
        return null;
      }
      // 맨 앞 버스를 놓쳤으면(새 프런티어에 그 버스가 없다), 이 정류소의 다음 버스로 올리기 전에 경로를 새로 찾는다.
      // 놓친 지금은 다른 정류소에서 타는 경로가 더 빠를 수 있기 때문이다. 새로 찾은 1등이 다음 안내가 된다.
      // 서울시 경로 조회는 이때(그리고 이 정류소에 탈 버스가 없을 때)만 부른다.
      if (lost && nearStopRef.current) {
        // 정류장에 닿은 뒤 맨 앞 버스가 목록에서 빠졌다. 탔는데 아직 BOARDED_M 안일 수 있다(막혀서 천천히 간다).
        // 바로 "놓쳤어요"라고 하지 않고 LOST_AT_STOP_MS 동안은 그대로 둔다. 그사이 멀어지면 approach가 "탔다"로 본다
        // (2026-12-04 점검: 탄 직후 "놓쳤어요. 길을 바꿨어요."가 나왔다)
        const w = lostAtStopRef.current;
        if (!w || w.vehId !== lost.vehId) lostAtStopRef.current = { vehId: lost.vehId, at: Date.now() };
        if (!w || w.vehId !== lost.vehId || Date.now() - w.at < LOST_AT_STOP_MS) return null;
      }
      lostAtStopRef.current = null;
      if (lost) {
        // 정류장에 닿은 뒤 그 버스가 목록에서 빠졌으면 탔을 수도 있다(멀어지기 전). 모르니 기록하지 않는다
        if (judgeRef.current?.vehId === lost.vehId && !nearStopRef.current) scored(closeJudge(judgeRef.current, false));
        judgeRef.current = null;
        const lead = wantReplan("놓쳤어요.");
        if (lead) return lead;
      }
      setFront(nf);
      // "다시 확인"을 눌렀어도 바뀐 것이 없으면 말하지 않는다. 누른 사람은 화면을 보고 있다 (voice.js)
      startFront(nf, position, exitSec, before);
    } catch (e) {
      if (fresh && !stale(s)) setError(e.message);
    }
  }

  // 완충 박스 (updateFront). m은 못 탐 목록의 그 차 { vehId, busEtaSec }
  // 아슬아슬한 차(완충 박스 또는 처음부터 아슬아슬한 놓친 버스)가 떠 있는 동안, 정류장 쪽으로 CLOSER_M 다가갈 때마다
  // 30초를 기다리지 않고 바로 다시 구한다 (2026-12-04 사용자 요청). 그 차를 탈 수 있게 되면 그 차가 다시 맨 앞으로 온다.
  // 다시 구하기는 CLOSER_MIN_MS에 한 번까지. 위치 오차가 크면(CLOSER_ACCURACY_M 넘게) 흔들림일 수 있어 보지 않는다
  function closerCheck(position, leg) {
    const box = topBoxRef.current;
    if (!box || !frontRef.current) {
      closerRef.current = null;
      return;
    }
    if ((position.accuracy ?? Infinity) > CLOSER_ACCURACY_M) return;
    const dist = distanceTo(position, leg.board);
    const c = closerRef.current;
    if (!c || c.vehId !== box.vehId) {
      closerRef.current = { vehId: box.vehId, dist, movedAt: 0 };
      return;
    }
    if (c.dist - dist < CLOSER_M) {
      if (dist > c.dist + CLOSER_M) closerRef.current = { ...c, dist }; // 멀어졌으면 기준을 지금 자리로
      return;
    }
    if (Date.now() - lastFrontAtRef.current < CLOSER_MIN_MS || busyRef.current) return;
    closerRef.current = { ...c, dist, movedAt: Date.now() };
    updateFront(false).then((lead) => {
      if (lead) replan(destRef.current, lead);
    });
  }
  // 그 차를 보는 동안 최근(BOX_MIN_MS 안)에 정류장 쪽으로 다가갔는가
  function stillCloser(vehId) {
    const c = closerRef.current;
    return c != null && c.vehId === vehId && Date.now() - c.movedAt < BOX_MIN_MS;
  }

  function openBox(head, m) {
    const b = { vehId: head.vehId, head, at: Date.now(), etaSec: m.busEtaSec, seenAt: Date.now() };
    boxRef.current = b;
    setBoxed(b);
  }
  function keepBox(m) {
    const b = { ...boxRef.current, etaSec: m.busEtaSec, seenAt: Date.now() };
    boxRef.current = b;
    setBoxed(b);
  }
  function clearBox() {
    boxRef.current = null;
    setBoxed(null);
  }
  // 박스의 차가 화면 맨 앞 차보다 지금에 더 가까이 오는가 (탔다고 볼 차를 고를 때)
  function boxCloser(b) {
    const f = frontRef.current;
    const h = f?.options?.[0];
    const leftBox = boxLeftSec(b);
    const leftHead = h?.busEtaSec == null ? Infinity : h.busEtaSec - (Date.now() - f.at) / 1000;
    return Math.abs(leftBox) <= Math.abs(leftHead);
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
      const say = startSay(answer, voicePlace(c.legs[0]), vehicleWord(c.legs[0]));
      judgeRef.current = openJudge(answer, answer?.busVehId, isSubway(c.legs[0]) ? "subway" : "bus");
      meterRef.current = paceMeter(distanceTo, answer?.ticket);
      if (say) tell(say, buzzFor(answer));
      stopMeasureRef.current = measureExit(position, askedAt, (sec) => {
        report("exit", { sec, accuracyM: position.accuracy }, answer?.ticket); // 익명, 위치는 보내지 않는다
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

  // "다른 경로"에서 걸어서를 골랐다. 버스 안내를 끝내고 걷는 길을 보여 준다
  function startWalk() {
    if (busy || !plan?.walk) return;
    endRide();
    setWalking(true);
  }

  // "다른 경로"에서 하나를 누르면 그 경로로 바꿔 안내한다. 그 경로의 버스들로만 프런티어를 만들고, 못 만들면 그 경로로 바로 시작한다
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
  // target: 목적지. 목적지를 막 고른 때는 dest가 아직 옛 값이라(같은 렌더) 부르는 쪽이 넘긴다 (2026-12-04 점검)
  async function startFrontFor(c, position, lead = "", target = dest) {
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
      const data = await refreshFrontier(position, target, c.legs[0].board.id, one, exitSec);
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
      if (front && ride.legIndex === 0 && !boardedRef.current) {
        lead = await updateFront(true);
        return;
      }
      const position = await getPosition();
      lastPosRef.current = position;
      onPosition?.(position);
      const answer = await askLeg(guide, ride.legIndex, position, 0);
      if (stale(s) || rideRef.current?.legIndex !== ride.legIndex || rideRef.current?.done) return; // 그사이 끝냈거나 갈아탔거나 내릴 때가 됐다
      // 화면에만. 누른 사람은 화면을 본다. 그사이 바뀐 값(내릴 때 등)을 옛 ride로 덮지 않게 지금 값에 더한다
      setRide((r) => (r && !r.done && r.legIndex === ride.legIndex ? { ...r, answer, position, exitSec: 0, askedAt: Date.now() } : r));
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
    if (!now || !g) return;
    if (arrive(now, position)) return;
    if (now.done) {
      walkingOff(now, g, position);
      return;
    }
    // 건물 밖으로 나왔으면(오차가 작아지고 조금 움직였다) 건물 아이콘을 치운다. measureExit과 같은 기준이다.
    const b = buildingRef.current;
    // 걷는 길로 어림한 건물(byRoute)은 오차가 작은 채로 건물 안을 걸을 수 있어서 이 기준을 쓰지 않는다 (위의 효과가 치운다)
    if (b && !b.byRoute && (position.accuracy ?? Infinity) <= OUTSIDE_ACCURACY_M && distanceTo(position, b) >= OUTSIDE_MOVE_M) {
      setBuilding(null);
      setRide((r) => (r ? { ...r, exitSec: 0 } : r)); // 밖으로 나왔다. 다시 구할 때 나오는 시간을 더하지 않는다
    } else if (b && distanceTo(position, b) >= BUILDING_FOLLOW_M
               && (b.byRoute || (position.accuracy ?? Infinity) > OUTSIDE_ACCURACY_M)) {
      // 오차가 작은 위치로 옮기면 걸어 나와도 아이콘이 따라와 "나왔다"(OUTSIDE_MOVE_M)가 되지 않았다 (2026-12-04 점검)
      // 아직 건물 안이면 건물 표시는 지금 위치에 둔다. 처음 받은 위치가 오차가 커서 엉뚱한 곳일 수 있다
      // (2026-12-03 화면: 처음 위치의 건물 아이콘이 사당로 쪽에 남고, 지금 위치는 250 m 떨어진 건물이었다)
      setBuilding({ ...b, lat: position.lat, lng: position.lng, accuracy: Math.round(position.accuracy ?? 0) });
    }
    const i = now.legIndex;
    const leg = g.legs[i];
    if (i === 0 && !boardedRef.current && !nearStopRef.current) closerCheck(position, leg);
    // 내 걸음 속도: 첫 정류장(역)에 닿기 전, 걸어가는 동안만 잰다 (탄 뒤·정류장에서 기다리는 동안은 재지 않는다)
    if (i === 0 && !boardedRef.current && !nearStopRef.current) meterRef.current?.(position);
    // 탔는지: 탈 정류소에 닿았다가(STOP_REACHED_M 안) 멀어지면(BOARDED_M 밖) 탔다고 본다. 구간마다 따로 본다.
    // 그때 타라고 한 버스를 탄 버스로 기억한다. 경유 정류소의 도착 시각을 그 버스로 구한다.
    if (!(onBoardRef.current && onBoardRef.current.legIndex === i)) {
      const toStop = distanceTo(position, leg.board);
      const sub = isSubway(leg);
      if (toStop <= (sub ? SUBWAY_STATION_M : STOP_REACHED_M)) {
        if (sub && i === 0 && nearStopAtRef.current == null) nearStopAtRef.current = Date.now();
        nearStopRef.current = true;
        maybeArriving();
      }
      else if (nearStopRef.current && toStop > (sub ? SUBWAY_BOARDED_M : BOARDED_M)) boardNow(i, toStop);
    }
    const away = distanceTo(position, leg.alight);
    // 짧은 구간은 탈 정류소에서 이미 ALIGHT_NOTICE_M 안이라, 타기도 전에 "곧 내리세요"가 됐다 (2026-12-04 501번 숭실대입구역 → 상도역).
    // 그래서 탈 곳과 내릴 곳 사이 곧은 거리의 절반보다 가까워져야 알린다
    if (away > Math.min(ALIGHT_NOTICE_M, distanceTo(leg.board, leg.alight) / 2)) return;
    // 남은 시간을 "건물 나오는 시간" 자리에 넣는다. 지하철에서 내려 버스로 갈아타면 승강장에서 올라오는 시간도 더한다
    noticeAlight(i, away / (isSubway(leg) ? SUBWAY_MPS : BUS_MPS));
  }

  // 목적지에 닿았으면 안내를 끝낸다. 탄 뒤(또는 내릴 때가 된 뒤)에만 본다. 탄 버스를 잘못 알아도(752를 탔는데 753으로 앎)
  // 내릴 곳 알림은 안 오지만 목적지에는 닿으므로 여기서 끝난다. 끝냈으면 true
  function arrive(now, position) {
    const d = destRef.current;
    if (!d || !(boardedRef.current || now.done) || !((position.accuracy ?? Infinity) <= 50)
        || distanceTo(position, d) > ARRIVED_M) {
      arriveSinceRef.current = null;
      return false;
    }
    if (!now.done) {
      arriveSinceRef.current ??= Date.now();
      if (Date.now() - arriveSinceRef.current < ARRIVED_STAY_MS) return false;
    }
    tell(`${d.name}에 도착했어요.`, BUZZ.notice);
    // 안내를 끝내고 목적지·찾은 경로도 비운다. 남겨 두면 처음 찾은 경로 목록(출발지 기준)이 다시 나왔다
    reset();
    setWord(""); // 검색칸에 다 온 목적지 이름이 남아 있으면 또 찾으라는 것처럼 보인다
    setArrived({ name: d.name });
    return true;
  }

  // 마지막 구간에서 내릴 때가 된 뒤: 내릴 곳에 닿았으면 "내려서 걸으세요"로 바꾸고, 그 뒤로는 목적지까지 남은 거리를 센다.
  // 남은 거리는 걷는 길(endPath)을 따라 잰다(지도의 회색 선을 지우는 것과 같은 방식). 길에서 벗어났으면 곧은 거리
  function walkingOff(now, g, position) {
    const leg = g.legs[now.legIndex];
    if (!offRef.current) {
      if (!leg || distanceTo(position, leg.alight) > OFF_AT_M) return;
      offRef.current = true;
    }
    const d = destRef.current;
    const path = g.endPath;
    let left = null;
    const cut = (path?.length ?? 0) >= 2 ? trimWalk(path, position, offAtMRef.current) : null;
    if (cut) {
      offAtMRef.current = cut.atM;
      left = 0;
      for (let k = 1; k < cut.path.length; k++) {
        left += distanceTo({ lat: cut.path[k - 1][0], lng: cut.path[k - 1][1] }, { lat: cut.path[k][0], lng: cut.path[k][1] });
      }
    } else if (d) {
      left = distanceTo(position, d);
    }
    if (left != null) setEndLeftM(Math.round(left / 10) * 10);
  }

  // 판정이 맞았으면 잠깐 알린다 (모으는 재미. 맞은 수는 첫 화면의 🎯에 쌓인다, judge.js)
  function scored(right) {
    if (right) setFlash({ text: "판정이 맞았습니다.", at: Date.now(), score: true });
  }

  // 탔다. 그때 타라고 한 차를 탄 차로 기억한다. at: 탄 시각 (지하철 경유 역 시간을 어림할 때 쓴다)
  // 걸음 재기를 끝낸다. 이번에 잰 속도를 서버로 보낸다 (mypace.js finish)
  function endMeter() {
    meterRef.current?.finish?.();
    meterRef.current = null;
  }

  // awayM: 탔다고 본 순간 정류장(역)에서 떨어진 거리. 시간으로 본 것(지하철)이면 null
  // pick: 위치로 찾은 탄 차 { vehId, option } (SNIFF_*). option이 있으면 탄 뒤 안내를 그 차의 경로로
  function boardNow(i, awayM, pick = null) {
    // 익명 기록: "탔다" 판정 거리가 맞는지 보려고 (usage_log.py "board")
    report("board", { mode: isSubway(guideRef.current?.legs[i]) ? "subway" : "bus", awayM, byTime: awayM == null },
      rideRef.current?.answer?.ticket);
    let vehId = pick?.vehId ?? targetRef.current;
    if (i === 0) {
      boardedRef.current = true;
      boardFrontRef.current = frontRef.current;
      nearStopRef.current = true;
      // 완충 박스에 차가 있으면, 지금 막 오는 쪽(박스의 차와 화면 맨 앞 가운데)을 탔다고 본다
      const b = boxRef.current;
      if (pick) {
        if (pick.option) setGuide(pick.option);
      } else if (b && boxCloser(b)) {
        vehId = b.vehId;
        setGuide(b.head); // 탄 뒤 안내(경유 정류소·내릴 곳)는 그 차의 경로로
      }
      clearBox();
      // 판정: 탄 차가 처음 판정한 차와 같으면 탔다. 다른 차(뒤차 등)를 탔으면 그 판정의 차는 놓쳤다
      const j = judgeRef.current;
      if (j) scored(closeJudge(j, vehId == null || vehId === j.vehId));
      judgeRef.current = null;
      endMeter();
    }
    const boarded = { legIndex: i, vehId, at: Date.now() };
    onBoardRef.current = boarded;
    setOnBoard(boarded);
    clearGuideNote(); // 탔다. 걸음 안내 알림("뛰세요")을 치운다
  }

  // "곧 내리세요"와 다음 구간 안내. 구간마다 한 번. leftSec: 내릴 곳까지 남은 초
  async function noticeAlight(i, leftSec) {
    const now = rideRef.current;
    const g = guideRef.current;
    if (!now || now.done || !g || now.legIndex !== i || noticedRef.current.has(i)) return;
    // 갈아타려고 새로 찾은 경로의 앞 차에 아직 타고 있다. 새 경로의 첫 구간은 아직 타지도 않았으니 "곧 내리세요"가 아니다
    if (transferNow()) return;
    const leg = g.legs[i];
    noticedRef.current.add(i);
    boardedRef.current = true; // 내릴 곳 가까이 왔으면 탄 것이다
    if (i === 0 && judgeRef.current) {
      // 탄 것을 못 알아챘어도 내릴 곳까지 왔으면 탔다. 다른 차를 탔는지는 타라고 한 차로 본다 (boardNow와 같게)
      scored(closeJudge(judgeRef.current, targetRef.current == null || targetRef.current === judgeRef.current.vehId));
      judgeRef.current = null;
      endMeter();
    }

    if (i === g.legs.length - 1) {
      tell(alightSay(voiceStop(leg, leg.alight.name)), BUZZ.notice); // 목적지까지 걷는 시간은 화면에 있다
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
    // 갈아탈 때는 내릴 곳에서 목적지까지 경로를 새로 찾는다 (2026-12-04 사용자 요청). 갈아타는 구간이 첫 구간이 되어
    // 걷기·뛰기·전속력으로 따로 계산된다(뛰면 한 대 앞 차), 30초마다·다가가면 다시 구하고, 더 빠른 길이 있으면 바꾼다.
    // 같은 역 안에서 지하철끼리 갈아탈 때는 그대로 둔다 (역 안 환승 거리로 따로 계산한다. 땅속이라 위치도 안 잡힌다).
    // 새로 찾지 못하면 아래 원래 방법(다음 구간만 묻기)으로 간다
    const sameStation = isSubway(leg) && isSubway(next) && leg.alight.name === next.board.name;
    const placeKey = `${leg.alight.lat.toFixed(4)},${leg.alight.lng.toFixed(4)}`;
    const again = lastTransferRef.current?.key === placeKey && Date.now() - lastTransferRef.current.at < TRANSFER_AGAIN_MS;
    if (!sameStation && !again && destRef.current) {
      lastTransferRef.current = { key: placeKey, at: Date.now() };
      const started = await replan(destRef.current, "", { position: from, exitSec, alightName: voiceStop(leg, leg.alight.name) });
      if (started) return;
      const cur = rideRef.current;
      if (cur && cur !== now) return; // 그사이 다른 안내가 시작됐다
      if (!cur) {
        // 새로 찾다가 실패했다. 원래 안내로 돌아간다 (endRide가 지웠다). 다른 일이 돌고 있어 찾지 않았으면(cur === now) 그대로다
        boardedRef.current = true;
        noticedRef.current = new Set([...Array(i + 1).keys()]);
        setGuide(g);
      }
    }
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
      tell(alightSay(voiceStop(leg, leg.alight.name), { answer, place: voicePlace(next), word: vehicleWord(next) }), BUZZ.notice);
    } catch (e) {
      if (stale(s)) return;
      setRide({ ...now, legIndex: i + 1, answer: null });
      tell(alightSay(voiceStop(leg, leg.alight.name), { answer: null, place: voicePlace(next), word: vehicleWord(next) }), BUZZ.notice);
      setError(e.message);
    }
  }

  // ---------------------------------------------------------------- 화면
  const plannedAt = front?.at ?? plan?.plannedAt ?? Date.now();
  // 시간 막대를 어디부터 그릴까(초). 탄 뒤에는 지나간 걷기·기다림을 빼고 탄 구간도 흘러간 만큼 줄인다.
  // 내린 뒤에는 남은 걷기만 (2026-12-05 실제 서비스 시험: 타고 가는 내내, 내린 뒤에도 "7분 버스"가 그대로였다)
  const barFrom = (() => {
    if (!ride || !guide || !(riding || ride.done)) return 0;
    const leg = guide.legs[ride.legIndex];
    if (leg?.boardInSec == null || leg.alightInSec == null) return 0;
    if (ride.done && endLeftM != null) return leg.alightInSec;
    const spent = (Date.now() - plannedAt) / 1000;
    return Math.min(leg.alightInSec, Math.max(leg.boardInSec, spent));
  })();
  const routeKey = (c) => c.legs.map((l) => l.routeName).join(">");
  const others = sameWay(candidates.map((c, i) => ({ c, i })).filter(({ c }) => !guide || routeKey(c) !== routeKey(guide)));
  const backups = front && ride?.legIndex === 0 && !riding && !ride.done ? front.options.slice(1, 3) : []; // 탄 뒤·내릴 때는 보이지 않는다
  // 다른 경로 사이에 걸어서를 도착 순서대로 끼운다 (버스로 안내 중일 때만. 걸어서 안내 중이면 위에 있다)
  const walkAt = ride && plan?.walk
    ? (() => {
        const k = others.findIndex(({ c }) => c.totalSec == null || c.totalSec > plan.walk.totalSec);
        return k < 0 ? others.length : k;
      })()
    : -1;
  const otherCount = others.length + (walkAt >= 0 ? 1 : 0);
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
            ref={searchRef}
            type="search"
            enterKeyHint="search"
            className="trip-input"
            placeholder={listening ? "듣고 있어요…" : "목적지"}
            aria-label="목적지 검색"
            value={word}
            onChange={(e) => {
              setWord(e.target.value);
              // 입력을 다 지우면 찾은 목록을 닫고 즐겨찾기로 돌아간다 (2026-12-04 버그 점검: 한 번 찾으면 못 돌아왔다)
              if (!e.target.value.trim()) setPlaces(null);
            }}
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
          onAdd={() => searchRef.current?.focus()}
        />
      )}

      {!dest && places && (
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
        <p key={flash.at} className={`trip-flash${flash.score ? " score" : ""}`} role="status">
          {flash.text}
        </p>
      )}
      {arrived && !dest && (
        <div className="ron-head trip-alight trip-arrived" role="status">
          <p className="trip-alight-head">
            <span className="ron-icon">🏁</span>
            도착했어요
          </p>
          <p className="trip-alight-sub">{arrived.name}</p>
          <button type="button" className="trip-arrived-close" aria-label="닫기" onClick={() => setArrived(null)}>
            ×
          </button>
        </div>
      )}
      {ride && topBox && (
        // 완충 박스: 방금 "못 탐"으로 빠진 차. 정말 놓쳤는지는 곧 다시 본다. 그 사이 쫓아갈지는 사용자가 정한다
        <p className="trip-box" role="status">
          <b>
            ⚠️ <BoxTag box={topBox} /> 아슬아슬해요
          </b>
        </p>
      )}
      {busy && <p className="ron-note">{busy}</p>}
      {!ride && note && <p className="ron-note">{note}</p>}
      {paused && <p className="ron-note">30분이 지나 자동 확인을 멈췄어요. ↻를 누르면 다시 시작해요.</p>}

      {/* 안내 중: 추천 경로, 구간 목록, 지금 구간의 답, 놓치면 탈 버스 */}
      {ride && guide && (
        <>
          {/* 다른 경로 줄과 같은 꼴: 추천 · 도착 시각(왼쪽) · 걸리는 시간(오른쪽 끝) (2026-12-04) */}
          <p className="trip-pick">
            <span className="ron-route">추천</span>
            <span className="oth-time">{guide.totalSec != null ? clockAfter(plannedAt, guide.totalSec) : "—"}</span>
            <span className="oth-dur">
              {guide.totalSec != null
                ? minutes(Math.max(0, (plannedAt + guide.totalSec * 1000 - Date.now()) / 1000))
                : `약 ${guide.apiMinutes}분`}
            </span>
          </p>
          <TimeBar c={guide} from={barFrom} />
          <ol className="trip-legs">
            {guide.legs.map((leg, i) => (
              <li key={i} className={i === ride.legIndex ? "now" : i < ride.legIndex ? "past" : ""}>
                <LegName leg={leg} /> {stopLabel(leg, leg.board.name)} → {stopLabel(leg, leg.alight.name)}
              </li>
            ))}
          </ol>
          {ride.done ? (
            <AlightSoon
              leg={guide.legs[ride.legIndex]}
              stops={lastStopsRef.current?.legIndex === ride.legIndex ? lastStopsRef.current : null}
              endWalkSec={guide.endWalkSec}
              endPath={guide.endPath}
              dest={dest}
              leftM={endLeftM}
            />
          ) : riding ? (
            <RideStops leg={guide.legs[ride.legIndex]} data={rideStops} transfer={ride.legIndex < guide.legs.length - 1} />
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
                <Answer result={ride} goTo={goToLabel(guide.legs[ride.legIndex])} />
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

      {/* 걸어서 가는 길 (2026-12-04): 추천 줄 · 걷는 길 한 줄. 횡단보도와 신호 대기는 걷는 길 줄을 눌러 자세히 보기를 펼쳐야 보인다(2026-12-04 사용자 결정). 길과 횡단보도 신호는 지도에 */}
      {walking && plan?.walk && (
        <WalkGuide walk={plan.walk} at={plan.plannedAt} dest={dest} leftM={walkLeftM} open={showMore} onToggle={() => setShowMore(!showMore)} />
      )}

      {/* 안내를 시작하지 못했을 때(위치를 못 받았거나 서버 오류): 후보를 눌러 다시 시작할 수 있다 */}
      {plan && !ride && !walking && !busy && candidates.length > 0 && (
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
      {(ride || walking) && otherCount > 0 && (
        <div className="trip-others">
          <button type="button" className="trip-link" onClick={() => setShowOthers(!showOthers)} aria-expanded={showOthers}>
            {showOthers ? "다른 경로 접기" : `다른 경로 ${otherCount}개`}
          </button>
          {showOthers && (
            <ul className="trip-list" aria-label="다른 경로">
              {others.map(({ c, i }, k) => (
                <Fragment key={i}>
                  {k === walkAt && (
                    <li>
                      <WalkRoute walk={plan.walk} at={plan.plannedAt} onPick={startWalk} />
                    </li>
                  )}
                  <li>
                    <OtherRoute c={c} at={plan.plannedAt} onPick={() => switchTo(i)} />
                  </li>
                </Fragment>
              ))}
              {walkAt === others.length && (
                <li>
                  <WalkRoute walk={plan.walk} at={plan.plannedAt} onPick={startWalk} />
                </li>
              )}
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

function FavoriteCards({ favs, editing, busy, lockOn, onGo, onEdit, onRemove, onLock, onAdd }) {
  const score = judgeStats().right;
  // 채운 칸 뒤에 빈 칸은 하나만 둔다(다 차면 없다). 빈 칸을 누르면 목적지 입력창으로 간다 (2026-12-04 사용자 요청: 빈 별 다섯 개 대신)
  const slots = favs.length < MAX_FAVORITES ? [...favs, null] : favs;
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
            // 빈 칸 하나: 누르면 목적지 입력창으로. 목적지를 고른 뒤 도착 줄의 ☆를 누르면 여기에 들어온다
            <li key={`empty${i}`} className="fav-card empty">
              <button type="button" className="fav-add" onClick={onAdd} aria-label="즐겨찾기 넣을 목적지 찾기">
                <span className="fav-plus" aria-hidden="true">
                  +
                </span>
              </button>
            </li>
          )
        )}
      </ul>
      <div className="fav-tools">
        {/* 맞힌 판정 수. 안내대로 갔는데 맞았으면 +1 (judge.js). 하나도 없으면 두지 않는다 */}
        {score > 0 && (
          <span className="judge-score" title={`달릴지 말지 판정이 맞은 횟수 ${score}번`} aria-label={`맞은 판정 ${score}번`}>
            🎯 {score}
          </span>
        )}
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
    ticket: head.ticket ?? null, // 익명 기록용 표 (서버 usage_log.stamp_front)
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
// 다른 경로 한 줄: 도착 시각 · 타는 곳들 · 걸리는 시간. "11:10  숭실대중문앞 → 9호선  49분"
// 눈이 먼저 가는 도착 시각을 맨 앞에, 걸리는 시간을 맨 끝에 두고, 가운데만 길면 줄인다.
// 가운데는 버스면 타는 정류장 이름, 지하철이면 호선이다 (2026-12-05 사용자. 전에는 버스 번호를 "752·040·6019"처럼 이었다).
// 계산하지 못한 경로는 흐리게, 서울시 예상 시간으로.
// 같은 길(구간마다 타는 곳·내리는 곳이 같은 것)은 한 줄로 합친다. 가장 일찍 닿는 것을 대표로 둔다(누르면 그것으로 안내).
// 서버의 trip.path_shape와 같은 기준이다.
function sameWay(rows) {
  const wayKey = (c) => c.legs.map((l) => `${l.mode}:${l.board.id}>${l.alight.id}`).join("|");
  const groups = new Map();
  for (const row of rows) {
    const k = wayKey(row.c);
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(row);
  }
  // 서버 trip.rank와 같은 순서: 시간을 구한 것 → 그 가운데 실제 오는 차만 타는 것 → 일찍 닿는 것
  const at = (c) => (c.totalSec == null ? Infinity : c.totalSec);
  const unsure = (c) => (c.totalSec != null && c.unsureLegs?.length ? 1 : 0);
  const before = (a, b) => unsure(a) - unsure(b) || at(a) - at(b);
  return [...groups.values()]
    .map((g) => g.reduce((a, b) => (before(b.c, a.c) < 0 ? b : a)))
    .sort((a, b) => before(a.c, b.c) || a.i - b.i);
}

// 실제로 오고 있는 차가 아닌 버스를 타는 경로 (서버 trip.plan의 unsureLegs). 그 시각에 가도 차가 안 올 수 있다 (2026-12-03)
// 노선의 도착 예측에는 지금 다니는 차가 모두 나온다. 그러니 그 버스는 아직 차고지에 있고, 시간은 배차 간격으로 친 값이다.
// 서버가 이런 경로를 실제 차만 타는 경로들 뒤에 둔다.
function unsureNote(c) {
  if (c.totalSec == null || !c.unsureLegs?.length) return null;
  const legs = c.unsureLegs.map((k) => c.legs[k]).filter(Boolean);
  if (!legs.length) return null;
  return `탈 ${legs.map((l) => `${l.routeName}번`).join("·")} 버스가 아직 차고지에 있어요. 제시간에 올지 몰라요`;
}

// 걷는 거리 "650m" / "1.2km"
function meters(m) {
  return m < 1000 ? `${Math.round(m / 10) * 10}m` : `${(m / 1000).toFixed(1)}km`;
}

// 걷는 시간이 지나가는 것을 보이게, 걸어서 안내 중에는 15초마다 다시 그린다
function useTick(ms) {
  const [, setTick] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => setTick((n) => n + 1), ms);
    return () => clearInterval(timer);
  }, [ms]);
}

// 걸어서 가는 길 안내. 추천 줄은 버스 안내와 같은 꼴(추천 · 도착 시각 · 걸리는 시간)이다.
// 걸리는 시간에는 실제 걷는 길(TMAP)과 횡단보도 신호 대기가 들어 있다. 신호 대기는 걷는 길 줄을 눌러 펼친 자세히에만 보인다
// leftM: 걷기 시작한 뒤 목적지까지 남은 거리. 아직 모르면 전체 거리
function WalkGuide({ walk, at, dest, leftM = null, open, onToggle }) {
  useTick(15_000);
  const left = Math.max(0, (at + walk.totalSec * 1000 - Date.now()) / 1000);
  const waitMin = Math.round(walk.waitSec / 60);
  return (
    <>
      <p className="trip-pick">
        <span className="ron-route">추천</span>
        <span className="oth-time">{clockAfter(at, walk.totalSec)}</span>
        <span className="oth-dur">{minutes(left)}</span>
      </p>
      <div
        className={`trip-walk-row${open ? " open" : ""}`}
        role="button"
        tabIndex={0}
        aria-expanded={open}
        aria-label="자세히 보기"
        onClick={onToggle}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            onToggle();
          }
        }}
      >
        <ol className="trip-legs">
          <li className="now">
            🚶 <b>걸어서</b> {dest?.name ?? "목적지"}까지 {meters(leftM ?? walk.walkM)}
          </li>
        </ol>
      </div>
      {open && (
        <p className="trip-walk-facts">
          {walk.crosswalkCount > 0
            ? `횡단보도 ${walk.crosswalkCount}곳, ${waitMin > 0 ? `신호 대기 약 ${waitMin}분 포함` : "신호 대기 거의 없음"}`
            : "건너는 횡단보도 없음"}
        </p>
      )}
      {walk.source === "straight" && <p className="ron-warn">걷는 길을 받지 못해 곧은 거리로 어림했어요.</p>}
    </>
  );
}

// 다른 경로 사이의 걸어서 한 줄: "17:40  🚶 걸어서 1.2km  25분". 누르면 걷는 길로 안내한다
function WalkRoute({ walk, at, onPick }) {
  const left = Math.max(0, (at + walk.totalSec * 1000 - Date.now()) / 1000);
  return (
    <button type="button" className="trip-row trip-other" onClick={onPick}>
      <span className="oth-time">{clockAfter(at, walk.totalSec)}</span>
      <span className="oth-legs">🚶 걸어서 {meters(walk.walkM)}</span>
      <span className="oth-dur">{minutes(left)}</span>
    </button>
  );
}

function OtherRoute({ c, at, onPick }) {
  const known = c.totalSec != null;
  const left = known ? Math.max(0, (at + c.totalSec * 1000 - Date.now()) / 1000) : null;
  return (
    <button
      type="button"
      className={`trip-row trip-other${known ? "" : " unknown"}`}
      onClick={onPick}
      title={[`${c.legs[0].board.name}에서 탑니다`, c.problem, unsureNote(c)].filter(Boolean).join(" · ")}
    >
      {/* 두 줄 (2026-12-05 사용자): 윗줄은 타는 곳("숭실대정보과학관앞 → 남성역"), 아랫줄은 노선("752 → 7호선").
          구간마다 한 칸이라 노선이 제 타는 곳 바로 밑에, 화살표도 위아래 같은 자리에 온다.
          폭이 모자라면 칸이 함께 줄되 노선 띠("7호선")만큼은 남긴다(3.6em). 구간이 셋 이상이면 그만큼도 안 들어가 고르게 줄인다.
          도착 시각·걸리는 시간은 윗줄에 맞추고, ⚠️는 시각 밑(아랫줄)에 둔다 */}
      <span className="oth-time">{known ? clockAfter(at, c.totalSec) : "—"}</span>
      <span className="oth-legs oth-two" style={{ gridTemplateColumns: c.legs.map(() => `minmax(${c.legs.length > 2 ? 0 : "3.6em"}, max-content)`).join(" auto ") }}>
        {c.legs.map((l, i) => (
          <Fragment key={i}>
            {i > 0 && (
              <>
                <span className="oth-arrow" style={{ gridColumn: 2 * i, gridRow: 1 }}>→</span>
                <span className="oth-arrow" style={{ gridColumn: 2 * i, gridRow: 2 }}>→</span>
              </>
            )}
            <span className="oth-stop" style={{ gridColumn: 2 * i + 1, gridRow: 1 }}>{boardLabel(l)}</span>
            <span className="oth-line" style={{ gridColumn: 2 * i + 1, gridRow: 2 }}><LegName leg={l} brief /></span>
          </Fragment>
        ))}
      </span>
      <span className="oth-dur">{known ? minutes(left) : `약 ${c.apiMinutes}분`}</span>
      {known && unsureNote(c) && <span className="oth-warn" aria-hidden="true">⚠️</span>}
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
      {unsureNote(c) && <span className="cand-sub cand-problem">⚠️ {unsureNote(c)}</span>}
    </button>
  );
}

// 걸리는 시간이 어떻게 나왔는지: 걷기 · 기다림 · 타고 가기를 순서대로 잇는 막대 (2026-12-03, 네이버 지도 모양)
// 서버 trip.plan의 시각(지금부터 몇 초 뒤)으로 나눈다. 다 더하면 totalSec과 같다.
//   첫 구간  걷기 = 정류소(승강장)까지 버스 전에 닿는 가장 느린 걸음(서버 paced_walk: 뛰라는 답이면 뛰는 시간),
//            기다림 = 버스가 오기까지 남은 것. 다 늦는 답이면 기다림이 없다
//   갈아탈 때 걷기 = 내린 곳 → 다음 정류소(역 안 포함), 기다림 = waitSec
//   마지막   걷기 = 내린 곳 → 목적지 (endWalkSec)
// from: 이 시각(초, 출발 기준) 앞은 지나갔으니 빼고 그린다. 걸친 조각은 남은 만큼만
function timeParts(c, from = 0) {
  if (c?.totalSec == null) return null;
  const parts = [];
  let at = 0; // 조각이 시작하는 시각
  const add = (kind, sec, leg) => {
    if (sec == null || sec <= 0) return;
    at += sec;
    const left = Math.min(sec, at - from);
    if (left >= 30) parts.push({ kind, sec: left, leg });   // 30초 안 되는 조각은 그리지 않는다
  };
  let t = 0; // 지금까지 센 시각
  for (const leg of c.legs) {
    if (leg.boardInSec == null || leg.alightInSec == null) return null;
    const walk = Math.min(leg.walkToSec ?? 0, Math.max(0, leg.boardInSec - t));
    add("walk", walk);
    add("wait", leg.boardInSec - t - walk);
    add("ride", leg.alightInSec - leg.boardInSec, leg);
    t = leg.alightInSec;
  }
  add("walk", c.totalSec - t);
  return parts;
}

// 버스 색: 서울 버스 번호로 (간선 3자리 파랑, 광역 9로 시작하는 4자리 빨강, 그 밖 지선·마을 초록)
function partColor(leg) {
  if (isSubway(leg)) return lineColor(leg.line);
  const n = String(leg.routeName ?? "");
  if (/^\d{3}$/.test(n)) return "#3d5bab";
  if (/^9\d{3}$/.test(n)) return "#e60012";
  return "#33a23d";
}

function TimeBar({ c, from = 0 }) {
  const parts = timeParts(c, from);
  if (!parts?.length) return null;
  const label = (p) => `${Math.max(1, Math.round(p.sec / 60))}분`;
  const what = (p) =>
    p.kind === "walk" ? "걷기" : p.kind === "wait" ? "기다림" : `${isSubway(p.leg) ? p.leg.routeName : `${p.leg.routeName}번`} 타고 가기`;
  return (
    <div className="time-bar" role="img" aria-label={parts.map((p) => `${what(p)} ${label(p)}`).join(", ")}>
      {parts.map((p, k) => {
        return (
          <span
            key={k}
            className={`tb-part tb-${p.kind}`}
            style={{ flexGrow: p.sec, "--c": p.leg ? partColor(p.leg) : undefined }}
            title={`${what(p)} ${label(p)}`}
          >
            {p.kind === "ride" && <span className="tb-icon" aria-hidden="true">{isSubway(p.leg) ? "🚇" : "🚌"}</span>}
            <span className="tb-min">{label(p)}</span>
          </span>
        );
      })}
    </div>
  );
}

// 다른 경로 윗줄의 타는 곳: 지하철은 "남성역", 버스는 정류장 이름 그대로 ("숭실대정보과학관앞")
function boardLabel(leg) {
  const name = stopLabel(leg, leg.board.name);
  return isSubway(leg) ? `${name}역` : name;
}

// 구간 목록에 쓰는 짧은 역·정류소 이름. 한 줄에 들어가게 괄호 속 다른 이름을 빼고, 지하철은 끝의 "역"도 뺀다.
//   "이수(총신대입구)역" → "이수", "숭실대입구역" → "숭실대입구" (지하철). 버스 정류소 이름은 괄호만 뺀다.
function stopLabel(leg, name) {
  const plain = String(name ?? "").replace(/\s*\([^)]*\)/g, "").trim();
  return isSubway(leg) ? plain.replace(/역$/, "") : plain;
}

// "걸으세요·뛰세요" 옆에 작게: 지금 걸어갈 곳(이번 구간의 타는 역·정류소). "숭실대입구역", "숭실대입구 정류장"
function goToLabel(leg) {
  if (!leg?.board?.name) return null;
  return isSubway(leg) ? `${stopLabel(leg, leg.board.name)}역` : `${stopLabel(leg, leg.board.name)} 정류장`;
}

// 놓친 버스라도 전속력으로 이 시간(초) 안쪽 차이로 못 타면 "아슬아슬해요"로 위에 띄운다 (nearMiss)
const NEAR_MISS_SEC = 60;
// 같은 곳에서 내려 갈아타려고 경로를 새로 찾는 것은 이 시간에 한 번만 (noticeAlight). 새 경로가 다시 같은 곳을 가리켜도 되풀이하지 않는다
const TRANSFER_AGAIN_MS = 3 * 60_000;
// 아슬아슬한 차가 떠 있는 동안 정류장 쪽으로 이만큼(m) 다가가면 바로 다시 구한다 (closerCheck).
// 다시 구하기는 CLOSER_MIN_MS에 한 번까지, 위치 오차가 CLOSER_ACCURACY_M보다 크면 보지 않는다
const CLOSER_M = 30;
const CLOSER_MIN_MS = 10_000;
const CLOSER_ACCURACY_M = 60;

// 정류장에서 기다릴 때 탈 차가 이 시간(초) 안에 오면 "N64번 곧 와요"라고 알린다
const ARRIVING_SEC = 60;

// 완충 박스 (TripCard의 updateFront)
function boxLeftSec(b) {
  return b.etaSec - (Date.now() - b.seenAt) / 1000;
}
// "아슬아슬해요" 앞의 바탕색 딱지 [4분 뒤 506번]. 그 차가 정류소에 닿을 때까지 남은 시간을 10초마다 다시 센다 (2026-12-04 사용자 요청)
function BoxTag({ box }) {
  const [, setTick] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => setTick((n) => n + 1), 10_000);
    return () => clearInterval(timer);
  }, []);
  const name = boxName(box.head);
  const left = box.still ? box.etaSec : boxLeftSec(box);
  return <span className="trip-box-tag">{box.etaSec == null ? name : `${when(left)} ${name}`}</span>;
}
function boxName(head) {
  const leg = head?.legs?.[0];
  return isSubway(leg) ? `${head.routeName ?? ""} 열차`.trim() : `${head?.routeName ?? ""}번`;
}

// 소리로 부르는 이름들 (voice.js가 문장을 만든다)
// 정류소 이름의 "."은 다른 이름을 잇는 것이라("서울역버스환승센터.강우규의거터") 소리로는 앞의 이름만 읽는다
function voiceStop(leg, name) {
  const plain = stopLabel(leg, String(name ?? "").split(".")[0]);
  return isSubway(leg) ? `${plain}역` : plain;
}
// 걸어갈 곳: "숭실대중문앞 정류장", "숭실대입구역"
function voicePlace(leg) {
  if (!leg?.board?.name) return null;
  const stop = voiceStop(leg, leg.board.name);
  return isSubway(leg) ? stop : `${stop} 정류장`;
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

// 탈 때 후보로 본 버스들: 차량 ID → { routeId, option(안내할 경로) }. 프런티어의 버스와 놓친 버스 (탄 버스 확인·위치로 탄 차 찾기)
function frontCands(f) {
  const cands = new Map();
  for (const o of f?.options ?? []) {
    if (o.vehId && o.legs?.[0]?.routeId && !isSubway(o.legs[0])) cands.set(o.vehId, { routeId: o.legs[0].routeId, option: o });
  }
  for (const m of f?.missed ?? []) {
    // 놓친 버스는 경로가 없다. 같은 노선의 다른 버스 경로를 빌려 차량만 바꾼다 (지나는 정류소 시간은 그 차로 다시 받는다)
    const same = (f?.options ?? []).find((o) => o.legs?.[0]?.routeId === m.routeId);
    if (m.vehId && same && !cands.has(m.vehId)) cands.set(m.vehId, { routeId: m.routeId, option: { ...same, vehId: m.vehId } });
  }
  return cands;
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

// 내릴 때가 됐다 (마지막 구간). 다른 안내와 같은 색 판에 "다음에 내려요"·"곧 내려요"와 내릴 곳·남은 정거장 수를,
// 판 밑에 내려서 목적지까지 걷는 길 한 줄을 둔다 (2026-12-04 사용자: "🏁 곧 내려요"만 크게 있어 어디서 내리는지 몰랐다)
// 남은 정거장: 마지막으로 받은 경유 정류소에서 아직 닿지 않은 것(내릴 곳 포함). 못 받았으면 내릴 곳 이름만
// leftM: 내릴 곳에 닿은 뒤(내린 뒤) 목적지까지 남은 거리. 그때는 "내려서 걸으세요"와 남은 거리만 보여 준다 (2026-12-05)
function AlightSoon({ leg, stops, endWalkSec, endPath, dest, leftM = null }) {
  useTick(10_000);
  const sub = isSubway(leg);
  if (leftM != null) {
    return (
      <div className="ron-head trip-alight trip-off" role="status">
        <p className="trip-alight-head">
          <span className="ron-icon">🚶</span>
          내려서 걸으세요
        </p>
        <p className="trip-alight-sub">{dest?.name ?? "목적지"}까지 {meters(leftM)}</p>
      </div>
    );
  }
  let left = null;
  if (stops?.stops?.length) {
    const passed = (Date.now() - stops.at) / 1000;
    left = stops.stops.filter((s) => s.seq <= stops.alightSeq && (s.etaSec == null || s.etaSec - passed > 15)).length;
    left = Math.max(1, left);
  }
  const name = leg.alight.name;
  let walkM = null;
  if ((endPath?.length ?? 0) >= 2) {
    walkM = 0;
    for (let k = 1; k < endPath.length; k++) {
      walkM += distanceTo({ lat: endPath[k - 1][0], lng: endPath[k - 1][1] }, { lat: endPath[k][0], lng: endPath[k][1] });
    }
  }
  return (
    <>
      <div className="ron-head trip-alight" role="status">
        <p className="trip-alight-head">
          <span className="ron-icon">{sub ? "🚪" : "🔔"}</span>
          {left === 1 ? "다음에 내려요" : "곧 내려요"}
        </p>
        <p className="trip-alight-sub">{left != null ? `${name}, ${left}${sub ? "역" : "정거장"} 남았어요` : `${name}에서 내려요`}</p>
      </div>
      {(walkM != null || endWalkSec != null) && (
        <p className="trip-alight-walk">
          🚶 내려서 {dest?.name ?? "목적지"}까지 {walkM != null ? meters(walkM) : `약 ${Math.max(1, Math.round(endWalkSec / 60))}분`}
        </p>
      )}
    </>
  );
}

// 탄 뒤: 가야 할 정류소(역)를 한 줄로, 옆으로 넘겨 본다 (2026-12-05 사용자: "숭실대중문앞 | 빈 칸 | 숭실대입구역", 빈 칸이 사이).
// 맨 앞은 방금 지난 정류소, 그다음 이름 없는 빈 칸(지금 자리), 그 뒤로 아직 닿지 않은 정류소와 닿기까지 남은 시간,
// 줄은 이 구간에서 내릴 곳("갈아타기" 또는 "내리기")에서 끝난다. 그보다 앞에 지나온 정류소는 서버가 이미 뺐다.
// 갈아탈 때는 그 곳에서 목적지까지 경로를 새로 찾고 지도 화면으로 돌아가므로 뒤 구간은 여기 두지 않는다 (2026-12-05 사용자).
// 시간은 받은 때부터 흘러간 만큼 빼서 보여 준다. 늘려 잡은 시간은 "약"을 붙인다.
function RideStops({ leg, data, transfer = false }) {
  useTick(10_000);
  const passed = data ? (Date.now() - data.at) / 1000 : 0;
  // 받은 뒤 시간이 흘러 이미 닿았을 정류소(남은 시간이 0 아래로 15초 넘게)는 지나온 것으로 보고 뺀다
  const ahead = [];
  let prev = data?.prev?.name ?? leg.board.name;
  for (const s of data?.stops ?? []) {
    if (s.etaSec != null && s.etaSec - passed < -15 && s.seq !== data.alightSeq) prev = s.name;
    else ahead.push(s);
  }
  return (
    <div className="trip-ride">
      <p className="trip-ride-title">
        <LegName leg={leg} /> 탑승 중
      </p>
      {!data ? (
        <p className="ron-note">{isSubway(leg) ? "역을" : "정류소를"} 불러오는 중…</p>
      ) : (
        <ol className="trip-ride-stops">
          {ahead.length > 0 && (
            <>
              <li className="prev">
                <span className="trip-ride-name">{prev}</span>
              </li>
              <li className="gap" aria-current="step" aria-label={`지금 ${prev}와 ${ahead[0].name} 사이`} />
            </>
          )}
          {ahead.map((s) => {
            const left = s.etaSec == null ? null : Math.max(0, s.etaSec - passed);
            const off = s.seq === data.alightSeq;
            return (
              <li key={s.seq} className={off ? "off" : ""}>
                <span className="trip-ride-name">{s.name}</span>
                {off && <span className="trip-ride-tag">{transfer ? "갈아타기" : "내리기"}</span>}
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

