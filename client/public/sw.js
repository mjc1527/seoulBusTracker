// 서비스 워커: 잠금화면 즐겨찾기 알림만 다룬다 (src/favorites.js). 파일을 저장해 두지(캐시) 않는다.
// 알림을 누르면 1번, 알림의 단추를 누르면 2·3번 즐겨찾기로 앱을 연다. 앱이 이미 열려 있으면 그 창에 알리고 앞으로 가져온다.

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("notificationclick", (event) => {
  const n = event.action && event.action.startsWith("fav") ? Number(event.action.slice(3)) : 1;
  event.waitUntil(
    (async () => {
      const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      const win = wins.find((w) => new URL(w.url).origin === self.location.origin);
      if (win) {
        win.postMessage({ type: "ron-fav", fav: n });
        await win.focus();
      } else {
        await self.clients.openWindow(`/?fav=${n}`);
      }
    })()
  );
  // 알림은 지우지 않는다 (requireInteraction). 안드로이드가 눌린 알림을 접어도 앱이 열리면 다시 띄운다.
});
