/*
 * AUREOM SEARCH — OPTIONAL service worker for served deployments (http:// or https://).
 * It is never used when index.html is opened directly from disk (file://), and it is
 * registered only after the user turns on Settings → Offline cache.
 *
 * Strategy: network-first for same-origin GET requests to the app's own files, falling
 * back to the cached copy when offline. Requests to other origins (for example an
 * external search provider) are never intercepted or cached.
 */
const CACHE = 'aureom-search-1.0.0';
const ASSETS = ['./', './index.html', './manifest.webmanifest', './icon.svg'];

self.addEventListener('install', event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(ASSETS)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k.startsWith('aureom-search') && k !== CACHE).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  const isAppFile = req.mode === 'navigate' || ASSETS.some(a => new URL(a, self.registration.scope).pathname === url.pathname);
  if (!isAppFile) return;
  event.respondWith(
    fetch(req)
      .then(res => {
        if (res.ok) { const copy = res.clone(); caches.open(CACHE).then(cache => cache.put(req, copy)); }
        return res;
      })
      .catch(() => caches.match(req, { ignoreSearch: true }).then(hit => hit || caches.match('./index.html')))
  );
});
