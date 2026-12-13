/// <reference types="@sveltejs/kit" />
/// <reference lib="webworker" />

import { build, files, version } from '$service-worker';

const sw = self as unknown as ServiceWorkerGlobalScope;
const CACHE = `dinheiro-${version}`;
const SHARE_CACHE = 'dinheiro-share-v1';
const IMMUTABLE_ASSETS = new Set([...build, ...files]);
const PRECACHE = [...build, ...files];

sw.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE).then(async (cache) => {
      await Promise.allSettled(PRECACHE.map((asset) => cache.add(asset)));
    }),
  );
});

sw.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys.filter((key) => key !== CACHE && key !== SHARE_CACHE).map((key) => caches.delete(key)),
        ),
      )
      .then(() => sw.clients.claim()),
  );
});

sw.addEventListener('message', (event) => {
  if (event.data?.type === 'SKIP_WAITING') {
    void sw.skipWaiting();
  }
});

sw.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);
  if (url.origin !== sw.location.origin) return;

  // Android Web Share Target API: receive shared Pix receipts (image/PDF/text) from bank apps
  if (event.request.method === 'POST' && url.pathname === '/financeiro/share-target') {
    event.respondWith(
      (async () => {
        try {
          const formData = await event.request.formData();
          const receipt = formData.get('receipt');
          const title = String(formData.get('title') || '').trim();
          const text = String(formData.get('text') || '').trim();
          const sharedUrl = String(formData.get('url') || '').trim();
          const shareCache = await caches.open(SHARE_CACHE);

          const meta: Record<string, string | boolean> = {
            title,
            text,
            url: sharedUrl,
            hasFile: false,
          };

          if (receipt instanceof File && receipt.size > 0) {
            meta.hasFile = true;
            meta.filename = receipt.name || 'comprovante';
            meta.mimeType = receipt.type || 'image/jpeg';
            await shareCache.put(
              '/_shared/receipt',
              new Response(receipt, {
                headers: { 'Content-Type': receipt.type || 'application/octet-stream' },
              }),
            );
          } else {
            await shareCache.delete('/_shared/receipt');
          }

          await shareCache.put(
            '/_shared/meta.json',
            new Response(JSON.stringify(meta), {
              headers: { 'Content-Type': 'application/json' },
            }),
          );
        } catch {
          // fallback cleanly to financeiro even if share payload couldn't be parsed
        }
        return Response.redirect('/financeiro?shared=1', 303);
      })(),
    );
    return;
  }

  if (event.request.method !== 'GET') return;
  // Never cache live API traffic so financial balances are always authoritative
  if (url.pathname.startsWith('/api/') || url.pathname === '/docs' || url.pathname === '/openapi.json') return;

  // Cache-first for immutable hashed app bundles and static icons
  if (IMMUTABLE_ASSETS.has(url.pathname)) {
    event.respondWith(
      caches.match(event.request).then(
        (cached) =>
          cached ??
          fetch(event.request).then((response) => {
            if (response.ok) {
              const copy = response.clone();
              void caches.open(CACHE).then((cache) => cache.put(event.request, copy));
            }
            return response;
          }),
      ),
    );
    return;
  }

  // Network-first with offline fallback for page navigations and dynamic routes
  event.respondWith(
    fetch(event.request)
      .then((response) => {
        if (response.ok && response.type === 'basic') {
          const copy = response.clone();
          void caches.open(CACHE).then((cache) => cache.put(event.request, copy));
        }
        return response;
      })
      .catch(async () => {
        const cached = await caches.match(event.request);
        if (cached) return cached;
        if (event.request.mode === 'navigate') {
          return (await caches.match('/financeiro')) ?? (await caches.match('/')) ?? Response.error();
        }
        return Response.error();
      }),
  );
});
