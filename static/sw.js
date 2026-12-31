/**
 * Service Worker for LLMReader offline support
 * Handles: chapters fetched ahead, offline navigation, images from IndexedDB
 */

// The worker is served from {BASE}/sw.js, where BASE may include a secret prefix.
const BASE = self.location.pathname.replace(/\/sw\.js$/, '');
const escapeRegExp = (value) => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const BASE_RE = escapeRegExp(BASE);
const CHAPTER_RE = new RegExp(`^${BASE_RE}/read/([^/]+)/(\\d+)$`);
const IMAGE_RE = new RegExp(`^${BASE_RE}/read/([^/]+)/images/`);

const CACHE_NAME = 'llmreader-v3';

// Chapters fetched before they are opened (see prefetch.js). Each is used once, and soon:
// what changes about a chapter, like its highlights, is requested by the page itself (except
// whether it has notes, which only decides how soon the page trusts its height).
const PREFETCH_CACHE = 'llmreader-prefetch-v1';
const PREFETCH_MAX_AGE = 30 * 60 * 1000;
const PREFETCH_REFRESH_AGE = 10 * 60 * 1000; // younger ones aren't fetched again
const PREFETCH_MAX_WAIT = 2500; // for one under way when its chapter is opened
const PREFETCH_MAX_ENTRIES = 12;
const prefetching = new Map(); // pathname -> { mode, done, abort }
const STATIC_ASSETS = [
    `${BASE}/static/offline-db.js`,
    `${BASE}/static/theme.css`,
    `${BASE}/static/theme-toggle.js`,
    `${BASE}/static/offline-shell.html`,
    `${BASE}/manifest.json`,
];

// Install: cache static assets
self.addEventListener('install', (event) => {
    event.waitUntil(
        caches.open(CACHE_NAME).then((cache) => {
            return cache.addAll(STATIC_ASSETS);
        })
    );
    self.skipWaiting();
});

// Activate: clean up old caches
self.addEventListener('activate', (event) => {
    event.waitUntil((async () => {
        const names = await caches.keys();
        await Promise.all(names
            .filter((name) => name !== CACHE_NAME && name !== PREFETCH_CACHE)
            .map((name) => caches.delete(name)));
        // Let the browser request pages while this worker is still starting.
        await self.registration.navigationPreload?.enable();
    })());
    self.clients.claim();
});

// Fetch handler. GET requests it doesn't answer go to the network without a detour.
self.addEventListener('fetch', (event) => {
    const { request } = event;
    const url = new URL(request.url);
    if (url.origin !== self.location.origin) return;

    // Chrome loses the reading position sent while leaving a page unless it is passed on here.
    if (request.method !== 'GET') {
        event.respondWith(fetch(request));
        return;
    }

    if (request.mode === 'navigate') {
        event.respondWith(handleNavigation(event, url));
        return;
    }

    const prefetchMode = request.headers.get('X-Reader-Prefetch');
    if (prefetchMode && CHAPTER_RE.test(url.pathname)) {
        event.respondWith(handlePrefetch(event, url, prefetchMode));
        return;
    }

    // Handle image requests from offline storage
    if (IMAGE_RE.test(url.pathname)) {
        event.respondWith(handleImageRequest(request, url));
        return;
    }

    // Unversioned static assets (cache-first); versioned ones are up to the browser's cache
    if (url.pathname.startsWith(`${BASE}/static/`) && !url.searchParams.has('v')) {
        event.respondWith(caches.match(request).then((cached) => cached || fetch(request)));
    }
});

function prefetchAge(response) {
    return Date.now() - Number(response.headers.get('X-Prefetched-At'));
}

// Fetch a chapter and keep it for when it is opened. The page only needs to know it's done.
async function handlePrefetch(event, url, mode) {
    const key = url.pathname;
    const pending = prefetching.get(key);
    if (pending?.mode !== mode) {
        pending?.abort();
        const controller = new AbortController();
        const done = storeChapter(event.request, key, mode, controller.signal)
            .catch(() => {}) // it is fetched when opened instead
            .finally(() => { if (prefetching.get(key)?.done === done) prefetching.delete(key); });
        prefetching.set(key, { mode, done, abort: () => controller.abort() });
        event.waitUntil(done);
    }
    await prefetching.get(key).done;
    return new Response(null, { status: 204 });
}

async function storeChapter(request, key, mode, signal) {
    const cache = await caches.open(PREFETCH_CACHE);
    const kept = await cache.match(key);
    // One that opens at the saved place isn't kept for turning to it, or the other way around.
    if (kept && kept.headers.get('X-Prefetch-Mode') === mode && prefetchAge(kept) < PREFETCH_REFRESH_AGE) return;

    const response = await fetch(request, { signal });
    if (!response.ok || response.redirected) return; // e.g. to the login page
    const headers = new Headers(response.headers);
    headers.delete('Content-Encoding'); // the body is decoded
    headers.delete('Content-Length');
    headers.set('X-Prefetched-At', String(Date.now()));
    headers.set('X-Prefetch-Mode', mode);
    await cache.put(key, new Response(await response.blob(), { headers }));

    const keys = await cache.keys(); // oldest first
    await Promise.all(keys.slice(0, -PREFETCH_MAX_ENTRIES).map((old) => cache.delete(old)));
}

