const CACHE_NAME = 'prism-static-v67';
const PAGE = './index.html';
const ASSET_PATHS = [
  './styles.css',
  './theme.js',
  './app.js',
  './static-search.js',
  './prim-static.js',
  './prim-model.json',
  './offline.html',
  './logo.svg',
  './icons/icon-192.png',
  './icons/icon-512.png',
  './icons/icon-maskable-512.png',
  './icons/apple-touch-icon.png',
];
const CORE_ASSETS = ['./manifest.webmanifest'];

const escapeRegExp = value => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const htmlResponse = html => new Response(html, {headers: {'Content-Type': 'text/html; charset=utf-8'}});

async function discoverAssets() {
  try {
    const [pageResponse, manifestResponse] = await Promise.all([
      fetch(PAGE, {cache: 'reload'}),
      fetch('./manifest.webmanifest', {cache: 'reload'}),
    ]);
    if (!pageResponse.ok) throw new Error('Index request failed');
    const html = await pageResponse.text();
    const manifest = manifestResponse.ok ? await manifestResponse.json().catch(() => null) : null;
    const manifestIcons = new Map();
    if (manifest && Array.isArray(manifest.icons)) {
      manifest.icons.forEach(icon => {
        if (icon && typeof icon.src === 'string') {
          const src = './' + icon.src.replace(/^\.?\//, '');
          manifestIcons.set(src.split('?')[0], src);
        }
      });
    }
    const assets = ASSET_PATHS.map(path => {
      const name = path.replace(/^\.\//, '');
      const match = html.match(new RegExp(escapeRegExp(name) + '(\\?[^"\'\\s>]*)?'));
      if (match) return './' + match[0];
      return manifestIcons.get(path) || path;
    });
    return {html, assets};
  } catch {
    return {html: null, assets: ASSET_PATHS.slice()};
  }
}

self.addEventListener('install', event => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE_NAME);
    const {html, assets} = await discoverAssets();
    if (html !== null) {
      await cache.put(PAGE, htmlResponse(html));
      await cache.put('./', htmlResponse(html));
    }
    const urls = [...new Set([...assets, ...CORE_ASSETS])];
    await Promise.all(urls.map(async url => {
      try {
        const response = await fetch(url, {cache: 'reload'});
        if (response && response.ok) await cache.put(url, response);
      } catch {}
    }));
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    const oldKeys = keys.filter(key => key !== CACHE_NAME);
    await Promise.all(oldKeys.map(key => caches.delete(key)));
    await self.clients.claim();
    if (oldKeys.length) {
      const clients = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
      clients.forEach(client => {
        client.navigate(client.url).catch(() => {});
      });
    }
  })());
});

self.addEventListener('fetch', event => {
  const request = event.request;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request).then(response => {
        if (response && response.status === 200) {
          const copy = response.clone();
          caches.open(CACHE_NAME).then(cache => cache.put(PAGE, copy));
        }
        return response;
      }).catch(async () => (await caches.match(PAGE)) || (await caches.match('./')))
    );
    return;
  }
  event.respondWith((async () => {
    const cache = await caches.open(CACHE_NAME);
    const cached = await cache.match(request);
    const networkPromise = fetch(request).then(response => {
      if (response && response.status === 200 && response.type === 'basic') {
        cache.put(request, response.clone());
      }
      return response;
    }).catch(() => null);
    if (cached) {
      event.waitUntil(networkPromise);
      return cached;
    }
    const response = await networkPromise;
    return response || (await cache.match(PAGE)) || new Response('', {status: 504});
  })());
});
