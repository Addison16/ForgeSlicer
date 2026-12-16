// Always network-first. Never cache printer status, private designs or API responses.
self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()))
self.addEventListener('fetch', (e) => {
  if (e.request.mode === 'navigate')
    e.respondWith(
      fetch(e.request).catch(
        () =>
          new Response(
            '<meta name="viewport" content="width=device-width"><style>body{background:#101114;color:white;padding:8vw;font:18px system-ui}a{color:#ff914f}</style><h1>ForgeSlice</h1><p>Cannot reach your server. Check your network or VPN. A print already running will continue on the printer.</p><a href="/">Reconnect</a>',
            { headers: { 'Content-Type': 'text/html; charset=utf-8' } },
          ),
      ),
    )
})
