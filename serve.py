#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Info Radar Web 服务器（纯标准库，无依赖）—— 局域网 / 服务器 通用。

两种模式：
  * 局域网模式（默认：IR_PASSWORD 为空）：不做鉴权，PC 与手机同一 Wi-Fi 直接访问。
  * 公网模式（设置 IR_PASSWORD）：除 /login、/health 与安装所需静态资源外都需要登录 Cookie。
    放在 Caddy/Nginx 后做 HTTPS 终结，IR_BIND=127.0.0.1 只监听本机。

环境变量：IR_PORT(8788)  IR_BIND(0.0.0.0)  IR_PASSWORD(空=不鉴权)

安全约定：
  * 只提供白名单路由，不做任意路径拼接；源码/密钥/反馈文件一律 404
  * 反馈（点击/红心/已读）只写本地文件：校验、加锁、原子替换；不转发任何数据
  * 登录 Cookie：HMAC 签名、HttpOnly、SameSite=Lax，经 HTTPS 时加 Secure；失败按 IP 限速
"""
import hashlib, hmac, http.server, json, os, re, socket, socketserver, sys, threading, time
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs, urlparse

PORT = int(os.environ.get("IR_PORT") or (sys.argv[1] if len(sys.argv) > 1 else "") or 8788)
BIND = os.environ.get("IR_BIND", "0.0.0.0")
PASSWORD = os.environ.get("IR_PASSWORD", "").strip()
COOKIE, COOKIE_MAX_AGE = "ir_auth", 90 * 86400

from paths import RES, DATA, OUT as _OUT, ARCHIVE as _ARCHIVE
BASE = Path(RES)
WEB = BASE / "web"
OUT = Path(_OUT)
FEEDBACK, ME_FILE = OUT / "feedback.json", OUT / "me.json"
LOCK = threading.Lock()
MAX_KEY = 300
DEVICE_RE = re.compile(r"^d_[a-z0-9_]{6,40}$")

MIME = {".html": "text/html; charset=utf-8", ".json": "application/json; charset=utf-8",
        ".xml": "application/rss+xml; charset=utf-8", ".md": "text/plain; charset=utf-8",
        ".js": "application/javascript; charset=utf-8", ".png": "image/png"}
WEB_ROUTES = {"/": "index.html", "/index.html": "index.html", "/manifest.json": "manifest.json", "/sw.js": "sw.js",
              "/icons/favicon.png": "icons/favicon.png", "/icons/apple-touch-icon.png": "icons/apple-touch-icon.png",
              "/icons/icon-192.png": "icons/icon-192.png", "/icons/icon-512.png": "icons/icon-512.png",
              "/icons/icon-512-dark.png": "icons/icon-512-dark.png",
              "/icons/maskable-192.png": "icons/maskable-192.png", "/icons/maskable-512.png": "icons/maskable-512.png"}
ROUTES = {k: WEB / v for k, v in WEB_ROUTES.items()}
ROUTES.update({"/data.json": OUT / "data.json", "/feed.xml": OUT / "feed.xml", "/report.md": OUT / "report.md",
               "/weekly.json": OUT / "weekly.json"})
PUBLIC = {"/login", "/logout", "/health", "/manifest.json", "/sw.js"} | {k for k in WEB_ROUTES if k.startswith("/icons/")}
API = {"/data.json", "/feed.xml", "/report.md", "/archive.json", "/weekly.json", "/me", "/track", "/admin/translations",
       "/api/article", "/api/tr", "/api/trm", "/api/list"}

LOGIN_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="theme-color" content="#f4f2ec">
<title>登录 · Info Radar</title>
<style>body{margin:0;background:#f4f2ec;color:#1c1b19;font-family:"Songti SC","SimSun",Georgia,serif;display:flex;min-height:100vh;align-items:center;justify-content:center;padding:24px}
form{width:100%;max-width:340px}h1{font-size:22px;margin:0 0 6px}h1 em{font-style:normal;color:#b5452c}
p{font-size:13px;color:#8a847a;margin:0 0 22px;font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
input{width:100%;box-sizing:border-box;padding:12px 14px;font-size:16px;border:1px solid #cfc8b8;border-radius:4px;background:#fffdf8;color:inherit;margin-bottom:12px;font-family:inherit}
button{width:100%;padding:12px;font-size:15px;border:0;border-radius:4px;background:#1c1b19;color:#f4f2ec;cursor:pointer;font-family:inherit}
.err{color:#b5452c;font-size:13px;margin:-4px 0 12px;font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
@media(prefers-color-scheme:dark){body{background:#14140f;color:#ebe7dc}input{background:#1c1b16;border-color:#3d3a30}button{background:#ebe7dc;color:#14140f}}</style></head>
<body><form method="post" action="/login"><h1>Info <em>Radar</em></h1><p>私有信息流 · 请输入访问口令</p>{err}
<input type="password" name="pw" placeholder="访问口令" autocomplete="current-password" autofocus required><button type="submit">进入</button></form></body></html>"""

