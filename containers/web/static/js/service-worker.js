// Served at /sw.js, after a line that defines CONFIGURATION.
// Only static files and the offline page are cached: pages with data never are.
const CACHE = `boardtiller-${CONFIGURATION.version}`;
const OFFLINE_URL = '/offline/';

self.addEventListener('install', (event) => {
    event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll([...CONFIGURATION.files, OFFLINE_URL])));
});

self.addEventListener('activate', (event) => {
    event.waitUntil(
        caches.keys()
            .then((names) => Promise.all(names.filter((name) => name !== CACHE).map((name) => caches.delete(name))))
            .then(() => self.clients.claim())
    );
});

self.addEventListener('message', (event) => {
    if (event.data === 'activate') {
        self.skipWaiting();
    }
});

async function fetchAndCache(request) {
    const response = await fetch(request);
    if (response.ok) {
        const cache = await caches.open(CACHE);
        await cache.put(request, response.clone());
    }
    return response;
}

async function getStaticFile(request) {
    if (CONFIGURATION.isDevelopment) {
        return fetchAndCache(request).catch(() => caches.match(request));
    }
    return (await caches.match(request)) || fetchAndCache(request);
}

self.addEventListener('fetch', (event) => {
    const url = new URL(event.request.url);
    if (event.request.method === 'GET' && url.origin === self.location.origin
            && url.pathname.startsWith(CONFIGURATION.staticUrl)) {
        event.respondWith(getStaticFile(event.request));
    } else if (event.request.mode === 'navigate') {
        event.respondWith(fetch(event.request).catch(() => caches.match(OFFLINE_URL)));
    }
});

// Notifications displayed by the page through this worker, as Android requires.
self.addEventListener('notificationclick', function (event) {
    event.notification.close();
    var url = event.notification.data && event.notification.data.url;
    if (url) {
        event.waitUntil(self.clients.openWindow(url));
    }
});
