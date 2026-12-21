// The web app's service worker (served by Home Assistant at /thesmarthome/sw.js).
//
// It keeps nothing offline: the house is only useful with Home Assistant, so every page and
// file comes from Home Assistant as usual. It is here so that the phone can install the web
// app on its home screen, and to show the house's notifications (web push from Home
// Assistant's HTML5 notifications) under the house's name and icon.

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()));

self.addEventListener('push', (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch { data = { body: event.data ? event.data.text() : '' }; }
  const title = data.title || 'Huset';
  event.waitUntil(self.registration.showNotification(title, {
    body: data.body || data.message || '',
    icon: '/thesmarthome/static/icon-192.png',
    badge: '/thesmarthome/static/icon-192.png',
    tag: data.tag,
    data: { url: (data.data && data.data.url) || data.url || '/thesmarthome/' }
  }));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || '/thesmarthome/';
  event.waitUntil((async () => {
    const open = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const app = open.find((c) => new URL(c.url).pathname.startsWith('/thesmarthome/'));
    if (app) { await app.focus(); return; }
    await self.clients.openWindow(url);
  })());
});
