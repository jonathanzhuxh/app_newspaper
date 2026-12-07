const CACHE_NAME = 'private-newspaper-v2';
const APP_BASE = new URL('./', self.location).pathname;
const SHELL_ASSETS = [
  './',
  './manifest.webmanifest',
  './site/newspaper.css?v=10',
  './site/reader.js?v=15',
  './site/icon.svg',
  './site/icon-180.png',
  './site/icon-192.png',
  './site/icon-512.png',
];
const RAW_PUBLIC_ENDPOINTS = new Set([
  'https://raw.githubusercontent.com/jonathanzhuxh/app_newspaper/main/editions.enc.json',
  'https://raw.githubusercontent.com/jonathanzhuxh/app_newspaper/main/sources.json',
]);

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(SHELL_ASSETS))
      .catch(() => {})
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys
          .filter((key) => key.startsWith('private-newspaper-') && key !== CACHE_NAME)
          .map((key) => caches.delete(key)),
      ))
      .then(() => self.clients.claim()),
  );
});

async function networkFirst(request, { noCache = false, fallbackUrl = '' } = {}) {
  const cache = await caches.open(CACHE_NAME);
  try {
    const response = noCache
      ? await fetch(request.url, { cache: 'no-cache', credentials: 'omit' })
      : await fetch(request);
    if (response && response.ok) {
      cache.put(request, response.clone()).catch(() => {});
    }
    return response;
  } catch (err) {
    const cached = await cache.match(request);
    if (cached) return cached;
    if (fallbackUrl) {
      const fallback = await cache.match(fallbackUrl);
      if (fallback) return fallback;
    }
    throw err;
  }
}

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;

  const url = new URL(request.url);
  if (url.pathname === '/private/vault.json') return;

  const rawKey = `${url.origin}${url.pathname}`;
  if (RAW_PUBLIC_ENDPOINTS.has(rawKey)) {
    event.respondWith(networkFirst(request, { noCache: true }));
    return;
  }

  if (url.origin === self.location.origin && url.pathname.startsWith(APP_BASE)) {
    const fallbackUrl = request.mode === 'navigate' ? './' : '';
    event.respondWith(networkFirst(request, { fallbackUrl }));
  }
});
