/* Info Radar Service Worker
   策略：页面壳「缓存优先」（秒开），数据「网络优先、失败回退上次缓存」（出门没网也能看上次内容）。 */
const VERSION = "v9";
const SHELL = ["/", "/index.html", "/manifest.json", "/icons/icon-192.png", "/icons/icon-512.png", "/icons/maskable-192.png", "/icons/maskable-512.png", "/icons/favicon.png", "/icons/apple-touch-icon.png"];
const DATA = ["/data.json"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open("shell-" + VERSION).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== "shell-" + VERSION && k !== "data").map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;
  const path = url.pathname;
  // 埋点：永远走网络，不缓存
  if (path === "/track" || path.startsWith("/api/") || path === "/me") return;
  // 数据：网络优先，失败回退缓存
  if (DATA.includes(path)) {
    e.respondWith(fetch(e.request).then((res) => {
      const clone = res.clone();
      caches.open("data").then((c) => c.put(e.request, clone));
      return res;
    }).catch(() => caches.match(e.request).then((r) => r || caches.match("/data.json")).then((r) => r || new Response(JSON.stringify({ groups: {}, offline: true }), { headers: { "Content-Type": "application/json" } }))));
    return;
  }
  // 壳与图标：缓存优先，后台更新
  e.respondWith(caches.match(e.request).then((cached) => {
    const net = fetch(e.request).then((res) => { if (res.ok) caches.open("shell-" + VERSION).then((c) => c.put(e.request, res.clone())); return res; }).catch(() => cached);
    return cached || net;
  }));
});