# ---------------- 鉴权 ----------------
_fail = {}   # ip -> [次数, 窗口起点]

def _sig(exp): return hmac.new(PASSWORD.encode(), ("ir:" + exp).encode(), hashlib.sha256).hexdigest()[:40]
def make_cookie():
    exp = str(int(time.time()) + COOKIE_MAX_AGE)
    return f"{exp}.{_sig(exp)}"
def cookie_valid(val):
    try: exp, sig = val.split(".", 1)
    except ValueError: return False
    if int(exp) < time.time(): return False
    return hmac.compare_digest(sig, _sig(exp))
def auth_ok(h):
    if not PASSWORD: return True
    c = SimpleCookie(); 
    try: c.load(h.headers.get("Cookie") or "")
    except Exception: return False
    m = c.get(COOKIE)
    return bool(m and cookie_valid(m.value))
def login_allowed(ip):
    now = time.time(); cnt, t0 = _fail.get(ip, [0, now])
    if now - t0 > 600: cnt, t0 = 0, now
    _fail[ip] = [cnt, t0]
    return cnt < 8
def login_failed(ip):
    cnt, t0 = _fail.get(ip, [0, time.time()]); _fail[ip] = [cnt + 1, t0]

# ---------------- 反馈 / 同步存储 ----------------
def load_feedback():
    try:
        d = json.loads(FEEDBACK.read_text(encoding="utf-8"))
        if not isinstance(d, dict): raise ValueError
    except Exception:
        d = {}
    if not isinstance(d.get("clicks"), dict): d["clicks"] = {}
    if not isinstance(d.get("hearts"), list): d["hearts"] = []
    if not isinstance(d.get("hidden"), list): d["hidden"] = []
    if not isinstance(d.get("log"), list): d["log"] = []
    return d

def _atomic_json(path, obj):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)

_FOCUS_LOCK = threading.Lock()
_FOCUS_AT = [0.0]
def refresh_focus(reason="feedback"):
    """红心 / 屏蔽变化后立刻重算「今日重点」（不等下一次采集）。
    只改 data.json 里的 focus 字段，不动 groups。失败不影响请求（静默）。"""
    with _FOCUS_LOCK:
        if time.time() - _FOCUS_AT[0] < 2.0: return       # 防抖：一次操作会同时打 /track 和 /me
        _FOCUS_AT[0] = time.time()
    try:
        import json as _json
        f = ROUTES.get("/data.json")
        if not f or not f.is_file(): return
        data = _json.loads(f.read_bytes().decode("utf-8"))
        groups = data.get("groups") or {}
        if not groups: return
        fb = load_feedback()
        hearts = set(fb.get("hearts") or []); hidden = set(fb.get("hidden") or [])
        me = load_me()
        for d in (me.values() if isinstance(me, dict) else []):
            if isinstance(d, dict):
                hearts |= set(d.get("hearts") or []); hidden |= set(d.get("hidden") or [])
        import info_radar as ir
        arch = ir.load_archive() if hasattr(ir, "load_archive") else None
        data["focus"] = ir.build_focus(groups, hearts, hidden=hidden, archive=arch)
        _atomic_json(f, data)
        with LOCK:
            lg = load_feedback()
            lg["log"].append({"kind": "focus_refresh", "reason": reason, "ts": int(time.time())})
            lg["log"] = lg["log"][-2000:]
            _atomic_json(FEEDBACK, lg)
    except Exception:
        pass

