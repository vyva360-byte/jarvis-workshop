// Lets Chrome install Jarvis as an app. Nothing is cached: Jarvis always runs live against its own server.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', () => {});
