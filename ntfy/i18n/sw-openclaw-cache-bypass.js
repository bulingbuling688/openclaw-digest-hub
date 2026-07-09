self.addEventListener("install", () => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    try {
      const keys = await caches.keys();
      await Promise.all(keys.map((key) => caches.delete(key)));
      await self.clients.claim();
      await self.registration.unregister();
    } catch (error) {
      // Keep activation non-fatal; the next page load should still use the network.
    }
  })());
});

self.addEventListener("fetch", () => {
  // Intentionally do not call respondWith(); all requests fall through to network.
});
