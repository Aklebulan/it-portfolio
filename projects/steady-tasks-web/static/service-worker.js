'use strict';

self.addEventListener('push', event => {
  // Ignore provider payload content: task details must never reach the OS notification.
  event.waitUntil(self.registration.showNotification('Steady Tasks reminder', {
    body: 'A task deadline has arrived. Open Steady Tasks to review it.',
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
