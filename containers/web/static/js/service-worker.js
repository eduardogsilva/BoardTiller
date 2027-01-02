// Served at /sw.js, after a line that defines CONFIGURATION.
// Only static files and the offline page are cached: pages with data never are.
const CACHE = `boardtiller-${CONFIGURATION.version}`;
const OFFLINE_URL = '/offline/';
const RETRY_DELAY = 1000;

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

// Used only if the browser removed the offline page from the cache. It tries the same address again by itself.
function buildOfflinePage() {
    return new Response(
        '<!DOCTYPE html><html><head><meta charset="utf-8"><meta http-equiv="refresh" content="5">'
        + '<meta name="viewport" content="width=device-width, initial-scale=1"><title>BoardTiller</title></head>'
        + '<body style="font-family: sans-serif; text-align: center; padding: 20vh 1rem">'
        + '<p>Offline</p><p><a href="">BoardTiller</a></p></body></html>',
        {status: 503, headers: {'Content-Type': 'text/html; charset=utf-8'}});
}

async function openPage(request) {
    try {
        return await fetch(request);
    } catch (error) {
        if (request.method !== 'GET') {
            // Reloading the answer of a form would send it again, so the page that had the form is opened instead.
            const isInternal = request.referrer && new URL(request.referrer).origin === self.location.origin;
            return Response.redirect(isInternal ? request.referrer : OFFLINE_URL);
        }
    }
    // A short interruption, such as a change of network, ends before the person notices.
    await new Promise((resolve) => setTimeout(resolve, RETRY_DELAY));
    try {
        return await fetch(request);
    } catch (error) {
        return (await caches.match(OFFLINE_URL)) || buildOfflinePage();
    }
}

self.addEventListener('fetch', (event) => {
    const url = new URL(event.request.url);
    if (event.request.method === 'GET' && url.origin === self.location.origin
            && url.pathname.startsWith(CONFIGURATION.staticUrl)) {
        event.respondWith(getStaticFile(event.request));
    } else if (event.request.mode === 'navigate') {
        event.respondWith(openPage(event.request));
    }
});

// Notifications that arrive with the application closed. Every message must display one.
self.addEventListener('push', function (event) {
    var message = event.data ? event.data.json().notification : {title: 'BoardTiller'};
    var work = [self.registration.showNotification(message.title, {
        body: message.body, tag: message.tag, icon: '/static/img/icon-192.png',
        badge: '/static/img/notification-badge.png', data: {url: message.navigate},
    })];
    if (self.navigator.setAppBadge && message.app_badge) {
        work.push(self.navigator.setAppBadge(Number(message.app_badge)).catch(function () {}));
    }
    event.waitUntil(Promise.all(work));
});

// Notifications displayed by the page through this worker, as Android requires.
self.addEventListener('notificationclick', function (event) {
    event.notification.close();
    var url = event.notification.data && event.notification.data.url;
    if (url) {
        event.waitUntil(self.clients.openWindow(url));
    }
});
