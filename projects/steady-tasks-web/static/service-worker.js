'use strict';

self.addEventListener('push', event => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch { data = {}; }
  const title = typeof data.title === 'string' && data.title.length <= 80 ? data.title : 'Steady Tasks reminder';
  const body = typeof data.body === 'string' && data.body.length <= 160 ? data.body : 'A task deadline has arrived. Open Steady Tasks to review it.';
  event.waitUntil(self.registration.showNotification(title, {
    body,
    icon: '/push-icon.svg',
    badge: '/push-icon.svg',
    data: { url: '/' },
    renotify: false
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const client of windows) {
      if (new URL(client.url).origin === self.location.origin && 'focus' in client) return client.focus();
    }
    return self.clients.openWindow('/');
  })());
});

self.addEventListener('install', event => event.waitUntil(self.skipWaiting()));
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));
