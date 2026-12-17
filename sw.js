'use strict';

importScripts('/shared/sw-core.js?v=1');

self.initShellServiceWorker({
  cacheName: 'private-newspaper-v8',
  cachePrefix: 'private-newspaper-',
  allowPrefixes: [new URL('./', self.location).pathname],
  shellUrls: [
    './',
    './manifest.webmanifest?v=3',
    './site/favicon.ico?v=3',
    './site/favicon.svg?v=3',
    './site/favicon-32.png?v=3',
    './site/favicon-16.png?v=3',
    './site/icon-180.png?v=3',
    './site/icon-192.png?v=3',
    './site/icon-512.png?v=3',
  ],
});