async function takePrefetchedChapter(request, key, preloaded) {
    // Reloading asks for what the server has now. Offline, downloaded copies are complete.
    if (request.cache === 'reload' || request.cache === 'no-cache' || !navigator.onLine) return null;
    const pending = prefetching.get(key);
    if (pending) {
        const pageArrived = preloaded.then((page) => page || new Promise(() => {}), () => new Promise(() => {}));
        const timeout = new Promise((resolve) => setTimeout(resolve, PREFETCH_MAX_WAIT));
        await Promise.race([pending.done, pageArrived, timeout]);
        // A stalled request also holds up others for the same URL
        if (prefetching.get(key) === pending) pending.abort();
    }
    const cache = await caches.open(PREFETCH_CACHE);
    const response = await cache.match(key);
    if (!response) return null;
    await cache.delete(key);
    return prefetchAge(response) < PREFETCH_MAX_AGE ? response : null;
}

async function handleNavigation(event, url) {
    const { request } = event;
    const preloaded = Promise.resolve(event.preloadResponse);
    event.waitUntil(preloaded.catch(() => {})); // it may turn out not to be needed
    const fromNetwork = async () => (await preloaded) || fetch(request);

    // Signed out: don't keep the books' text around.
    if (url.pathname === `${BASE}/logout` || url.pathname === `${BASE}/login`) {
        event.waitUntil(caches.delete(PREFETCH_CACHE));
    }

    const match = url.pathname.match(CHAPTER_RE);
    if (!match) return fromNetwork();

    const prefetched = await takePrefetchedChapter(request, url.pathname, preloaded).catch(() => null);
    if (prefetched) return prefetched;

    let response = null;
    try {
        response = await fromNetwork();
        // Redirects (to the login page, or to another chapter) are the browser's to follow
        if (response.ok || response.type === 'opaqueredirect') return response;
    } catch (e) {
        // Network failed, try offline
    }

    // Check if we have this chapter offline
    const chapter = await getChapterFromIDB(match[1], parseInt(match[2], 10));
    if (!chapter) {
        return response || new Response('Chapter not available offline', { status: 404 });
    }

    // Return the shell HTML - it will read from IndexedDB on load
    const shell = await caches.match(`${BASE}/static/offline-shell.html`);
    return shell || response || new Response('Offline shell not cached', { status: 500 });
}

async function handleImageRequest(request, url) {
    // Try network first
    try {
        const response = await fetch(request);
        if (response.ok) {
            return response;
        }
    } catch (e) {
        // Network failed, try IndexedDB
    }

    // Extract book_id from URL
    const match = url.pathname.match(IMAGE_RE);
    if (!match) {
        return new Response('Not found', { status: 404 });
    }

    const bookId = match[1];
    const imagePath = url.pathname;

    // Get image from IndexedDB
    const image = await getImageFromIDB(bookId, imagePath);
    if (!image || !image.blob) {
        return new Response('Image not available offline', { status: 404 });
    }

    return new Response(image.blob, {
        headers: {
            'Content-Type': image.mime || 'image/jpeg',
        },
    });
}

// IndexedDB access from Service Worker
const DB_NAME = 'llmreader_offline';
const DB_VERSION = 1;

function openDB() {
    return new Promise((resolve, reject) => {
        const request = indexedDB.open(DB_NAME, DB_VERSION);
        request.onerror = () => reject(request.error);
        request.onsuccess = () => resolve(request.result);
        request.onupgradeneeded = (event) => {
            const db = event.target.result;
            if (!db.objectStoreNames.contains('books')) {
                db.createObjectStore('books', { keyPath: 'book_id' });
            }
            if (!db.objectStoreNames.contains('chapters')) {
                const chaptersStore = db.createObjectStore('chapters', { keyPath: ['book_id', 'chapter_index'] });
                chaptersStore.createIndex('by_book', 'book_id', { unique: false });
            }
            if (!db.objectStoreNames.contains('images')) {
                const imagesStore = db.createObjectStore('images', { keyPath: ['book_id', 'path'] });
                imagesStore.createIndex('by_book', 'book_id', { unique: false });
            }
            if (!db.objectStoreNames.contains('outbox')) {
                db.createObjectStore('outbox', { keyPath: 'id' });
            }
        };
    });
}

async function getChapterFromIDB(bookId, chapterIndex) {
    try {
        const db = await openDB();
        return new Promise((resolve, reject) => {
            const tx = db.transaction('chapters', 'readonly');
            const store = tx.objectStore('chapters');
            const request = store.get([bookId, chapterIndex]);
            request.onsuccess = () => resolve(request.result);
            request.onerror = () => reject(request.error);
        });
    } catch (e) {
        console.error('[SW] Failed to get chapter from IDB:', e);
        return null;
    }
}

async function getImageFromIDB(bookId, path) {
    try {
        const db = await openDB();
        return new Promise((resolve, reject) => {
            const tx = db.transaction('images', 'readonly');
            const store = tx.objectStore('images');
            const request = store.get([bookId, path]);
            request.onsuccess = () => resolve(request.result);
            request.onerror = () => reject(request.error);
        });
    } catch (e) {
        console.error('[SW] Failed to get image from IDB:', e);
        return null;
    }
}

async function getBookFromIDB(bookId) {
    try {
        const db = await openDB();
        return new Promise((resolve, reject) => {
            const tx = db.transaction('books', 'readonly');
            const store = tx.objectStore('books');
            const request = store.get(bookId);
            request.onsuccess = () => resolve(request.result);
            request.onerror = () => reject(request.error);
        });
    } catch (e) {
        console.error('[SW] Failed to get book from IDB:', e);
        return null;
    }
}