_BBG_ALT = [None, None, {}]        # [文件 mtime, 大小, {原站链接: 雅虎链接}]：bbg_body.json 没变就不重读（里面是全文，有几 MB）
BBG_BODY_PATH = None              # bbg_body.json 的路径，第一次用到时从 info_radar 取
def bbg_alt_map():
    """{彭博原站链接: 雅虎副本链接}。采集时对过稿的副本都在里面；读不到就给空。
    文件是数据目录根上的 bbg_body.json（路径来自 info_radar.BBG_BODY），不对外提供下载。"""
    global BBG_BODY_PATH
    try:
        if BBG_BODY_PATH is None:
            import info_radar as ir
            BBG_BODY_PATH = getattr(ir, "BBG_BODY", "")
        f = BBG_BODY_PATH or None
    except Exception:
        f = None
    try:
        st = os.stat(f) if f else None
    except Exception:
        st = None
    if st and _BBG_ALT[0] == st.st_mtime and _BBG_ALT[1] == st.st_size:
        return _BBG_ALT[2]
    m = {}
    if st:
        try:
            with open(f, "rb") as fh:
                b = json.loads(fh.read().decode("utf-8"))
            if isinstance(b, dict):
                for k, v in b.items():
                    if isinstance(v, dict) and v.get("alt") and (v.get("paras") or []): m[k] = v["alt"]
        except Exception:
            m = {}
    _BBG_ALT[0], _BBG_ALT[1], _BBG_ALT[2] = (st.st_mtime if st else None), (st.st_size if st else None), m
    return m

def _with_bbg_alt(groups, weekly):
    """给彭博条目补 alt（雅虎全文副本的链接），并返回「库里有全文的彭博链接 → 副本链接」映射。
    副本可能是在采集**之后**才补到的（雅虎转载晚于 RSS），那时条目上还没有 alt，而 App 只看 alt 决定读全文还是显示导语。
    只改要发出去的副本，不写 data.json。"""
    alt = bbg_alt_map()
    if not alt: return groups, weekly, {}
    def fix(x):
        x = dict(x)
        if x.get("type") == "bbg" and not x.get("alt") and x.get("link") in alt: x["alt"] = alt[x["link"]]
        return x
    g = {k: [fix(x) for x in rows] for k, rows in groups.items()}
    w = weekly
    if isinstance(weekly, dict) and isinstance(weekly.get("sections"), dict):
        w = dict(weekly); w["sections"] = {k: [fix(x) for x in (rows if isinstance(rows, list) else [])]
                                            for k, rows in weekly["sections"].items()}
    return g, w, dict(alt)

def record(kind, key, val):
    if not key or len(key) > MAX_KEY or kind not in ("click", "heart", "hide"): return False
    if kind in ("heart", "hide") and val not in ("0", "1"): return False
    with LOCK:
        fb = load_feedback()
        if kind == "click":
            fb["clicks"][key] = int(fb["clicks"].get(key, 0)) + 1
        elif kind == "hide":
            # 不感兴趣：hidden 列表，采集时从「今日重点」里排除
            if not isinstance(fb.get("hidden"), list): fb["hidden"] = []
            if val == "1" and key not in fb["hidden"]: fb["hidden"].append(key)
            if val == "0" and key in fb["hidden"]: fb["hidden"].remove(key)
            fb["hidden"] = fb["hidden"][-3000:]
        else:
            if val == "1" and key not in fb["hearts"]: fb["hearts"].append(key)
            if val == "0" and key in fb["hearts"]: fb["hearts"].remove(key)
        fb["log"].append({"kind": kind, "key": key, "val": val, "ts": int(time.time())})
        fb["log"] = fb["log"][-2000:]
        if len(fb["clicks"]) > 5000: fb["clicks"] = dict(sorted(fb["clicks"].items(), key=lambda kv: -kv[1])[:5000])
        _atomic_json(FEEDBACK, fb)
    return True

def load_me():
    try:
        d = json.loads(ME_FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}

def clean_keys(arr, limit=800):
    out = []
    for k in arr if isinstance(arr, list) else []:
        if isinstance(k, str) and 0 < len(k) <= MAX_KEY and k not in out: out.append(k)
        if len(out) >= limit: break
    return out

