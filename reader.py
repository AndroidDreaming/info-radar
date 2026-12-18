#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阅读视图 + 即时翻译（serve.py 调用；无第三方依赖）。

  * article(url)    ：实时抓网页正文，复用 info_radar.fetch_body 的段落密度提取；内存缓存 30 分钟
  * translate(...)  ：英文 -> 中文。Google 免费接口（client=gtx，~1s/段）为主，失败时 GLM 兜底（IR_GLM_KEY，中转站 8s+/段），
                      按内容哈希缓存到 reader_cache.json；失败返回 None（前端显示「翻译暂不可用」）
  * 只翻「需要翻译」的文本（与 needs_zh 同口径）；中文不送翻
"""
import hashlib, json, os, re, threading, time, urllib.parse, urllib.request
import importlib.util

# GLM 配置在 info_radar.py（IR_GLM_KEY / IR_GLM_MODEL）；这里通过 ir.glm_chat 调用

BASE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("ir", os.path.join(BASE, "info_radar.py"))
ir = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(ir)

CACHE_PATH = os.path.join(ir.DATA, "reader_cache.json")
TR_TTL = 90 * 86400          # 译文缓存 90 天
ART_TTL = 30 * 60            # 正文内存缓存 30 分钟
MAX_PARA = 1400              # 单段送翻上限
_cache = None
_lock = threading.Lock()     # 缓存读写 + 落盘互斥（serve.py 是多线程服务器）
_art = {}                    # url -> (ts, paragraphs)


def _load():
    global _cache
    if _cache is None:
        _cache = ir.read_json(CACHE_PATH, {"tr": {}})
        _cache.setdefault("tr", {})
        if not isinstance(_cache["tr"], dict):
            _cache["tr"] = {}
    return _cache


def _save():
    tmp = f"{CACHE_PATH}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_cache, f, ensure_ascii=False, indent=1)
    os.replace(tmp, CACHE_PATH)


def _tk(text):
    return hashlib.sha1(("tr:" + text).encode("utf-8")).hexdigest()[:20]


def needs_tr(text):
    """与前端 needsZh 同口径：含 >=6 个汉字即视为中文，不翻。"""
    if not text:
        return False
    han = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
    letters = sum(1 for c in text if c.isascii() and c.isalpha())
    return han < 6 and letters > max(8, len(text) * 0.3)


def _split(text):
    """按段落切；超长段按句子边界切到 MAX_PARA 以内。"""
    out = []
    for para in text.split("\n"):
        para = re.sub(r"\s+", " ", para).strip()
        if not para:
            continue
        if len(para) <= MAX_PARA:
            out.append(para)
            continue
        chunks, buf = [], ""
        for s in re.split(r"(?<=[.!?])\s+", para):
            if len(s) > MAX_PARA:
                s = s[:MAX_PARA]
            if buf and len(buf) + len(s) + 1 > MAX_PARA:
                chunks.append(buf)
                buf = s
            else:
                buf = (buf + " " + s).strip() if buf else s
        if buf:
            chunks.append(buf)
        out.extend(chunks)
    return [x for x in out if x]

def gtx(text):
    """Google 免费接口（client=gtx）。返回译文或 None。"""
    url = "https://translate.googleapis.com/translate_a/single"
    data = urllib.parse.urlencode({"client": "gtx", "sl": "en", "tl": "zh-CN", "dt": "t", "q": text}).encode()
    headers = {"User-Agent": ir.UA, "Content-Type": "application/x-www-form-urlencoded"}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=20) as r:
            d = json.loads(r.read().decode("utf-8"))
        segs = d[0] or []
        return "".join(s[0] for s in segs if s and s[0]) or None
    except Exception:
        return None


def glm(text):
    """GLM 翻译（复用 info_radar.glm_chat，带熔断）。返回译文或 None。"""
    return ir.glm_chat(ir.TR_PROMPT, text, timeout=40) if ir.GLM_KEY else None


def translate_paragraphs(paras, force=False):
    """返回 {段落原文: 中文}。命中缓存直接用；未命中的逐段送翻（串行，避免限流）。

    线程安全：缓存读取与写回都在锁内；网络请求在锁外（不阻塞其它请求）。
    """
    cache = _load()
    out, todo = {}, []
    with _lock:
        for t in paras:
            if not t or not needs_tr(t):
                continue
            k = _tk(t)
            v = cache["tr"].get(k)
            if not force and isinstance(v, dict) and v.get("zh") and time.time() - v.get("ts", 0) < TR_TTL:
                out[t] = v["zh"]
            else:
                todo.append(t)
    for t in todo:
        # 正文翻译以 Google 为主（~1s/段）；GLM 中转站 8s+/段，只在 Google 失败时兜底
        zh = gtx(t) or glm(t)
        if zh:
            with _lock:
                cache["tr"][_tk(t)] = {"zh": zh, "ts": time.time()}
                _save()
            out[t] = zh
        time.sleep(0.25)
    return out


def translate_one(text):
    return translate_paragraphs([text]).get(text)

def cached_translations(paras):
    """只查缓存，不触发翻译。返回 {段落: 中文}（只含命中的）。给阅读页「打开就显示已翻过的段落」用。"""
    cache = _load()
    out = {}
    with _lock:
        for t in paras:
            if not t or not needs_tr(t): continue
            v = cache["tr"].get(_tk(t))
            if isinstance(v, dict) and v.get("zh") and time.time() - v.get("ts", 0) < TR_TTL:
                out[t] = v["zh"]
    return out


def article(url):
    """返回 {"url", "paras": [...], "cached": bool}。抓不到返回 paras=[]。"""
    now = time.time()
    hit = _art.get(url)
    if hit and now - hit[0] < ART_TTL:
        return {"url": url, "paras": hit[1], "cached": True}
    # 彭博条目：原站抓不到（付费墙 + 人机验证，服务器 403；本机直连时通时不通，最坏要等 30 秒）。
    # 正文只来自采集时存下的雅虎全文副本——库里没有就直接算抓不到，不去碰原站
    paras = bbg_stored_paras(url)
    if not paras and "bloomberg.com" not in url:
        body = ir.fetch_body(url, max_len=40000)
        paras = _split(body) if body else []
    if paras:
        _art[url] = (now, paras)
    return {"url": url, "paras": paras, "cached": False}


def bbg_stored_paras(url):
    """原站链接在 bbg_body.json 里（采集时对过稿的雅虎副本）→ 返回段落；否则 []。"""
    if "bloomberg.com" not in url: return []
    try:
        rec = ir.load_bbg_body().get(url)
    except Exception:
        return []
    paras = (rec or {}).get("paras") or []
    return [p for p in paras if isinstance(p, str) and p.strip()]
