// 앱 푸시용 서비스 워커 — 푸시는 본문 없이 「깨우기」만 온다. 깨어나면 Bridge 에서 알림 내용을 가져와 띄운다.
// (그래서 대화 제목 같은 내용이 Google·Apple 푸시 서버를 지나지 않는다. server/push.py)
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));

async function pull() {
  const sub = await self.registration.pushManager.getSubscription();
  if (!sub) return [];
  const r = await fetch(new URL('api/push/pull?ep=' + encodeURIComponent(sub.endpoint), self.registration.scope), { credentials: 'same-origin', cache: 'no-store' });
  if (!r.ok) return [];
  return (await r.json()).items || [];
}

self.addEventListener('push', (e) => {
  e.waitUntil((async () => {
    let items = [];
    try { items = await pull(); } catch { }
    if (!items.length) items = [{ title: 'Bridge', body: /^ko/i.test(navigator.language || '') ? '새 알림이 있습니다' : 'New notification', url: '#/', tag: 'bridge' }];
    for (const it of items.slice(-4)) {
      await self.registration.showNotification(it.title || 'Bridge', {
        body: it.body || '', tag: it.tag || it.id, renotify: true,
        icon: new URL('favicon.svg', self.registration.scope).href,
        data: { url: new URL(it.url || '#/', self.registration.scope).href },
      });
    }
  })());
});

self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  const url = (e.notification.data && e.notification.data.url) || self.registration.scope;
  e.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const w of wins) {
      if (w.url.startsWith(self.registration.scope)) {
        await w.focus();
        try { await w.navigate(url); } catch { w.postMessage({ t: 'open', url }); }
        return;
      }
    }
    await self.clients.openWindow(url);
  })());
});
