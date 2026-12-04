// 즐겨찾기 목적지 (최대 MAX_FAVORITES=5개, 알림에는 앞의 3개)와 잠금화면 알림 (2026-12-03)
//
// 즐겨찾기는 이 브라우저의 localStorage에만 둔다. 모양: [{ name, lat, lng, addr, kind }, ...] (목적지 검색 결과와 같다)
// 잠금화면: 웹앱은 잠금화면 위젯을 만들 수 없어서, 안드로이드 크롬의 알림을 쓴다. 서비스 워커(public/sw.js)가
//   조용한 알림 하나를 띄우고, 알림을 누르면 1번, 알림의 단추를 누르면 2·3번 즐겨찾기로 앱을 연다 (/?fav=N).
//   크롬 안드로이드는 알림 단추를 2개까지만 보여 준다(Notification.maxActions). 그래서 1번은 알림 자체가 단추다.
//   잠금화면에 보이려면 폰 설정에서 "잠금화면에 알림 내용 표시"가 켜져 있어야 한다. 알림은 밀어서 지울 수 있고,
//   앱을 열 때마다(켜 둔 경우) 다시 띄운다.

export const MAX_FAVORITES = 5; // 첫 화면 한 줄에 들어가는 만큼 (2026-12-03 3 → 5). 알림에는 앞의 3개만 (NOTE_FAVORITES)
const NOTE_FAVORITES = 3; // 알림 자체(1번) + 알림 단추 2개(2·3번). 크롬 안드로이드는 단추를 2개까지만 보여 준다
const KEY = "ron.favorites";
const LOCK_KEY = "ron.favorites.lock";
const NOTE_TAG = "ron-favorites";

function read(key, fallback) {
  try {
    const v = JSON.parse(localStorage.getItem(key));
    return v ?? fallback;
  } catch {
    return fallback;
  }
}

function write(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* 저장할 수 없는 브라우저(사생활 보호 모드 등): 이번에만 쓴다 */
  }
}

const same = (a, b) => a && b && Math.abs(a.lat - b.lat) < 1e-5 && Math.abs(a.lng - b.lng) < 1e-5;

// 카드·알림에 쓰는 짧은 이름: 검색 결과 끝의 "[수도권3호선]" 같은 꼬리를 뗀다. "고속터미널역[수도권3호선]" → "고속터미널역"
export function favLabel(f) {
  return f.name.replace(/\s*\[[^\]]*\]\s*$/, "").trim() || f.name;
}

export function loadFavorites() {
  const list = read(KEY, []);
  if (!Array.isArray(list)) return [];
  const ok = list.filter((f) => f && typeof f.name === "string" && Number.isFinite(f.lat) && Number.isFinite(f.lng));
  // 같은 자리가 두 번 저장돼 있으면 하나만 (칸 key가 겹치고, 별을 한 번 누르면 둘 다 빠지던 것)
  return ok.filter((f, i) => ok.findIndex((g) => same(f, g)) === i).slice(0, MAX_FAVORITES);
}

export function isFavorite(list, place) {
  return list.some((f) => same(f, place));
}

// 넣거나 뺀다. 이미 3개면 넣지 않고 null을 돌려준다.
export function toggleFavorite(list, place) {
  let next;
  if (isFavorite(list, place)) next = list.filter((f) => !same(f, place));
  else if (list.length >= MAX_FAVORITES) return null;
  else next = [...list, { name: place.name, lat: place.lat, lng: place.lng, addr: place.addr ?? "", kind: place.kind ?? null }];
  write(KEY, next);
  return next;
}

export function removeFavorite(list, index) {
  const next = list.filter((_, i) => i !== index);
  write(KEY, next);
  return next;
}

// 주소의 ?fav=N (1부터). 없거나 틀리면 null. 읽은 뒤 주소에서 지운다(새로고침해도 다시 시작하지 않게).
export function takeFavParam() {
  const url = new URL(window.location.href);
  const n = Number(url.searchParams.get("fav"));
  if (!url.searchParams.has("fav")) return null;
  url.searchParams.delete("fav");
  window.history.replaceState(null, "", url.pathname + (url.search || "") + url.hash);
  return Number.isInteger(n) && n >= 1 && n <= MAX_FAVORITES ? n : null;
}

// ---------------------------------------------------------------- 잠금화면 알림
export function canLockScreen() {
  return typeof window !== "undefined" && "Notification" in window && "serviceWorker" in navigator;
}

export function lockScreenOn() {
  return canLockScreen() && read(LOCK_KEY, false) === true && Notification.permission === "granted";
}

async function registration() {
  const reg = await navigator.serviceWorker.register("/sw.js");
  return navigator.serviceWorker.ready.then(() => reg);
}

// 알림을 지금 즐겨찾기로 다시 띄운다 (즐겨찾기가 없으면 지운다).
export async function showLockScreen(list) {
  if (!lockScreenOn()) return;
  const reg = await registration();
  if (!list.length) {
    (await reg.getNotifications({ tag: NOTE_TAG })).forEach((n) => n.close());
    return;
  }
  // 보이는 것은 꼭 필요한 것만: 제목 = 누르면 판정할 목적지 이름, 본문 없음, 단추 = 나머지 목적지 이름
  await reg.showNotification(favLabel(list[0]), {
    tag: NOTE_TAG,
    icon: "/brand/icon-192.png",
    badge: "/brand/badge-96.png", // 상태표시줄 아이콘: 안드로이드는 투명한 바탕의 모양만 보고 흰색으로 칠한다 (꽉 찬 그림은 흰 네모)
    silent: true,
    renotify: false,
    requireInteraction: true,
    actions: list.slice(1, NOTE_FAVORITES).map((f, i) => ({ action: `fav${i + 2}`, title: favLabel(f).slice(0, 20) })),
    data: { favorites: list.map(favLabel) },
  });
}

// 켜기: 알림 허락을 받고 띄운다. 허락하지 않으면 false.
export async function enableLockScreen(list) {
  if (!canLockScreen()) return false;
  const perm = Notification.permission === "granted" ? "granted" : await Notification.requestPermission();
  if (perm !== "granted") return false;
  write(LOCK_KEY, true);
  await showLockScreen(list);
  return true;
}

export async function disableLockScreen() {
  write(LOCK_KEY, false);
  if (!canLockScreen()) return;
  const reg = await navigator.serviceWorker.getRegistration();
  if (reg) (await reg.getNotifications({ tag: NOTE_TAG })).forEach((n) => n.close());
}
