'use strict';

const CACHE_NAME = 'private-newspaper-v6';
const APP_BASE = new URL('./', self.location).pathname;
const SHELL_URLS = [
  './',
  './manifest.webmanifest?v=3',
  './site/favicon.ico?v=3',
  './site/favicon.svg?v=3',
  './site/favicon-32.png?v=3',
  './site/favicon-16.png?v=3',
  './site/icon.svg?v=3',
  './site/icon-180.png?v=3',
  './site/icon-192.png?v=3',
  './site/icon-512.png?v=3',
  './site/icon-maskable-512.png?v=3',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(SHELL_URLS))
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

async function networkFirst(request) {
  try {
    const response = await fetch(request);
    if (response && response.ok && response.type === 'basic') {
      const copy = response.clone();
      caches.open(CACHE_NAME).then((cache) => cache.put(request, copy)).catch(() => {});
    }
    return response;
  } catch {
    const cached = await caches.match(request);
    if (cached) return cached;
    if (request.mode === 'navigate') {
      const fallback = await caches.match('./');
      if (fallback) return fallback;
    }
    return Response.error();
  }
}

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  // Never cache /private/ auth endpoints, encrypted archives, or key configs
  if (url.pathname.startsWith('/private/') || /(\.enc|-key)\.json$/i.test(url.pathname)) return;
  if (!url.pathname.startsWith(APP_BASE)) return;

  event.respondWith(networkFirst(request));
});
