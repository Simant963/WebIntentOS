const PREFIX = 'webintentos-shell-';
const CACHE = PREFIX + '5';
const ASSETS = ['/style.css', '/app.js', '/auth.js', '/local-database.js'];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(ASSETS)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter((key) => key.startsWith(PREFIX) && key !== CACHE).map((key) => caches.delete(key)));
    await self.clients.claim();
  })());
});

self.addEventListener('fetch', (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== self.location.origin || !ASSETS.includes(url.pathname)) return;
  event.respondWith((async () => {
    const cache = await caches.open(CACHE).catch(() => null);
    try {
      const response = await fetch(request);
      if (cache && response.ok) event.waitUntil(cache.put(url.pathname, response.clone()).catch(() => {}));
      return response;
    } catch {
      return (await cache?.match(url.pathname)) ?? Response.error();
    }
  })());
});