def read_body(h, limit):
    """读请求体。支持 Content-Length 和 chunked（客户端不设长度时 Dart/一些库会用 chunked）。
    空体返回 None；超过 limit 返回 None。"""
    te = (h.headers.get("Transfer-Encoding") or "").lower()
    if "chunked" in te:
        out = bytearray()
        while True:
            line = h.rfile.readline(64)
            if not line: break
            try: size = int(line.split(b";")[0].strip() or b"0", 16)
            except ValueError: break
            if size == 0:
                h.rfile.readline(64); break          # 结尾 CRLF
            if len(out) + size > limit: return None
            out += h.rfile.read(size); h.rfile.read(2)
        return bytes(out) if out else None
    try:
        n = int(h.headers.get("Content-Length") or "0")
    except ValueError:
        return None
    if n <= 0 or n > limit: return None
    return h.rfile.read(n)

# ---------------- HTTP ----------------
class H(http.server.BaseHTTPRequestHandler):
    server_version = "InfoRadar/4"
    # HTTP/1.1：响应都带 Content-Length，客户端读完即释放；避免 1.0 模式下服务端写完立即 close
    # 在 NAT/模拟器链路上触发 RST，Dart HttpClient 报 "Connection closed while receiving data"
    protocol_version = "HTTP/1.1"
    _head = False

    def _send(self, code, body=b"", ctype="text/plain; charset=utf-8", cache="no-cache", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in (headers or {}).items(): self.send_header(k, v)
        self.end_headers()
        if body and not self._head:
            self.wfile.write(body)
            try: self.wfile.flush()
            except Exception: pass

    def _redirect(self, to, headers=None):
        self._send(303, b"", headers={"Location": to, **(headers or {})}, cache="no-store")

    def _login_page(self, code=200, err=""):
        self._send(code, LOGIN_HTML.replace("{err}", err).encode("utf-8"), "text/html; charset=utf-8", cache="no-store")

    def do_GET(self):
        u = urlparse(self.path); p = u.path
        if p == "/login":
            if not PASSWORD or auth_ok(self): self._redirect("/"); return
            self._login_page(); return
        if p == "/logout":
            self._redirect("/login", headers={"Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0; SameSite=Lax"}); return
        if PASSWORD and not auth_ok(self) and p not in PUBLIC:
            if p in API: self._send(401, b'{"error":"unauthorized"}', "application/json; charset=utf-8")
            else: self._redirect("/login")
            return
        if p == "/health":
            self._send(200, b'{"ok":true,"app":"info-radar","api":2}', "application/json; charset=utf-8"); return
        if p == "/track":
            q = parse_qs(u.query)
            kind, key, val = (q.get("kind") or [""])[0], (q.get("key") or [""])[0], (q.get("val") or [""])[0]
            ok = record(kind, key, val)
            self._send(204 if ok else 400)
            if ok and kind in ("hide", "heart"): refresh_focus("track:" + kind)
            return
        if p == "/api/list":
            dev = (parse_qs(u.query).get("device") or [""])[0]
            f = ROUTES.get("/data.json")
            try: data = json.loads(f.read_bytes().decode("utf-8")) if f and f.is_file() else {}
            except Exception: data = {}
            me = {}
            if DEVICE_RE.match(dev):
                with LOCK: me = load_me().get(dev, {})
            hidden = sorted(set((load_feedback().get("hidden") or []) + (me.get("hidden") or [])))
            # 周总结：采集时生成的 weekly.json（没有就给空结构，App / Web 显示「还没有」）
            wf = ROUTES.get("/weekly.json")
            try: weekly = json.loads(wf.read_bytes().decode("utf-8")) if wf and wf.is_file() else {}
            except Exception: weekly = {}
            # 彭博全文副本可能是采集之后才补到的（雅虎转载晚于 RSS）：发出去之前按 bbg_body.json 补上 alt，
            # 前端 / App 只看条目上有没有 alt 来决定「显示导语」还是「读全文」；bbg_full（原站链接 → 副本链接）给 App 的往期页用
            groups, weekly, bbg_full = _with_bbg_alt(data.get("groups", {}), weekly)
            body = json.dumps({"updated": data.get("updated", ""), "meta": data.get("meta", {}),
                               "groups": groups, "focus": data.get("focus", []),
                               "weekly": weekly, "bbg_full": bbg_full,
                               "me": {"hearts": me.get("hearts", []), "read": me.get("read", []), "hidden": hidden}},
                              ensure_ascii=False).encode("utf-8")
            self._send(200, body, "application/json; charset=utf-8", cache="no-store"); return
        if p == "/api/article":
            target = (parse_qs(u.query).get("url") or [""])[0].strip()
            if not (target.startswith("http://") or target.startswith("https://")) or len(target) > 2000:
                self._send(400, b'{"error":"bad url"}', "application/json; charset=utf-8"); return
            try:
                import reader
                res = reader.article(target)
            except Exception as e:
                self._send(502, json.dumps({"error": type(e).__name__, "paras": []}).encode("utf-8"), "application/json; charset=utf-8"); return
            body = json.dumps(res, ensure_ascii=False).encode("utf-8")
            self._send(200, body, "application/json; charset=utf-8", cache="no-store"); return
        if p == "/api/tr":
            q = parse_qs(u.query)
            text = (q.get("q") or [""])[0]
            force = (q.get("force") or [""])[0] == "1"
            if not text or len(text) > 6000:
                self._send(400, b'{"error":"bad q"}', "application/json; charset=utf-8"); return
            try:
                import reader
                zh = reader.translate_paragraphs([text], force=force).get(text)
            except Exception:
                zh = None
            body = json.dumps({"zh": zh}).encode("utf-8")
            self._send(200, body, "application/json; charset=utf-8", cache="no-store"); return
        if p == "/me":
            dev = (parse_qs(u.query).get("device") or [""])[0]
            if not DEVICE_RE.match(dev):
                self._send(400, b'{"error":"bad device"}', "application/json; charset=utf-8"); return
            with LOCK: d = load_me().get(dev, {})
            body = json.dumps({"hearts": d.get("hearts", []), "read": d.get("read", []), "hidden": d.get("hidden", []), "updated": d.get("updated", 0)}, ensure_ascii=False).encode("utf-8")
            self._send(200, body, "application/json; charset=utf-8", cache="no-store"); return
        if p == "/archive.json":
            f = Path(_ARCHIVE)
            body = f.read_bytes() if f.is_file() else b'{"days":{},"items":{}}'
            # 去掉误入选的条目（规则收紧后被否决的）和内部字段，往期里不再出现
            try:
                a = json.loads(body)
                bad = {k for k, v in (a.get("items") or {}).items() if isinstance(v, dict) and v.get("_rejected")}
                if bad:
                    a["items"] = {k: v for k, v in a["items"].items() if k not in bad}
                    a["days"] = {d: [k for k in ks if k not in bad] for d, ks in a["days"].items()}
                # 来源可信度按 source 现算：等级表调整后往期立即跟着变，不用重写归档。
                # 放在单独的 try 里：这块出错只是往期不带 cred，不能把整个往期页面弄坏
                try:
                    import info_radar as ir
                    cred = getattr(ir, "source_cred", None)
                    cred_types = getattr(ir, "CRED_TYPES", ())
                except Exception:
                    cred, cred_types = None, ()
                for v in (a.get("items") or {}).values():
                    if isinstance(v, dict):
                        for f_ in ("_rejected", "_score"): v.pop(f_, None)
                        if cred and v.get("type") in cred_types: v["cred"] = cred(v.get("source", ""))
                body = json.dumps(a, ensure_ascii=False).encode("utf-8")
            except Exception:
                pass
            self._send(200, body, "application/json; charset=utf-8", cache="no-store"); return
        f = ROUTES.get(p)
        if not f or not f.is_file():
            self._send(404, b"not found"); return
        try: data = f.read_bytes()
        except Exception:
            self._send(503, b"unavailable"); return
        self._send(200, data, MIME.get(f.suffix.lower(), "application/octet-stream"))

    def do_POST(self):
        u = urlparse(self.path); p = u.path
        if p == "/api/trm":
            # 批量查缓存（不触发翻译）。阅读页打开时先贴上已翻过的段落。body: {"paras": [...]}
            if PASSWORD and not auth_ok(self):
                self._send(401, b'{"error":"unauthorized"}', "application/json; charset=utf-8"); return
            raw = read_body(self, 256 * 1024)
            try:
                paras = [str(x)[:1400] for x in (json.loads(raw or b"{}").get("paras") or [])][:200]
            except Exception:
                paras = []
            try:
                import reader
                m = reader.cached_translations(paras)
            except Exception:
                m = {}
            body = json.dumps({"zh": m}, ensure_ascii=False).encode("utf-8")
            self._send(200, body, "application/json; charset=utf-8", cache="no-store"); return
        if p == "/login":
            if not PASSWORD: self._redirect("/"); return
            ip = self.client_address[0]
            if not login_allowed(ip):
                self._login_page(429, '<div class="err">尝试次数过多，请 10 分钟后再试</div>'); return
            raw = read_body(self, 4096)
            pw = (parse_qs(raw.decode("utf-8", "replace") if raw else "").get("pw") or [""])[0]
            if hmac.compare_digest(pw.encode("utf-8"), PASSWORD.encode("utf-8")):
                _fail.pop(ip, None)
                secure = (self.headers.get("X-Forwarded-Proto") == "https")
                c = f"{COOKIE}={make_cookie()}; Path=/; HttpOnly; SameSite=Lax; Max-Age={COOKIE_MAX_AGE}" + ("; Secure" if secure else "")
                self._redirect("/", headers={"Set-Cookie": c}); return
            login_failed(ip); time.sleep(0.4)
            self._login_page(401, '<div class="err">口令不对</div>'); return
        if PASSWORD and not auth_ok(self):
            self._send(401, b'{"error":"unauthorized"}', "application/json; charset=utf-8"); return
        if p == "/me":
            raw = read_body(self, 200_000)
            try: payload = json.loads(raw.decode("utf-8")) if raw else None
            except Exception: payload = None
            dev = str((payload or {}).get("device") or "")
            if not DEVICE_RE.match(dev):
                self._send(400, b'{"error":"bad device"}', "application/json; charset=utf-8"); return
            hearts = clean_keys(payload.get("hearts")); read = clean_keys(payload.get("read"), 500)
            hidden = clean_keys(payload.get("hidden"), 1000)
            with LOCK:
                d = load_me()
                if len(d) > 30 and dev not in d:
                    oldest = sorted(d.items(), key=lambda kv: kv[1].get("updated", 0))[0][0]; d.pop(oldest, None)
                d[dev] = {"hearts": hearts, "read": read, "hidden": hidden, "updated": int(time.time())}
                _atomic_json(ME_FILE, d)
                # 红心并进 feedback.json：让采集脚本（社区线锚点）能看到所有设备的红心，不只是本机点的那几条
                if hearts:
                    fb = load_feedback()
                    if not isinstance(fb.get("hearts"), list): fb["hearts"] = []
                    added = [k for k in hearts if k not in fb["hearts"]]
                    if added:
                        fb["hearts"].extend(added)
                        fb["log"].append({"kind": "me_sync", "device": dev, "added": len(added), "ts": int(time.time())})
                        fb["log"] = fb["log"][-2000:]
                        _atomic_json(FEEDBACK, fb)
            self._send(200, b'{"ok":true}', "application/json; charset=utf-8")
            refresh_focus("me_sync")
            return
        if p == "/admin/translations":
            raw = read_body(self, 4_000_000)
            try: payload = json.loads(raw.decode("utf-8")) if raw else None
            except Exception: payload = None
            if not isinstance(payload, dict):
                self._send(400, b'{"error":"bad json"}', "application/json; charset=utf-8"); return
            sys.path.insert(0, str(BASE))
            import apply_translations, info_radar as ir
            n_t, n_d, n_s, miss = apply_translations.apply_payload(payload)
            regen = ir.regenerate_outputs()
            body = json.dumps({"ok": True, "title": n_t, "desc": n_d, "summary": n_s, "unmatched": miss[:20], "regenerated": regen}, ensure_ascii=False).encode("utf-8")
            self._send(200, body, "application/json; charset=utf-8"); return
        self._send(405, b"method not allowed")

    def do_HEAD(self):
        self._head = True
        try: self.do_GET()
        finally: self._head = False

    def log_message(self, fmt, *args):
        pass

class S(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80)); return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()

if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    with S((BIND, PORT), H) as srv:
        where = f"http://127.0.0.1:{PORT}" + (f"  |  LAN: http://{lan_ip()}:{PORT}" if BIND == "0.0.0.0" else "")
        print(f"Info Radar {where}  |  鉴权: {'已开启' if PASSWORD else '关闭（局域网模式）'}", flush=True)
        srv.serve_forever()
