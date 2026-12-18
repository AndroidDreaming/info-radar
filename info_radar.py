#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Info Radar —— 低噪音个人信息流。先选稿，后增强。

  * 规则选稿 → 只对「入选」条目翻译 / 总结 → 按内容哈希缓存（enrich_cache.json）
  * 模型额度不可用时：页面显示原文 +「待翻译」，下次运行自动补齐
  * GitHub 只按真实观测到的 24h / 7d star 净变化排序；没有基线就标「数据积累中」
  * 严格 TLS 校验；反馈只存本地，绝不发给模型

输出：output/data.json（网页）/ feed.xml（RSS）/ report.md（简报）
"""
import argparse, base64, concurrent.futures, hashlib, html as htmlmod, http.client, json, os, re, ssl, sys, time
import urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime

from paths import OUT, STATE, SNAP, ENRICH, DATA, ARCHIVE
BASE = DATA

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
CTX = ssl.create_default_context()
TZ = timezone(timedelta(hours=8))
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
ATOM = "{http://www.w3.org/2005/Atom}"

# ---------------- 基础 ----------------

def log(msg): print(msg, flush=True)

# 网络自适应：单次超时 / 重试次数可配；连续失败的域名进入冷却，冷却期内只给一次短超时
HTTP_TIMEOUT = float(os.environ.get("IR_HTTP_TIMEOUT", "12"))
HTTP_RETRIES = int(os.environ.get("IR_HTTP_RETRIES", "1"))
_COOLDOWN = {}          # host -> (fail_count, last_fail_ts)
COOLDOWN_AFTER = 2      # 连续失败几次后进入冷却
COOLDOWN_SEC = 6 * 3600 # 冷却时长：6 小时

def _host(url):
    try: return urllib.parse.urlparse(url).netloc.lower()
    except Exception: return ""

def http_raw(url, timeout=None, headers=None, retries=None):
    timeout = HTTP_TIMEOUT if timeout is None else timeout
    retries = HTTP_RETRIES if retries is None else retries
    host = _host(url)
    # 冷却中的域名：只试一次，短超时；成功则立即解除冷却
    in_cd = host in _COOLDOWN and _COOLDOWN[host][0] >= COOLDOWN_AFTER and time.time() - _COOLDOWN[host][1] < COOLDOWN_SEC
    if in_cd:
        retries = 0; timeout = min(timeout, 6)
    h = {"User-Agent": UA, "Accept": "*/*"}
    if GITHUB_TOKEN and "api.github.com" in url:
        h["Authorization"] = "Bearer " + GITHUB_TOKEN
    if headers: h.update(headers)
    last = None
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
                raw = r.read()
                try: _LAST_HEADERS.update(dict(r.headers.items()))
                except Exception: pass
                enc = (r.headers.get_content_charset() or "utf-8").lower()
            m = re.search(rb"charset=[\"']?([A-Za-z0-9_\-]+)", raw[:3000])
            if not r.headers.get_content_charset() and m: enc = m.group(1).decode().lower()
            if enc in ("gb2312", "gbk"): enc = "gb18030"
            if host and host in _COOLDOWN: _COOLDOWN.pop(host, None)
            return raw.decode(enc, errors="replace")
        except urllib.error.HTTPError as e:
            if e.code == 429 and i < retries:
                reset = e.headers.get("X-RateLimit-Reset")
                wait = min(max(5, (int(reset) - int(time.time())) if reset else 30), 75)
                log(f"    限流，等待 {wait}s"); time.sleep(wait); continue
            if e.code == 403 and host:
                # 403 = 拒绝访问（付费墙 / Cloudflare / 反爬），重试没用。记冷却，本轮内这个域名不再试
                _COOLDOWN[host] = (_COOLDOWN.get(host, (0, 0))[0] + 1, time.time())
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.IncompleteRead, http.client.RemoteDisconnected) as e:
            last = e
            if i < retries: time.sleep(1.0 * (i + 1))
    if host:
        n, _ = _COOLDOWN.get(host, (0, 0))
        _COOLDOWN[host] = (n + 1, time.time())
    raise last or RuntimeError("network error")

_LAST_HEADERS = {}

def http_json(url, timeout=None): return json.loads(http_raw(url, timeout, {"Accept": "application/json"}))

def _http_json_headers(url, timeout=None):
    """同 http_json，但失败返回 None（让调用方读 _LAST_HEADERS 里的限速头）。"""
    try: return http_json(url, timeout)
    except Exception as e:
        log(f"  [github/search] {type(e).__name__}: {str(e)[:70]}"); return None

PAGE_JUNK = re.compile(r"(您正在使用IE低版浏览器[^\n]*|本文作者：[^\n]*|\d+条评论\s*-->?|雷峰网\s*\(公众号：雷峰网\)|点击查看原文|扫码下载[^\n]*|关注[^\n]{0,10}公众号[^\n]*|分享到：?[\s\w、]*$|订阅现在\s*Subscribe now|Subscribe now\s*)", re.I)

def strip_tags(s):
    s = re.sub(r"<script.*?</script>|<style.*?</style>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<br\s*/?>|</p>|</div>|</li>|</h\d>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = htmlmod.unescape(s)
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n", s)
    s = PAGE_JUNK.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s

def clip(s, n):
    s = (s or "").strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"

def to_iso_date(s):
    if not s: return ""
    s = s.strip()
    try: return parsedate_to_datetime(s).astimezone(TZ).strftime("%Y-%m-%d")
    except Exception: pass
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d.astimezone(TZ).strftime("%Y-%m-%d")
    except Exception: pass
    m = re.match(r"(\d{4}-\d{2}-\d{2})", s)
    return m.group(1) if m else ""

def _parse_dt(s):
    """把 RSS/Atom 的时间字符串解析成带时区的 datetime；失败返回 None。to_iso_date 只留日期，这里要小时。"""
    if not s: return None
    try: return parsedate_to_datetime(s)
    except Exception: pass
    try: return datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    except Exception: return None

_BODY_CACHE = {}
_PAYWALL_CACHE = {}

def is_substack_url(url):
    """可能是 Substack 文章页的链接：*.substack.com/p/<slug>，或自定义域名下的 /p/<slug>（Substack 文章页的固定路径格式）。
    只用来决定「值不值得多抓一次页面查 audience」；是不是付费稿以页面里有没有 preloads-json 为准，
    所以自定义域名不用逐个登记。"""
    u = url or ""
    return bool(re.search(r"\.substack\.com/p/[^/]+/?$", u, re.I) or re.search(r"^https?://[^/]+/p/[^/]+/?(\?[^#]*)?$", u, re.I))

def substack_paywalled(url):
    """Substack 文章页是不是「仅付费订阅者可看」。只读页面里的一个字段，不解析正文、不绕过任何限制。

    Substack 把文章数据放在 <script type="application/json" id="preloads-json"> 里，其中 post.audience 是
    "everyone"（免费）或 "only_paid"（付费）。付费稿服务端只发给未登录访客开头一部分，网页 / RSS / 页面 JSON
    三处拿到的都是同一段截断（2026-12-15 实测）。之前付费稿会带着这段内容入选，点开后半截是空的。
    按页面特征判断，不看域名：自定义域名的 Substack（noahpinion.blog / notboring.co / exponentialview.co）也适用。
    返回 True / False；页面取不到或没有这个字段 → False（不认识的页面不拦，交给原有的正文判断）。"""
    if url in _PAYWALL_CACHE: return _PAYWALL_CACHE[url]
    ans = False
    try:
        h = http_raw(url, 15)
        m = re.search(r'<script type="application/json" id="preloads-json"[^>]*>(.*?)</script>', h, re.S)
        if m:
            aud = (((json.loads(m.group(1)) or {}).get("post") or {}).get("audience"))
            ans = aud == "only_paid"
    except Exception as e:
        log(f"  [paywall] {type(e).__name__}: {str(e)[:50]}")
    _PAYWALL_CACHE[url] = ans
    return ans

def _clean_html_fragment(frag):
    t = re.sub(r"<script.*?</script>|<style.*?</style>|<noscript.*?</noscript>", " ", frag, flags=re.S | re.I)
    t = re.sub(r"<br\s*/?>|</p>|</div>|</li>|</h\d>|</blockquote>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = htmlmod.unescape(t)
    t = re.sub(r"[ \t\r\f\v]+", " ", t)
    t = re.sub(r" *\n *", "\n", t)
    t = re.sub(r"\n{2,}", "\n", t)
    return t.strip()

def fetch_body(url, min_len=400, max_len=6000):
    """按「段落密度」提取网页正文（只读，不执行任何内容）。

    做法：把 HTML 按块级标签切成段落，去掉短句（导航/评论/分享），找出连续长段落最密集的窗口。
    对量子位、Substack、MIT TR 这类结构各异的站点都适用，不依赖具体 class 名。
    """
    if url in _BODY_CACHE: return _BODY_CACHE[url]
    # Substack 付费稿：未登录访客拿不到付费墙后的正文，抓到的只是开头几段。直接当「取不到正文」返回空串
    if is_substack_url(url) and substack_paywalled(url):
        _BODY_CACHE[url] = ""; return ""
    text = ""
    try:
        h = http_raw(url, 15)
        h = re.sub(r"<script.*?</script>|<style.*?</style>|<noscript.*?</noscript>|<footer.*?</footer>|<nav.*?</nav>", " ", h, flags=re.S | re.I)
        blocks = re.split(r"<(?:p|div|section|article|li|h\d|blockquote|br)\b[^>]*>", h, flags=re.I)
        paras = []
        for b in blocks:
            t = _clean_html_fragment(b)
            t = re.sub(r"\s+", " ", t)
            if len(t) >= 40: paras.append(t)
        if not paras:
            _BODY_CACHE[url] = ""; return ""
        # 滑动窗口：找总字数最大的 12 段窗口
        W = 12; best = (0, 0)
        for i in range(0, max(1, len(paras) - W + 1)):
            tot = sum(len(x) for x in paras[i:i + W])
            if tot > best[0]: best = (tot, i)
        i0 = best[1]; win = paras[i0:i0 + W]
        # 向两侧扩展到文章真正的边界（允许夹少量短段：小标题 / 图片说明 / 引言）
        i0 = _expand_start(paras, i0, _page_title(h))
        j = _expand_end(paras, i0 + W)
        win = _trim_boilerplate(paras[i0:j])
        text = clip("\n".join(win), max_len)
    except Exception as e:
        log(f"  [body] {type(e).__name__}: {str(e)[:50]}")
    _BODY_CACHE[url] = text
    return text

def _page_title(h):
    """从 HTML 里取文章标题（<title> 去掉「| 站点」尾巴；或 <h1>）。取不到返回空串。"""
    m = re.search(r"<h1[^>]*>(.*?)</h1>", h, flags=re.S | re.I)
    cand = _clean_html_fragment(m.group(1)) if m else ""
    if not cand:
        m = re.search(r"<title[^>]*>(.*?)</title>", h, flags=re.S | re.I)
        cand = _clean_html_fragment(m.group(1)) if m else ""
    cand = re.sub(r"\s*[|–—::]\s*[^|–—:]{1,40}$", "", cand).strip()
    return cand[:160]

# 页眉 / 页脚 / 图注 / 转载声明 / 推荐位 等非正文噪音（中英文）。
# 强模式：无论多长都剔除（邮箱式订阅提示 / 版权行 / Substack 页脚）
_BOILER_STRONG = re.compile(
    r"(customer-service@|all rights reserved|©\s*\d{4}|is the home for writing, podcasting|"
    r"版权归原作者|如有侵权|转载请注明|未经授权禁止|"
    # AI 生成声明 / 免责（第一财经「星翼大模型」、其它站的「本文由 AI 生成」）：
    # 2026-12-11 用户反馈「第一财经总是能看到前述内容由 XXX 大模型产生，影响阅读体验」。
    # 这类声明有的在文末、有的在文首（第一财经就在正文最前面），所以不能只靠 _trim_boilerplate 的尾部清理，
    # 必须整段剔除；句式很固定，直接强模式。
    r"前述内容由.{0,30}(大模型|智能生成|AI ?生成)|"
    r"本文(?:内容|稿件)?(?:由|经).{0,30}(?:AI|人工智能|大模型|机器|算法)\s*(?:辅助)?\s*生成|"
    r"相关\s*AI\s*内容(?:力求|不保证|仅供参考)|"
    # 「注意甄别 / 不承担责任」单独出现可能是正文（评论法律责任），必须和 AI 语境共现才算声明
    r"(?:AI|人工智能|大模型|算法).{0,80}(?:注意甄别|不承担|免责)|(?:注意甄别|不承担|免责).{0,80}(?:AI|人工智能|大模型|算法)|"
    # 第一财经 AI 声明的第二句（和第一句被换行 / 句号拆开时单独出现）：
    # 「请用户注意甄别，第一财经不承担由此产生的任何责任。」——固定模板，正常评论不会这么写
    r"请(?:用户|读者)?注意甄别.{0,30}不承担由此产生的|不承担由此产生的任何责任|"
    r"AI ?generated (?:content|disclaimer)|generated (?:by|with) (?:AI|an AI|a large language model))", re.I)
_BOILER = re.compile(
    r"(getty images|/\s*mit technology review\s*\||originally appeared|this story (was|is) (first )?published|"
    r"reprinted|republished|image credit|photo credit|illustration by|courtesy of|"
    r"subscribe|newsletter|sign up|follow us|share this|related (articles|stories)|read (more|next)|"
    r"discover special offers|top stories|upcoming events|the download|our new weekly newsletter|"
    r"keep (reading|watching)|see also|you may also like|most (popular|read)|"
    r"customer-service@|privacy\s*[∙·|]\s*terms|all rights reserved|©\s*\d{4}|"
    r"skip to (content|main)|advertisement|sponsored|is the home for writing|"
    r"点击(阅读原文|关注|分享)|扫码|二维码|关注我们|责任编辑|来源[：:]|版权归原作者|如有侵权|请联系删除|"
    r"分享到|相关阅读|推荐阅读|往期回顾|加入社群|转载请联系|未经授权|禁止转载)", re.I)

def _is_boilerplate(t):
    """是否页眉/页脚噪音。短段（<200）且命中噪音词；或者「A | B」形式的图片署名。"""
    if not t:
        return True
    if _BOILER_STRONG.search(t):
        return True
    if len(t) > 220:
        return False
    if _BOILER.search(t):
        return True
    # 图片署名：「Stephanie Arnett/MIT Technology Review | Getty Images」「图源：xxx」
    if len(t) < 120 and re.search(r"\|\s*(getty|afp|reuters|ap|bloomberg|nyt|the new york times)\b", t, re.I):
        return True
    if len(t) < 60 and re.search(r"^(图|图片来源|图片|来源|摄影|作者)[：:]", t):
        return True
    return False

def _trim_boilerplate(win):
    """剔除窗口内的页眉/页脚/图注/转载声明等噪音段（模式够具体 + 长度上限，不会误伤正文）。"""
    return [t for t in win if not _is_boilerplate(t)]

def _expand_start(paras, i, title=""):
    """从密集窗口左端往前找正文起点。
    规则：连续 SHORT_RUN 段都「短」才算到头；短段之间只要有长段就继续（小标题 / 图注不算边界）。
    回溯到的第一段如果是页面 <title>（含站点名、以 | 或 :: 分隔）或与文章标题重复，丢掉。"""
    SHORT_RUN = 2
    run = 0
    while i > 0:
        if len(paras[i - 1]) >= 80:
            run = 0; i -= 1
        elif run < SHORT_RUN:
            run += 1; i -= 1
        else:
            break
    # 回退开头那几段短的（导航 / 分享 / 面包屑 / 栏目标签，不是正文）。
    # 只有「前后都是长段」的短段才可能是小标题 / 图注，留在正文里。
    while 0 < i < len(paras) and len(paras[i]) < 80:
        i += 1
    # 页面 <title>：含站点名（| / :: / –）或与文章标题重复 → 不是正文
    for _ in range(2):
        if i < len(paras) and _looks_like_page_title(paras[i], title):
            i += 1
            while i < len(paras) and len(paras[i]) < 40:
                i += 1
    return i

def _looks_like_page_title(t, title=""):
    if len(t) > 160:
        return False
    if title and t.strip() == title.strip():
        return True
    # 「文章标题 | 站点名」「站点名 :: 文章标题」
    return bool(re.search(r"\s[|::–—]\s", t)) and not t.endswith((".", "!", "?", "\"", "”"))

_SENT_END = re.compile(r"[.!?:;\u3002\uff01\uff1f\uff1b\"\u201d\u2019)\]]\s*$")

def _is_heading(t):
    """标题 / 推荐位条目：短，且不以句末标点结尾。正文段落几乎总以句号/引号收尾。"""
    return len(t) < 200 and not _SENT_END.search(t.strip())

def _expand_end(paras, j):
    """从窗口右端往后扩展到正文结束。
    停止条件：连续 TITLE_RUN 个「标题式」段（推荐位 / 相关文章 / 页脚链接），或连续 SHORT_RUN 个短段。
    命中噪音词的段直接跳过（最后由 _trim_boilerplate 剔掉），不因为文章中间插了张推荐卡就截断正文。"""
    SHORT_RUN, TITLE_RUN = 3, 2
    run = title_run = 0
    while j < len(paras):
        t = paras[j]
        if _is_boilerplate(t):
            j += 1; continue
        if _is_heading(t):
            title_run += 1
            if title_run >= TITLE_RUN:
                j -= title_run - 1     # 推荐位整体不要
                break
            j += 1; continue
        title_run = 0
        if len(t) >= 80:
            run = 0; j += 1
        elif run < SHORT_RUN:
            run += 1; j += 1
        else:
            break
    return j

def needs_zh(text):
    """英文内容才需要翻译；含足量汉字的中文（哪怕夹着产品名）不翻。"""
    if not text: return False
    han = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
    letters = sum(1 for c in text if c.isascii() and c.isalpha())
    if han >= 6: return False
    return letters > max(8, len(text) * 0.3)

def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f: return json.load(f)
    except Exception: return default

def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)

def write_text(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: f.write(text)
    os.replace(tmp, path)

def feed_items(url, limit=25):
    """RSS 2.0 / Atom 通吃，返回统一字段。不在此处做主题过滤。"""
    root = ET.fromstring(http_raw(url).encode("utf-8"))
    out = []
    if root.tag == ATOM + "feed":
        for e in root.findall(ATOM + "entry")[:limit]:
            link = ""
            for l in e.findall(ATOM + "link"):
                if l.get("rel") in (None, "alternate") and l.get("href"): link = l.get("href"); break
            if not link: link = (e.findtext(ATOM + "link") or "").strip()
            body = e.findtext(ATOM + "content") or e.findtext(ATOM + "summary") or ""
            cats = [c.get("term") for c in e.findall(ATOM + "category") if c.get("term")]
            dt_raw = e.findtext(ATOM + "published") or e.findtext(ATOM + "updated") or ""
            out.append({"title": (e.findtext(ATOM + "title") or "").strip(), "link": link, "desc": strip_tags(body),
                        "date": to_iso_date(dt_raw), "cat": cats, "body_len": len(strip_tags(body)),
                        "dt": _parse_dt(dt_raw), "author": (e.findtext(ATOM + "author/{http://www.w3.org/2005/Atom}name") or e.findtext(ATOM + "author") or "").strip()})
    else:
        for it in root.findall(".//item")[:limit]:
            cats = [c.text.strip() for c in it.findall("category") if c.text]
            body = it.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or it.findtext("description") or ""
            dt_raw = it.findtext("pubDate") or ""
            out.append({"title": (it.findtext("title") or "").strip(), "link": (it.findtext("link") or "").strip(),
                        "desc": strip_tags(body),
                        "date": to_iso_date(dt_raw), "cat": cats, "body_len": len(strip_tags(body)),
                        "dt": _parse_dt(dt_raw), "author": (it.findtext("{http://purl.org/dc/elements/1.1/}creator") or "").strip()})
    return [x for x in out if x["title"] and x["link"]]

# ---------------- 过滤规则 ----------------

AI_MUST = re.compile(r"(AI|人工智能|大模型|LLM|Agent|智能体|\bRAG\b|推理|训练|微调|开源|模型|算力|GPU|芯片|机器人|多模态|embedding|向量|Claude|GPT|Gemini|Llama|Qwen|DeepSeek|豆包|混元|MiniCPM|MiniMax|Kimi|skill|MCP|harness|coding|vibe|具身|世界模型|视频生成|端侧|A2A|OpenAI|Anthropic|Nvidia|英伟达|xAI|Grok|Gemini|基础模型|基座|智能|算法|数据集|benchmark|基准)", re.I)
AI_BAD = re.compile(r"(融资|完成.{0,6}轮|估值|上市|IPO|股价|市值|裁员|发布会|签约|战略合作|捐赠|赞助|广告|点击查看原文|倒计时|报名|早报|晚报|峰会|直播预告|征文|招聘|训练营)", re.I)
AI_SOFT = re.compile(r"(正式签约|签署战略合作|战略合作伙伴|携手.{0,12}(打造|共建|推动)|达成合作|生态合作论坛|品牌升级|官宣|独家上线|重磅发布|隆重发布|赋能|助力.{0,8}数字化转型)", re.I)
# C 端推广稿 / 第一人称体验式软文：标题就是广告口吻，正文再装成行业分析
# 2026-12-10 加：价格促销口吻（「抽卡自由了！15秒2K大片仅需2毛」「5块钱直出」）。「N秒 + 成品」也拦（不限动词）
AI_PROMO_TITLE = re.compile(r"(神器|嘴替|利器|宝藏|王炸|杀疯了|直接封神|遥遥领先|彻底炸了|太强了|yyds|种草|测评|上手|我用.{0,10}(把|将|让)|免费领|限时|附链接|同款|平替|外包给|一键直出|\d+秒(直出|搞定|生成|出)|\d+秒\d*K|仅需|白菜价|干到|自由了|分钱/秒|块钱直出|打工人.{0,6}(福音|必备)|程序员.{0,6}(福音|必备|救星)|老板.{0,4}(哭了|慌了)|玩爽了|真香|体验了一周|实测|我试了|试着用|用了一段时间)", re.I)
AI_PROMO_BODY = re.compile(r"(本文由.{0,12}(提供|赞助|支持)|广告.{0,4}声明|合作请联系|商务合作|扫码(下载|体验|试用)|点击(阅读原文|文末).{0,8}(下载|领取|试用)|关注.{0,6}公众号.{0,10}(回复|领取)|粉丝专属|专属优惠|优惠码|折扣码)", re.I)
# B 端产品发布稿：堆砌「底座/大脑/矩阵/闭环/生态」而无具体可验证信息
AI_BUZZ_RELEASE = re.compile(r"(构建完整.{0,8}(底座|大脑|矩阵|闭环|生态)|打造.{0,6}(行业|领域)(首个|领先|一流).{0,6}(底座|平台|引擎)|全面赋能|全场景覆盖|一站式.{0,6}(解决方案|能力)|重新定义.{0,6}(行业|标准|范式))", re.I)
# 客户案例软文：「某公司 + 依托/借助/通过 + 厂商产品 + 走稳/打通/做好」
AI_CASE_STUDY = re.compile(r"((依托|借助|通过|基于|携手|联合).{0,12}(SAP|Oracle|微软|阿里云|华为云|腾讯云|百度智能云|AWS|Azure|金山云|京东云|用友|金蝶|钉钉|飞书|企业微信).{0,20}(出海|转型|升级|走稳|打通|管好|做好|降本|增效|增长))|((用|靠).{0,4}(SAP|Oracle|阿里云|华为云|腾讯云|AWS|Azure).{0,6}(算清|算好|算准|管好|搞定|兜住))", re.I)
# 厂商软文的结构特征：「落地成效 / 实测数据 / 客户案例」+ 具体百分比，或通篇围绕单一公司产品
AI_AD = re.compile(r"(落地成效|落地成果|实施成效|实测数据|客户案例|客户见证|应用成效|取得了?显著成效|已成功落地|联合推出|独家合作|官方合作伙伴|技术底座由.{0,10}提供|由.{2,12}(提供|打造|承建)的.{0,8}(平台|引擎|底座|方案))", re.I)
# 媒体自家活动/榜单/发布稿：不是行业信息，是媒体自己的 PR
AI_SELF_PR = re.compile(r"(InnoForce|年度榜单|年度评选|正式发布$|重磅发布|发布会|峰会|论坛|颁奖|获奖名单|入选名单|正式上线$|全新发布|官宣|闭门沙龙|闭门会|私享会|沙龙|路演|技术开放日|Demo ?Day|生态大会|开发者日|成功举办|拿下第一|夺得第一|斩获第一|考崩一众|难倒|登顶|刷屏|霸榜|遥遥领先|稳居第一|排名力压|位列第一)")
# 单一厂商产品发布稿：标题「X 发布/推出 Y」，正文围绕一个产品
AI_LAUNCH = re.compile(r"^[^。]{0,30}?(发布|推出|上线|亮相)[了：:]?[\u4e00-\u9fffA-Za-z0-9 .]{2,30}(模型|助手|智能体|Agent|产品|功能|平台|硬件|手机|眼镜|耳机)|(发布|推出)[了：:].{0,12}(同事|助手|智能体)|(AI|智能体|Agent)[^。]{0,10}发布[了：:]|^.{2,8}对话.{2,8}[：:|｜]")
AI_AD_STRONG = re.compile(r"(PUE\s*(从|由).{0,8}降|节能(超|率|达)|降本.{0,6}\d+%|效率(提升|提高).{0,6}\d+%|成本(降低|下降|减少).{0,6}\d+%|性能(提升|提高).{0,6}\d+%|准确率(达|提升).{0,6}\d+%)", re.I)

# 「先行业分析、后品牌 PR」的软文：开头 1500 字装成分析，后半段全是一家公司
BRAND_PR_TAIL = re.compile(r"(实践(?:也)?印证|的初衷|持续服务\d+余家|市场持续选择|不是先有了|而是先|布局都围绕|沉淀下来的|产业积累|长期信任的延续|时代土壤|真实投票|本质区别|先产业.{0,4}后|九年|十年|成立至今|多年来|一直深耕)")

def _brand_pr(blob):
    """「先行业分析、后品牌 PR」的软文：正文后半段单一主体密集出现 + 品牌叙事词。
    公司名取「去后缀的短名」（镁信健康 → 镁信），避免全称/简称混用导致漏计。"""
    if len(blob) < 2500: return False
    tail = blob[1500:]
    if not BRAND_PR_TAIL.search(tail): return False
    full = set(re.findall(r"([\u4e00-\u9fff]{2,4})(?:健康|科技|集团|股份|智能|数据|云|医疗|生物|医药|银行|保险)", blob))
    for c in full:
        if len(c) >= 2 and tail.count(c) >= 6: return True
    return False

def is_ad(blob):
    """软文判定。四类：B 端合作稿、C 端推广/体验稿、堆砌词的产品发布稿、先分析后 PR 的品牌稿。"""
    head = blob[:900]
    title = head.split("\n")[0][:160]
    if AI_SOFT.search(head): return True
    if AI_AD.search(head) and AI_AD_STRONG.search(head): return True
    if _brand_pr(blob): return True
    # C 端推广：标题就是广告口吻（「神器」「我用 X 把 Y 外包」），正文再装行业分析
    if AI_PROMO_TITLE.search(title): return True
    if AI_PROMO_BODY.search(blob): return True
    # 发布稿：标题堆砌「构建完整底座/大脑/矩阵」而无具体事实
    if AI_BUZZ_RELEASE.search(title): return True
    if AI_CASE_STUDY.search(blob[:600]): return True
    if AI_SELF_PR.search(title): return True
    if AI_LAUNCH.search(title): return True
    return False
CN_AI_STRONG = re.compile(r"(大模型|智能体|Agent|LLM|GPT|Claude|Gemini|DeepSeek|Qwen|豆包|混元|Kimi|MiniMax|开源模型|基座|多模态|具身|世界模型|视频生成|算力|AI芯片|推理成本|token|RAG|微调|MCP|skill|AI应用|AI产品|工作流|copilot|编程助手|AI编程|Vibe)", re.I)

POLICY_OK = re.compile(r"(意见|条例|规定|办法|规划|方案|决定|通知|公告|目录|清单|标准|细则|准则|指南|政策|措施)$")
POLICY_BAD = re.compile(r"(习近平|李强|韩正|丁薛祥|会见|调研|考察|出席|讲话|致辞|慰问|致电|致信|代表团|座谈会|主持|强调|指出)")
POLICY_TOPICS = re.compile(r"(人工智能|AI|智能|数据|数字|科技|技术|创新|产业|经济|就业|创业|平台|网络|信息|软件|芯片|半导体|算力|机器人|教育|人才|金融|资本|民营|中小企业|新质生产力|自由贸易|出口|进口|关税|投资|基金|市场|消费|能源|电力|低碳|医药|医疗|养老|生育|住房|房地产|地方债|化债|汇率|跨境|外资|制造业|服务业|农业|文旅|物流|交通)", re.I)

# 资金流向 / 配置变化 / 行业冷热
# ---- 资金动向判定（三层信号，必须组合命中）----
# 旧做法是 200 个关键词堆砌，「反弹/指数/板块」都能命中，等于没过滤。
# 新做法：流向动词 × 钱的主体 × 宏观杠杆，三者要有「动词 + (主体 或 杠杆)」的组合，并排除行情日报。
FIN_FLOW_VERB = re.compile(r"(流入|流出|涌入|撤出|撤离|逃离|回流|转向|增持|减持|加仓|减仓|抄底|抛售|抢购|囤积|调仓|押注|布局|撤退|撤资|加注|出手|抢筹|吸筹|换手|抱团|轮动|风格切换|净买入|净卖出|迁出|转移|配置|加码|收紧|放开|抢滩|涌入|外逃|出清|抛售|清仓|建仓)", re.I)
FIN_FLOW_ACTOR = re.compile(r"(热钱|外资|北向|南向|大基金|国家集成电路产业投资基金|国家制造业转型基金|国新控股|诚通|主权基金|险资|社保基金|产业基金|母基金|引导基金|中央汇金|国家队|游资|主力|公募|私募|创投|VC|PE|机构|LP|富豪|家族办公室|大鳄|散户|资本|热钱|国际资本|长期资金|耐心资本)", re.I)
FIN_FLOW_MACRO = re.compile(r"(降准|降息|加息|LPR|逆回购|社融|信贷|M2|存款利率|国债收益率|收益率曲线|利差|汇率|美元指数|黄金储备|外汇储备|特别国债|专项债|地方债|化债|财政赤字|货币政策|宽松|紧缩|量化宽松|缩表|资本管制|关税|制裁|出口管制)", re.I)
FIN_FLOW_INDUSTRY = re.compile(r"(资本开支|capex|数据中心|智算|算力投资|核电|电力|产能|扩建|新工厂|投产|量产|供应链|库存|并购|收购|重组|分拆|私有化|募资|一级市场| dry powder|估值)", re.I)
# 行情日报 / 个股涨跌 / 交易台评论：明确排除
FIN_MARKET_DAILY = re.compile(r"(涨停|跌停|连板|龙虎榜|涨超?\d|跌超?\d|涨幅|跌幅|收盘|开盘|盘中|午盘|尾盘|报收|报\d|涨\d|跌\d|三大股指|沪指|深成指|创业板指|恒指|恒科指|纳指|道指|标普|Kospi|日经|富时|收涨|收跌|高开|低开|缩量|放量|涨停潮|跌停潮|个股|五连跌|三连阳|CTA|买盘|卖盘|交易台|多空|空头|多头|期权|期货|主力合约|北向资金净|南向资金净|龙虎|换手率|市盈率|市净率|股息率|财报季|业绩|营收|净利润|EPS|分红|回购|股改|解禁|IPO打新|打新|新股|首日|挂牌)", re.I)

def _fin_flow_score(title, desc):
    """返回 (score, reason)。score<=0 表示不算资金动向。
    必须同时有「流向动词」且（主体 或 宏观杠杆 或 产业资本），且不是行情日报。"""
    blob = title + " " + (desc or "")
    head = title + " " + (desc or "")[:300]
    if FIN_MARKET_DAILY.search(head) or FIN_EN_MARKET_DAILY.search(head): return (0, "行情日报")
    v = len(set(FIN_FLOW_VERB.findall(blob)))
    a = len(set(FIN_FLOW_ACTOR.findall(blob)))
    m = len(set(FIN_FLOW_MACRO.findall(blob)))
    ind = len(set(FIN_FLOW_INDUSTRY.findall(blob)))
    if v == 0:
        # 纯宏观杠杆变化（降息/降准/收益率曲线/汇率拐点）本身就是「钱变贵或变便宜」，≥2 个宏观词才算
        if m >= 2 and re.search(r"(降|升|上调|下调|调整|转向|变化|拐点|放缓|加速|扩大|收窄)", blob):
            return (m * 2, f"macro-only m{m}")
        return (0, "无流向动词")
    if a + m + ind == 0: return (0, "动词无主体")
    score = v * 2 + a * 3 + m * 2 + ind * 2
    if re.search(r"(资金|热钱|资本).{0,6}(流向|去向|涌入|撤出|逃离|回流|转向)|钱.{0,4}(往哪|去哪|去哪儿)", blob): score += 4
    return (score, f"v{v} a{a} m{m} i{ind}")

FIN_BAD = re.compile(r"(公证|诉讼|判决|讣告|活动|峰会|报名|招标|公示|声明|反侵权|侵权|道歉|抽奖|节目单|节目预告|遗嘱|外交|战略对话|访问|会见|商品猪|生猪|猪肉|鸡苗|蛋鸡|连板|龙虎榜|午间道|T早报|早知道|速递|打新|股民|炒股|理财|保险|试驾|测评|评测|赞助|课程|被查|违纪|落马|受贿|一审|二审|死刑|起诉|批捕|拘留|警方|警方通报|事故|遇难|坠亡|火灾|爆炸|疫情|确诊|演员|明星|综艺|电影|票房|剧集|综艺|婚变|出轨|恋情|选秀|粉丝|演唱会|球赛|联赛|冠军|奥运|世界杯|美食|食谱|旅游|攻略|星座|运势|风水|彩票|中奖)", re.I)
FIN_EN_BAD = re.compile(r"\b(horoscope|lottery|obituary|recipe|recipes|sponsor\w*|newsletter|podcast|webinar|job\s|hiring|lawsuit|indicted|trial|celebrity|kardashian|sports|football|basketball|cricket|weather|cooking|travel guide|astrology|horoscopes|crossword)\b", re.I)
FIN_CN_SOFT = re.compile(r"(财富管理|银行理财|保险|卖产品|穿越估值波动|中场思考|长期确定性|价值锚点|投资感悟|新财富|券商策略|首席观点|大咖|论坛|峰会|年会|沙龙|闭门会|路演|公开课|直播间|蝉联|荣获|斩获|摘得|上榜|榜单|颁奖|颁奖典礼|最佳|优秀|卓越|领军|标杆|典范|案例|入选|获评|获此|授予|称号|社会责任报告|责任价值|责任案例|信任成色|品牌信任|企业社会责任|ESG报告|可持续报告|责任品牌|一路生花|向新而行|向善而行|一砖一石|越是.{0,8}越是)", re.I)
FIN_MIN_BODY = 50

INTL_NOISE = re.compile(r"(datasette|advent day|weeknotes|^quoting |talk python|\bsponsors?\b|^\s*\d+\.\d+(\.\d+)?[a-z]?\d*\s*$|^podcast\b|#\d+\s*[:：]|\bpodcast\b.*\b(?:episode|ep\b)|\bvideo\b.*\bwatch\b|^the download\b)", re.I)

# ---------------- 采集：中文 AI ----------------

def ai_quality(title, body):
    """AI 栏的质量分（0~100，国内外同一把尺子）。只用来**排序**，入选门槛不变。
      判断句密度（最多 40）：作者在分析、预测、下判断，不是「XX 发布了 YY」的新闻通稿
      AI 相关度（最多 30）：标题 + 正文里 AI 词的密度（ai_relevance）
      篇幅（最多 15）：正文 > 1500 字 15 / > 800 字 10 / > 400 字 5
      来源性质（15）：深度博客 / 评论刊（MIT TR、Import AI、One Useful Thing、Interconnects、Simon Willison）天然是分析；
                     国内资讯站（量子位 / 极客公园 / 钛媒体）是新闻站，要靠判断句密度证明自己
    判断句里引述他人的不算（_is_quote），避免「专家表示…」的通稿刷分。"""
    t, b = title or "", body or ""
    n_claim = 0
    for s_ in _sentences(b[:4000]):
        if _is_quote(s_): continue
        st = CN_STANCE.search(s_) or EN_STANCE.search(s_)
        fu = CN_FUTURE.search(s_) or EN_FUTURE.search(s_)
        wh = CN_WHY.search(s_) or EN_WHY.search(s_)
        if st or (fu and wh): n_claim += 1
    q_claim = min(40, n_claim * 4)
    q_rel = round(ai_relevance(t, b) * 30)
    L = len(b)
    q_len = 15 if L > 1500 else (10 if L > 800 else (5 if L > 400 else 0))
    q = q_claim + q_rel + q_len
    # 「通稿 / 榜单 / 盘点 / 大会金句」特征：标题就是报道口吻，不是分析 → 降分
    if AI_LISTICLE.search(t): q -= 20
    if AI_PR_TITLE.search(t): q -= 12
    # 正文引述占比高（≥ 0.4）且判断句少 → 这是「专家说」的报道
    if L > 400 and n_claim <= 4 and _quote_ratio(b) >= 0.4: q -= 10
    return max(0, q)

AI_DEEP_SRC = {"Import AI", "One Useful Thing", "Interconnects", "MIT Tech Review", "Simon Willison",
               "Exponential View", "seangoedecke", "Understanding AI", "Dwarkesh Patel"}   # 后三个 2026-12-13 实测加入、Dwarkesh 2026-12-15，见 INTL_FEEDS
AI_LISTICLE = re.compile(r"(榜单|排名|盘点|年终观察|年终|年度盘点|年度总结|大事记|回顾| top ?\d|\d+ ?位|\d+ ?大|\d+ ?个|金句|年度认知|被\d+万人围观|登顶|刷屏|最新|一周|今日|早报|晚报|速递|the download|daily|weekly|roundup|\d+ (?:things|takeaways|ways)|best of|year in review|in review|looking back|a history of|the history of|anniversary|years? ago|decades? of|lessons from (?:the|my)|what we (?:learned|got wrong))", re.I)
AI_PR_TITLE = re.compile(r"(正式发布|正式上线|官宣|重磅推出|隆重推出|携手|联合发布|战略合作|签署|达成合作|发布(?:了|全新|最新)|推出了|推出了全新|launches|announces|unveils|introduces|\bdebuts?\b|partners with)", re.I)

def collect_ai_cn(per_source=3, seen=None):
    """seen = 已展示过的 key 集合：命中就跳过，一条内容只「首次展示」一次（停留靠 carry_over）。"""
    if seen is None: seen = set()
    out = []
    # 中文 AI 源：量子位 / AI科技评论 / 极客公园 / 钛媒体（机器之心/36氪 RSS 格式坏，新智元/澎湃 403）
    for src, url, cats in (("量子位", "https://www.qbitai.com/feed", None),
                           ("AI科技评论", "https://www.leiphone.com/feed", ("人工智能",)),
                           ("极客公园", "https://www.geekpark.net/rss", None),
                           ("钛媒体", "https://www.tmtpost.com/feed", None)):
        try:
            items = feed_items(url, 40)
        except Exception as e:
            log(f"  [cn/{src}] {type(e).__name__}: {str(e)[:70]}"); continue
        n = 0
        for it in items:
            if it["link"] in seen: continue
            if cats and not any(c in it["cat"] for c in cats): continue
            blob = it["title"] + " " + it["desc"]
            # 中文源：标题必须命中 AI 词（拼多多「免费送货入村」这类只靠正文混进来的不要）
            if not AI_MUST.search(it["title"]): continue
            if AI_BAD.search(it["title"]): continue
            # 早报/晚报/晨报：多条新闻拼接，标题里塞「；」超过 2 个就跳过
            if re.search(r"(早报|晚报|晨报|早知道|日报|速递|简报)", it["title"]): continue
            # 榜单 / 盘点 / 大会金句：不是「今天发生了什么」，是媒体凑数的（2026-12-11：量子位「考崩一众VLA…拿下第一」）
            if AI_LISTICLE.search(it["title"]): continue
            # 拼接稿：标题里 ≥2 个「；」或 ≥2 个「|」，说明是多条新闻塞一起
            if it["title"].count("；") >= 2 or it["title"].count("|") >= 2: continue
            if is_ad(blob): continue
            # 中文源一律抓全文：软文的 PR 部分常在 1500 字之后，RSS 摘要看不到
            full = fetch_body(it["link"]) if it.get("body_len", 0) < 2500 or len(it["desc"]) < 2500 else it["desc"]
            if full:
                it = {**it, "desc": clip(full, 2000), "body_len": len(full)}
                blob = it["title"] + " " + full
                if is_ad(blob): continue
            # 钛媒体：编译稿/新闻综叙多，单独要求「正文 ≥ 1200 且有判断句」，否则不要
            if src == "钛媒体":
                if it.get("body_len", 0) < 1200 and len(it["desc"]) < 1200: continue
                n_cl = sum(1 for s_ in _sentences(it["desc"])
                           if (CN_STANCE.search(s_) or EN_STANCE.search(s_))
                           or ((CN_FUTURE.search(s_) or EN_FUTURE.search(s_)) and (CN_WHY.search(s_) or EN_WHY.search(s_))))
                if n_cl < 7: continue   # 新闻综叙/编译稿的判断句密度不够
            strong = bool(CN_AI_STRONG.search(blob))
            out.append({"type": "ai", "key": it["link"], "source": src, "title": it["title"], "link": it["link"], "region": "cn",
                        "desc": clip(it["desc"], 320), "date": it["date"], "body_len": it.get("body_len", 0),
                        "_score": (3 if strong else 0) + (2 if it.get("body_len", 0) > 800 else 0) + (1 if it["desc"] else 0),
                        "_q": ai_quality(it["title"], it["desc"])})
            n += 1
            if n >= per_source: break
    return out

POLICY_MAX_AGE_DAYS = 45   # 政策文件只看近 45 天；再老的（9 月的）对「今天发生了什么」没信息量

def collect_policy(max_n=6, seen=None):
    """seen = 已展示过的 key 集合。"""
    if seen is None: seen = set()
    try:
        data = http_json("https://www.gov.cn/zhengce/zuixin/ZUIXINZHENGCE.json")
    except Exception as e:
        log(f"  [policy] {type(e).__name__}: {str(e)[:70]}"); return []
    out = []
    cutoff = (datetime.now(TZ) - timedelta(days=POLICY_MAX_AGE_DAYS)).strftime("%Y-%m-%d")
    for r in data[:150]:
        title = (r.get("TITLE") or "").strip()
        if not title or POLICY_BAD.search(title) or not POLICY_OK.search(title): continue
        if not POLICY_TOPICS.search(title): continue
        if (r.get("DOCRELPUBTIME") or "") < cutoff: continue
        if r["URL"] in seen: continue
        out.append({"type": "policy", "key": r["URL"], "source": "国务院政策文件库", "title": title, "link": r["URL"],
                    "desc": "", "date": r.get("DOCRELPUBTIME", "")})
        if len(out) >= max_n: break
    return out

# ---------------- 采集：部委政策文件 ----------------
# 2026-12-13 发现的缺口：上面那个「国务院最新政策」接口更新极慢（12 月头 11 天只有 5 条，最新一条停在 12-02），
# 而且只有国务院 / 国办文件。AI / 算力 / 数据这类主题的主要发文单位是部委（工信部、发改委、数据局…），
# 它们只在「国务院政策文件库 · 部门文件」里——所以政策栏一连三天 0 条，而同期工信部发了
# 《中小企业人工智能应用参考读本》、「智赋万企」、9 部门的「人工智能+城市治理」。
# 部委文件的标题是「发文机关 + 关于 + 事由 + 文种」，机关名里几乎必带「信息」「工业」「发展」「农业」，
# 所以主题词**只看事由部分**——不剥掉机关名，「工业和信息化部…乳制品产业提质升级」会因为「信息」入选。
POLICY_BM_URL = ("http://sousuo.www.gov.cn/search-gov/data?t=zhengcelibrary_bm&q=&timetype=timeqb&mintime=&maxtime="
                 "&sort=pubtime&sortType=1&searchfield=title&pcodeJiguan=&childtype=&subchildtype=&tsbq=&pubtimeyear="
                 "&puborg=&pcodeYear=&pcodeNum=&filetype=&p=1&n=60&inpro=&bmfl=&dup=&orpro=&type=gwyzcwjk")
POLICY_BM_MAX_AGE_DAYS = 14    # 部委接口更新快，窗口比国务院的短；首次接入时不会一次性涌入几十条旧文件
# 比 POLICY_TOPICS 窄：没有「产业 / 经济 / 市场 / 消费 / 投资 / 金融」这类几乎每份文件都带的词
POLICY_BM_TOPICS = re.compile(r"(人工智能|\bAI\b|智能|大模型|数据|数字|算力|芯片|半导体|机器人|平台|网络|信息|软件|科技|"
                              r"新质生产力|民营|中小企业|出口|进口|关税|贸易|跨境|外资|外贸|制造业|就业|创业|人才|"
                              r"能源|低碳|新能源|产业政策|产业基础|生物制造|通信)")

def _policy_subject(title):
    """部委文件标题的事由部分：去掉「发文机关 + 关于」。"""
    t = title or ""
    i = t.find("关于")
    return t[i + 2:] if 0 <= i <= 60 else t

def collect_policy_bm(max_n=4, seen=None):
    """部委政策文件（与国务院文件分开采，source 也分开，前端能看出是谁发的）。"""
    if seen is None: seen = set()
    try:
        j = http_json(POLICY_BM_URL)
        sv = j.get("searchVO") or {}
        rows = sv.get("listVO") or []
    except Exception as e:
        log(f"  [policy-bm] {type(e).__name__}: {str(e)[:70]}"); return []
    out, cutoff = [], (datetime.now(TZ) - timedelta(days=POLICY_BM_MAX_AGE_DAYS)).strftime("%Y-%m-%d")
    for r in rows:
        title = (r.get("title") or "").strip()
        date = to_iso_date((r.get("pubtimeStr") or "").replace(".", "-"))
        url = r.get("url") or ""
        if not title or not url or not date: continue
        if POLICY_BAD.search(title) or not POLICY_OK.search(title): continue
        if POLICY_BM_TOPICS.search(_policy_subject(title)) is None: continue
        if date < cutoff or url in seen: continue
        org = (r.get("puborg") or "").strip()
        out.append({"type": "policy", "key": url, "source": "部委政策文件", "title": title, "link": url,
                    "desc": "", "date": date, "author": org})
        if len(out) >= max_n: break
    return out

# ---------------- 采集：国际 AI ----------------

INTL_FEEDS = [
    # 深度博客（周更 / 双周更；分析性强，_q 加 15）
    ("Import AI", "https://importai.substack.com/feed", None),
    ("One Useful Thing", "https://www.oneusefulthing.org/feed", None),
    ("Interconnects", "https://www.interconnects.ai/feed", None),
    ("Simon Willison", "https://simonwillison.net/atom/everything/", None),
    # 评论刊（日更，长文多）
    ("MIT Tech Review", "https://www.technologyreview.com/feed/", ("Artificial intelligence",)),
    # 日更新闻站（2026-12-11 加：深度博客更新慢，AI·国际经常是 0 条；新闻站靠判断句密度证明自己）
    ("The Verge AI", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", None),
    ("Ars Technica", "https://feeds.arstechnica.com/arstechnica/technology-lab", None),
    ("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/", None),
    # 官方博客（重要发布，少而有价值）
    ("OpenAI", "https://openai.com/news/rss.xml", None),
    # 2026-12-13 实测新增（本机，14 天窗口，规则同本函数；控制组 Interconnects 3 条 / One Useful Thing 1 条都正常）。
    # 入选标准：署名 + 正文完整 + 质量分 ≥20 + 和已有源的标题基本不重叠（讲的是别的源没讲的事）。
    #   Exponential View（Azeem Azhar） 3/3 条对题，正文 2.6k~6k 字符、11~19 段，质量分 46~57，重叠 0~2 词
    #   seangoedecke                    6/6 条对题，正文 4.7k~6k、11~14 段，质量分 67~81（实测最高），重叠 0~2 词
    #   Understanding AI（Timothy Lee） 2/2 条对题，正文 6k、21~24 段，质量分 49~61，重叠 1 词
    # 测了没加的：Latent Space（[AINews] 日报，和已有源重叠最多——GPT-6.3 Astra 这类已有源在报）、
    #   Marcus on AI（3 条里 1 条质量分只有 5，不稳定）、Ben's Bites（newsletter 摘要，有正文不到 2k 的短讯）、
    #   DeepMind / Hugging Face（窗口内 0 条对题）、Stratechery / The Batch / Inference（本机取不到，HTTP 错误）。
    # 注意：OpenAI 在这套规则下 14 天有 24 条「对题」、8 条质量分 ≥20——标题是产品发布和客户案例，判断句密度却够。
    #   它现在靠每源上限和「已展示」过滤压着，不是靠规则识别出「这是厂商稿」。
    ("Exponential View", "https://exponentialview.co/feed", None),
    ("seangoedecke", "https://seangoedecke.com/rss.xml", None),
    ("Understanding AI", "https://www.understandingai.org/feed", None),
    # 2026-12-15 加（服务器实测，规则同本函数）：最近 14 篇 11 篇对题，全部过 AI_MUST，0 付费（dwarkesh.com 是 Substack 自定义域名）；
    # 12-03「Anthropic & OpenAI should release their secret internal models」质量分 77，和其他源最近 14 天 120 个标题的最高相似度 0.46。
    # 署名长文（每篇 2~13 万字符，部分带播客转录；desc 截 500 不受影响）。约每周 1~2 篇，慢源，靠停留期撑住。
    # 非 AI 主题（罗伯特·卡罗、西班牙士兵史）由 AI_MUST 挡在外面。
    ("Dwarkesh Patel", "https://www.dwarkesh.com/feed", None),
]
INTL_NEWS_SRC = {"The Verge AI", "Ars Technica", "TechCrunch AI", "OpenAI"}      # 日更新闻站 / 官方博客：_q 不加深度分

def collect_ai_intl(per_source=3, seen=None):
    """seen = 已展示过的 key 集合。"""
    if seen is None: seen = set()
    out = []
    for name, url, cats in INTL_FEEDS:
        try:
            items = feed_items(url, 25)
        except Exception as e:
            log(f"  [ai/{name}] {type(e).__name__}: {str(e)[:70]}"); continue
        n = 0
        cutoff = (datetime.now(TZ) - timedelta(days=14)).strftime("%Y-%m-%d")      # 14 天：周更博客能覆盖两期
        per = 3 if name not in INTL_NEWS_SRC else per_source
        for it in items:
            if it["date"] and it["date"] < cutoff: continue
            if it["link"] in seen: continue
            blob = it["title"] + " " + it["desc"]
            if cats and not any(c in it["cat"] for c in cats): continue
            if not AI_MUST.search(blob): continue
            if AI_BAD.search(it["title"]) or INTL_NOISE.search(it["title"]): continue
            if name == "Simon Willison" and re.search(r"datasette|^llm\b|\bLLM CLI\b", it["title"], re.I): continue
            if name == "Simon Willison" and not re.search(r"prompt|agent|skill|claude|gpt|gemini|llm|ai\b|tools?|MCP", it["title"], re.I): continue
            if name == "Import AI" and it.get("body_len", 0) < 2000: continue
            # 新闻站：标题必须命中 AI 词（正文里提一嘴 OpenAI 的安全新闻不算 AI 新闻）
            if name in INTL_NEWS_SRC and not AI_MUST.search(it["title"]): continue
            # 新闻站的短讯（< 300 字符且没摘要）不要：只是「XX 发布了」
            if name in INTL_NEWS_SRC and len(it["desc"]) < 300 and it.get("body_len", 0) < 600: continue
            # Substack 付费稿一律跳过（不看 RSS 给了多少：付费稿的 RSS 常带前半截，后半截在付费墙后）。
            # 免费稿（audience=everyone）不受影响，照常抓全文
            if is_substack_url(it["link"]) and substack_paywalled(it["link"]): continue
            if len(it["desc"]) < 400:
                full = fetch_body(it["link"])
                if full:
                    it = {**it, "desc": clip(full, 2000), "body_len": len(full)}
            out.append({"type": "ai", "key": it["link"], "source": name, "title": it["title"], "link": it["link"], "region": "intl",
                        "desc": clip(it["desc"], 500), "date": it["date"], "body_len": it.get("body_len", 0),
                        "_score": 3 + (2 if it.get("body_len", 0) > 1500 else 0),
                        "_q": ai_quality(it["title"], it["desc"]) + (15 if name in AI_DEEP_SRC else 0)})
            n += 1
            if n >= per: break
    return out

# ---------------- 旧版：经济金融（资金流向版，已被「方向与判断」替代，仅保留备查） ----------------

def _fin_ok(title, desc):
    blob = title + " " + desc
    if FIN_BAD.search(blob) or FIN_EN_BAD.search(blob): return False
    return True

def collect_fin_cn(max_n=5):
    out = []
    # 第一财经（公开 JSON）：只取「金融」与「全球频道」，A股/产经频道是行情稿
    try:
        rows = http_json("https://www.yicai.com/api/ajax/getlatest?page=1&pagesize=100")
        for r in rows:
            if not isinstance(r, dict): continue
            title = (r.get("NewsTitle") or "").strip()
            ch = (r.get("ChannelName") or "").strip()
            notes = (r.get("NewsNotes") or "").strip()
            if ch not in ("金融", "全球频道"): continue
            if not title: continue
            score, why = _fin_flow_score(title, notes)
            if score <= 0: continue
            if FIN_CN_SOFT.search(title + " " + notes): continue
            nid = r.get("NewsID")
            out.append({"type": "fin", "region": "cn", "key": f"yicai-{nid}", "source": "第一财经", "title": title,
                        "link": f"https://www.yicai.com/news/{nid}.html", "desc": clip(notes, 300),
                        "date": to_iso_date(r.get("CreateDate") or ""), "_score": score, "_why": why})
    except Exception as e:
        log(f"  [fin/第一财经] {type(e).__name__}: {str(e)[:70]}")
    # 财新（RSS）：有真正的资金流向报道
    try:
        for it in feed_items("https://rsshub.app/caixin/latest", 40):
            score, why = _fin_flow_score(it["title"], it["desc"])
            if score <= 0: continue
            if FIN_CN_SOFT.search(it["title"] + " " + it["desc"]): continue
            out.append({"type": "fin", "region": "cn", "key": it["link"], "source": "财新", "title": it["title"],
                        "link": it["link"], "desc": clip(it["desc"], 400), "date": it["date"], "_score": score + 1, "_why": why})
    except Exception as e:
        log(f"  [fin/财新] {type(e).__name__}: {str(e)[:70]}")
    out.sort(key=lambda x: -x["_score"])
    by_src, res = {}, []
    for x in out:
        if by_src.get(x["source"], 0) >= 3: continue
        by_src[x["source"]] = by_src.get(x["source"], 0) + 1
        res.append(x)
    return res[:max_n]

FIN_INTL_FEEDS = [
    # 行情日报源已砍（FT Markets / MarketWatch）：它们是「今天涨了跌了」，不是「钱往哪去」
    ("FT Companies", "https://www.ft.com/companies?format=rss"),          # 并购、产业资本、公司战略
    ("FT Technology", "https://www.ft.com/technology?format=rss"),        # 产业投资、数据中心、capex
    ("The Economist", "https://www.economist.com/finance-and-economics/rss.xml"),
    ("Fed Notes", "https://www.federalreserve.gov/feeds/feds_notes.xml"),  # 一线研究，有数据
    ("FT Opinion", "https://www.ft.com/opinion?format=rss"),               # 深度分析（含宏观配置观点）
]
FIN_EN_FLOW = re.compile(r"\b(?:flows?|inflows?|outflows?|allocation|rebalanc\w*|rotation|position\w*|selloff|sell-off|retreat|exit\w*|pull(?:s|ed|ing)? back|shift\w*|pivot\w*|bet\w*|back\w*|dry powder|LPs?|venture|VC|private equity|M&A|acquisition\w*|merger\w*|buyout|capex|capital spending|data ?cent?ers?|AI infrastructure|power|energy|nuclear|supply chain\w*|tariff\w*|sanctions|export controls?|reserves?|rate cuts?|rate hikes?|the Fed|central bank\w*|yields?|treasur\w+|dollar|yuan|renminbi|gold|oil|commodit\w+|inflation|deflation|stimulus|subsid\w+|overcapacity|slowdown|correction|bubble|liquidity|bull market|bear market|frenzy|euphoria|capital flight|reallocation|underweight|overweight|hot money|sovereign wealth|pension funds?|institutional investors?|family offices?)\b", re.I)
FIN_EN_VERB = re.compile(r"\b(?:flow(?:s|ed|ing)?|inflow\w*|outflow\w*|pour(?:s|ed|ing)?|flee(?:s|d|ing)?|retreat(?:s|ed|ing)?|exit(?:s|ed|ing)?|pull(?:s|ed|ing)? back|shift(?:s|ed|ing)?|pivot\w*|reallocat\w*|rotat\w*|rebalanc\w*|accumulat\w*|dump(?:s|ed|ing)?|unwind\w*|piling|pile(?:s|d)? into|flock\w*|rush\w*|bet\w*|double(?:s|-d)? down|back(?:s|ed|ing)?|fund\w*|divest\w*|reallocat\w*)\b", re.I)
FIN_EN_ACTOR = re.compile(r"\b(?:sovereign (?:wealth )?funds?|pension funds?|institutional investors?|family offices?|hedge funds?|private equity|venture (?:capital|funds?)|LPs|limited partners|foreign (?:investors|capital)|hot money|central banks?|the Fed|asset managers?|insurers?|endowments?|SWFs?|state funds?|big investors|billionaires?|retail investors?|day traders?|Wall Street|Silicon Valley|corporate (?:America|Japan|Asia)|Big Tech|magnates?|tycoons?)\b", re.I)
FIN_EN_MARKET_DAILY = re.compile(r"\b(?:stocks? (?:rise|fall|gain|sink|slide|jump|climb|drop|rally|slump|rebound|soar|plunge|tumble|end|close|open)|shares? (?:rise|fall|gain|sink|slide|jump|climb|drop|rally|slump|rebound|soar|plunge|tumble)|futures|options|S&P|Nasdaq|Dow|Nikkei|Kospi|FTSE|DAX|CAC|Hang Seng|Shanghai Composite|earnings season|quarterly (?:results|earnings)|EPS|dividend|buyback|IPO|premarket|after[- ]hours|trading desk|CBOE|VIX|volume|close[ds]? (?:at|up|down)|opens? (?:at|up|down)|best day|worst day|winning streak|losing streak)\b", re.I)

def _fin_en_flow_score(title, desc):
    blob = title + " " + (desc or "")
    head = title + " " + (desc or "")[:300]
    if FIN_EN_MARKET_DAILY.search(head): return (0, "行情日报")
    v = len(set(m.lower() for m in FIN_EN_VERB.findall(blob)))
    a = len(set(m.lower() for m in FIN_EN_ACTOR.findall(blob)))
    kw = len(set(m.lower() for m in FIN_EN_FLOW.findall(blob)))
    if v == 0:
        if kw >= 3: return (kw, f"macro-only k{kw}")
        return (0, "无流向动词")
    if a + kw == 0: return (0, "动词无主体")
    return (v * 2 + a * 3 + kw, f"v{v} a{a} k{kw}")

def collect_fin_intl(max_n=5):
    out = []
    for name, url in FIN_INTL_FEEDS:
        try:
            items = feed_items(url, 25)
        except Exception as e:
            log(f"  [fin/{name}] {type(e).__name__}: {str(e)[:70]}"); continue
        for it in items:
            if not _fin_ok(it["title"], it["desc"]): continue
            score, why = _fin_en_flow_score(it["title"], it["desc"])
            if score <= 0: continue
            # Fed Notes / Economist 是分析稿，正文长则加权
            if name in ("Fed Notes", "The Economist") and len(it["desc"]) > FIN_MIN_BODY: score += 2
            out.append({"type": "fin", "region": "intl", "key": it["link"], "source": name, "title": it["title"], "link": it["link"],
                        "desc": clip(it["desc"], 420), "date": it["date"], "_score": score, "_why": why})
    out.sort(key=lambda x: -x["_score"])
    by_src, res, seen_title = {}, [], set()
    for x in out:
        nt = re.sub(r"[^a-z0-9]", "", x["title"].lower())[:60]
        if nt in seen_title: continue
        seen_title.add(nt)
        if by_src.get(x["source"], 0) >= 2: continue
        by_src[x["source"]] = by_src.get(x["source"], 0) + 1
        res.append(x)
    return res[:max_n]

# ---------------- 判定：「方向与判断」----------------
# 要的是「有署名的判断者 + 对未来的明确主张 + 理由」。不是行情、不是融资播报、不是人物访谈。
# 做法：按句扫描正文，统计「判断句」（有主张词，或 未来词+理由词），并排除访谈/新闻稿标题。
CN_INTERVIEW = re.compile(r"(对话|专访|访谈|独家采访|聊了聊|谈了谈|圆桌|论坛实录|演讲实录|实录)")
CN_PR = re.compile(r"(宣布|发布|上线|签署|授牌|荣获|入选|达成|正式启动|战略合作|官宣|发布会在|揭牌|荣获)")
CN_STANCE = re.compile(r"(认为|指出|判断|预计|预判|展望|预测|押注|看好|看空|相信|提醒|担心|强调|直言|建议|呼吁|预期|断言|提到|表示|概括|看来|称)")
CN_FUTURE = re.compile(r"(将|会|可能|有望|预计|预期|趋势|拐点|转折|下半场|未来|明年|2027|2028|2029|2030|结构性|周期|范式|转向|走向|演化|演变|格局|重估|分化|爆发|放缓|衰退|泡沫|机会|风险|考验|路径|情景|动力|可持续)")
CN_WHY = re.compile(r"(因为|由于|原因|背后|核心|关键|逻辑|取决于|意味着|本质|根本|理由|依据|驱动|支撑|约束|如果|若|一旦|反之|相比|相对)")
EN_INTERVIEW = re.compile(r"\b(on going|on the|discusses?|talks? about|in conversation|interview|q&a|fireside|keynote|sits down with|explains? why|on why|takes a shot|admits|wants to|names|charges|launching|reveals|has a new name|new name for|said on|told|says|declares|unveils|debuts|version of|meet [a-z]+.?s)\b", re.I)
EN_STANCE = re.compile(r"\b(think|thinks|believe|believes|argue|argues|expect|expects|predict|predicts|forecast|forecasts|contend|contends|insist|insists|warn|warns|thesis|bet|bets|conviction|my view|in my view|i suspect|i doubt|we think|we believe|underdiscussed|the case for|the argument|probably|in fact|means|imply|implies|should|will likely|my bet|the bet|the thesis)\b", re.I)
EN_FUTURE = re.compile(r"\b(will|likely|unlikely|could|may|might|next year|by 20\d\d|in 20\d\d|20(?:27|28|29|30)|future|trend|trends|shift|shifts|inflection|structural|cycle|regime|reprice|repricing|divergence|slowdown|recession|bubble|opportunity|risk|test|path|scenario|outlook|fungible|interchangeable|deflationary|moat|moats|commoditiz\w*|winner|winners|loser|losers|dominant|replace|replaces|replaceable)\b", re.I)
EN_WHY = re.compile(r"\b(because|since|due to|given|the reason|driver|drivers|driven by|underpins|means|implies|essentially|fundamentally|if|unless|otherwise|whereas|while|compared to|relative to)\b", re.I)

def _sentences(text):
    parts = re.split(r"(?<=[。！？!?])|(?<=\.)\s+|\s*\n+\s*", text or "")
    return [p.strip() for p in parts if p and len(p.strip()) >= 12]

# 「谁在说」：机构名/地名/媒体名不是判断者。标题「欧盟：…」「机构：…」不算署名
CN_NOT_PERSON = re.compile(
    r"^(欧盟|美国|中国|日本|韩国|欧洲|亚洲|联合国|世卫|世行|国际货币基金|IMF|美联储|央行|财政部|发改委|商务部|外交部|工信部|国家|国务院|统计局|研究中心|研究院|研究所|学会|协会|委员会|专家组|报告|研究|机构|分析师|专家|官方|媒体|第一财经|财新|新华社|路透|彭博|华尔街日报|金融时报|日经|卫报|CNN|BBC|NBC|ABC|CBS|AP|法新社|路透社"
      r"|[\u4e00-\u9fff]{0,6}(?:机构|协会|学会|委员会|研究院|研究所|中心|大学|学院|组织|银行|基金|公司|集团|交易所))$", re.X)
# 引述句：主语是「X 表示/认为」的转述，不是作者自己的判断。全文引述占比过半 → 这是在「报道」
CN_QUOTE_LEAD = re.compile(r"^(?:[\u4e00-\u9fff]{2,6}(?:局长|院长|主任|总裁|首席[^，。]{0,6}|合伙人|教授|研究员|分析师|总经理|董事长|创始人|秘书长|理事长)|[^。，]{0,24}(?:表示|认为|指出|称|说|预计|判断|预计|预计)[：:]?)[^。]{0,120}(?:表示|认为|指出|称|说|预计|判断|预计|提醒|强调|直言|看来|断言)")
EN_QUOTE_LEAD = re.compile(r"^\s*[A-Z][\w.'\-]*(?:\s+[A-Z][\w.'\-]*){0,3},?\s+(?:chief|ceo|cfo|coo|president|chairman|head|director|economist|professor|analyst|founder|partner|minister|secretary|governor)\b[^.]{0,80}\b(said|says|told|wrote|argues|warns|expects|predicts|believes|thinks)\b", re.I)

CN_QUOTE_TO = re.compile(r"^[\u4e00-\u9fff]{2,5}(?:对|向|接受)[^。]{0,12}(?:表示|说|指出|称|谈)|^[\u4e00-\u9fff]{2,5}(?:表示|认为|指出|称|说|预计|判断)[，。：]")

def _is_quote(s):
    """这句是不是「在转述别人」：X 对媒体表示 / X 院长表示 / CEO said。引述不算作者的判断。"""
    return bool(CN_QUOTE_LEAD.search(s) or EN_QUOTE_LEAD.search(s) or CN_QUOTE_TO.search(s))

def _quote_ratio(body):
    """正文里「引述他人」的句子占比（按句数）。"""
    ss = _sentences(body)
    if len(ss) < 4: return 0.0
    return sum(1 for x in ss if _is_quote(x)) / len(ss)

def ai_relevance(title, body):
    """主题相关性（0~1）：标题/正文里 AI/科技词的出现密度。只用于**排序**，不影响「是不是判断」的门槛。
    判断栏里「有判断但不关 AI」的文章（Noah Pinion 的地铁 / 兔子 / 钠离子电池）判断句很多、_score 很高，
    但不是用户关注的主题 → 按 0.6 降权，排在同等的 AI 相关判断后面。"""
    t = title or ""
    b = body or ""
    n_t = len(AI_MUST.findall(t))
    # 正文每 1500 字算一个密度单位；最多算 3 次
    n_b = len(AI_MUST.findall(b[:4500])) / 3.0
    rel = min(1.0, n_t * 0.5 + n_b * 0.25)
    return round(rel, 2)

def judge_score(title, body):
    """返回 (score, why)。score<=0 不算「判断」。
    判断句 = 含主张词，或（未来词 + 理由词）。访谈/新闻稿标题直接 0。

    2026-12-10 收紧（「欧盟：首个气温…」纯新闻进了判断栏）：
      * 正文 < 1200 字符不算（一句话摘要 + 两条引述就能凑够 3 个判断句）
      * 引述他人（「X 表示」「CEO said」）的句子不算判断句
      * 标题「机构：…」不算署名判断者
    """
    t = re.sub(r"\s+", " ", title or "").strip()
    b = re.sub(r"\s+", " ", body or "").strip()
    if CN_INTERVIEW.search(t) or CN_PR.search(t) or EN_INTERVIEW.search(t): return (0, "访谈/新闻稿")
    if len(b) < 1200: return (0, f"正文太短 {len(b)}")
    n_claim = 0; reasons = 0
    for s in _sentences(b):
        if _is_quote(s):
            continue    # 引述句：是「他在说」，不是作者的判断
        st = CN_STANCE.search(s) or EN_STANCE.search(s)
        fu = CN_FUTURE.search(s) or EN_FUTURE.search(s)
        wh = CN_WHY.search(s) or EN_WHY.search(s)
        if st or (fu and wh): n_claim += 1
        if wh: reasons += 1
    # 「署名判断者」的判定：这个人必须是文章的主角，不是被引述一句的路人。
    #   ① 标题就是他的名字（「陶冬：…」「张晓晶展望…」）
    #   ② 正文前 600 字出现「职务+人名」或「人名+职务」，且该人名在全文出现 ≥3 次
    #   ③ 英文：作者本人就是投资人（Elad / Not Boring 的第一人称长文），或标题有人名
    named = False; who = ""
    m_t = re.match(r"^([\u4e00-\u9fff]{2,4})(?:：|展望|谈|论)", t)
    if m_t and not CN_NOT_PERSON.match(m_t.group(1)): named = True; who = m_t.group(1)
    # 标题是「机构/国家：…」→ 这是机构表态/报道，不是署名判断
    if re.match(r"^(欧盟|美国|中国|日本|欧洲|联合国|美联储|央行|IMF|财政部|发改委|商务部)[：:]", t): named = False
    if not named:
        m = re.search(r"(?:总裁|首席经济学家|首席分析师|合伙人|创始人|教授|研究员|董事总经理|首席策略|所长|院长|主任|副所长)(?:\(|（)?[^。，]{0,8}?([\u4e00-\u9fff]{2,4})(?:\)|）)?(?:表示|认为|指出|称|说|看来|强调)", b[:600])
        if m:
            cand = m.group(1)
            if len(cand) >= 2 and b.count(cand) >= 3: named = True; who = cand
    if not named:
        m = re.search(r"([\u4e00-\u9fff]{2,4})(?:总裁|首席经济学家|首席分析师|合伙人|创始人|教授|研究员|董事总经理|首席策略|所长|院长)", b[:600])
        if m and b.count(m.group(1)) >= 3: named = True; who = m.group(1)
    # 代笔访谈（「X introduced me to Y, the CEO of Z … I asked … he said」）不算作者的判断
    # 代笔访谈（「X introduced me to Y, the CEO of Z … I asked … he said」）直接排除：这是访谈，不是判断
    if re.search(r"\b(introduced me to|i asked (?:him|her|[A-Z][a-z]+)|i spoke with|when (?:we|he|she) spoke|told me that|i told (?:him|her))\b", b[:1500], re.I) \
       and re.search(r"\b(?:ceo|founder|co-founder|president|chief)\b", b[:1500], re.I):
        return (0, "代笔访谈")
    if not named and re.search(r"\b(i|we)\b", b[:800], re.I) and len(b) > 3000 and not re.search(r"\b(according to|reports?|spoke with)\b", b[:800], re.I):
        named = True; who = "author"   # 第一人称投资长文（Elad / Not Boring）
    score = n_claim * 2 + min(reasons, 10)
    if named: score += 6
    else: score = score // 2   # 没有署名判断者 → 最多一半分：这是「报道」不是「判断」
    qr = _quote_ratio(b)
    if qr >= 0.5 and n_claim <= 5: return (0, f"通篇引述 q={qr:.2f}")
    return (score, f"claim{n_claim} why{reasons} named={named}{'/'+who if who else ''} q={qr:.2f}")

# 判断类内容的黑名单（只看标题）：政治/诉讼/人事/丑闻/娱乐
JUDGE_OFFTOPIC = re.compile(r"(donor|donat\w*|democrats?|republicans?|election|senate|congress|campaign|convicted|indicted|charges?|charged|lawsuit|smuggling|fraud|sentenced|philanthrop\w*|foundation(?! (models?|model))|bezos.{0,10}wedding|l[oa]ren s[áa]nchez|divorce|mega-donor|ceo (?:steps down|exits|quits)|names? (?:new )?(?:cfo|coo|president)|board (?:seat|member)|捐赠|起诉|诉讼|判决|被捕|落马|违纪|反腐|专访|访谈|讣告|逝世|婚变|出轨|恋情|综艺|票房|演唱会|球赛|冠军|社论|职务犯罪|廉政|纪律处分|极右翼|极左翼|联邦州|政坛|大选|选举|胜选|执政党|在野党|内阁|首相|总统候选|议会选举|公投|罢免|弹劾|党魁|党首|\bnew right\b|\bmaga\b|\bwoke(?:ism)?\b|\bculture war|\bidentity politics\b|\bthanksgiving\b|\bchristmas\b|\bhalloween\b|\beaster\b|\bholiday (dinner|meal|recipes?)|\bthanksgiving|\bpie\b|\brecipes?\b|\bcooking\b|\brestaurants?\b|\bmy (kids?|son|daughter|wife|husband|mom|dad|mother|father|family)\b|\bparenting\b|\bnostalgia\b|\bmy (childhood|hometown)\b|\bi (grew up|was born|remember when)\b|\bbaseball\b|\bfootball\b|\bbasketball\b|\bworld cup\b|\bolympics?\b|\bscience fiction\b|\bstar (wars|trek)\b|\blord of the rings\b|\bdungeons and dragons\b|\bvideo games?\b|\banime\b|\bmanga\b|\bpokemon\b)", re.I)

# 美国国内议题的题材闸（只看英文标题）。2026-12-11 用户拍板口径（显式、可撤——删掉下面任一正则即恢复对应题材）：
#   1) 经济政策判断要：房地产、农业、劳工 / 罢工 / 工会、财税、养老金危机（作为宏观议题）全部放行；
#   2) 美国社会议题只看深度内容，题材上可能只要教育、医疗——但取决于质量：教育 / 医疗不按题材拦，交给 judge_score 把质量关；
#      治安 / 移民 / 堕胎 / 枪支 / 种族 / 党争 / 宗教 / 娱乐 / 生活方式随笔仍然拦；
#   3) 能源、电动车也算，是趋势和方向：整条能源链（油 / 气 / 煤 / 核 / 电网 / 可再生 / EV）放行。
#   个人理财操作类（401k / Roth / ETF / 还房贷 / 财务自由）不是方向判断，继续拦。
#   豁免：JUDGE_US_KEEP 命中（经济 / 科技 / 国际 / 能源词）就放行，优先级高于所有拦截。
#   只看英文标题——国内判断源没有一句纯英文标题；只取标题（不抓正文）就没有更多上下文可判。
JUDGE_US_POLITICS = re.compile(r"\b(democrats?|republicans?|election|senate|congress|campaign|capitol|white house|impeach|indict|grand jury|supreme court|scotus|ruling|verdict|lawsuit|\bdoj\b|department of justice|\bfbi\b|attorney general|district attorney|prosecut|governor|mayor|city council|nominee|cabinet|caucus|convention|ballot|voter|voting|recount|electoral college|gerrymander|voter id|mail-in|early voting|\bpolls?\b|polling|approval rating|partisan|polariz|political violence|january 6|insurrect|\btrump\b|\bbiden\b|\bharris\b|desantis|newsom|\bpence\b|obama|clinton|cheney|vance|rubio|blinken|yellen)\b", re.I)
# 社会 / 教育 / 医疗议题：用户口径「质量 >> 中国 > 美国」——
#   * 教育 schools / college / tuition / student loans / vocational；医疗 healthcare / hospitals / insurance / drug prices / public health：
#     不在这里拦，放行到 collect_judge_intl，再由 JUDGE_US_SOCIAL_MAX（每轮最多 1 条）+ 标准分门槛把关；
#   * 治安 / 交通 / 流浪 / 移民 / 堕胎 / 枪支 / 种族 / 宗教 / 生育控制：硬拦（「美国需要安全的地铁」judge_score 72 照样进，分数分不出这类）；
#   * 这一条是美国专属；国内社会判断（教育 / 医疗 / 人口）走中文源，门槛不变、min_cn=3 配额优先。
JUDGE_US_SOCIETY = re.compile(r"\b(subway|subways|\bmetro\b|transit|public transport|\bbus\b|buses|homeless|homelessness|crime|crimes|criminal|murder|murd(er|ers)|homicide|shootings?|gun (control|violence|rights|laws)|\bguns\b|polic(?:e|ing)|police reform|defund|prisons?|incarceration|jail|\bbail\b|opioid|fentanyl|overdose|immigration|immigrants?|the border|deport|asylum|migrant|refugee|rac(?:e|ism|ial)|segregation|discriminat|affirmative action|\bdei\b|transgender|\blgbtq?\b|abortion|roe v|birth control|contraception|pro-?life|pro-?choice|church|christian|christians|evangelical|catholic|religio|atheis|family values|masculinity|feminism|manosphere|porn\b|onlyfans|dating apps?|tinder|divorce|parenting)\b", re.I)

# 教育 / 医疗「深度议题」白名单：命中才放行到判断池，再受 JUDGE_US_SOCIAL_MAX 配额限制。
JUDGE_US_SOCIAL_OK = re.compile(r"\b(schools?|schooling|teachers?|colleges?|universit|tuition|student (?:debt|loans?)|higher education|education|vocational|community college|student enrollment|healthcare|health (?:care|insurance|system|costs?)|hospitals?|medicare|medicaid|obamacare|drug prices?|pharma|public health|physicians?|nurses?|medical (?:care|debt|school))\b", re.I)
JUDGE_US_SOCIAL_MAX = 1          # 每轮英文教育 / 医疗判断最多 1 条（质量 >> 中国 > 美国）
JUDGE_US_SOCIAL_MIN = 12         # 教育 / 医疗门槛比常规英文判断高 2 分（常规 10）
# 娱乐 / 节日 / 出行 / 饮食 / 健身 / 心理随笔：生活方式，不是方向。
JUDGE_US_LIFESTYLE = re.compile(r"\b(\bsports\b|\bnfl\b|\bnba\b|\bmlb\b|\bncaa\b|college football|super bowl|olympics|celebrit|kardashian|hollywood|netflix|disney|box office|tv show|music industry|spotify|video games?|\bgaming\b|nintendo|xbox|playstation|thanksgiving|christmas|halloween|holiday|road trip|national parks?|camping|hiking|\btravel\b|airlines?|airports?|\btsa\b|hotels?|restaurants?|cooking|recipes?|coffee|beer|\bwine\b|whiskey|diet|nutrition|fitness|marathon|yoga|meditation|mental health|therapy|therapist|depression|anxiety|burnout|loneliness)\b", re.I)
# 个人理财操作（怎么配 401k / 买不买房 / 怎么省钱）：不是方向判断。财税 / 养老金作为宏观议题的词（estate tax / social security / pension / wealth tax）不在这里，走放行。
JUDGE_US_FIN_ADVICE = re.compile(r"\b(pretax|\broth\b|\birs\b|tax bracket|emergency fund|savings account|credit score|pay off (?:my|your)|refinanc|house down payment|buy (?:a|my) house|index fund|\betf\b|\b403b\b|401k|\bhysa\b|financial independence|\bfire\b.*\b(?:movement|number)|retir(?:e|ing) (?:early|at)|\bretire[ds]?\b|dividend (?:stocks?|etfs?|income|portfolio|yields?)|high[- ]dividend|stock pick|dollar[- ]cost|portfolio|asset allocation|financial advisor|wealth manager|budgeting|frugal|save money|side hustle|passive income)", re.I)
# 豁免词：命中就放行（经济 / 产业 / 国际 / 科技 / 能源 / 住房 / 劳工 / 农业）。
JUDGE_US_KEEP = re.compile(r"\b(econom|inflation|interest rate|fed\b|federal reserve|monetary|fiscal|\bGDP\b|recession|growth|productiv|labor market|jobs report|unemployment|wages?|tariff|trade|exports?|imports?|china|chinese|beijing|taiwan|india|japan|europe|\beu\b|germany|russia|ukraine|middle east|saudi|iran|opec|global|international|geopolit|supply chain|semiconductor|chip|nvidia|\bai\b|tech|software|internet|platform|startup|venture|capital|invest|stock|market|equity|bond|yield|dollar|currency|crypto|bitcoin|bank|credit|debt|deficit|treasury|deregulat|antitrust|regulat|industr|manufactur|energy|oil|gas|nuclear|electric|utilit|infrastructur|data center|compute|cloud|cyber|defen[cs]e|military|arms|missile|nato|pentagon|space|satellite|spacex|rocket|innovation|research|science|productivity|automation|robot|manufactur|reshor|grid|power|renewable|solar|climate|emissions|carbon|\bev\b|electric vehicle|vehicles?|autos?|housing|real estate|\brent|property tax|welfare|minimum wage|union|strike|labou?r|pension|social security|retirement|estate tax|inheritance|wealth tax|inequality|poverty|gig economy|trucking|truckers|farm|agricult|crop|drought|flood|hurricane|wildfire|zoning|demograph|population|fertility|birth rate|life expectancy|tax(?:es|ation)?\b|subsid|industrial policy|permitting|chip act|chips act|inflation reduction act|export controls?|sanction\w*|budget deficit|government spending|fiscal stimulus|stimulus)", re.I)

def judge_offtopic_en(title):
    """英文判断稿的题材闸：只放「大方向」（宏观 / 产业 / 国际 / 科技 / 能源），美国党争 / 治安 / 生活随笔 / 理财操作不收。
    返回 True = 拦；False = 放。教育 / 医疗走 is_us_social() 单独配额（质量 >> 中国 > 美国）。"""
    t = title or ""
    if JUDGE_US_FIN_ADVICE.search(t): return True      # 个人理财操作（先判：豁免里的 stock / market 不能救它）
    if JUDGE_US_KEEP.search(t): return False          # 豁免：经济 / 科技 / 国际 / 能源 / 住房 / 劳工 / 农业 / 人口
    if JUDGE_US_POLITICS.search(t): return True        # 党争 / 选举 / 诉讼
    if JUDGE_US_SOCIETY.search(t): return True         # 治安 / 移民 / 堕胎 / 枪支 / 种族 / 宗教
    if JUDGE_US_LIFESTYLE.search(t): return True       # 娱乐 / 节日 / 出行 / 饮食 / 健身 / 心理随笔
    return False

def is_us_social(title):
    """英文「美国教育 / 医疗」深度议题：放行但要单独限量（JUDGE_US_SOCIAL_MAX）。"""
    return bool(title and JUDGE_US_SOCIAL_OK.search(title))

def collect_judge_cn(max_n=4, seen=None):
    """国内判断者：第一财经「金融」「全球频道」「评论」+ 财新。用判断句规则而非流向动词。"""
    if seen is None: seen = set()
    out = []
    try:
        rows = []
        for p in (1, 2):
            try: rows += http_json(f"https://www.yicai.com/api/ajax/getlatest?page={p}&pagesize=100")
            except Exception as e: log(f"  [judge/第一财经 p{p}] {type(e).__name__}"); break
        for r in rows:
            if not isinstance(r, dict): continue
            title = (r.get("NewsTitle") or "").strip()
            ch = (r.get("ChannelName") or "").strip()
            notes = (r.get("NewsNotes") or "").strip()
            if ch not in ("金融", "全球频道", "评论", "一财号", "大政"): continue
            if not title or FIN_BAD.search(title + " " + notes) or FIN_CN_SOFT.search(title + " " + notes): continue
            if JUDGE_OFFTOPIC.search(title): continue
            if FIN_MARKET_DAILY.search(title): continue
            # 企业社会责任报告 = 第一财经发的一组企业软文（东鹏 / 海尔…），整组不要
            if FIN_CN_SOFT.search(title + " " + notes) or "社会责任" in title: continue
            nid = r.get("NewsID")
            if f"yicai-{nid}" in seen: continue
            body = fetch_body(f"https://www.yicai.com/news/{nid}.html")
            score, why = judge_score(title, body or notes)
            # 最低分 6：实测「欧盟：首个气温…」4 分、「兰州银行蝉联…」7 分（标题规则已拦）这类报道/软文在 7 以下，
            # 真有判断的（售电公司办法 37、首席经济学家调研 114）都在 13 以上
            if score < JUDGE_MIN_SCORE["cn"]: continue
            out.append({"type": "judge", "region": "cn", "key": f"yicai-{nid}", "source": "第一财经", "title": title,
                        "link": f"https://www.yicai.com/news/{nid}.html", "desc": clip(body or notes, 420),
                        "date": to_iso_date(r.get("CreateDate") or ""), "body_len": len(body),
                        "_score": score, "_why": why})
    except Exception as e:
        log(f"  [judge/第一财经] {type(e).__name__}: {str(e)[:70]}")
    # 财新 rsshub 403，不可用；国内判断源暂只有第一财经
    out.sort(key=lambda x: -x["_score"])
    by_src, res = {}, []
    for x in out:
        if by_src.get(x["source"], 0) >= 3: continue
        by_src[x["source"]] = by_src.get(x["source"], 0) + 1
        res.append(x)
    return res[:max_n]

# 国外判断者源。元组：(名称, RSS, 本轮最多取几条, 窗口天数, 最低分)
#
# 2026-12-10 大调整（用户：「Economist / Fed Notes / FT 也可以进方向和判断，只要符合规则和质量」）：
#   * Economist / FT：服务器上实测 12 个 feed（leaders / by-invitation / finance / opinion / big-read / lex / companies …）
#     RSS 摘要全部只有 50–140 字符，正文一律 403（付费墙）。没有正文 → 判断句统计永远 0 → 无法按规则筛选。
#     不降规则硬塞（塞进来就是「标题党投票」），所以不加。
#   * Project Syndicate / VoxDev / Marginal Revolution：摘要 300 字符以内，正文 403，同样不加。
#   * Fortune（之前叫 "Term Sheet"）：那个 URL 其实是 Fortune **全站**新闻流（时尚/零售/政治都有），
#     不是 Term Sheet 专栏，也没有专栏 RSS。它是记者报道不是署名判断 → 移除。
#   * Crunchbase：Cloudflare 403。
#   * Fed Notes：公开研究笔记，正文抓得到，保留。
#   * 新增 Noah Pinion（Noah Smith，经济学家/ Bloomberg 专栏作者，Substack 全文 10k–20k 字符，18/20 篇过线）
#   * 新增 Benedict Evans（独立分析师，月更，窗口给 90 天）
JUDGE_FEEDS = [
    ("Elad Gil", "https://blog.eladgil.com/feed/", 2, 14, 10),
    ("Not Boring", "https://www.notboring.co/feed", 2, 14, 10),
    ("Noah Pinion", "https://www.noahpinion.blog/feed", 2, 14, 10),
    ("Fed Notes", "https://www.federalreserve.gov/feeds/feds_notes.xml", 1, 30, 8),
    ("Benedict Evans", "https://www.ben-evans.com/benedictevans?format=rss", 2, 35, 10),
    # 2026-12-11 加（用户：「我确实对 AI 感兴趣，但我不希望关注面只有 AI」）。上面 5 个全是 AI/科技向。
    #   服务器实测 30 多个候选，这 4 个是「有更新 + 全文抓得到 + 过判断句规则」且是署名分析、不是行情稿的：
    #   * Damodaran（纽约大学估值教授）：长文 2~4 万字符，8/8 过线；一半 AI 估值、一半宏观/市场
    #   * Conversable Economist（Tim Taylor）：经济学分析，5/8 过线
    #   * Faster, Please!（James Pethokoukis）：增长/技术政策，6/8（「Week In Review」链接合集由 JUDGE_BAD 拦）
    #   * Econbrowser（Menzie Chinn）：数据驱动的宏观，2/8（产量低，够了）
    #   测过不要的：Pragmatic Engineer（行业新闻）/ 华尔街见闻（行情稿）/ Volts（能源专业刊）/ Pekingnology（转述访谈）/
    #   Robin Hanson（哲学向）/ Tooze Chartbook（链接合集）/ Brad DeLong（过线的是 CROSSPOST 转发）/ Stratechery（过线的是 Daily Update 摘要）
    #   测过不可用：Krugman、Cochrane、The Diff、Reformed Broker（RSS 停在 2022–2024）、Guardian 403、FT 中文 404、Lyn Alden 断连
    ("Damodaran", "https://aswathdamodaran.blogspot.com/feeds/posts/default", 2, 14, 10),
    ("Conversable Economist", "https://conversableeconomist.blogspot.com/feeds/posts/default", 2, 14, 10),
    ("Faster Please", "https://fasterplease.substack.com/feed", 2, 14, 10),
    ("Econbrowser", "https://econbrowser.com/feed", 1, 14, 10),
]
JUDGE_CN_OK = ("第一财经", "Damodaran", "Conversable Economist", "Faster Please", "Econbrowser", "Elad Gil", "Not Boring", "Noah Pinion", "Fed Notes", "Benedict Evans")

SHOWN_KEEP_DAYS = 125  # state.shown 保留天数 > 最长采集窗口（120）

# 最低分：实测「欧盟：首个气温…」4 分、「兰州银行蝉联…」7 分这类报道/软文都在 7 以下；
# 真有判断的（售电公司办法 37、首席经济学家调研 114、Elad 24+）都在 10 以上
JUDGE_MIN_SCORE = {"cn": 6, "intl": 10}

JUDGE_BAD = re.compile(r"(weekly dose of optimism|weekly dose|newsletter|podcast|webinar|hiring|we.?re hiring|job board|sponsor|giveaway|contest|discount code|coupon|essay on|in LIFE|my book|assorted links|roundup|what i (?:read|listened|watched)|should i ask|what should i|week in review|top links|crosspost|cross-post|repost|guest post|chart of the day|daily update|the pulse|breakfast|早餐|早报|晚报|晨报|日报|速递|合集|盘点|转发|回顾|大事记|年终观察|year in review|in review|looking back|a history of|the history of|anniversary|years? ago|decades? of|lessons from (?:the|my)|what we (?:learned|got wrong)|\bmy (?:spring|fall|autumn) \d{4} classes\b|\b(?:class|classes|course|courses|syllabus|curriculum)\b.*(?:spring|fall|autumn|semester|teach|offering)|\bteaching in the\b|\bwhat i (?:am|will be) teach|\bsemester\b|\bsabbatical\b|\boffice hours\b|\bexam\b.*\b(week|schedule)|\bcommencement\b|\bgraduation\b)", re.I)

def collect_judge_intl(max_n=5, seen=None):
    """seen = 已展示过的 key 集合。"""
    if seen is None: seen = set()
    out = []
    for name, url, per, days, min_score in JUDGE_FEEDS:
        try:
            items = feed_items(url, 25)
        except Exception as e:
            log(f"  [judge/{name}] {type(e).__name__}: {str(e)[:70]}"); continue
        n = 0
        for it in items:
            if n >= per: break
            title, desc = it["title"], it["desc"]
            if JUDGE_BAD.search(title) or FIN_EN_BAD.search(title): continue
            if JUDGE_OFFTOPIC.search(title) or judge_offtopic_en(title): continue
            # Substack 付费稿一律跳过，不看 RSS 给了多少：付费稿的 RSS 常带前半截（实测 Noah Pinion「A requiem for Bitcoin」
            # 8700 字符、EV「orbital data centers」6787 字符），后半截在付费墙后。之前只在这里的「正文短」分支里查，
            # RSS 给得多的付费稿就绕过去了
            if is_substack_url(it["link"]) and substack_paywalled(it["link"]): continue
            # RSS 摘要太短 → 抓全文再判断
            if it.get("body_len", 0) < 3000 and len(desc) < 1500:
                full = fetch_body(it["link"])
                if full:
                    it = {**it, "desc": clip(full, 3000), "body_len": len(full)}
                    desc = it["desc"]
            score, why = judge_score(title, desc)
            if score < max(min_score, JUDGE_MIN_SCORE["intl"]): continue
            cutoff = (datetime.now(TZ) - timedelta(days=days)).strftime("%Y-%m-%d")
            if it["date"] and it["date"] < cutoff: continue
            if it["link"] in seen: continue
            us_social = is_us_social(title)          # 教育 / 医疗：放行但单独限量（质量 >> 中国 > 美国）
            if us_social and score < JUDGE_US_SOCIAL_MIN: continue
            out.append({"type": "judge", "region": "intl", "key": it["link"], "source": name, "title": title, "link": it["link"],
                        "desc": clip(desc, 600), "date": it["date"], "body_len": it.get("body_len", 0),
                        "_score": score, "_why": why, "_us_social": us_social})
            n += 1
    out.sort(key=lambda x: -x["_score"])
    # 英文教育 / 医疗判断每轮最多 JUDGE_US_SOCIAL_MAX 条：按分排序后先挑出配额内的，再让位给其它题材
    if JUDGE_US_SOCIAL_MAX >= 0:
        kept, n_social = [], 0
        for x in out:
            if x["_us_social"]:
                n_social += 1
                if n_social > JUDGE_US_SOCIAL_MAX: continue
            kept.append(x)
        out = kept
    out = out[:max_n]
    out.sort(key=lambda x: x.get("date", ""), reverse=True)
    return out

# ---------------- 采集：彭博快览（独立栏目，不进「方向与判断」） ----------------
# 2026-12-10。Bloomberg 正文付费墙（www.bloomberg.com 对服务器 403 / "Are you a robot"），
# 但 feeds.bloomberg.com 的 RSS 是公开的：标题 + 署名作者 + 1–3 句导语（100–750 字符）。
# 导语不够 judge_score 的 1200 字符门槛，所以不进判断栏、不降规则；单独做「彭博快览」：
# 看标题/导语知道彭博在报什么，点开去原站读全文。
#   * business 栏：大半是播客，导语只有 "Source: Bloomberg, 15:24" → 不要
#   * politics 栏：以政治为主 → 不要（Fed 这种会从 economics 进来）
#   * 4 个栏目重复率高（同一篇 Nvidia 稿 4 处都有）→ 按 link 去重，先到先得（economics 优先）
#   * 2026-12-13 复测（服务器）：彭博栏 5 天里 4 天是 0 条，查过是不是栏目不够——不是。
#     开放的 RSS 只有这 6 个新闻栏目（opinion / view / 各种子栏目全是 404，彭博专栏没有公开 RSS）。
#     按天的条数：markets 26 / business 15 / politics 12 / technology 6.5 / industries 3.4 / economics 2.8。
#     business 此刻过主题词剩 3 条，全是行情快讯（「新兴市场债券 2027 能涨 10%」）；politics 过主题词是 0。
#     所以 0 条是「彭博 RSS 本来就是行情快讯 + 不要行情稿」的正常结果，不是缺源；business / politics 维持不加。
#     彭博专栏作者（真正是「判断」的那部分）没有 RSS，不做。
BBG_FEEDS = [
    ("Bloomberg Economics", "https://feeds.bloomberg.com/economics/news.rss"),
    ("Bloomberg Markets", "https://feeds.bloomberg.com/markets/news.rss"),
    ("Bloomberg Technology", "https://feeds.bloomberg.com/technology/news.rss"),
    ("Bloomberg Industries", "https://feeds.bloomberg.com/industries/news.rss"),
]
BBG_MAX_AGE_HOURS = 30      # 快览是「今天彭博在报什么」，超过 30 小时的不收
BBG_PER_FEED = 3            # 每个栏目最多几条：防止一个栏目刷屏
BBG_IN_JUDGE = 6            # 并进判断栏后最多几条（用户 2026-12-10：判断栏里要有彭博，不要单独 tab）
BBG_BACKFILL_DAYS = 7       # 已展示过的彭博稿，发布后这么多天内还继续找雅虎副本（雅虎转载有延迟）
BBG_BACKFILL_MAX = 12       # 每轮最多试几篇旧稿（按新到旧；标题对不上的不会去抓正文）
_bbg_backfill = []          # collect_bbg 的副产物：[(发布时间, {title, link, desc})]，bbg_attach_yahoo 拿它补抓旧稿的副本
# 只看标题：彭博的栏目后缀（"Title: Markets Wrap"）、播客/视频、人物稿、行情日报
BBG_NOISE = re.compile(r"(\bmarkets wrap\b|\bstock movers\b|\blatest [\w ]{0,12}market news\b|\bdata check\b|\bcharting\b|\bdot plot explained\b|\bexplainer\b|\bnewsletter\b|\bpodcast\b|\bdaybreak\b|\bbig take\b|\bodd lots\b|\bthe readout\b|\bfive things\b|\bthe wrap\b|\bq&a\b|\binterview\b|\bopinion\b|:\s*(?:markets\s+)?analysis\b|\bhow bloomberg\b|\bcorrection\b|\bdeaths\b|\bobituary\b|\bhoroscope\b|\bcrossword\b|\brecipe\b)", re.I)
BBG_AUDIO_VIDEO = re.compile(r"/news/(audio|videos|podcasts)/", re.I)
# 重要性打分：命中「宏观 / AI / 中国 / 大宗」这些硬主题词的次数。0 分的是社会/人物/旅行类软新闻，
# 排序时自然沉底——「每栏目取最新 3 条」会把 Fed 加息这种大事挤掉，所以要先按主题分排。
BBG_PRIORITY = re.compile(r"\b(fed|federal reserve|central bank|rates?|rate[- ]hikes?|inflation|cpi|gdp|recession|tariffs?|trade war|ipo|ai|nvidia|chips?|data centers?|deepseek|openai|anthropic|tsmc|china|beijing|bitcoin|crypto|oil|gold|bonds?|treasury|dollar|yen|jobs|unemployment)\b", re.I)
BBG_STOP = {"bloomberg", "says", "new", "after", "with", "from", "over", "into", "will", "more", "than",
            "that", "this", "their", "its", "his", "her", "about", "amid", "as", "at", "by", "for", "in",
            "of", "on", "to", "up", "the", "and", "or", "a", "an", "is", "are", "was", "were", "be", "not",
            "now", "still", "amid", "how", "why", "what", "who", "over", "under", "first", "second"}

def _title_tokens(t):
    """标题实义词（小写、去复数 s），用于「同一事件多篇稿」去重。"""
    return set(w[:-1] if len(w) > 4 and w.endswith("s") else w
               for w in re.findall(r"[a-z]{4,}", (t or "").lower()) if w not in BBG_STOP)

def collect_bbg(max_n=8, seen=None):
    """彭博快览：4 个 RSS 栏目合并 → 过滤 → 按重要性/时间排序 → 每栏目限 3 条。

    这是「发现」栏目，不是「判断」栏目：不跑 judge_score，只保证 (a) 是署名文章不是播客/视频，
    (b) 不是行情日报/解释稿，(c) 30 小时内，(d) 同一事件不重复占位，(e) 每栏目不刷屏。
    seen = 已展示过的 key 集合。"""
    if seen is None: seen = set()
    cand = []
    _bbg_backfill.clear()     # 已展示过、但雅虎副本可能还没到的旧稿：交给 bbg_attach_yahoo 再找一次（不进页面）
    for name, url in BBG_FEEDS:
        try:
            items = feed_items(url, 25)
        except Exception as e:
            log(f"  [bbg/{name}] {type(e).__name__}: {str(e)[:70]}"); continue
        for it in items:
            link, title, desc = it["link"], it["title"].strip(), it["desc"].strip()
            if not title or not desc or BBG_AUDIO_VIDEO.search(link): continue
            # 只匹配标题：导语里出现 "analysis"/"lawsuit" 是正常行文，不代表这是分析稿/诉讼稿
            if FIN_EN_BAD.search(title) or BBG_NOISE.search(title) or JUDGE_OFFTOPIC.search(title): continue
            age = None
            if it.get("dt"):
                age = (datetime.now(TZ) - it["dt"].astimezone(TZ)).total_seconds() / 3600
            # 雅虎的转载比 RSS 晚到，而彭博条目不 carry、30 小时就滚出页面：已经展示过的稿子再留 BBG_BACKFILL_DAYS，
            # 否则等雅虎上有全文时条目早就不在了（2026-12-13 实测：两轮采集分别对上 1/3、0/3，没对上的都还没转载）
            if link in seen:
                if age is not None and -1 <= age <= BBG_BACKFILL_DAYS * 24:
                    _bbg_backfill.append((it["dt"], {"type": "bbg", "key": link, "source": "Bloomberg", "title": title,
                                                     "link": link, "desc": clip(desc, 400), "date": it["date"]}))
                continue
            if age is not None:
                if age > BBG_MAX_AGE_HOURS or age < -1: continue
            cand.append({"type": "bbg", "region": "intl", "key": link, "source": "Bloomberg", "title": title,
                         "link": link, "desc": clip(desc, 400), "date": it["date"],
                         "body_len": it.get("body_len", 0), "author": (it.get("author") or ""),
                         "_dt": it["dt"].isoformat() if it.get("dt") else "", "_dtt": it.get("dt"),
                         "_prio": len(BBG_PRIORITY.findall(title)), "_score": 0, "_why": "bbg"})
    # 先按 (主题分, 发布时间) 排：0 分的软新闻沉底，但同分时新的在前
    cand.sort(key=lambda x: (x["_prio"], x["_dtt"] or datetime.min.replace(tzinfo=timezone.utc)), reverse=True)
    picked, toks, per_feed = [], [], {}
    for x in cand:
        if per_feed.get(x["source"], 0) >= BBG_PER_FEED: continue
        # 同事件去重：两条标题共享 ≥3 个实义词 → 只留分数高/更新的那条（Fed 加息常一天发 4 稿）
        t = _title_tokens(x["title"])
        if len(t) >= 4 and any(len(t & p) >= 3 for p in toks): continue
        picked.append(x); toks.append(t); per_feed[x["source"]] = per_feed.get(x["source"], 0) + 1
        if len(picked) >= max_n: break
    for x in picked: x.pop("_dtt", None); x.pop("_prio", None)
    _bbg_backfill.sort(key=lambda t: t[0], reverse=True)
    return picked

# ---- 彭博全文：Yahoo Finance 的授权转载（用户 2026-12-13 选的路线 A：只接雅虎）----
# 彭博原站对服务器 403，但 Yahoo Finance 转载一部分彭博稿并带全文（署名是彭博原作者，正文以 "(Bloomberg) --" 开头，
# 页尾有 ©Bloomberg 版权行）。2026-12-12 实测：RSS 里 44 篇有 6 篇在雅虎，延迟 0–30 分钟。
# 做法：采集时抓一次雅虎的彭博列表页（不用搜索引擎），按标题对稿，再抓正文、用 RSS 导语核对——
# 标题像但正文对不上导语的不要（防止同题的别家稿 / 视频文字稿被当成全文）。
BBG_YAHOO_LIST = "https://finance.yahoo.com/topic/bloomberg/"
BBG_YAHOO_MIN_TITLE = 0.6   # 标题词集合的 Jaccard 下限
BBG_YAHOO_MIN_LEAD = 0.5    # RSS 导语的连续 5 词片段，在正文里命中的比例下限
YAHOO_H = {"Accept": "text/html,application/xhtml+xml,*/*;q=0.8", "Accept-Language": "en-US,en;q=0.9"}

def _words(s):
    return re.findall(r"[a-z0-9]+", (s or "").lower())

def yahoo_bbg_list():
    """雅虎彭博列表页：只留发布者是 Bloomberg 的行。返回 [{title, url}]。"""
    h = http_raw(BBG_YAHOO_LIST, 15, YAHOO_H)
    out = []
    for li in re.findall(r'<li class="list-item[^"]*"[^>]*role="listitem"[^>]*>(.*?)</li>', h, re.S):
        m = re.search(r'<a class="hyperlink-wrapper[^"]*"[^>]*href="([^"]+)"[^>]*title="([^"]*)"', li)
        pub = re.search(r'<span class="publisher">\s*([^<]*?)\s*</span>', li)
        if not m or not pub or pub.group(1).strip() != "Bloomberg": continue
        url = htmlmod.unescape(m.group(1))
        if url.startswith("/"): url = "https://finance.yahoo.com" + url
        out.append({"title": htmlmod.unescape(m.group(2)).strip(), "url": url})
    return out

def yahoo_bbg_body(h):
    """雅虎转载的彭博稿正文段落。
    正文在 data-testid="article-body" 容器里；「Most Read from Bloomberg」推荐位的标题也是 paragraph <p>，
    但它们在 <ul> 里，所以先把列表整体删掉。开头的 (Bloomberg) -- 标记去掉，版权行不要。"""
    m = re.search(r'<div\b[^>]*data-testid="article-body"[^>]*>(.*)', h, re.S | re.I)
    seg = m.group(1) if m else ""
    if not seg: return []
    seg = re.sub(r"<(ul|ol)\b.*?</\1>", " ", seg, flags=re.S | re.I)
    out = []
    for mm in re.finditer(r'<p\b[^>]*\bclass="[^"]*\bparagraph\b[^"]*"[^>]*>(.*?)</p>', seg, re.S | re.I):
        t = re.sub(r"\s+", " ", _clean_html_fragment(mm.group(1))).strip()
        if not t or re.match(r"^(Most Read from\b|More stories like this|©\s*20\d\d\s*Bloomberg)", t): continue
        out.append(t)
    if out: out[0] = re.sub(r"^\(Bloomberg\)\s*--\s*", "", out[0])
    return out

def bbg_attach_yahoo(items):
    """给彭博条目接上雅虎的全文副本：条目上多了 alt（雅虎链接）；正文存进 bbg_body.json（按原站链接）。
    雅虎抓不到 / 对不上稿的条目原样返回——这一步任何失败都只是「没有全文」，不影响采集。

    除了本轮的条目，还会把 collect_bbg 留下的旧稿（已展示过、副本还没到）再对一遍：正文只进库，不产生条目。"""
    backlog = [x for _, x in _bbg_backfill if x["link"] not in load_bbg_body()][: BBG_BACKFILL_MAX]
    if not items and not backlog: return items
    try:
        rows = yahoo_bbg_list()
    except Exception as e:
        log(f"  [bbg/yahoo] 列表页 {type(e).__name__}: {str(e)[:60]}"); return items
    bodies = load_bbg_body()

    def _find(x):
        """在雅虎列表里给一篇稿找副本并对稿。找到了就写进 bodies 并返回 True。"""
        if x["link"] in bodies:
            x["alt"] = bodies[x["link"]]["alt"]; return True          # 之前抓到过，不再抓
        tw = set(_words(x["title"]))
        best, best_s = None, 0.0
        for r in rows:
            rw = set(_words(r["title"]))
            s = len(tw & rw) / len(tw | rw) if (tw | rw) else 0.0
            if s > best_s: best, best_s = r, s
        if not best or best_s < BBG_YAHOO_MIN_TITLE: return False
        h = http_raw(best["url"], 15, YAHOO_H)
        paras = yahoo_bbg_body(h)
        # 用 RSS 导语核对：导语的连续 5 词片段至少一半出现在正文里，才算同一篇
        lead = re.sub(r"^\(Bloomberg\)\s*--\s*", "", strip_tags(x.get("desc") or ""))
        lw = _words(lead)
        sh = {" ".join(lw[i:i + 5]) for i in range(max(0, len(lw) - 4))}
        body = " ".join(_words(" ".join(paras)))
        frac = (sum(1 for s in sh if s in body) / len(sh)) if sh else 0.0
        if len(paras) < 2 or frac < BBG_YAHOO_MIN_LEAD: return False
        bodies[x["link"]] = {"alt": best["url"], "paras": paras}
        x["alt"] = best["url"]
        return True

    n_hit = 0
    for x in items:
        try: n_hit += 1 if _find(x) else 0
        except Exception as e:
            log(f"  [bbg/yahoo] 正文 {type(e).__name__}: {str(e)[:60]}")
    n_old = 0
    for x in backlog:
        try: n_old += 1 if _find(x) else 0
        except Exception as e:
            log(f"  [bbg/yahoo] 旧稿 {type(e).__name__}: {str(e)[:60]}")
    if n_hit or n_old: save_bbg_body(bodies)
    log(f"      雅虎全文：{n_hit}/{len(items)} 篇（列表 {len(rows)} 行）" + (f"；旧稿补到 {n_old}/{len(backlog)} 篇" if backlog or n_old else ""))
    return items

BBG_BODY = os.path.join(DATA, "bbg_body.json")   # 彭博条目的雅虎全文副本：{原站链接: {alt, paras}}

def load_bbg_body():
    b = read_json(BBG_BODY, {})
    return b if isinstance(b, dict) else {}

def save_bbg_body(b):
    # 只留最近 400 篇，避免无限增长
    if len(b) > 400:
        for k in list(b)[: len(b) - 400]: b.pop(k, None)
    write_json(BBG_BODY, b)

# ---------------- 采集：社区风向（Hacker News，按你的红心/点击个性化排序） ----------------

# 主题层：先判断「是不是在讲 AI 相关的做事方法」，而不是什么热门就收什么
COMMUNITY_TOPIC = re.compile(r"\b(ai|llm|llms|agent|agents|agentic|claude|codex|gpt|gemini|llama|qwen|deepseek|mistral|cursor|copilot|mcp|skill|skills|prompt|prompts|prompting|coding|vibe|rag|fine[- ]?tun|open[- ]weights|open[- ]source model|inference|training|model|models|context window|jailbreak|token|tokens|embeddings|transformer|gpu|cuda|robot|robotics|drone|automation|workflow|workflows|devtools?|developer tools?|ide|editor|terminal|cli)\b", re.I)
COMMUNITY_BAD = re.compile(r"(who is hiring|who wants to be hired|freelancer|seeking freelancer|job\s+board|\bhiring\b|\bjob\b|\bjobs\b|salary|layoff|layoffs|resume|interview(ing)?|recruiter|died|death|obituary|rip\b|war\b|election|politic|tax|gun|religion|heresy|trinitar|cancer|vaccine|crypto coin|bitcoin|nft|web3|sponsor|donation|ask hn: what are you working|ask hn: what non-ai|ask hn: how do you|ask hn: best|ask hn: recommend|ask hn: who is|ask hn: do you|ask hn: how much|ask hn: what do you|show hn: i (found|built|made) a (website|blog|page|portfolio)|thank you hn|happy (new year|birthday))", re.I)
# 产品名 / 领域词权重更高（避免 "Personal Finance in Claude" 仅凭一个词冲上来）
COMMUNITY_STRONG = re.compile(r"\b(agent|agents|agentic|claude code|codex|cursor|copilot|mcp|skills?|prompt(ing)?|vibe cod|coding|coding agent|llm|llms|open[- ]weights|jailbreak|fine[- ]?tun|rag\b|context window|coding tools?|developer tools?|autonomous|workflow|robotics?|drone)\b", re.I)
STOP = set("""the a an and or of to in for with from on your you it is are be by at as more any all its this that
i me my we our you they he she his her their them not no so if but than then there here what which who how when
why do does did have has had will would can could should about into over under just also very really some
such other than only own same too s t don now new one two like get got make made use used using want way ways
week weeks day days time year years ago after before since still up down out off again further once""".split())

def _tokens(text):
    return [w for w in re.findall(r"[a-z][a-z0-9+#\-]{2,}", (text or "").lower()) if w not in STOP]

_ANCHOR_NOISE = [   # RSS 导语开头的噪音句（和 web/index.html 的 oneLine() 同一套规则）：图片署名 / 作者行 / 一财 AI 免责
    re.compile(r"^((照片|图片|封面)[^。？!?]{4,42}[。？!?]\s*)", re.I),
    re.compile(r"^((文|作者)\s*[|｜][^。？!?]{1,30}[。？!?]\s*)"),
    re.compile(r"(前述内容由[^。？!?]{0,40}[^。？!?]{0,2}[。？!?]\s*)"),     # 可能在末尾，不加 ^
    re.compile(r"^(“[^”]{1,40}”\s*——\s*[^。？!?]{1,25}[。？!?]\s*)"),
]
def strip_lead_noise(d):
    """剥掉 RSS 导语开头/结尾的噪音句（最多 3 句），避免「星翼大模型智能生成」这类免责声明污染主题判断。"""
    d = (d or "").strip()
    for _ in range(3):
        before = d
        d = d.strip()
        for pat in _ANCHOR_NOISE:
            d = pat.sub("", d, count=1)
        if d == before: break
    return d.strip()

def anchor_text(r):
    parts = [r.get("title", ""), strip_lead_noise(r.get("desc", "")),
             " ".join(r.get("topics", []) or []),
             " ".join(filter(None, [(r.get("summary") or {}).get("what", ""), (r.get("summary") or {}).get("can", "")]))]
    blob = " ".join(p for p in parts if p)
    blob = re.sub(r"[+＋]\s*[\d,]+\s*★|现\s*[\d,]+\s*★|\b\d{2,}\b", " ", blob)
    return re.sub(r"\s+", " ", blob).strip()

def community_anchors(fb, data_groups, saved=None):
    """把你的红心 + 点击 + 当前展示的项目描述变成「兴趣锚点」文本列表。

    saved: state.json 里持久化的 {key: 锚点文本}，保证项目滚出页面后红心仍能生效。
    """
    idx = {}
    for rows in data_groups.values():
        for r in rows: idx[r["key"]] = r
    for k, t in (saved or {}).items(): idx.setdefault(k, {"key": k, "title": t, "type": "repo"})
    texts, weighted = [], []
    for k in fb.get("hearts", []):
        if k in idx: weighted.append((k, 3))
    for k, n in sorted(fb.get("clicks", {}).items(), key=lambda kv: -kv[1]):
        if k in idx and k not in [w[0] for w in weighted]: weighted.append((k, 1))
    for k, w in weighted:
        r = idx[k]
        if r.get("type") == "policy": continue            # 政策点击不拉偏 AI/机会类的社区排序
        blob = anchor_text(r)
        if blob: texts.extend([blob] * w)
    return texts

CONCEPTS = {
    "coding-agent": r"coding (agent|tool)|code (agent|gen)|claude code|codex|cursor|copilot|vibe cod|programming (agent|assistant)|ide\b|devtools?|developer tools?",
    "agent": r"\bagents?\b|agentic|autonomous|orchestrat|harness|multi-agent|sub-?agent",
    "skill": r"\bskills?\b|agent[- ]skills?|plugin|slash[- ]command",
    "design": r"design|ui\b|ux\b|frontend|front-end|visual|diagram|polish|aesthetic|slop",
    "security": r"security|penetration|pentest|jailbreak|exploit|vulnerab|reverse engineer|malware|crypto|cryptograph",
    "search": r"search|research|retriev|rag\b|scrape|crawl|index",
    "workflow": r"workflow|automation|pipeline|orchestration|n8n|zapier|no-code|low-code",
    "model": r"\bllms?\b|open[- ]weights?|open[- ]source model|fine[- ]?tun|inference|training|benchmark|frontier model|base model|foundation model",
    "robot": r"robot|drone|embodied|hardware|physical ai|actuator|sensor",
    "memory": r"memory|context window|long[- ]context|remember|cache",
    "data": r"data|database|analytics|dashboard|etl|warehouse",
    "infra": r"infrastructur|cloud|kubernetes|k8s|serverless|gpu|cuda|cluster|deployment|hosting",
    "product": r"product|startup|launch|ship|shipping|build|building|bootstrapp|indie|saas|revenue|customers?",
    "future": r"future|2030|2027|prediction|trend|trajectory|agi\b|singularity|rsi\b|recursive self|post-?training|scaling",
    "org": r"org|organization|team|engineering culture|management|adoption|enterprise|hiring|workforce|jobs?",
}
# 英文概念表的「严格版」：补词边界，避免 forgot→org、guide→ide、MAGI→agi 这种子串误命中。
# 只给「今日重点」的兴趣画像用；社区线的 relevance() 沿用原表（改它会动到已调好的社区排序）。
CONCEPTS_STRICT = dict(CONCEPTS)
CONCEPTS_STRICT.update({
    "coding-agent": r"\bcoding (agent|tool)s?\b|\bcode (agent|gen)\w*|claude code|\bcodex\b|\bcursor\b|\bcopilot\b|vibe cod|programming (agent|assistant)|\bide\b|devtools?|developer tools?",
    "org": r"\borgs?\b|organization|\bteams?\b|engineering culture|management|adoption|enterprise|hiring|workforce|\bjobs?\b",
    "future": r"\bfuture\b|2030|2027|prediction|\btrends?\b|trajectory|\bagi\b|singularity|\brsi\b|recursive self|post-?training|scaling",
    "design": r"\bdesign|\bui\b|\bux\b|frontend|front-end|visual|diagram|polish|aesthetic|slop",
    "agent": r"\bagents?\b|agentic|autonomous|orchestrat|harness|multi-agent|sub-?agent",
    "model": r"\bllms?\b|open[- ]weights?|open[- ]source model|fine[- ]?tun|inference|training|benchmark|frontier model|base model|foundation model",
})

# 中文概念词（同一标签的中文说法）。「今日重点」的兴趣画像里，中文条目（一财 / 极客公园 / 钛媒体 / 彭博中文）靠这张表命中
CONCEPTS_ZH = {
    "coding-agent": r"编程智能体|编程代理|编程助手|代码助手|代码生成|vibe cod|claude code|copilot|codex|cursor|开发者工具|ide",
    "agent": r"智能体|agentic|自主(智能体|代理)|多智能体|多代理|agent|编排|harness",
    "skill": r"技能|skill|插件|slash command",
    "design": r"设计|前端|界面|ui|ux|可视化|交互设计|图表生成|架构图|美感|slop",
    "security": r"网络安全|信息安全|渗透测试|渗透|越狱|漏洞|逆向工程|恶意软件|勒索|密码学|比特币|加密货币",
    "search": r"搜索|检索|rag\b|爬虫|抓取|索引|深度研究",
    "workflow": r"工作流|自动化|流程|流水线|n8n|低代码|无代码",
    "model": r"大模型|语言模型|开源模型|多模态模型|微调|llm|评测|基准测试|基座模型|基础模型|模型权重|frontier|open weights",
    "robot": r"机器人|无人机|具身|硬件|传感器|执行器|物理 ?ai",
    "memory": r"记忆|上下文窗口|长上下文|缓存",
    "data": r"数据库|数据分析|数据仓库|仪表盘|etl|大数据",
    "infra": r"基础设施|云计算|kubernetes|k8s|serverless|无服务器|gpu|cuda|服务器集群|模型部署|托管|算力",
    "product": r"产品经理|做产品|创业|初创|独立开发|出海|saas|营收|商业化|产品化",
    "future": r"预言|预测|(?<![a-z])agi(?![a-z])|奇点|递归自我|后训练|scaling law|展望|长期趋势|技术奇点|失业",
    "org": r"组织架构|团队协作|工程文化|企业管理|企业采用|企业级|招聘|劳动力市场|人才",
}

CONCEPT_LABEL = {"coding-agent": "编程 Agent", "agent": "Agent", "skill": "Skill", "design": "设计", "security": "安全",
                 "search": "搜索/检索", "workflow": "工作流", "model": "模型", "robot": "机器人", "memory": "记忆",
                 "data": "数据", "infra": "基础设施", "product": "产品", "future": "趋势", "org": "组织"}

def concept_tags(text, strict=False):
    """把一段文本映射到概念标签集合（社区线相关度与反馈分析共用）。英文正则 + 中文关键词。
    strict=True 用带词边界的严格英文表（「今日重点」的兴趣画像用，避免子串误命中）。"""
    t = (text or "").lower()
    tags = {k for k, pat in (CONCEPTS_STRICT if strict else CONCEPTS).items() if re.search(pat, t)}
    tags |= {k for k, pat in CONCEPTS_ZH.items() if re.search(pat, t)}
    return tags

# ---------------- HN 非 AI 技术帖（2026-12-11，用户：「思路是同样的：HN 社区栏」） ----------------
# 之前 COMMUNITY_TOPIC 只放 AI 话题：近 7 天 133 条高分帖里 93 条非 AI 的被整个丢掉——
# 其中有本周最大的密码学事件（P-256 被破解 → OpenSSH 换默认密钥）、Lean 证明 ABC 猜想、Intel 超线程漏洞。
# 规则：技术 / 工程类正面信号（HN_TECH / HN_TECH_POLICY）才进；生活方式 / 融资 / 政治 / 娱乐（HN_NONTECH）不要——
#       HN 是技术社区，那些帖子的讨论质量不在这儿，方向判断归判断栏。
#       负面词优先于技术词（「Lutnick Meddled in Nvidia Probes」命中 Nvidia 但它是政治调查）。
HN_TECH = re.compile(r"\b(cryptograph|elliptic[- ]curve|\bECC\b|\bP-256\b|post-quantum|quantum[- ](resistant|safe|secure)|ML-DSA|hashing|key exchange|\bTLS\b|HTTPS|OpenSSH|OpenSSL|encryption|cipher|vulnerabilit|exploit|zero[- ]day|0day|CVE-\d|security (update|advisory|research|breach|incident)|data breach|unauthorized access|pentest|reverse[- ]engineer|malware|ransomware|botnet|kernel|\bLinux\b|\bBSD\b|Windows 1[01]|macOS|operating system|file ?system|\bTCP\b|\bUDP\b|\bDNS\b|\bBGP\b|IPv6|router|protocol|browser|Chrome|Firefox|Safari|WebKit|Blink|compiler|interpreter|type system|\bRust\b|\bC\+\+\b|\bZig\b|formal verification|theorem prover|proof assistant|\bLean\b|\bCoq\b|number theory|conjecture|mathematician|\bproofs?\b|\bCPU\b|\bGPU\b|Nvidia|Intel|hyper-threading|microarchitecture|semiconductor|chips?\b|transistor|lithography|\bRAM\b|\bSSD\b|embedded|microcontroller|\bFPGA\b|firmware|database|postgres|mysql|sqlite|\bSQL\b|query (planner|optimizer|engine)|distributed (systems?|consensus)|replication|kubernetes|docker|containers?\b|virtualization|hypervisor|emulator|webassembly|\bWASM\b|runtime|garbage collector|concurrency|scheduler|latency|throughput|profil(e|ing)|benchmark|storage engine|column store|time[- ]series|data structure|algorithm|compression|codec|rendering|graphics|OpenGL|Vulkan|shader|desktop environment|window manager|terminal|shell|editors?\b|\bIDE\b|devtools?|debugger|oscilloscope|telescope|LoRa|off-grid|self-hosted|home ?lab|backups?\b|decentralized|federated|ActivityPub|peer-to-peer|\bP2P\b|torrent|\bgit\b|version control|build system|CI/CD|package (manager|registry)|supply chain|open source|GPL|AGPL|copyright|DMCA|API design|REST|GraphQL|gRPC|OAuth|authentication|passkey|SSO|MFA|CAPTCHA|web (scraping|crawler|crawling|archive|archiving)|search engine|indexing|crawler|\bRSS\b|feed reader|blogging|static site|frontend|backend|accessibility|screen reader|web standards|W3C|IETF|\bRFC\b|internet (infrastructure|architecture|protocol|censorship|freedom)|ISPs?\b|net neutrality|bandwidth|fiber|Wi-?Fi|bluetooth|fonts?\b|typography|Unicode|ASCII|UTF-8|parsing|parsers?\b|lexer|regex|Pandoc|Lua|Python\b|JavaScript|TypeScript|\bWebGL\b|\bGUI\b|UIs?\b|ASCII art|3D (render|print|model)|retrocomput|arcade|boot(?:loader| sector)|secure boot|\bESP32\b|single[- ]board|serial port|USB\b|PCIe|Thunderbolt|NAND|flash memory|eeprom|debugging|segfault|memory (leak|safety|corruption)|undefined behavior|stack (overflow|trace)|core dump|fuzzing|sanitizer|race condition|deadlock|cache (coherence|line|invalidation)|NUMA|out-of-order|speculative execution|side[- ]channel|Spectre|Meltdown|rowhammer|jailbreak|rootkit|typosquatt|dependency confusion|reproducible builds|deterministic build|signing keys?|key management|hardware security|\bHSM\b|\bTPM\b|secure enclave|attestation|zero[- ]trust|sandbox|seccomp|\bcgroups\b|namespaces?\b|portable executables?\b|linkers?\b|loaders?\b|assemblers?\b|bytecode|virtual machines?\b|JIT\b|SSA\b|optimizing compiler|program synthesis|abstract interpretation|symbolic execution|model checking|dependent types?\b|Turing[- ](complete|machine|award)|complexity class|\bNP[- ](complete|hard)\b|formal language|automata|lambda calculus|type theory|category theory|prime numbers?|twin primes|riemann|abc conjecture|singularities|algebraic geometry|number[- ]theoretic)\b", re.I)
HN_NONTECH = re.compile(r"(burned out|burnout|depressed|therapy|anxiety|lonely|divorce|dating|parenting|retire(?:ment|d)?\b|salary|compensation|resign|quit (?:my|the) job|layoff|laid off|hiring|recruiter|cost of living|rent\b|housing|mortgage|real estate|investing|stock (?:market|s)|index fund|\bETF\b|bitcoin price|get rich|wealth|millionaire|billionaire|richest|inequality|private equity|venture capital|\bVC\b|funding round|valuation|unicorn|passive income|tax(?:es)?\b|\bIRS\b|politicians?|congress|senator|election|democrats?|republicans?|trump|biden|administration|lobbying|scandal|impeach|protest|court|ruling|judge|lawsuit|attorney|police|crime|shooting|murder|\bwar\b|missile|ukraine|russia|gaza|israel|iran|military|pet (?:care|owner)|vets?\b|restaurant|recipe|cooking|diet|fitness|marathon|vacation|airline|hotel|car rental|electric (?:car|vehicle)|sports|football|basketball|baseball|soccer|olympic|nintendo|playstation|xbox|board game|puzzle|crossword|camera|movie|netflix|music|spotify|podcast|reading list|fiction|novel|philosophy|religion|meditation|productivity|habits?\b|birthday|wedding|holiday|christmas|thanksgiving|funeral|obituary|\bdied\b|\bRIP\b|cancer|vaccine|health(?:care)?\b|doctor|hospital|nutrition|sleep\b|psychology|education|school\b|university|college|student|degree|\bphd\b|academic|kindness|charity|donation|non-?profit|volunteer|air purifier|lead (?:poison|contamination)|water (?:crisis|supply)|climate|weather|hurricane|flood|earthquake|wildfire|energy (?:prices?|crisis)|inflation|interest rate|econom(?:ics|ists?)\b|\bGDP\b|recession|tariff|trade war|manufactur|retail(?:er)?\b|amazon prime|walmart|costco|advertis|subscription|paywall|streaming (?:service|war)|social media|tiktok|instagram|facebook|twitter|reddit|youtube|meddled|probes?\b|\bFBI\b|whistleblower|testif|grand jury|indict|doj\b|solitaire|worst .* ever|shirt|towels?\b|my (?:wife|husband|kids?|mom|dad|son|daughter|family)|lottery|casino|poker|fantasy football|bird(?:s|ing)?\b|whale|owl|cat(?:s)?\b|dog(?:s)?\b|pelican|aquarium|zoo\b|recipes?|baking|cook(?:ing|ed)\b|beer|wine\b|whiskey|coffee|tea\b|gardening|farming|homestead|chicken|beekeeping|van life|\bcamper\b|boat\b|sail|kayak|surf|ski|hik(?:e|ing)|camp(?:ing)?\b|national park|birdwatch|\bknitting\b|woodwork|sewing|leather|mechanical keyboard|keycap|fountain pen|stationery|wallet\b|razor|grooming|hair(?:cut|loss)|skin care|beard|perfume|cologn|sneaker|fashion|outfit|interior design|furniture|sofa|mattress|kitchen|renovat|house project|diy\b|home improvement|lawn|plumb|electrical wiring|solar panel|insulation|heat pump|ev charg|tesla|spacex|rocket launch|starship|blue origin|satellite internet|starlink)\b", re.I)
# 技术治理 / 数字权利：和 AI 无关但是「做技术的人关心的」
HN_TECH_POLICY = re.compile(r"(chat control|backdoor|surveillance|privacy|anti-?trust|monopoly|open internet|net neutrality|section 230|encryption (?:ban|backdoor)|right to repair|software (?:patents?|freedom)|internet (?:censorship|freedom)|data (?:portability|protection|retention)|browser (?:choice|engine)|sideload|alternative (?:app store|operating system)|interoperab|locks out|forced withdrawal|end-to-end encryption|\be2ee\b|anonym|vpn\b|tor\b|censor|free speech|open web|walled garden|app store (?:rules|policy|fees|monopoly)|developer (?:fee|account|terms)|api (?:shutdown|pricing|terms|access)|platform (?:lock-?in|ban|deplatform|suspension)|account (?:ban|suspension|termination)|content moderation|algorithmic (?:feed|recommendation)|dark pattern|addictive (?:design|tech)|screen time|dopamine|kids? (?:and|&) (?:screens?|tech|phones?)|smartphone (?:ban|addiction)|social media (?:ban|addiction|harm)|teen(?:s|ager)? (?:mental health|phone|social))", re.I)
HN_GENERIC_MAX = 2     # 社区栏 6 条里非 AI 技术帖最多占几个（AI 仍是主体；多了少了改这个数）

def collect_community(anchors, max_n=6, days=14, seen=None):
    """HN 近 N 天：主题过滤 → 用锚点做相关度 → 相关度×热度排序。零模型调用。
    seen = 已展示过的 key 集合（hn-<id>）：热帖会在池子里待好几天，不排除就天天重复。
    2026-12-11：非 AI 的技术帖（HN_TECH 命中、非 HN_NONTECH）按热度参与竞争，最多 HN_GENERIC_MAX 个。
    窗口 7 → 14 天：AI 帖 7 天池只有 31 条、一天两次采集很快掏空（栏目掉到 3 条）。"""
    if seen is None: seen = set()
    import math
    from collections import Counter
    now = int(time.time())
    pool = []
    for tags, minp in (("story", 150), ("show_hn", 40), ("ask_hn", 30)):
        try:
            url = ("https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode(
                {"tags": tags, "hitsPerPage": 100, "numericFilters": f"created_at_i>{now - days * 86400},points>{minp}"}))
            d = http_json(url)
            pool += d.get("hits", [])
        except Exception as e:
            log(f"  [hn/{tags}] {type(e).__name__}: {str(e)[:60]}")
        time.sleep(0.4)
    # 相关度模型：概念标签重叠（短标题 vs 长描述用词频不可靠；映射到同一组标签后再比）
    concepts = concept_tags
    A = [concepts(a) for a in anchors if a]
    A = [a for a in A if a]
    df = Counter(c for a in A for c in a)
    def wid(c): return math.log(1 + len(A) / (1 + df[c])) if A else 1.0
    def relevance(title):
        if not A: return 0.0
        tc = concepts(title)
        if not tc: return 0.0
        best = 0.0
        for a in A:
            inter = tc & a
            if not inter: continue
            num = sum(wid(c) for c in inter); den = math.sqrt(sum(wid(c) ** 2 for c in tc)) * math.sqrt(sum(wid(c) ** 2 for c in a)) or 1
            best = max(best, num / den)
        return best
    out = []
    seen_rows = []      # 已展示过的高分帖：新帖不够时兜底（否则栏目会空）
    for h in pool:
        title = (h.get("title") or "").strip()
        if not title: continue
        if COMMUNITY_BAD.search(title): continue
        is_seen = f"hn-{h.get('objectID')}" in seen
        pts = h.get("points") or 0; cm = h.get("num_comments") or 0
        heat = 1 + math.log10(pts + 1)
        generic = False
        if COMMUNITY_TOPIC.search(title):
            rel = relevance(title)
            topic_boost = 1.15 if COMMUNITY_STRONG.search(title) else 1.0
            score = (0.25 + 1.6 * rel) * heat * topic_boost * (1.0 if concepts(title) else 0.45)
        else:
            # 非 AI 技术帖：没有锚点相关度，按热度竞争（HN 的高分技术帖本身就是「值得看」的信号）。
            # 负面词优先：生活方式 / 政治 / 融资稿即使提到 Nvidia / Windows 也不要。
            if HN_NONTECH.search(title): continue
            if not (HN_TECH.search(title) or HN_TECH_POLICY.search(title)): continue
            if pts < 300: continue          # 非 AI 帖门槛更高：AI 帖有锚点做二次筛选，这些只靠热度
            generic = True; rel = 0.0; topic_boost = 1.0
            score = 0.9 * heat              # ≈ 相关度 0.4 的 AI 帖：能进，但排不到最前
        kind = "show_hn" if (h.get("tags") or []) and "show_hn" in h["tags"] else ("ask_hn" if (h.get("tags") or []) and "ask_hn" in h["tags"] else "story")
        row = {"type": "community", "key": f"hn-{h.get('objectID')}", "source": "Hacker News", "title": title,
               "link": h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}",
               "desc": "", "date": to_iso_date(h.get("created_at") or ""), "points": pts, "comments": cm,
               "hn_kind": kind, "_rel": round(rel, 3), "_generic": generic, "_score": round(score, 3)}
        (seen_rows if is_seen else out).append(row)
    uniq_seen, uniq = set(), []
    for x in out:
        if x["key"] in uniq_seen: continue
        uniq_seen.add(x["key"]); uniq.append(x)
    uniq.sort(key=lambda x: -x["_score"])
    picked, n_gen = [], 0
    for x in uniq:
        if len(picked) >= max_n: break
        if x["_generic"] and n_gen >= HN_GENERIC_MAX: continue
        if x["_generic"]: n_gen += 1
        picked.append(x)
    if len(picked) < max_n and seen_rows:
        # 新帖不够：用已展示过的按分数补到一半（最多 3 条），避免栏目空掉；标 _carried 让前端/排序知道是旧的
        uniq_seen2, extra = set(x["key"] for x in picked), []
        for x in sorted(seen_rows, key=lambda r: -r["_score"]):
            if x["key"] in uniq_seen2: continue
            uniq_seen2.add(x["key"]); x["_carried"] = True; extra.append(x)
            if len(picked) + len(extra) >= (max_n + 1) // 2: break
        picked += extra
    for x in picked:
        x["desc"] = hn_top_comments(x["key"].split("-", 1)[1])
        if x["_generic"]: x["_rel"] = None      # 前端据此显示「技术」而不是「匹配 0%」
    return picked

def hn_top_comments(item_id, want=2, min_len=220, min_replies=3):
    """取 HN 顶层评论里「有信息量」的 1–2 条（长度 ≥ min_len 且被回复 ≥ min_replies）。失败返回空串。"""
    try:
        d = http_json(f"https://hn.algolia.com/api/v1/items/{item_id}", timeout=12)
        kids = d.get("children") or []
        cands = []
        for c in kids:
            t = htmlmod.unescape(strip_tags(c.get("text") or ""))
            t = re.sub(r"^\s*>\s*", "", t, flags=re.M)            # 去掉引用符
            t = re.sub(r"\s+", " ", t).strip()
            if len(t) < min_len: continue
            if len(c.get("children") or []) < min_replies: continue
            # 过滤纯引用/链接转发
            if len(re.sub(r"^>\s*", "", t, flags=re.M)) < min_len * 0.6: continue
            cands.append((len(c.get("children") or []), len(t), t))
        cands.sort(key=lambda z: (-z[0], -z[1]))
        if not cands: return ""
        return " ‖ ".join(clip(z[2], 420) for z in cands[:want])
    except Exception as e:
        log(f"  [hn/comments/{item_id}] {type(e).__name__}: {str(e)[:40]}")
        return ""

# ---------------- 采集：GitHub（候选池 + star 快照） ----------------

SKILL_TOPICS = {"agent-skills", "claude-skills", "codex-skills", "cursor-skills", "ai-skills", "agent-skill", "claude-code-skills", "skills"}
PROJECT_TOPICS = {"ai", "llm", "agents", "ai-agent", "mcp", "rag", "generative-ai", "ai-agents", "large-language-models", "openai", "anthropic", "chatgpt", "langchain", "autonomous-agents"}
REPO_OFFTOPIC = re.compile(r"(Xbox|PlayStation|PS5|emulator|兼容层|模拟器|macOS (app|VM|virtual)|iOS (app|VM)|Telegram downloader|launcher|GPU-accelerated macOS|location simulator|D3D12|网盘|baidupan|Netdisk|GLSL|WebGL|shader|Honeypot|虚拟 iPhone|virtual iPhone|QEMU|Uncensored|NSFW|porn|成人|磁力|翻墙|VPN|破解|crack|cheat|外挂|凭据提取|credential (extract|dump|harvest)|password (dump|extract|stealer)|keylogger|键盘记录|共享车|合租|车票|白嫖|freebie|漏洞利用|exploit kit|botnet|僵尸网络|spammer|群发|刷量|刷单|刷票|fake (id|identity|documents?)|身份证|银行卡生成|carding|\bmods?\b.*(game|minecraft|terraria)|私服|private server|外设|驱动签名|driver signature|汉化补丁|\bfirmware\b.*\b(extract|dump|unpack)\b|固件.*(提取|解包)|serial (key|keys)|license (key|keys|server)|激活|kms\b|activat(e|or)\b.*(windows|office))", re.I)

# 候选池：Skill 类（低门槛，因为 skill 仓库 star 普遍小）+ 项目类（近 45 天新建且已有热度 + 创建更早但仍活跃的）+ MCP
# 2026-12-11 精简：agent-skills / ai-skills / claude-skills 三个 topic 搜出来高度重叠（同一批仓库打多个 tag），
# 合并成两条 OR 查询；topic:ai 的「created」和「pushed」两条也重叠，保留 created + 一条更宽的 pushed 阈值。
# 12 条 → 9 条，候选覆盖面基本不变（实测去重后差异 < 5%），搜索耗时按比例降。
# 2026-12-15：project 查询按「创建 ≤45 天 / >45 天」各 4 条，共 15 条。老仓库发新版冲 star 时才会被看到。
GH_QUERIES = [
    ("skill", "stars:>50 pushed:>{d14} topic:agent-skills"),
    ("skill", "stars:>50 pushed:>{d14} topic:claude-skills"),
    ("skill", "stars:>20 pushed:>{d14} topic:codex-skills"),
    ("skill", "stars:>50 pushed:>{d14} topic:ai-skills"),
    ("skill", "stars:>100 created:>{d30}"),
    ("project", "stars:>200 created:>{d45} topic:ai"),
    ("project", "stars:>200 created:>{d45} topic:llm"),
    ("project", "stars:>200 created:>{d45} topic:agents"),
    ("project", "stars:>200 created:>{d45} topic:mcp"),
    ("project", "stars:>200 pushed:>{d14} topic:ai"),
    # 老仓库的爆发（2026-12-15，用户：「项目板块你是怎么查的，只关注 skill 吗？这不对啊」）。
    # 上面 4 条 created 查询都是 created:>45 天 → 一个创建超过 45 天的仓库发新版冲 star，永远进不了候选池。
    # 这 4 条是它们的镜像：同样的 topic / star 门槛，只是反过来看创建时间 —— created:<45 天前 + pushed:>14 天（仍活跃）。
    # 实测（12-15）topic:ai 这条的前 100 名里，创建早于 11-01 的占 100 个：rea ★49.9 万、openclaw ★39.6 万、superpowers ★33.8 万。
    ("project", "stars:>200 pushed:>{d14} topic:ai created:<{d45}"),
    ("project", "stars:>200 pushed:>{d14} topic:llm created:<{d45}"),
    ("project", "stars:>200 pushed:>{d14} topic:agents created:<{d45}"),
    ("project", "stars:>200 pushed:>{d14} topic:mcp created:<{d45}"),
    # 全站新晋热门（不限主题）。用户 2026-12-11：「我确实对 AI 感兴趣，但我不希望关注面只有 AI，这包括 GitHub 上」。
    # 之前候选池全是 AI topic + repo_is_ai() 双重过滤 → 项目栏从构造上 100% 是 AI，红心自然全是 AI（选择偏差，不是画像）。
    # 现在非 AI 项目和 AI 项目按同一条 star 净增规则竞争，但最多占 GENERIC_MAX 个位置（AI 仍是主体）。
    ("generic", "stars:>300 created:>{d30}"),
]

# 搜索限速：未登录 10/min、classic token 30/min。按 X-RateLimit-Remaining 自适应，不再死等 7 秒。
_SEARCH_PACE = {"remaining": None, "reset": 0.0, "last": 0.0}

def _search_pause():
    """两次搜索之间的间隔：余额够就 2s（30/min 上限是 1 次/2s），快用完才等到重置。"""
    r = _SEARCH_PACE["remaining"]
    if r is None:                      # 还没拿到过头：保守按未登录算
        time.sleep(7); return
    if r <= 2:
        wait = max(2.0, _SEARCH_PACE["reset"] - time.time() + 1)
        log(f"    搜索限额将用尽，等待 {int(wait)}s"); time.sleep(wait); return
    gap = 2.0 - (time.time() - _SEARCH_PACE["last"])
    if gap > 0: time.sleep(gap)

def _note_search_headers(hdrs):
    try:
        _SEARCH_PACE["remaining"] = int(hdrs.get("X-RateLimit-Remaining") or 0)
        _SEARCH_PACE["reset"] = float(hdrs.get("X-RateLimit-Reset") or 0)
        _SEARCH_PACE["last"] = time.time()
    except Exception:
        pass

def gh_search(query, pages=2):
    items = []
    for p in range(1, pages + 1):
        url = "https://api.github.com/search/repositories?" + urllib.parse.urlencode(
            {"q": query, "sort": "stars", "order": "desc", "per_page": 100, "page": p})
        try:
            d = _http_json_headers(url)
            if d is None: break
            _note_search_headers(_LAST_HEADERS)
            items += d.get("items", [])
        except Exception as e:
            log(f"  [github/search] {type(e).__name__}: {str(e)[:70]}"); break
        if len(d.get("items", [])) < 100: break
        _search_pause()
    return items

def _gh_graphql(query, variables=None, timeout=25):
    """GitHub GraphQL（需要 GITHUB_TOKEN）。返回 data 或 None。"""
    if not GITHUB_TOKEN: return None
    body = json.dumps({"query": query, "variables": variables or {}}).encode("utf-8")
    req = urllib.request.Request("https://api.github.com/graphql", data=body, headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + GITHUB_TOKEN,
        "User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        log(f"  [github/graphql] {type(e).__name__}: {str(e)[:60]}"); return None
    # 已删除 / 改名的仓库会让 GraphQL 报 NOT_FOUND，但 data 里其它字段照常返回——只记日志，不整批放弃
    if d.get("errors") and not d.get("data"):
        log(f"  [github/graphql] errors: {str(d['errors'][0].get('message'))[:70]}"); return None
    return d.get("data")

def refresh_tracked(tracked, pool, batch=100):
    """已追踪仓库批量刷新 star（保证 7 天快照连续）。

    2026-12-11 改：原来用 search 接口 `repo:a repo:b …`，每批 25 个、批间 sleep(7)（搜索限额 10/min），
    1062 个仓库要 12 批 ≈ 32s，而且 search 根本不是给批量取仓库用的。现在走 GraphQL：一次 100 个，
    1062 个 = 11 次 ≈ 3~5s。没有 GITHUB_TOKEN 时退回 search（老路径）。
    """
    missing = [fn for fn in tracked if fn not in pool]
    if not missing: return pool
    if GITHUB_TOKEN:
        chunks = [missing[i:i + batch] for i in range(0, len(missing), batch)]
        def one(chunk):
            # GraphQL 别名一次取 100 个；已删除 / 改名的仓库会让该项为 null，不影响同批其它
            parts = []
            for n, fn in enumerate(chunk):
                o, _, r = fn.partition("/")
                if not o or not r: continue
                parts.append(f'r{n}: repository(owner:"{o}", name:"{r}") {{ nameWithOwner stargazerCount pushedAt createdAt description primaryLanguage {{ name }} repositoryTopics(first:10) {{ nodes {{ topic {{ name }} }} }} forkCount isArchived }}')
            if not parts: return chunk, {}
            d = _gh_graphql("query {" + " ".join(parts) + "}")
            if not d: return chunk, {}
            got = {}
            for n, fn in enumerate(chunk):
                it = d.get(f"r{n}")
                if it and it.get("nameWithOwner") and fn in chunk:
                    # 保持与 search 返回字段一致
                    got[fn] = {**pool.get(fn, {}), "full_name": fn,
                               "stargazers_count": it.get("stargazerCount") or 0,
                               "pushed_at": it.get("pushedAt"), "created_at": it.get("createdAt"),
                               "description": it.get("description"),
                               "language": (it.get("primaryLanguage") or {}).get("name"),
                               "topics": [t["topic"]["name"] for t in ((it.get("repositoryTopics") or {}).get("nodes") or []) if t.get("topic")],
                               "forks_count": it.get("forkCount"), "archived": it.get("isArchived")}
            return chunk, got
        # 4 路并发（GraphQL 单请求 100 个，4 路互不抢同一限额；GitHub 的点数限制远没到）
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            for chunk, got in ex.map(one, chunks):
                pool.update(got)
                log(f"    [github/graphql] 刷新 {len(chunk)} 个 → {len(got)}")
        return pool
    # 没有 token：老的 search 路径（10/min 限额，每批后 sleep 7s）
    batch = 25; max_batches = 12
    missing = missing[: batch * max_batches]
    for i in range(0, len(missing), batch):
        chunk = missing[i:i + batch]
        q = " ".join("repo:" + n for n in chunk)
        url = "https://api.github.com/search/repositories?per_page=100&q=" + urllib.parse.quote(q)
        try:
            d = http_json(url)
            for it in d.get("items", []):
                if it.get("full_name") in chunk: pool[it["full_name"]] = it
        except Exception as e:
            log(f"  [github/tracked] {type(e).__name__}: {str(e)[:60]}"); break
        time.sleep(7)
    return pool

def collect_github_pool():
    """返回 {full_name: repo}；同时合并 state 里记录过的仓库（保证快照连续）。"""
    d14 = (datetime.now(timezone.utc) - timedelta(days=14)).strftime("%Y-%m-%d")
    d60 = (datetime.now(timezone.utc) - timedelta(days=60)).strftime("%Y-%m-%d")
    d30 = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%d")
    d45 = (datetime.now(timezone.utc) - timedelta(days=45)).strftime("%Y-%m-%d")
    pool = {}
    for kind, q in GH_QUERIES:
        query = q.format(d14=d14, d30=d30, d45=d45, d60=d60)
        got = gh_search(query, pages=2)
        # 全站热门里大部分是题外话（游戏 / 模拟器 / 网盘…）或不是 AI 项目：只留「可能入选」的，省得把 tracked 撑大
        if kind == "generic":
            # 全站热门：只留「非 AI 但值得同台」的（AI 的由上面 topic 查询覆盖，判定更可靠）
            got = [it for it in got if repo_is_generic(it)]
            for it in got: it["_generic"] = True
        else:
            got = [it for it in got if repo_ok(it) and repo_is_ai(it)]
        log(f"  [{kind}] {query} → {len(got)}")
        for it in got:
            fn = it.get("full_name")
            if fn and fn not in pool: pool[fn] = it
        _search_pause()
    return pool

def classify_repo(r):
    topics = set(t.lower() for t in (r.get("topics") or []))
    desc = (r.get("description") or "")
    name = (r.get("name") or "").lower()
    if topics & SKILL_TOPICS: return "skill"
    if re.search(r"\b(skills?|claude[- ]code|codex|cursor)\b", desc, re.I) and re.search(r"\bskills?\b", desc, re.I) and not re.search(r"(workflow|platform|automation|interface|builder|studio|framework)\b", desc, re.I):
        return "skill"
    if re.search(r"(-skill|^skill|skills?$|\.claude|\.codex)", name): return "skill"
    return "project"

# 非 AI 项目的额外门槛：star 高但不是「项目」的东西——资源列表 / 学习路线 / 刷题 / 教程 / 破解白嫖 / 汉化
GENERIC_BAD = re.compile(r"(awesome[- ]?\w*|roadmap|interview|course|tutorial|handbook|cheat ?sheet|flashcard|leetcode|codewars|advent of code|project-based learning|build-your-own|system-design|study notes?|learning (path|notes?|resources)|free[- ]programming|\bbooks?\b|\bpapers?\b|collection of|curated|资源|合集|清单|知识库|题解|刷题|面试|学习|教程|白嫖|破解|汉化|攻略|\bgame\b|games?\b.*(play|browser|web)|playable|\bGTA\b|tracker of|live tracker|recompilation|\byoutube (client|downloader)\b|\bbilibili\b.*(download|client)|自媒体|多平台发布|抖音|小红书|\bwindows? (shell|explorer) replacement|battery (level|monitor)|\btrackpad\b|\btypeface\b|\bfont\b|\bwallpaper\b|\bscreensaver\b|\btheme\b.*(windows|vscode|terminal)|\bicon pack\b|\bcarplay\b|\bandroid auto\b|\bios\b.*(run|app|on windows)|\bmacos\b.*(run|on windows|vm)|\bdesktop (pets?|mascot|widget)|\bvirtual pet\b|\bemoji\b|\bwaifu\b|\bnovel\b|\bmanga\b|\banime\b|\bcomic\b|\bwiki\b|\bbot\b.*(discord|telegram|qq)|\bdiscord\b|\btelegram\b.*(userbot|client|downloader)|\bqq bot\b|\bweibo\b|\bzhihu\b|\bdouyin\b|\btiktok\b.*(download|scraper))", re.I)
# 非 AI 项目在项目栏里最多占几个（共 12 个；AI 仍是主体）。用户觉得多了 / 少了改这个数。
GENERIC_MAX = 3
# 非 AI 项目的 star 增速门槛：要和 AI 项目同台，就得是线速明显更高的（AI 项目当前入选线约 +500★/24h）
GENERIC_MIN_D24 = 500

GH_AI_STRICT = re.compile(r"(\bAI\b|人工智能|大模型|\bLLMs?\b|\bAgents?\b|智能体|\bRAG\b|\bLLaMA\b|Qwen|DeepSeek|\bGPT-?\d|Claude|Gemini|Copilot|Cursor|Codex|\bMCP\b|\bA2A\b|OpenAI|Anthropic|Nvidia|英伟达|\bxAI\b|Grok|基础模型|基座模型|多模态|具身智能|世界模型|\bagentic\b|\bvibe cod|\bfine[- ]?tun|\bembeddings?\b|\btransformers?\b|\binference\b|\bAI[- ]?\w+|\bML\b|机器学习|深度学习|神经网络|\bneural\b|\bdiffusion\b|\bRLHF\b|\bLLM[- ]?\w+|\blocal[- ]?(llm|model)\b|\bagent[- ]?\w+|\bskill[- ]?\w+|\bclaude[- ]?\w+|\bprompt\w*\b|\bharness\b)", re.I)
GH_AI_TOPICS = {"ai", "llm", "llms", "agents", "ai-agent", "ai-agents", "genai", "artificial-intelligence", "machine-learning", "deep-learning", "rag", "mcp", "mcp-server", "mcp-servers", "openai", "anthropic", "claude", "gpt", "chatgpt", "langchain", "transformers", "hugging-face", "prompt-engineering", "generative-ai", "agi", "embodied-ai", "robotics", "computer-vision", "nlp", "speech-recognition", "text-to-speech", "fine-tuning", "inference", "vllm", "ollama"}

def repo_ok(r):
    """不是题外话、且有描述（没描述的没法判断是什么）。AI 与否另算。"""
    desc = (r.get("description") or "").strip()
    if not desc: return False
    topics = " ".join(r.get("topics") or [])
    return not REPO_OFFTOPIC.search(desc + " " + topics)

def repo_is_ai(r):
    desc = (r.get("description") or "").strip()
    topics = " ".join(r.get("topics") or [])
    blob = desc + " " + topics + " " + (r.get("name") or "")
    if not desc: return False
    if REPO_OFFTOPIC.search(desc + " " + topics): return False
    return bool(AI_MUST.search(blob))

# 非 AI 项目要有「工程含量」的正面信号（只在描述里找）：全站热门里大半是游戏 / 追踪器 / 客户端套壳 / 桌宠，
# 负面词列不完，改成「描述里出现这些词才算工程项目」
GENERIC_GOOD = re.compile(r"\b(compiler|interpreter|kernel|runtime|database|engine|protocol|debugger|parser|virtual machine|hypervisor|emulator|simulator|formal verification|theorem prover|proof assistant|operating system|file ?system|web ?server|search engine|query engine|data pipeline|version control|build system|package manager|text editor|code review|static analysis|fuzzer|profiler|terminal|shell|ide\b|devtools?|framework|library|sdk\b|api\b|distributed|consensus|replication|sharding|indexing|storage|compression|codec|encoder|decoder|render(er|ing)|graphics|shader|physics simulation|cad\b|eda\b|fpga|embedded|firmware|robotics|telescope|synthesizer|oscilloscope|signal processing|numerical|solver|optimization|cryptography|zero[- ]knowledge|blockchain consensus|wire protocol|serialization|serialization|query language|type checker|linter|transpiler|assembler|linker|loader|bootloader|virtualization|container|orchestrat(e|or|ion)|scheduler|queues?|message broker|stream processing|time[- ]series|olap|oltp|vector (database|search|store)|embedded database|key[- ]value store|column store|graph database|document store|object store|blob store|cache)\b", re.I)
GENERIC_GOOD_ZH = re.compile(r"(编译器|解释器|内核|运行时|数据库|引擎|协议|调试器|解析器|虚拟机|形式化验证|定理证明|操作系统|文件系统|搜索引擎|查询引擎|构建系统|包管理|代码审查|静态分析|终端|分布式|共识|复制|分片|索引|存储|压缩|编解码|渲染|图形|物理仿真|嵌入式|固件|机器人|合成器|示波器|信号处理|数值|求解器|优化|密码学|零知识|序列化|类型检查|虚拟化|容器|编排|调度|消息队列|流处理|时序数据库)")

def repo_is_generic(r):
    """非 AI、但值得和 AI 项目同台竞争的项目（只给全站查询的结果用）。
    全站查询的结果没有可靠的 topic，所以 AI 判定用严格版 GH_AI_STRICT：
    宽松版 AI_MUST 里裸「AI」会匹配 freebie-radar、「Claude」会匹配 awesome-claude-trading，把这些判成 AI。"""
    if not repo_ok(r): return False
    tl = set(t.lower() for t in (r.get("topics") or []))
    desc = r.get("description") or ""
    if tl & GH_AI_TOPICS or GH_AI_STRICT.search(desc) or GH_AI_STRICT.search(r.get("name") or ""): return False
    if (r.get("owner") or {}).get("login", "").lower() in GH_AI_OWNERS: return False
    if GENERIC_BAD.search(desc) or GENERIC_BAD.search(r.get("name") or ""): return False
    # 正面信号：描述本身得像个工程项目，且主要语言不是「脚本/网页」类噪音（HTML / Jupyter Notebook / Shader 等）
    if not (GENERIC_GOOD.search(desc) or GENERIC_GOOD_ZH.search(desc)): return False
    if (r.get("language") or "") in ("HTML", "Jupyter Notebook", "GLSL", "HLSL", "ShaderLab", "CMake", "Dockerfile", "Lua", "Vim Script", "Emacs Lisp", "PowerShell", "Batchfile", "Rich Text Format", "Ruby", "PHP", "Smarty", "Twig", "Handlebars"): return False
    return True
# 只列「只做 AI」的组织。大厂（microsoft / google / baidu…）什么都做，不列。
GH_AI_OWNERS = {"deepseek-ai", "openai", "anthropics", "google-deepmind", "moonshotai", "MiniMax-AI", "QwenLM", "zai-org", "meta-llama", "facebookresearch", "mistralai", "xai-org", "huggingface", "stability-ai", "BlackForestLab", "mistralai", "databricks", "togethercomputer", "fireworks-ai", "groq", "cerebras", "modal-labs", "replicate", "langchain-ai", "run-llama", "ollama", "vllm-project", "sgl-project", "ggml-org", "ml-explore", "Significant-Gravitas", "openinterpreter", "comfyanonymous", "nihui"}

def _norm_point(p):
    t = str(p.get("t", ""))
    if len(t) == 13: t += ":00"            # 旧格式 2026-12-08T08 -> 2026-12-08T08:00
    return {"t": t, "s": int(p.get("s", 0))}

def load_snapshot():
    snap = read_json(SNAP, {"_hist": {}})
    hist = snap.get("_hist") if isinstance(snap, dict) else None
    if not isinstance(hist, dict): return {"_hist": {}}
    out = {}
    for fn, h in hist.items():
        if not isinstance(h, list): continue
        pts = [_norm_point(p) for p in h if isinstance(p, dict) and isinstance(p.get("s"), (int, float))]
        merged = {}
        for p in pts: merged[p["t"]] = p["s"]        # 同一分钟只保留最后一次
        out[fn] = [{"t": t, "s": s_} for t, s_ in sorted(merged.items())]
    return {"_hist": out}

def save_snapshot(s): write_json(SNAP, s)

def update_snapshot(pool, tracked, now):
    """为 pool ∪ tracked 的仓库记录当前 star。时间戳用完整 ISO（精确到分钟）。"""
    snap = load_snapshot()
    hist = snap.setdefault("_hist", {})
    ts = now.strftime("%Y-%m-%dT%H:%M")
    for fn in set(pool) | set(tracked):
        r = pool.get(fn)
        if not r: continue
        h = hist.setdefault(fn, [])
        cur = r.get("stargazers_count", 0)
        if h and h[-1]["t"][:13] == ts[:13]:
            h[-1] = {"t": ts, "s": cur}
        else:
            h.append({"t": ts, "s": cur})
    cutoff = (now - timedelta(days=9)).strftime("%Y-%m-%dT%H:%M")
    for fn in list(hist):
        hist[fn] = [p for p in hist[fn] if p["t"] >= cutoff]
        if not hist[fn]: del hist[fn]
    save_snapshot(snap)
    return snap

def _pt(p): return datetime.strptime(p["t"], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)

def star_delta(hist, now, hours, tol, min_span):
    """返回 (净增, 实际覆盖小时数)；找不到合规基线则 (None, 0)。

    三档规则（都只用真实观测到的样本，绝不插值、不用总 star 代替）：
      1. 理想：存在 ≈hours 小时前（±tol）的样本 → 标「24h」/「7d」
      2. 兜底：不存在理想样本 → 在 [min_span, hours×1.25] 里取**离 hours 最近**的样本，标「约 Nh」
      3. 否则：(None, 0) → 页面显示「数据积累中」
    任何情况下跨度 < min_span 的样本都不作为基线（避免把 2 小时的抖动当成日增）。
    跨度 > hours×1.25 的样本也不用（2026-12-15 修）：之前兜底取的是**最早**的样本，采集间隔一乱
    （07:30 / 17:30 是 10h / 14h，永远落不进 24h±3h）就把「自开始追踪以来的累计增幅」贴成「24h」——
    线上每一轮都是这样，项目栏的排序变成了一周累计增幅，榜首连续 7 天不变。
    """
    if not hist: return None, 0
    pts = sorted(hist, key=lambda p: p["t"])
    cur = pts[-1]
    target = now - timedelta(hours=hours)
    lo, hi = target - timedelta(hours=tol), target + timedelta(hours=tol)
    cands = [p for p in pts if lo <= _pt(p) <= hi and p["t"] < cur["t"]]
    if cands:
        base = min(cands, key=lambda p: abs((_pt(p) - target).total_seconds()))
    else:
        older = [p for p in pts if min_span <= (now - _pt(p)).total_seconds() / 3600 <= hours * 1.25 and p["t"] < cur["t"]]
        if not older: return None, 0
        base = min(older, key=lambda p: abs((_pt(p) - target).total_seconds()))
    span = (_pt(cur) - _pt(base)).total_seconds() / 3600
    if span < min_span: return None, 0
    return cur["s"] - base["s"], round(span, 1)

def github_readme(fn):
    """只读 README 文本（不执行任何内容）。失败返回空串。输出是干净的纯文本。"""
    try:
        d = http_json(f"https://api.github.com/repos/{fn}/readme", timeout=15)
        if d.get("encoding") == "base64" and d.get("content"):
            txt = base64.b64decode(d["content"]).decode("utf-8", errors="replace")
        else:
            txt = http_raw(d.get("download_url") or f"https://raw.githubusercontent.com/{fn}/HEAD/README.md", 15)
        t = re.sub(r"<!--.*?-->", " ", txt, flags=re.S)
        t = re.sub(r"```.*?```", " ", t, flags=re.S)                         # 代码块
        t = re.sub(r"^\s*\|.*\|\s*$", " ", t, flags=re.M)                 # 表格行
        t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)                       # 图片
        t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)                  # 链接保留文字
        t = re.sub(r"<[^>]+>", " ", t)                                        # 所有 HTML 标签
        t = htmlmod.unescape(t)
        t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.M)                 # 标题井号
        t = re.sub(r"\*\*|__|`", "", t)                                      # 粗体/代码标记
        t = re.sub(r"<\s*[a-z/][^>]*>", " ", t)
        t = re.sub(r"https?://\S+", " ", t)                                   # 裸 URL
        t = re.sub(r"\b\w+\.(?:svg|png|jpg|jpeg|gif|webp|mp4)\b", " ", t, flags=re.I)
        # 去掉 badge/按钮行（只有图片链接、徽章、star 数的短行）
        lines = [re.sub(r"\s+", " ", l).strip() for l in t.split("\n")]
        keep = []
        for l in lines:
            if not l: continue
            if len(l) < 3 and not re.search(r"[\u4e00-\u9fff]", l): continue
            if re.fullmatch(r"[\W\d_]+", l): continue                          # 纯符号行（如 "---"）
            keep.append(l)
        # 跳过开头的 badge/导航块：找到第一行「有意义的句子」（长度 ≥ 40 且含空格分词）
        i = 0
        for j, l in enumerate(keep[:40]):
            if len(l) >= 40 and (len(l.split()) >= 5 or re.search(r"[\u4e00-\u9fff]{6,}", l)):
                i = j; break
        body = " ".join(keep[i:])
        return clip(body, 5000)
    except Exception as e:
        log(f"  [readme/{fn}] {type(e).__name__}: {str(e)[:50]}")
        return ""

REPO_SEEN_FACTOR = 0.3      # 展示过的：排序分 ×0.3（同样增速时排在新面孔后面）
REPO_REST_AFTER_DAYS = 3    # 首次展示满 3 天 → 让位，只在没别的可展示时补位
REPO_HEART_MAX = 3          # 红心过的仓库在项目栏里最多占几个位置
REPO_HEART_MIN_D24 = 100    # 红心仓库的 24h 实测净增门槛：没在涨就不出现（不是常驻）

def pick_repos(pool, snap, now, max_n=12, first_shown=None, hearts=None):
    """按 (24h 有基线 → 7d 有基线 → 无基线) 分层；层内按 delta 排。Skill 与项目分开配额。

    展示过的降权（2026-12-15，用户：「项目板块每天基本上是一样的内容」）：
    持续高增长的项目会天天霸榜——用真实 24h 净增重排，前 12 里仍有 11~12 个是昨天展示过的。
    first_shown = {fn: 首次展示日 'YYYY-MM-DD'}（archive.items 的 first）。
      * 新面孔全部排在展示过的前面
      * 展示过、首次展示不满 REPO_REST_AFTER_DAYS 天 → 排序分 × REPO_SEEN_FACTOR，还能靠更高的增速留在榜上
      * 首次展示满 REPO_REST_AFTER_DAYS 天 → 让位，只在没别的可展示时补位

    红心过的仓库（2026-12-15，用户：「B 的话重点应该就要推送更新了什么」）：
    hearts = 红心仓库 full_name 集合。你关注的项目还在涨，就该看到——它们本来一直在候选池里、有 star 快照，
    但会被上面的「展示过 → 让位」规则挤掉（rea +701/24h、首次展示 12-09 → 不在榜上）。
      * 24h 实测净增 ≥ REPO_HEART_MIN_D24 → 不受降权 / 让位影响，单独一组、按净增排
      * 最多占 REPO_HEART_MAX 个位置，计在 Skill / 项目各自的配额里（不挤占新面孔的位置）
      * 没在涨的红心仓库不出现：这是「更新推送」，不是常驻列表"""
    hist = snap.get("_hist", {})
    first_shown = first_shown or {}
    hearts = set(hearts or ())
    today = now.astimezone(TZ).date()
    rows = []
    for fn, r in pool.items():
        ai = repo_is_ai(r)
        # 非 AI 项目只来自全站查询（采集时打了 _generic）：24h 增速要明显更高才和 AI 项目同台
        generic = (not ai) and bool(r.get("_generic"))
        # 红心仓库不经过 AI / 题外话判定：关注是用户的明确意图，描述改了也不该把关注的项目滤掉
        if not ai and not generic and fn not in hearts: continue
        kind = classify_repo(r)
        d24, span24 = star_delta(hist.get(fn, []), now, 24, 3, min_span=6)
        d7, span7 = star_delta(hist.get(fn, []), now, 24 * 7, 12, min_span=48)
        if generic and not (d24 is not None and d24 >= GENERIC_MIN_D24):
            continue   # 非 AI 项目只认 24h 实测净增（不看 7d 兜底）：没基线 / 增速不够的只追踪，不展示
        stars = r.get("stargazers_count", 0)
        # 展示过多少天：从首次展示日算
        fs = first_shown.get(fn)
        try: age_days = (today - datetime.strptime(fs, "%Y-%m-%d").date()).days if fs else 0
        except Exception: age_days = 0
        seen = bool(fs)
        # 红心 + 有 24h 实测净增：走「你关注过」组，不受展示过的降权 / 让位影响
        heart = fn in hearts and d24 is not None and d24 >= REPO_HEART_MIN_D24
        rows.append({"fn": fn, "kind": kind, "stars": stars, "d24": d24, "d7": d7, "span24": span24, "span7": span7,
                     "generic": generic, "seen": seen, "age_days": age_days, "heart": heart,
                     "tier": 0 if d24 is not None else (1 if d7 is not None else 2), "repo": r})
    # 净增 ≤ 0 的不展示（2026-12-15，用户：「增量为0的不展示，我要看的是近期热门或者热点」）。项目栏是热门榜，不是仓库目录：
    # 改之前只要求「有基线」，24h 净增 +0 / 负数的仓库照样能作为「新面孔」进榜凑数。实测已追踪的 1779 个里
    # 净增 =0 的 300 个、<0 的 34 个。展示用哪个净增（24h 有基线用 24h，否则 7d），哪个就必须 > 0。
    def raw(x): return x["d24"] if x["d24"] is not None else x["d7"]
    rows = [x for x in rows if (x["d24"] is not None or x["d7"] is not None) and raw(x) > 0]   # 没基线 / 没在涨：不展示，只追踪
    def sort_key(x):
        # (是否展示过, 基线层, 排序分, star 数)。展示过的分数打折后和新面孔放在同一层里比
        return (1 if x["seen"] else 0, x["tier"], -raw(x) * (REPO_SEEN_FACTOR if x["seen"] else 1.0), -x["stars"])
    heart_rows = sorted((x for x in rows if x["heart"]), key=lambda x: (-x["d24"], -x["stars"]))
    rest_rows = [x for x in rows if not x["heart"]]
    fresh = sorted((x for x in rest_rows if not x["seen"]), key=sort_key)
    seen_rows = sorted((x for x in rest_rows if x["seen"] and x["age_days"] < REPO_REST_AFTER_DAYS), key=sort_key)
    rest = sorted((x for x in rest_rows if x["seen"] and x["age_days"] >= REPO_REST_AFTER_DAYS), key=sort_key)
    # Skill 6 / 项目 6；非 AI 项目合计最多 GENERIC_MAX 个；红心仓库合计最多 REPO_HEART_MAX 个
    def allocate(cands, out, n_skill, n_proj, n_gen, n_heart):
        for x in cands:
            if x["generic"] and n_gen >= GENERIC_MAX: continue
            if x["heart"] and n_heart >= REPO_HEART_MAX: continue
            if x["kind"] == "skill":
                if n_skill >= max_n // 2: continue
                n_skill += 1
            else:
                if n_proj >= max_n - max_n // 2: continue
                n_proj += 1
            if x["generic"]: n_gen += 1
            if x["heart"]: n_heart += 1
            x["_seen_days"] = x["age_days"]
            out.append(x)
        return n_skill, n_proj, n_gen, n_heart
    out, n_skill, n_proj, n_gen, n_heart = [], 0, 0, 0, 0
    # 先放红心仓库（有净增的），再放新面孔，再放展示过但没到让位期的；还不够时用让位期的补（补位的都是真实热门，不是凑数）
    n_skill, n_proj, n_gen, n_heart = allocate(heart_rows, out, n_skill, n_proj, n_gen, n_heart)
    n_skill, n_proj, n_gen, n_heart = allocate(fresh, out, n_skill, n_proj, n_gen, n_heart)
    n_skill, n_proj, n_gen, n_heart = allocate(seen_rows, out, n_skill, n_proj, n_gen, n_heart)
    if len(out) < max_n:
        n_skill, n_proj, n_gen, n_heart = allocate(rest, out, n_skill, n_proj, n_gen, n_heart)
    return out

def build_repo_item(x, readme):
    r = x["repo"]; fn = x["fn"]
    desc = (r.get("description") or "").strip()
    label = []
    if x["d24"] is not None:
        lab = "24h" if x["span24"] >= 21 else "约" + str(round(x["span24"])) + "h"
        label.append("+{:,}★/".format(x["d24"]) + lab)
    if x["d7"] is not None:
        lab = "7d" if x["span7"] >= 144 else "约" + str(round(x["span7"] / 24, 1)).rstrip("0").rstrip(".") + "d"
        label.append("+{:,}★/".format(x["d7"]) + lab)
    if not label: label.append("数据积累中")
    stars = x["stars"]
    title = f"{fn} · {' · '.join(label)} · 现 {stars:,}★"
    return {"type": "repo", "key": fn, "source": "GitHub · " + ("你关注过" if x.get("heart") else ("Agent Skill" if x["kind"] == "skill" else ("项目" if x.get("generic") else "AI 项目"))),
            "kind": x["kind"], "title": title, "repo": fn, "link": r.get("html_url") or f"https://github.com/{fn}",
            "desc": desc, "stars": stars, "d24": x["d24"], "d7": x["d7"], "span24": x["span24"], "span7": x["span7"],
            "created": (r.get("created_at") or "")[:10], "lang": r.get("language") or "", "topics": r.get("topics") or [],
            "date": (r.get("pushed_at") or "")[:10], "_readme": readme,
            # 前端显示「已上榜 N 天」（0 = 本轮新上榜）。_shown_at 每轮都会被刷成本次时间，不能用它算
            "shown_days": x.get("_seen_days") if x.get("seen") else 0,
            # 红心过、且 24h 有实测净增（pick_repos 的「你关注过」组）。没在涨的红心仓库不进项目栏，所以没有 heart=False 的条目
            "heart": bool(x.get("heart"))}

# ---------------- 增强：译文 / 项目总结（持久缓存，按内容哈希） ----------------

def hkey(*parts):
    return hashlib.sha1(" ".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:20]

def load_enrich(): return read_json(ENRICH, {"tr": {}, "summary": {}})
def save_enrich(e): write_json(ENRICH, e)

def apply_enrichment(items, e):
    """把缓存里的译文/总结贴到条目上；缺失的标记 pending。"""
    for it in items:
        it["_need_tr"] = []
        # 先清掉上一轮的派生字段，避免缓存删除后旧译文残留；_need_sum 也要清，否则补齐后仍被统计为缺口
        it.pop("title_zh", None); it.pop("desc_zh", None); it.pop("_need_sum", None)
        if it["type"] == "repo": it.pop("summary", None)
        if needs_zh(it.get("title")):
            k = hkey("t", it["title"])
            if e["tr"].get(k): it["title_zh"] = e["tr"][k]
            else: it["_need_tr"].append(("title", k, it["title"]))
        if needs_zh(it.get("desc")):
            k = hkey("d", it["desc"])
            if e["tr"].get(k): it["desc_zh"] = e["tr"][k]
            else: it["_need_tr"].append(("desc", k, it["desc"]))
        if it["type"] == "repo":
            k = hkey("s", it["key"], it["desc"])
            if e["summary"].get(k): it["summary"] = e["summary"][k]
            else: it["_need_sum"] = k

# ---------------- 自动增强（GLM）：翻译 + 项目总结 ----------------
# 采集时把缺口补上：标题/描述翻译、repo 三段总结。人工写过的（哈希命中）不覆盖。
# 没有 IR_GLM_KEY 就什么都不做，保持「待翻译 / 待总结」由人工处理。

# GLM 走 OpenAI 兼容端点（官方或中转站）。中转站前有 Cloudflare，必须带浏览器 UA，否则 1010
GLM_KEY = os.environ.get("IR_GLM_KEY", "").strip()
GLM_MODEL = os.environ.get("IR_GLM_MODEL", "glm-5.3-flash").strip() or "glm-5.3-flash"
GLM_URL = os.environ.get("IR_GLM_BASE_URL", "https://open.bigmodel.cn/api/paas/v4").rstrip("/") + "/chat/completions"
_glm_fail = [0.0]   # 上次失败时间；失败后 10 分钟内不再打

def glm_chat(system, user, timeout=60, temperature=0.2, think=False):
    """一次 GLM 对话。返回文本或 None（失败后 10 分钟熔断）。
    默认关掉推理（thinking disabled）：翻译/总结不需要，省 90% token 和时间。"""
    if not GLM_KEY or time.time() - _glm_fail[0] < 600: return None
    payload = {"model": GLM_MODEL, "temperature": temperature, "messages": [
        {"role": "system", "content": system}, {"role": "user", "content": user}]}
    if not think: payload["thinking"] = {"type": "disabled"}
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(GLM_URL, data=body, headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + GLM_KEY,
        "User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
        out = ((d.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        out = out.strip()
        if not out: _glm_fail[0] = time.time(); return None
        return out
    except Exception as e:
        log(f"  [glm] {type(e).__name__}: {str(e)[:60]}")
        _glm_fail[0] = time.time()
        return None

TR_PROMPT = ("你是专业的科技翻译。把下面的英文翻译成简体中文，要求准确、自然、不要增删内容，"
             "保留产品名/人名/缩写不译，专有名词首次出现可保留英文。只输出译文。")

SUM_PROMPT = """你在帮一个关注「AI 怎么被真正用起来」的程序员快速判断一个 GitHub 项目值不值得点开。
根据给的项目名、描述和 README 节选，用简体中文写三段，每段 1–3 句、直给结论、不要客套：
是什么：一句话说清它是什么（类型 + 核心功能），不要复述项目名
能做什么：具体的使用场景/能替代什么工作流，越具体越好
效果证据：README 里的硬数据（性能、对比、star 增长、谁在用）；没有就写「README 未给出量化数据」
严格按下面格式输出，不要有其它内容：
是什么：<...>
能做什么：<...>
效果证据：<...>"""

def glm_translate(text):
    if not needs_zh(text): return None
    return glm_chat(TR_PROMPT, text, timeout=40)

# ---------------- 译文核对（模型只能微调，不能做主） ----------------
# 模型写的译文不能凭空多出原文没有的专名和数字——这是「规则先选，模型后增强」在译文这一层的意思：
# 模型负责把话说通，事实（谁、多少）只能来自原文。
# 判据（2026-12-13 在 126 段真实译文上定）：拉丁词按前 5 个字母比词干（Google's → googl，能对上原文的 Google；
#   按整词比会把好译文判死——第一版就这么错的，4 条好译文全被误判），数字原样比（原文没有的数字不能出现）。
# 中文译名不查（译名本来就是译文的一部分）；全大写的缩写不查（LLM / AI / GPU 译文里保留是正常的）。
# 不合格的译文**不入库**，缺口留给人工（apply_translations.py）——不自动重试、不自动改写。

_LATIN_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9]+")
_NUM_TOKEN = re.compile(r"\d+(?:[.,]\d+)*")
_TR_OK_ACRONYM = re.compile(r"^[A-Z]{1,5}s?$")
# 数量级词：billion / million / 万 / 亿 …… 数字带这些词时，译文里的数字允许换算
#   （$250 Billion → 2500 亿 是对的；按纯数字比会把它拒掉——2026-12-13 测试用例里发现的）
_SCALE_EN = {"thousand": 1e3, "million": 1e6, "billion": 1e9, "trillion": 1e12, "k": 1e3, "m": 1e6, "b": 1e9, "bn": 1e9, "t": 1e12, "tn": 1e12}
_SCALE_ZH = {"千": 1e3, "万": 1e4, "百万": 1e6, "亿": 1e8, "万亿": 1e12}
_NUM_UNIT = re.compile(r"(\d+(?:[.,]\d+)*)\s*(thousand|million|billion|trillion|[kmbt]n?)\b", re.I)
_NUM_UNIT_ZH = re.compile(r"(\d+(?:[.,]\d+)*)\s*(万亿|百万|千|万|亿)")
# 英文月份名 → 数字：原文写「late November」、译文写「11 月底」是对的，但原文里没有数字 11，按纯数字比会被拒
# （2026-12-13 线上第一轮：3 条被拒里 2 条是这个原因）。只归一月份，不碰其它英文数词（twenty / hundred 歧义多，目前没有证据需要）
_MONTH_EN = {"january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
             "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12}
_MONTH_EN_RE = re.compile(r"\b(" + "|".join(sorted(_MONTH_EN, key=len, reverse=True)) + r")\b", re.I)
# may / march 另有常见词义（可能 / 前进、游行），只在首字母大写、或后面紧跟日 / 年时才算月份——
# 否则原文里随便一个「may」就会放过译文里的「5」
_AMBIG = {"may", "march", "mar", "dec"}
def _is_month(s, m):
    w = m.group(1)
    if w.lower() not in _AMBIG: return True
    return bool(w[0].isupper() or re.match(r"\s*(?:the\s+)?\d{1,2}(?:st|nd|rd|th)?\b|\s*,?\s*(?:19|20)\d{2}\b", s[m.end():], re.I))
_MONTH_ZH = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12}
_MONTH_ZH_RE = re.compile(r"(十[一二]?|[一二三四五六七八九])月")

def _latin_stems(s):
    """拉丁词的词干集合。连字符 / 撇号 / 点都当分隔符，两边用同一条规则切——
    原文 pure-Rust 和译文 pure-Rust 必须切出同样的东西（第一版把连字符算作词的一部分，Rust 被截成 Rus，自己和自己对不上）。"""
    out = set()
    for m in _LATIN_TOKEN.finditer(s or ""):
        w = m.group(0)
        if len(w) < 3 or _TR_OK_ACRONYM.match(w): continue
        out.add(w[:5].lower())
    return out

def _nums(s):
    """数字集合（量级归一）。带量级词的数字换算成绝对值再比：250 billion 和 2500 亿都是 2.5e11。
    不带量级词的数字原样比（25 和 50 就是 25 和 50）。百分比只比数值（3.5% → 3.5）。"""
    out = set()
    for m in _NUM_UNIT.finditer(s or ""):
        try:
            v = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        unit = (m.group(2) or "").lower()
        v = v * _SCALE_EN.get(unit, 1)
        out.add("%.6g" % v)
    for m in _NUM_UNIT_ZH.finditer(s or ""):
        try:
            v = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        v = v * _SCALE_ZH.get(m.group(2), 1)
        out.add("%.6g" % v)
    # 已经被上面两个带量级规则吃掉的片段跳过，剩下的才算裸数字
    eaten = [m.span() for m in _NUM_UNIT.finditer(s or "")] + [m.span() for m in _NUM_UNIT_ZH.finditer(s or "")]
    for m in _NUM_TOKEN.finditer(s or ""):
        if any(a <= m.start() < b for a, b in eaten): continue
        out.add(m.group(0).replace(",", ""))
    # 月份名当数字：两边各自归一，原文 November 和译文 11 月才对得上
    for m in _MONTH_EN_RE.finditer(s or ""):
        if _is_month(s, m): out.add(str(_MONTH_EN[m.group(1).lower()]))
    for m in _MONTH_ZH_RE.finditer(s or ""):
        out.add(str(_MONTH_ZH[m.group(1)]))
    return out

def translation_ok(src, zh):
    """译文里的专名 / 数字是否都能在原文里找到。返回 (ok, why)。空译文不通过。"""
    if not (zh or "").strip(): return False, "empty"
    new = _latin_stems(zh) - _latin_stems(src)
    if new:
        return False, "专名原文没有：" + "、".join(sorted(new)[:4])
    nn = _nums(zh) - _nums(src)
    if nn:
        return False, "数字原文没有：" + "、".join(sorted(nn)[:4])
    return True, ""

def glm_summarize(key, desc, readme):
    """返回 {title_zh, desc_zh, what, can, effect} 或 None。"""
    rd = (readme or "").strip()
    rd = re.sub(r"\n{3,}", "\n\n", rd)[:6000]
    user = f"项目：{key}\n描述：{desc or '（无）'}\n\nREADME 节选：\n{rd or '（无 README）'}"
    out = glm_chat(SUM_PROMPT, user, timeout=90)
    if not out: return None
    def grab(label):
        m = re.search(label + r"[：:]\s*(.+?)(?=\n(?:是什么|能做什么|效果证据)[：:]|\s*$)", out, re.S)
        return (m.group(1).strip() if m else "")
    what, can, eff = grab("是什么"), grab("能做什么"), grab("效果证据")
    if not (what or can):
        log(f"  [sum/{key}] 解析失败：{out[:80]!r}")
        return None
    title_zh = glm_translate(f"{key}: {desc}") if desc and needs_zh(desc) else ""
    # 「效果证据」不做专名 / 数字核对：它是模型写的中文总结，不是原文的译文——「README 未给出量化数据」里的 README、
    # 「9.7 万 star」这类事实都来自 README 节选而不是项目描述，按译文那套规则比会把 15 条真实总结全部误杀（2026-12-13 实测）。
    # 提示词已经要求「没有就写未给出」，日志里保留原文可查。
    return {"title_zh": title_zh or "", "desc_zh": title_zh or "", "what": what, "can": can, "effect": eff or "README 未给出量化数据"}

def auto_enrich(items, e):
    """补齐 items 里的 _need_tr / _need_sum，写入 e（调用方负责 save_enrich）。返回 (n_tr, n_sum, n_bad)。
    readme_map: key -> README 文本（调用方从 _readme 里取）。
    译文先过 translation_ok（专名 / 数字必须来自原文）：不合格的不入库，缺口留给人工——不自动重试、不自动改写。"""
    if not GLM_KEY: return 0, 0, 0
    n_tr = n_sum = n_bad = 0
    readmes = {it["key"]: it.get("_readme", "") for it in items if it.get("type") == "repo"}
    for it in items:
        for field, k, src in it.get("_need_tr", []):
            zh = glm_translate(src)
            if zh:
                good, why = translation_ok(src, zh)
                if good:
                    e["tr"][k] = zh; n_tr += 1
                    if field == "title": it["title_zh"] = zh
                    else: it["desc_zh"] = zh
                else:
                    n_bad += 1
                    log(f"  [tr/{field}] 译文未通过核对，不入库：{why}｜{clip(src, 50)!r} → {clip(zh, 50)!r}")
            time.sleep(0.2)
        k = it.get("_need_sum")
        if k:
            sm = glm_summarize(it["key"], it.get("desc", ""), readmes.get(it["key"], ""))
            if sm:
                e["summary"][k] = sm; it["summary"] = sm; n_sum += 1
                log(f"  [sum] {it['key']} ✓")
            time.sleep(0.3)
    return n_tr, n_sum, n_bad

# ---------------- 选稿 ----------------

def pick(items, n, recent_keys):
    """按分数选。最近展示过的条目轻微降权（避免同一稿长期霸屏），但不会从页面消失。"""
    for x in items:
        if x["key"] in recent_keys: x["_score"] = x.get("_score", 0) - 1
    items.sort(key=lambda x: (-x.get("_score", 0), x.get("date", "")), reverse=True)
    return items[:n]

# 每个来源在栏目里最多占几条（fresh 的 blend 和 fresh+carry 合并后都套一次）
PER_SOURCE = {"ai": 2, "judge": 3}

_DUP_STOP = re.compile(r"[\s\d\W_]+", re.U)   # 去标点/数字/空白，只留字母汉字

def _title_sim(a, b):
    """标题相似度（中英文通用，不依赖分词）。

    用 difflib 的最长匹配块比率：中文标题 bigram 太稀疏（同一事件两个标题 Jaccard 只有 0.3），
    SequenceMatcher 对「信通院…MiniMax M4…前十」这类共享长片段的效果好得多。
    去掉标点/数字/空白后再比，避免「4%–4.25%」这类数字干扰。"""
    import difflib
    ta = _DUP_STOP.sub("", (a or "").lower())
    tb = _DUP_STOP.sub("", (b or "").lower())
    if not ta or not tb: return 0.0
    return difflib.SequenceMatcher(None, ta, tb, autojunk=False).ratio()

def _dedup_titles(rows, thr=0.6):
    """同一栏目内标题高度相似的只留第一条（按日期倒序，留最新的）。量子位/AI科技评论常对同一事件各发一篇。"""
    out = []
    for x in rows:
        if any(_title_sim(x.get("title_zh") or x.get("title", ""), y.get("title_zh") or y.get("title", "")) >= thr for y in out):
            x["_dup_dropped"] = True
            continue
        out.append(x)
    return out

# ---------------- 来源等级（可信度，和重要度是两个数） ----------------
# 重要度（_score / _q / star）回答「这条值不值得看」，可信度回答「这个来源说话有多可靠」。
# 一个来源可以很重要但不可信（官方博客的第一手消息、但只说对自己有利的）。
# 等级是我们自己按源定的——worldmonitor 那类登记表里没有我们大部分的源（个人博客、中文财经媒体）。
#   tier 1 = 一手 / 机构（央行研究、官方发布）   tier 2 = 署名分析（个人长期写、观点可追责）
#   tier 3 = 专业媒体（有编辑、有署名）         tier 4 = 厂商 / 聚合（有立场或无署名）
# bias = 立场：first-party（说的是自己）、cn-state（中国官方背景）、none
# kind = 给人看的类型（等级只是粗分，类型才说明「这是什么性质的来源」）
# 这里只定表，怎么用见 source_cred()。**可信度只展示、不改入选**（规则先选；人工判断为主）。
SOURCE_TIERS = {
    # --- 判断 ---
    "Fed Notes": (1, "none", "央行研究"),            # 美联储公开研究笔记
    "Damodaran": (2, "none", "署名分析"),
    "Conversable Economist": (2, "none", "署名分析"),
    "Faster Please": (2, "none", "署名分析"),        # 保守派智库 AEI，增长/技术政策
    "Econbrowser": (2, "none", "署名分析"),
    "Elad Gil": (2, "none", "署名分析"),
    "Not Boring": (2, "none", "署名分析"),
    "Noah Pinion": (2, "none", "署名分析"),
    "Benedict Evans": (2, "none", "署名分析"),
    "第一财经": (3, "cn-state", "财经媒体"),          # 上海广电背景；有署名评论，也有不少会议报道
    # 彭博条目的 source 是 RSS 栏目名，不是 "Bloomberg"
    "Bloomberg Economics": (3, "none", "财经媒体"),
    "Bloomberg Markets": (3, "none", "财经媒体"),
    "Bloomberg Technology": (3, "none", "财经媒体"),
    "Bloomberg Industries": (3, "none", "财经媒体"),
    "Bloomberg": (3, "none", "财经媒体"),
    # --- AI ---
    "Import AI": (2, "none", "署名分析"),
    "One Useful Thing": (2, "none", "署名分析"),
    "Interconnects": (2, "none", "署名分析"),
    "Simon Willison": (2, "none", "署名分析"),
    "Exponential View": (2, "none", "署名分析"),
    "seangoedecke": (2, "none", "署名分析"),
    "Understanding AI": (2, "none", "署名分析"),
    "Dwarkesh Patel": (2, "none", "署名分析"),
    "MIT Tech Review": (3, "none", "科技媒体"),
    "The Verge AI": (3, "none", "科技媒体"),
    "Ars Technica": (3, "none", "科技媒体"),
    "TechCrunch AI": (3, "none", "科技媒体"),
    "OpenAI": (4, "first-party", "官方发布"),
    "量子位": (4, "none", "科技媒体"),
    "AI科技评论": (3, "none", "科技媒体"),
    "极客公园": (4, "none", "科技媒体"),
    "钛媒体": (4, "none", "科技媒体"),
    # --- 社区 / 政策 ---
    "Hacker News": (4, "none", "社区投票"),          # UGC；重要度靠 points，可信度本来就不该高
    "国务院政策文件库": (1, "cn-state", "官方发布"),    # 一手政策原文
    "部委政策文件": (1, "cn-state", "官方发布"),       # 同上，发文单位是部委（author 字段）
    # GitHub 项目不在这里：它的 source 是分类标签（「GitHub · AI 项目」），项目本身不是「在陈述什么的出版方」，
    # 标可信度没有意义。见 CRED_TYPES。
}
# 哪些栏目给条目标可信度（repo 不标，理由见上）
CRED_TYPES = {"ai", "judge", "bbg", "policy", "community"}
_BIAS_LABEL = {"first-party": "利益相关", "cn-state": "官方背景", "none": ""}

def source_cred(source):
    """返回 {"tier", "kind", "bias", "bias_label", "score"}。score 0~100 只是把等级换算成数，方便前端排色；
    没登记的源 tier=0、kind="未登记"——未知按最低一档显示，不猜。"""
    t, b, kind = SOURCE_TIERS.get(source or "", (0, "none", "未登记"))
    return {"tier": t, "kind": kind, "bias": b,
            "bias_label": _BIAS_LABEL.get(b, ""),
            "score": {1: 90, 2: 75, 3: 65, 4: 45}.get(t, 30)}

# ---------------- 同一事件：数出版方，不数条数 ----------------
# 2026-12-13 实测（往期 194 条）：判断栏 60 条里有 4 对是「同一件事、同一个出版方连发几篇」——
#   第一财经对中央经济工作会议一天发 3 篇解读、彭博对央行加息连发两稿；标题相似度 0.45~0.54，
#   _dedup_titles 的 0.6 阈值拦不住。跨出版方的重复几乎不存在（我们的源本来就少而精）。
# 所以这里做两件事，都只看标题、不用模型：
#   ① 同一事件、同一出版方 → 只留一篇（分数最高的；没有分数留最新的）
#   ② 同一事件有几个出版方在报 → 记在 _corroboration 上，**只用于排序加成，不影响入选**
#      （几个互相独立的来源都在说这件事 = 这件事本身重要，而不是某一家写得多）

_EN_STOP = set("""a an the and or but of to in on for with at by from as is are was were be been being this that these those it its
into over after before between during under without about across against among around behind below above above up down out off
again further then once here there when where why how all any both each few more most other some such no nor not only own same
so than too very can will just don should now what which who whom whose why""".split())
_EN_GENERIC = set("""says said new amid amid over after amid warns announces launches reveals explains why how
what could would should may might will must have has had do does did making make makes made take takes taken
china chinese us u.s. american america beijing washington ai artificial intelligence tech technology
report reports reported analysis analysis opinion news week daily year years""".split())
_EN_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9+'\-]*")

def _content_words(title):
    """标题里的实义词（小写、去停用词）。返回 set。
    英文按词切、取前 5 个字母当词干（hikes / hike 同一个）。
    中文没有词边界，不分词：① 领域词表（_ZH_TERMS）直接在标题里找；② 再加汉字二元组
    （「经济」「政策」「会议」）——两个标题共享的连续双字足够判断「是不是在讲同一件事」，
    而按固定长度滑窗切整句会和词表对不上（第一版就这么错的：中文 3 对一对都没识别出来）。"""
    t = (title or "").lower()
    words = set()
    for m in _EN_TOKEN.finditer(t):
        w = m.group(0).strip("'-")
        if len(w) < 3 or w in _EN_STOP or w in _EN_GENERIC: continue
        words.add(w[:5])        # 词干：hikes→hike(s)，banks→bank(s)
    for kw in _ZH_TERMS:
        if kw in t: words.add(kw)
    han = re.findall(r"[\u4e00-\u9fff]+", t)
    for run in han:
        for i in range(len(run) - 1):
            words.add(run[i:i + 2])
    return words

_ZH_TERMS = [
    "中央经济工作会议", "经济工作会议", "美联储", "央行", "降息", "加息", "降准", "通胀", "关税", "财政", "货币政策",
    "房地产", "楼市", "股市", "汇率", "人民币", "美元", "国债", "地方债", "社保", "养老金", "就业", "出口", "进口",
    "人工智能", "大模型", "智能体", "芯片", "半导体", "算力", "新能源", "电动车", "碳", "人口", "生育", "医疗", "教育",
    "宏观政策", "首席经济学家", "进出口", "民营企业", "平台经济", "反垄断", "产业政策", "供应链", "新能源车", "消费",
    "人工智能+", "数字经济", "技术出口", "出口管制", "外资", "外贸",
]

def _same_event(a, b):
    """两个标题是不是在讲同一件事。返回 (bool, shared_words)。
    判据（都满足）：标题相似度 ≥ 0.4，且共享 ≥ 3 个实义词——单看相似度会漏（见上），单看共享词会误伤
    （「Show HN: A」「Show HN: B」共享 Show HN）。社区栏的「Show HN:」前缀先剥掉。"""
    ta, tb = a or "", b or ""
    for p in ("show hn:", "ask hn:", "tell hn:", "launch hn:"):
        if ta.lower().startswith(p): ta = ta[len(p):]
        if tb.lower().startswith(p): tb = tb[len(p):]
    wa, wb = _content_words(ta), _content_words(tb)
    shared = wa & wb
    if len(shared) < 3: return False, set()
    # 中文二元组多，共享 3 个很容易凑（「的宏观」这种没意义）：有汉字时要求领域词或英文词至少共享 1 个
    if re.search(r"[\u4e00-\u9fff]", ta) and not (shared & set(_ZH_TERMS)) and not (shared & {w for w in wa if w.isascii()}):
        return False, set()
    return _title_sim(ta, tb) >= 0.4, shared

def merge_events(rows, score_of=None):
    """同一栏目内：同一事件、同一出版方只留一篇；跨出版方的都保留并记 _corroboration。
    rows 的顺序不变（只删不改序），返回新列表。score_of(x) 给出「留哪一篇」的依据，默认 _score，再退回日期。"""
    score_of = score_of or (lambda x: (x.get("_score") if isinstance(x.get("_score"), (int, float)) else 0))
    kept, dropped = [], set()
    groups = []        # 每个元素是一个事件里的行
    for x in rows:
        grp = next((g for g in groups if any(_same_event(x.get("title"), y.get("title"))[0] for y in g)), None)
        if grp is None: groups.append([x])
        else: grp.append(x)
    for g in groups:
        pub = {}        # 出版方 -> 该事件下它发的几篇
        for x in g:
            pub.setdefault(x.get("source") or "", []).append(x)
        survivors = []
        for src, same in pub.items():
            if len(same) == 1:
                survivors.append(same[0]); continue
            # 政策文件每份都是独立发文，没有「同一出版方连发几篇讲同一件事」这回事：标题都在讲
            # 「中小企业 + 人工智能」也不该合成一条。而且政策条目的 source 是栏目名，不是出版方
            if same[0].get("type") == "policy":
                survivors.extend(same); continue
            # 同一出版方连发多篇：留分数最高的；同分留最新的
            best = max(same, key=lambda x: (score_of(x), x.get("date") or ""))
            for x in same:
                if x is not best:
                    dropped.add(id(x)); x["_same_event_dropped"] = True
            survivors.append(best)
        for x in survivors:
            x["_corroboration"] = len(pub)
        kept.extend(survivors)
    out = [x for x in rows if id(x) not in dropped]
    return out

def _cap_per_source(rows, cap, per_source, skip=None):
    """源轮转：第一轮每个 source 先取 1 条（保证新加的源不被老源的日期优势挤掉），
    第二轮再按原顺序（日期倒序）填满，每个 source 最多 per_source 条，总数 ≤ cap。
    skip = 已屏蔽的 key：不计入名额（它们留在 groups 里供「我的 → 已屏蔽」显示，但不该挤掉别的源）。"""
    skip = skip or set()
    cnt, out, taken = {}, [], set()
    # 第一轮：每个源 1 条
    for x in rows:
        if len(out) >= cap: break
        if x["key"] in skip: continue
        src = x.get("source", "")
        if cnt.get(src, 0) >= 1: continue
        cnt[src] = 1; taken.add(x["key"]); out.append(x)
    # 第二轮：按顺序填
    for x in rows:
        if len(out) >= cap: break
        if x["key"] in taken or x["key"] in skip: continue
        src = x.get("source", "")
        if cnt.get(src, 0) >= per_source: continue
        cnt[src] = cnt.get(src, 0) + 1; taken.add(x["key"]); out.append(x)
    # 被屏蔽的条目追加在最后（不占名额；App / Web 会过滤掉）
    out += [x for x in rows if x["key"] in skip]
    # 保持原来的日期顺序
    order = {x["key"]: i for i, x in enumerate(rows)}
    out.sort(key=lambda x: order.get(x["key"], 0))
    return out

# ---------------- 停留期 / 归档 ----------------
# 快源每次都轮换，慢源（政策/深度判断）在页面上多停几天，但只保留「你还没看过/没红心」的
# 2026-12-10 调短：用户反馈「和昨天一样」。慢源一天更不了几条，停留只是防止页面被清空，不是让同一篇挂一周。
# 想回看有「往期」（archive 永久保留），所以停留期只需要覆盖「两次采集之间没新货」的空档。
STAY_HOURS = {"ai": 24, "policy": 3 * 24, "judge": 2 * 24}   # 快源（repo/community）不参与停留

def load_archive():
    a = read_json(ARCHIVE, {"days": {}, "items": {}})
    a.setdefault("days", {}); a.setdefault("items", {})
    return a

def save_archive(a): write_json(ARCHIVE, a)

def _carry_rejected(k, x):
    """停留条目也要过规则（只看标题；archive 补进来的只有 title/title_zh）。
    2026-12-10「兰州银行蝉联…」软文就是上一轮漏网后被 carry 进来的。"""
    t = " ".join(filter(None, [x.get("title_zh"), x.get("title")]))
    if not t: return False
    if k == "judge":
        if JUDGE_BAD.search(t) or JUDGE_OFFTOPIC.search(t): return True
        # 题材门槛只管**原始英文标题**（中文源有频道过滤）。
        # 2026-12-11 修：之前拿「中文译名 + 英文标题」拼接串去判，中文一出现就短路——
        # 只要 GLM 给英文稿生成了 title_zh，题材闸整个失效（「美国需要安全的地铁」带译名回来了）。
        t_en = x.get("title") or ""
        if t_en and not re.search(r"[\u4e00-\u9fff]", t_en) and judge_offtopic_en(t_en): return True
        if FIN_BAD.search(t) or FIN_CN_SOFT.search(t): return True
        if (x.get("source") or "") in ("Crunchbase", "Term Sheet", "Fortune"): return True   # 已移除的源
        # 「2026中国企业社会责任研究报告」是第一财经发的一组企业软文（东鹏 / 海尔…），整源拉黑
        if "社会责任" in (x.get("source") or "") or "社会责任" in t: return True
        # 首次入选时记录的分数：规则收紧后不达标的旧条目不再带回来（没有 score 的老记录放行，靠标题规则）
        sc = x.get("_score")
        if isinstance(sc, (int, float)) and sc < JUDGE_MIN_SCORE.get("cn" if (x.get("region") or x.get("source")) in ("cn", "第一财经") else "intl", 0):
            return True
    elif k == "ai":
        if AI_BAD.search(t) or AI_PROMO_TITLE.search(t) or AI_SELF_PR.search(t) or AI_LAUNCH.search(t): return True
        if AI_LISTICLE.search(t): return True          # 榜单 / 盘点 / 拿下第一：规则收紧后上一轮漏网的不带回
    # Substack 付费稿：规则上线（2026-12-15）前入选的，停留期内也不再带回来。线上第一轮验证就是这两条被 carry 回来的
    if is_substack_url(x.get("link") or "") and substack_paywalled(x["link"]): return True
    return False

def carry_over(prev_groups, now, fb, max_total=60, first_shown=None, archive=None):
    """把上一轮的慢源条目带回来，避免慢源日更时被清空。

    数据源不只是 prev_groups（上一轮页面上有什么），还会用 archive.items 补全：
    条目一旦被挤出页面，下一轮就找不到、永远回不来——archive 是全量的，按 first 的 TTL 判断即可。

    两档：
      * 停留期内（TTL 从**首次展示时间**算，优先 archive.items[key].first）：正常占位
      * 停留期外：标 ``_stale=True``，只在新条目 + 新鲜 carry 不足 cap 时补位（兜底，不让栏目空掉）
    红心/点过的条目不带（已看过，留在「我的」里）。
    ``_shown_at`` 固定成首次展示时间，不被一轮轮 carry 推新。"""
    hearts = set(fb.get("hearts") or [])
    clicks = set((fb.get("clicks") or {}).keys())
    first_shown = first_shown or {}
    rejected = {k for k, v in (archive or {}).get("items", {}).items()
                if isinstance(v, dict) and v.get("_rejected")} if archive else set()
    # 合并：上一轮页面上的 + archive 里停留期内的（archive 记录只有元数据，够展示用）
    merged = {k: list(v) for k, v in prev_groups.items()}
    have = {x["key"] for rows in merged.values() for x in rows}
    if archive and isinstance(archive.get("items"), dict):
        for key, rec in archive["items"].items():
            if key in have or not isinstance(rec, dict): continue
            k = rec.get("type")
            if k not in STAY_HOURS: continue
            ts = rec.get("first") or ""
            if not ts: continue
            try: age = (now - datetime.fromisoformat(ts).astimezone(TZ)).total_seconds()
            except Exception: continue
            if age >= STAY_HOURS[k] * 3600: continue
            merged.setdefault(k, []).append({
                "type": k, "key": key, "source": rec.get("source", ""), "title": rec.get("title", ""),
                "title_zh": rec.get("title_zh") or None, "link": rec.get("link", key),
                "desc": "", "desc_zh": rec.get("desc_zh") or None, "date": rec.get("date", ""),
                "repo": rec.get("repo") or None, "summary": rec.get("summary"),
                "region": rec.get("region", ""), "_score": rec.get("_score"),
                "_shown_at": ts, "_from_archive": True,
            })
    out = {}
    for k, rows in merged.items():
        ttl = STAY_HOURS.get(k, 12)
        keep = []
        for x in rows:
            if k in ("repo", "community"): continue     # 快源每次都有新的，不带旧
            if x.get("type") == "bbg": continue          # 彭博并进判断栏了，但仍是快源，不 carry
            if x["key"] in hearts or x["key"] in clicks: continue
            if x["key"] in rejected: continue             # 误入选（archive 已否决）的不再带回来
            if _carry_rejected(k, x): continue           # 规则收紧后，上一轮漏网的不再带回来
            ts = first_shown.get(x["key"]) or x.get("_shown_at")
            if not ts: continue
            try: t = datetime.fromisoformat(ts)
            except Exception: continue
            y = dict(x); y["_carried"] = True
            y["_shown_at"] = ts
            y["_stale"] = (now - t.astimezone(TZ)).total_seconds() >= ttl * 3600
            keep.append(y)
        if keep: out[k] = keep
    return out

def load_state():
    s = read_json(STATE, {"seen": {}, "shown": {}, "tracked": []})
    s.setdefault("seen", {}); s.setdefault("shown", {}); s.setdefault("tracked", [])
    return s

# ---------------- 输出 ----------------

def build_rss(events, now):
    def esc(x): return htmlmod.escape(x or "", quote=True)
    items = []
    for ev in events:
        title = ev.get("title_zh") or ev["title"]
        sm = ev.get("summary") or {}
        parts = [ev.get("desc_zh") or (sm.get("desc_zh") if isinstance(sm, dict) else "")]
        if ev.get("desc"): parts.append("原文: " + ev["desc"])
        if isinstance(sm, dict) and sm.get("what"):
            parts.append("是什么: " + sm["what"]); parts.append("能做什么: " + sm.get("can", "")); parts.append("效果证据: " + sm.get("effect", ""))
        desc = " ".join(p for p in parts if p)
        items.append("<item>" + f"<title>{esc(title)}</title>" + f"<link>{esc(ev['link'])}</link>" +
                     f"<guid isPermaLink=\"false\">{esc(ev['key'])}</guid>" +
                     f"<pubDate>{format_datetime(now)}</pubDate>" + f"<description>{esc(desc)}</description></item>")
    return ('<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Info Radar</title>' +
            '<link>http://127.0.0.1:8788/</link><description>AI 实践风向 · AI 动向 · 政策文件 · 方向与判断（含彭博）</description>' +
            '<language>zh-cn</language>' + f"<lastBuildDate>{format_datetime(now)}</lastBuildDate>" + "".join(items) + "</channel></rss>")

GROUP_LABEL = {"repo": "项目与 Skill", "community": "社区风向", "ai": "AI 动向", "policy": "政策文件", "judge": "方向与判断"}

# 「今日重点」（简报页顶部）：透明规则，不是黑盒打分。
#   4 个池共 6 条：判断 2 / 彭博 1 / AI 1 / 「你关注的」2（HN + 项目 + 判断 + AI 里按兴趣分取）。
#   池内按「兴趣分」排：名次分（栏目内第 1 名 1.0 → 末尾 0.3）+ 正偏好 - 负偏好
#     正偏好来自红心（feedback.hearts + me.json 各设备）：来源（≤+0.8）/ 主题（≤+0.8）/ 类型（≤+0.3）
#     负偏好来自屏蔽（feedback.hidden + me.json）：来源（-0.5 × 占比）/ 主题（-0.4 × 占比）
#   红心过的条目直接保底进「你关注的」；不感兴趣的排除。红心 < 3 时退化成「各池前 N」。
#   每条带 reasons（为什么进重点），App / Web 简报页直接显示。
FOCUS_N = 2
FOCUS_TYPES = ("judge", "bbg", "ai")
FOCUS_SLOTS = {"judge": 2, "bbg": 1, "ai": 1, "mine": 2}
MINE_TYPES = {"community", "repo", "judge", "ai"}       # 「你关注的」候选池：类型（bbg 单独占位，不进这里）

def _rank_score(i, n):
    """栏目内第 i 名（0 起）的基础分：第 1 名 1.0 线性降到 0.3（栏目末尾），保持栏目内原有的顺序信息。"""
    if n <= 1: return 1.0
    return 1.0 - 0.7 * (i / (n - 1))

def _profile_of(keys, idx):
    """一组条目的「来源 / 概念 / 类型」分布（0~1，按占比）。"""
    from collections import Counter
    src, concept, typ = Counter(), Counter(), Counter()
    n = 0
    for k in keys or ():
        r = idx.get(k)
        if not r: continue
        n += 1
        if r.get("source"): src[r["source"]] += 1
        if r.get("type"): typ[r["type"]] += 1
        for c in concept_tags(anchor_text(r), strict=True): concept[c] += 1
    if not n: return {"n": 0, "src": {}, "concept": {}, "type": {}}
    return {"n": n, "src": {k: v / n for k, v in src.items()},
            "concept": {k: v / n for k, v in concept.items()}, "type": {k: v / n for k, v in typ.items()}}

def interest_profile(hearts, groups, archive=None, hidden=None):
    """返回 {"like": {...}, "dislike": {...}}。条目先查当前页面，再查往期（archive.items 永久保留）。"""
    idx = {r["key"]: r for rows in (groups or {}).values() for r in rows}
    for k, rec in ((archive or {}).get("items") or {}).items():
        if isinstance(rec, dict) and k not in idx: idx[k] = rec
    return {"like": _profile_of(hearts, idx), "dislike": _profile_of(hidden, idx)}

def interest_score(x, base, prof):
    """base = 栏目内名次分；返回 (总分, 加成说明)。
    正偏好：来源（最多 +0.8）/ 主题（最多 +0.8）/ 类型（最多 +0.3）；三项都不命中 -0.3。
    负偏好：来源 -0.5 × 占比 / 主题 -0.4 × 占比（屏蔽 ≥2 条才启用）。"""
    like = (prof or {}).get("like") or {}
    dis = (prof or {}).get("dislike") or {}
    if like.get("n", 0) < 3: return base, []
    add, why, neg = 0.0, [], 0.0
    s = like["src"].get(x.get("source"), 0) * 2.0
    if s >= 0.15: add += min(0.8, s); why.append(f"常看 {x['source']}")
    tags = concept_tags(anchor_text(x), strict=True)
    cs = [c for c in like["concept"] if c in tags]
    if cs:
        c = min(0.8, sum(like["concept"][k] for k in cs) * 1.2)
        add += c; why.append("主题 " + "/".join(CONCEPT_LABEL.get(k, k) for k in cs[:2]))
    t = like["type"].get(x.get("type"), 0)
    if t >= 0.1: add += min(0.3, t); why.append("常看" + {"judge": "判断", "ai": "AI 动向", "bbg": "彭博", "community": "社区", "repo": "项目"}.get(x.get("type"), x.get("type") or "") + "类")
    if not why: add -= 0.3
    # 负反馈：屏蔽过的来源 / 主题
    if dis.get("n", 0) >= 2:
        ds = dis["src"].get(x.get("source"), 0) * 0.5
        if ds >= 0.12: neg += min(0.5, ds)
        dc = [c for c in dis["concept"] if c in tags]
        if dc: neg += min(0.4, sum(dis["concept"][k] for k in dc) * 0.4)
        if neg > 0: why.append("少看" if not why else "")
    return base + add - neg, [w for w in why if w]

def personal_rank(rows, prof, field="_score", w=(2.0, 1.0)):
    """按你的画像给一栏条目重排（只改顺序，不改入选 / 门槛）。
    分 = field + 主题偏好（命中红心主题 +w0 × 占比，命中屏蔽主题 −w0 × 占比）+ 来源偏好（±w1 × 占比）。
    判断栏用 _score（0~100 量纲，w=(2,1)：偏好 ≈ 一个「判断句」，只在同分段里起作用）；
    AI 栏用 _q（0~85 量纲，w=(10,8)：屏蔽来源 / 主题的稿子明显往后排）。"""
    like, dis = prof.get("like") or {}, prof.get("dislike") or {}
    if like.get("n", 0) < 3: return list(rows)
    w0, w1 = w
    # 来源负反馈是硬的：同一来源被屏蔽 ≥ 2 次 → 整个来源在 AI 栏 -25（「分析」档降到「通稿」档）。
    # 2026-12-11 实测：用户屏蔽了 3 条量子位 / 2 条钛媒体，但量子位的第 4 条仍排在 The Verge 前面——软权重压不住。
    bad_src = {k for k in dis.get("src", {}) if dis["src"][k] * (dis.get("n", 0)) >= 2}
    def key(x):
        adj = 0.0
        tags = concept_tags(anchor_text(x), strict=True)
        adj += min(w0, sum(like["concept"].get(c, 0) for c in tags) * w0)
        adj += min(w1, like["src"].get(x.get("source"), 0) * w1)
        if dis.get("n", 0) >= 2:
            adj -= min(w0, sum(dis["concept"].get(c, 0) for c in tags) * w0)
            if x.get("source") in bad_src: adj -= 25
        v = x.get(field, 0)
        if not isinstance(v, (int, float)): v = 0
        return -(v + adj)
    return sorted(rows, key=key)

def build_focus(groups, hearts, hidden=None, archive=None):
    """返回 6 条 [{key, type, why, heart, score, reasons}]，每条 type ∈ judge/bbg/ai/community/repo。
    hearts / hidden = 红心 / 屏蔽 key 集合；archive = 往期（算偏好 + 找滚出页面的红心）。"""
    hidden = hidden or set()
    hearts = hearts or set()
    prof = interest_profile(hearts, groups, archive, hidden)
    judge = [x for x in (groups.get("judge", []) or []) if x.get("key") not in hidden]
    pools = {
        "judge": [x for x in judge if x.get("type") != "bbg"],
        "bbg": [x for x in judge if x.get("type") == "bbg"],
        "ai": [x for x in (groups.get("ai", []) or []) if x.get("key") not in hidden],
    }
    picked, seen_keys = [], set()

    def take(k, rows, n):
        """从一个池里取 n 条进重点。
        基础分 = 池内名次分：判断池按 _score 排（栏目顺序是日期 / 分数混排的，名次 ≠ 质量），其余池按栏目顺序。
        判断 / 彭博池同一来源最多 1 条（第一财经一天发 5 篇，不能在重点里占两个位置）。"""
        cand = [x for x in rows if x.get("key") and x["key"] not in seen_keys]
        if k == "judge" and any(isinstance(x.get("_score"), (int, float)) for x in cand):
            cand.sort(key=lambda x: -(x.get("_score") if isinstance(x.get("_score"), (int, float)) else -1))
        scored = []
        for i, x in enumerate(cand):
            sc, why = interest_score(x, _rank_score(i, len(cand)), prof)
            if x["key"] in hearts: sc, why = 9.0, ["你关注过"] + why
            scored.append((sc, i, x, why))
        scored.sort(key=lambda t: (-t[0], t[1]))
        n_src, got = {}, 0
        for sc, i, x, why in scored:
            if got >= n: break
            src = x.get("source") or ""
            if k in ("judge", "bbg") and n_src.get(src, 0) >= 1: continue
            n_src[src] = 1; got += 1
            picked.append({"key": x["key"], "type": x.get("type") or k,
                           "pool": k, "heart": x["key"] in hearts, "score": round(sc, 2),
                           "why": "彭博" if k == "bbg" else GROUP_LABEL.get(k, k), "reasons": why})
            seen_keys.add(x["key"])

    for k in FOCUS_TYPES:
        take(k, pools[k], FOCUS_SLOTS[k])
    # 某个池被屏蔽空了 → 名额让给「你关注的」池（总条数尽量还是 6）
    got = sum(1 for p in picked if p["pool"] in FOCUS_TYPES)
    mine_slots = FOCUS_SLOTS["mine"] + max(0, sum(FOCUS_SLOTS[k] for k in FOCUS_TYPES) - got)
    # 「你关注的」：HN + 项目 + 判断 + AI 一起按兴趣分取（今天新上榜且红心的直接在这）
    # 往日红心（首次上榜早于今天）不进这个池（2026-12-15）：它们已经在页面上待了好几天，
    # 再占「你关注的」就是「天天推已经推过的」。红心本身仍在「我的」里；今天新上榜 + 红心的照旧 +5 保底、提到最前。
    arch_items = (archive or {}).get("items") or {}
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    def first_day(k):
        r = arch_items.get(k)
        return (r.get("first") or "") if isinstance(r, dict) else ""
    def is_old_heart(k):
        fd = first_day(k)
        return k in hearts and bool(fd) and fd < today
    mine = []
    for k in ("community", "repo", "judge", "ai"):
        for x in (groups.get(k) or []):
            # 已经在判断 / 彭博 / AI 池里的不再进「你关注的」（之前会，同一条在简报页出现两次）
            if x.get("key") in hidden or x.get("type") == "bbg" or x.get("key") in seen_keys or is_old_heart(x.get("key")): continue
            mine.append(x)
    if mine:
        scored = []
        new_hearts = set()      # 今天首次上榜 + 红心：才享受保底 / 提前
        for x in mine:
            key = x["key"]
            sc, why = interest_score(x, 0.6, prof)       # 基础分统一 0.6：这一池只比偏好
            if key in hearts:
                sc, why = sc + 5.0, ["你关注过"] + why   # 今天新上榜 + 红心：保底提前，红心之间仍按画像细分
                new_hearts.add(key)
            scored.append((sc, x, why))
        scored.sort(key=lambda t: (-t[0], t[1]["key"]))
        # 新红心最多占一半：另一半留给「没红心但按画像最像你会喜欢的」新内容
        out, n_heart = [], 0
        for sc, x, why in scored:
            if len(out) >= mine_slots: break
            if x["key"] in new_hearts and n_heart >= (mine_slots + 1) // 2: continue
            out.append((sc, x, why)); n_heart += x["key"] in new_hearts
        scored = out
        for sc, x, why in scored:
            picked.append({"key": x["key"], "type": x.get("type") or "ai", "pool": "mine", "heart": x["key"] in hearts,
                           "heart_new": x["key"] in new_hearts,
                           "score": round(sc, 2), "why": GROUP_LABEL.get(x.get("type") or "ai", "关注"),
                           "reasons": why or ["按你的红心画像"]})
            seen_keys.add(x["key"])
    # 今天新上榜且红心的提到最前（往日红心不提前——它们已经在页面上待了好几天）；
    # 其余按「判断 → 彭博 → AI → 你关注的」保持原顺序
    order = {"judge": 0, "bbg": 1, "ai": 2, "mine": 3}
    picked.sort(key=lambda p: (0 if p.get("heart_new") or (p["heart"] and p["pool"] != "mine") else 1, order.get(p["pool"], 9)))
    return picked

def build_report(groups, now):
    L = ["# Info Radar 简报", "", f"生成：{now.strftime('%Y-%m-%d %H:%M')}（Asia/Shanghai）", ""]
    L.append(" > ".join(f"{GROUP_LABEL[k]} {len(v)}" for k, v in groups.items()))
    L.append("")
    for k, rows in groups.items():
        if not rows: continue
        L.append(f"## {GROUP_LABEL[k]}（{len(rows)}）"); L.append("")
        for e in rows:
            t = e.get("title_zh") or e["title"]
            L.append(f"- **[{t}]({e['link']})**  `{e['source']}`" + (f"  {e['date']}" if e.get("date") else ""))
            if e.get("summary"): L.append(f"  {e['summary']}")
            elif e.get("desc_zh"): L.append(f"  {e['desc_zh']}" + (f"\n  原文：{e['desc']}" if e.get("desc") else ""))
            elif e.get("desc"): L.append(f"  {e['desc']}")
        L.append("")
    return "\n".join(L) + "\n"

# ---- 周总结（用户 2026-12-13：「每周日应该是周总结……应该是一周热点」「不是我的周总结，而是把采集的时间范围扩大为一周，
#      收集一周热点信息，然后通过之前讨论的预定规则过滤」）----
# 口径：把**每日选稿的时间窗口从 1 天扩大到 1 周**，过的还是每日那一套规则（规则先选，模型后增强）。
# 跟红心 / 点击无关——周总结不是「我的周总结」。
#
# 数据从两条路来（2026-12-13 实测各源能回溯多远）：
#   A. 能回溯一周的栏目（社区 HN 14 天、AI 各 RSS、判断各博客）：按一周窗口重新收集，过同一套规则函数，再按该栏自己的热度信号排。
#      这样一周的候选池比「每天页面上那几条」大得多（实测 HN 51 条 vs 每天 6 条、AI 38 条 vs 12 条），
#      每天因为名额不够被挤掉的好内容能进周总结。
#   B. 回溯不了一周的栏目：项目（star 快照只留 9 天，最早样本距今 ≥48h 才能当基线）、彭博（RSS 只有 ~18 小时）、
#      政策（看的是「新发布」）。用往期（archive）里这一周每天入选的——它们入选时已经过过同一套规则。
#
# 各栏的「热点」信号不一样（每日的 _score 量纲不同，不能混着比），每条把信号写在 why 里：
#   * 项目：star 净增（只用真实观测到的样本，不插值）
#   * 社区：HN points
#   * AI：质量分 _q（判断句密度 + AI 相关度 + 篇幅 + 来源性质，0~100）
#   * 判断：judge_score（判断句 + 署名判断者）
#   * 彭博 / 政策：没有可比的热度信号 → 取这一周每天入选的全部（按主题分 / 时间），不冒充排名
# 宁缺毋滥：某个池里没有够格的就不凑数。
WEEKLY_N = {"repo": 8, "community": 6, "ai": 8, "judge": 8, "bbg": 6, "policy": 6}
WEEKLY_DAYS = 7
WEEKLY_BAD_SRC = ("Crunchbase", "Term Sheet", "Fortune")   # 与 _carry_rejected 里「已移除的源」一致
WEEKLY_LABEL = {"repo": "项目与 Skill", "community": "社区风向", "ai": "AI 动向", "judge": "方向与判断", "bbg": "彭博", "policy": "政策文件"}

def weekly_range(now):
    """**上一个**完整自然周：周一 ~ 周日。周总结在周日生成（统计刚过去的这一周），之后一直展示到下一个周日。
    `now` 本身是周日时，统计的就是本周（周一到今天），所以当天傍晚那轮生成。"""
    if now.weekday() != 6:
        now = now - timedelta(days=now.weekday() + 1)      # 不是周日：退到上一个周日
    mon = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    sun = mon + timedelta(days=6)
    return mon, sun, mon.strftime("%Y-%m-%d"), sun.strftime("%Y-%m-%d")

def _wk_row(k, r, why, metric=None):
    # repo 的 source 是分类标签不是出版方，不标可信度（和每日页面、往期一致）；只标 CRED_TYPES 里的类型
    t = r.get("type", "")
    return {"key": k, "type": t, "title": r.get("title") or "", "title_zh": r.get("title_zh") or "",
            "link": r.get("link") or k, "source": r.get("source", ""), "desc_zh": r.get("desc_zh") or "",
            "summary": r.get("summary"), "repo": r.get("repo") or "", "heart": False, "clicked": False,
            "why": why, "metric": metric,
            "cred": source_cred(r.get("source", "")) if t in CRED_TYPES else None,
            "corroboration": r.get("_corroboration") if (r.get("_corroboration") or 0) > 1 else None}

def _wk_archived(archive, since, upto):
    """往期里 [since, upto] 首次上过页面的条目：key -> record。已下线的源和被否决的不算。"""
    items = archive.get("items") or {}
    week = {}
    for d, keys in (archive.get("days") or {}).items():
        if d < since or d > upto: continue
        for k in keys:
            r = items.get(k)
            if not isinstance(r, dict) or r.get("_rejected"): continue
            if (r.get("source") or "") in WEEKLY_BAD_SRC: continue
            week[k] = r
    return week

def weekly_pool(now):
    """按一周窗口重新收集能回溯一周的三栏（社区 / AI / 判断），过每日同一套规则，**不**排除已展示过的条目
    （周总结要的是这一周的全部好内容，不管它哪天上过页面）。返回 {pool: [row]}，每条带该栏的热度信号。"""
    _, _, since, upto = weekly_range(now)
    # 各采集器自带 14~35 天的窗口，这里再收紧到这一个自然周（周一到周日）
    def in_week(rows):
        return [x for x in rows if since <= (x.get("date") or "") <= upto]
    # 社区：每日的锚点（红心 / 点击）在这里不用——周总结不按个人偏好选，只用主题规则 + 热度。
    # collect_community 的相关度靠锚点算，没有锚点时 AI 帖的相关度是 0，所以出来后按 points 自己排。
    comm = sorted(in_week(collect_community([], max_n=10 ** 6, seen=set())), key=lambda x: -(x.get("points") or 0))
    # AI：中英合并，过完规则后按质量分 _q 排
    ai = in_week(collect_ai_cn(per_source=10 ** 6, seen=set()) + collect_ai_intl(per_source=10 ** 6, seen=set()))
    for x in ai:
        if not isinstance(x.get("_q"), (int, float)): x["_q"] = 0
    # 判断：国内 + 国外，同一套 judge_score 门槛和题材闸；彭博不在这里（单独一栏）
    judge = in_week(collect_judge_cn(max_n=10 ** 6, seen=set()) + collect_judge_intl(max_n=10 ** 6, seen=set()))

    return {"community": comm, "ai": ai, "judge": judge}

def build_weekly(archive, fb, now, prof=None, pool=None):
    """返回 {"from", "to", "days", "note", "sections": {栏: [row]}}。

    pool = weekly_pool() 的结果；None 时只用往期（archive）——这时社区 / AI / 判断三栏取这一周每天入选的。
    往期记录从 2026-12-13 起才存 points / _q，之前的没有热度信号：社区的这些老记录排不出来（不进周总结），
    AI / 判断的老记录按 0 分排在后面。所以 pool=None 只是兜底，正常走 weekly_pool()。"""
    _, _, since, upto = weekly_range(now)
    pool = pool or {}
    # 周日的重收集会把这一周最后一天（今天）也算进去；周一补建时这一周已经完整，统计区间更准
    out = {"from": since, "to": upto, "days": WEEKLY_DAYS, "built": now.isoformat(timespec="seconds"),
           "note": "把每天选稿的时间窗口扩大到一周：这一周的候选先过每日同一套规则，再按各栏自己的热度排"
                   "（项目看 star 净增、社区看 HN 分数、AI 看质量分、判断看判断分）。每周日更新，只在周日当天展示。"
                   "彭博、政策、项目按它们这一周上过页面的日子算——彭博的源只留一天，所以主要是最近一次采集里的。",
           "sections": {}}
    week = _wk_archived(archive, since, upto)
    hist = (load_snapshot() or {}).get("_hist", {})

    # ---- 项目：这一周上过页面的项目，按 star 净增排 ----
    # star 的基准时间用这一周周日 24:00，不用 now：周一补建时 now 已经在统计周之外了
    wk_end = (weekly_range(now)[1] + timedelta(days=1)).astimezone(timezone.utc)
    repos = []
    for k, r in week.items():
        if r.get("type") != "repo": continue
        d7, span = star_delta(hist.get(k, []), wk_end, 24 * WEEKLY_DAYS, 12, min_span=48)
        if d7 is None or d7 <= 0: continue
        repos.append((d7, span, k, r))
    repos.sort(key=lambda t: (-t[0], t[2]))
    sec = []
    for d7, span, k, r in repos[: WEEKLY_N["repo"]]:
        sec.append(_wk_row(k, r, "star +%s" % format(d7, ","), {"stars": d7, "span_h": span}))
    out["sections"]["repo"] = sec

    # ---- 社区：一周的 HN 帖，过主题规则后按 points 排；非 AI 技术帖仍受 HN_GENERIC_MAX 限制 ----
    cand = pool.get("community") or []
    if not cand:
        cand = [dict(r, key=k, points=r.get("points") or 0) for k, r in week.items()
                if r.get("type") == "community" and isinstance(r.get("points"), (int, float))]
        cand.sort(key=lambda x: -(x.get("points") or 0))
    sec, n_gen = [], 0
    for x in cand:
        if len(sec) >= WEEKLY_N["community"]: break
        if x.get("_generic") and n_gen >= HN_GENERIC_MAX: continue
        if x.get("_generic"): n_gen += 1
        pts = x.get("points") or 0
        cm = x.get("comments") or 0
        sec.append(_wk_row(x["key"], x, "%d 分 · %d 评论" % (pts, cm), {"points": pts, "comments": cm}))
    out["sections"]["community"] = sec

    # ---- AI：一周的文章，按质量分 _q 排，每个源最多 2 条（和每日一样）----
    cand = pool.get("ai") or []
    if not cand:
        cand = [dict(r, key=k, _q=r.get("_q")) for k, r in week.items()
                if r.get("type") == "ai" and isinstance(r.get("_q"), (int, float))]
    # 同一事件、同一出版方只留质量分最高的一篇（和每日一样），再按每源上限取
    cand = merge_events(_dedup_titles(cand), score_of=lambda x: x.get("_q") if isinstance(x.get("_q"), (int, float)) else 0)
    # 质量分高的在前；同分时新的在前（先按日期倒序，再稳定排序按质量分倒序）
    cand.sort(key=lambda x: x.get("date") or "", reverse=True)
    cand.sort(key=lambda x: -(x.get("_q") if isinstance(x.get("_q"), (int, float)) else 0))
    sec, cnt = [], {}
    for x in cand:
        if len(sec) >= WEEKLY_N["ai"]: break
        src = x.get("source", "")
        if cnt.get(src, 0) >= PER_SOURCE["ai"]: continue
        cnt[src] = cnt.get(src, 0) + 1
        q = x.get("_q") if isinstance(x.get("_q"), (int, float)) else 0
        sec.append(_wk_row(x["key"], x, "质量分 %d" % q, {"q": q}))
    out["sections"]["ai"] = sec

    # ---- 判断：一周的文章，按判断分排，每个源最多 3 条（和每日一样）；美国教育 / 医疗题材仍最多 1 条 ----
    cand = pool.get("judge") or []
    if not cand:
        cand = [dict(r, key=k, _score=r.get("_score")) for k, r in week.items() if r.get("type") == "judge"]
    # 同一事件、同一出版方只留判断分最高的一篇：一周窗口里同一家连发 3 篇解读同一件事的情况比一天里更多
    cand = merge_events(_dedup_titles(cand), score_of=lambda x: x.get("_score") if isinstance(x.get("_score"), (int, float)) else 0)
    # 判断分高的在前；同分时新的在前（先按日期倒序，再稳定排序按判断分倒序）
    cand.sort(key=lambda x: x.get("date") or "", reverse=True)
    cand.sort(key=lambda x: -(x.get("_score") if isinstance(x.get("_score"), (int, float)) else 0))
    sec, cnt, n_social = [], {}, 0
    for x in cand:
        if len(sec) >= WEEKLY_N["judge"]: break
        if x.get("_us_social"):
            n_social += 1
            if n_social > JUDGE_US_SOCIAL_MAX: continue
        src = x.get("source", "")
        if cnt.get(src, 0) >= PER_SOURCE["judge"]: continue
        cnt[src] = cnt.get(src, 0) + 1
        sc = x.get("_score") if isinstance(x.get("_score"), (int, float)) else 0
        sec.append(_wk_row(x["key"], x, "判断分 %d" % sc, {"score": sc}))
    out["sections"]["judge"] = sec

    # ---- 彭博 / 政策：回溯不了一周，取往期里这一周每天入选的全部 ----
    # 彭博按主题分（BBG_PRIORITY，和每日一样）排，同分时新的在前；政策按发布时间倒序
    bbg = [(len(BBG_PRIORITY.findall(r.get("title") or "")), r.get("date") or "", k, r)
           for k, r in week.items() if r.get("type") == "bbg"]
    bbg.sort(key=lambda t: t[1], reverse=True)
    bbg.sort(key=lambda t: -t[0])
    sec = []
    for prio, d, k, r in bbg[: WEEKLY_N["bbg"]]:
        sec.append(_wk_row(k, r, "彭博本周报道" + (" · 主题分 %d" % prio if prio else ""), {"prio": prio}))
    out["sections"]["bbg"] = sec
    pol = [(r.get("date") or "", k, r) for k, r in week.items() if r.get("type") == "policy"]
    pol.sort(key=lambda t: (t[0], t[1]), reverse=True)
    out["sections"]["policy"] = [_wk_row(k, r, "本周发布") for d, k, r in pol[: WEEKLY_N["policy"]]]
    return out

def build_weekly_full(archive, now):
    """完整口径：先按一周窗口重新收集社区 / AI / 判断，再组装。
    重收集失败时把异常抛给 update_weekly（由它写一份不标 full 的版本，下一轮再试）——
    不能在这里吞掉异常：否则一份「社区 / AI / 判断三栏是空的」的周总结会被当成完整版，整周不再重试。"""
    pool = weekly_pool(now)
    return build_weekly(archive, None, now, None, pool=pool)

def main():
    for stream in (sys.stdout, sys.stderr):
        try: stream.reconfigure(encoding="utf-8")
        except Exception: pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-repo", type=int, default=12)
    ap.add_argument("--max-ai", type=int, default=12, help="AI 栏目总条数（中英合并）")
    ap.add_argument("--max-policy", type=int, default=6)
    ap.add_argument("--max-judge", type=int, default=8, help="方向与判断总条数")
    ap.add_argument("--max-bbg", type=int, default=BBG_IN_JUDGE, help="彭博条数（并进判断栏）")
    ap.add_argument("--skip-github", action="store_true")
    ap.add_argument("--skip-readme", action="store_true")
    ap.add_argument("--no-write", action="store_true", help="只跑采集与选稿，不落盘")
    ap.add_argument("--weekly-only", action="store_true", help="只重算周总结，不跑每日采集（已有这一周的完整版就不重算；--force 一定重算）")
    ap.add_argument("--force", action="store_true", help="配合 --weekly-only：一定重算，按一周窗口重新收集（联网，约 9 分钟）")
    a = ap.parse_args()
    if a.weekly_only:
        weekly_only(force=a.force); return

    t0 = time.time()
    now_utc = datetime.now(timezone.utc)
    now = now_utc.astimezone(TZ)
    st = load_state()
    enrich = load_enrich()

    # 已展示过的条目不再当「新条目」捞回来（否则 RSS 里还在的旧文天天重复入选）。
    # 停留期内的旧条目由 carry_over() 带回（有 TTL、红心/点过的不带），两条路分开。
    seen = set(st["shown"].keys())
    log("[1/5] 抓取各线 ...")
    ai_cn = collect_ai_cn(3, seen)
    ai_intl = collect_ai_intl(3, seen)
    policy = collect_policy(a.max_policy, seen)
    # 部委文件在同一上限内补足：国务院文件层级更高、排前面；国务院那边没新文件时（常见）部委填上
    policy += collect_policy_bm(a.max_policy - len(policy), seen)
    judge_cn = collect_judge_cn(4, seen)
    judge_intl = collect_judge_intl(5, seen)
    bbg = collect_bbg(a.max_bbg, seen)
    for name, rows in (("AI·国内", ai_cn), ("AI·国际", ai_intl), ("政策（含部委）", policy), ("判断·国内", judge_cn), ("判断·国外", judge_intl), ("彭博快览", bbg)):
        log(f"      {name}: {len(rows)}")
    # 彭博条目再试着接雅虎的全文副本（每轮只多抓 1 次列表页 + 命中条目的正文；失败不影响采集）
    bbg_attach_yahoo(bbg)

    repo_items, pool = [], {}
    # 红心（feedback.json + me.json 各设备）：项目栏里「你关注过」的仓库有净增时要看到，所以在项目栏之前读。
    # /me 同步的红心（手机/PC 各自浏览器里的）也并入，保证跨设备红心都参与
    fb_prev = read_json(os.path.join(OUT, "feedback.json"), {"clicks": {}, "hearts": []})
    me_all = read_json(os.path.join(OUT, "me.json"), {})
    if isinstance(me_all, dict):
        for _d in me_all.values():
            for _k in (_d.get("hearts") or []) if isinstance(_d, dict) else []:
                if _k not in fb_prev.setdefault("hearts", []): fb_prev["hearts"].append(_k)
    # 红心里的 GitHub 仓库（full_name 形式：owner/repo，不是 URL）
    heart_repos = {k for k in (fb_prev.get("hearts") or []) if isinstance(k, str) and "/" in k and not k.startswith("http")}
    if a.skip_github:
        # 跳过刷新时沿用上一轮的 repo 条目，避免页面上的项目栏被清空
        prev = read_json(os.path.join(OUT, "data.json"), {"groups": {}}).get("groups", {})
        repo_items = [dict(x) for x in prev.get("repo", [])]
        log(f"      （跳过 GitHub，沿用上一轮 {len(repo_items)} 条）")
    if not a.skip_github:
        log("[2/5] GitHub 候选池 ...")
        pool = collect_github_pool()
        log(f"      候选 {len(pool)} 个；刷新已追踪 {len(st['tracked'])} 个 ...")
        pool = refresh_tracked(st["tracked"], pool)
        log(f"      合并后 {len(pool)} 个")
        snap = update_snapshot(pool, st["tracked"], now_utc)
        # 展示过的项目降权 / 让位：按 archive 里的首次展示日算（pick_repos）
        _arch_r = load_archive()
        _first_r = {k: (v.get("first") or "") for k, v in _arch_r.get("items", {}).items()
                    if isinstance(v, dict) and v.get("type") == "repo" and (v.get("first") or "")}
        picked = pick_repos(pool, snap, now_utc, a.max_repo, first_shown=_first_r, hearts=heart_repos)
        n_new = sum(1 for x in picked if not x.get("seen"))
        n_heart = sum(1 for x in picked if x.get("heart"))
        # 「你关注过」的条目多数之前展示过，所以这三个数不互斥：新上榜 + 展示过 = 总数；你关注过是其中带 heart 的
        log(f"      项目栏：新上榜 {n_new} / 展示过 {len(picked) - n_new}；其中「你关注过」{n_heart}（红心仓库共 {len(heart_repos)} 个）")
        log(f"[3/5] 读取 {len(picked)} 个展示仓库的 README ...")
        for x in picked:
            readme = "" if a.skip_readme else github_readme(x["fn"])
            item = build_repo_item(x, readme)
            item["_readme_hash"] = hkey(readme[:400])
            repo_items.append(item)
        tracked_all = sorted({fn for fn, r in pool.items() if repo_is_ai(r) or r.get("_generic")} | set(st["tracked"]))
        st["tracked"] = tracked_all[:1500]

    # 社区风向：用你的红心/点击做锚点（fb_prev 在项目栏之前已经读了，这里直接用）
    prev_data = read_json(os.path.join(OUT, "data.json"), {"groups": {}, "updated": ""})
    prev_groups = prev_data.get("groups", {})
    anchors = community_anchors(fb_prev, prev_groups, st.get("anchors"))
    # 持久化红心对应的锚点文本（项目滚出页面后仍生效）
    idx_all = {r["key"]: r for rows in prev_groups.values() for r in rows}
    for k in fb_prev.get("hearts", []):
        r = idx_all.get(k)
        if r and r.get("type") != "policy":
            st.setdefault("anchors", {})[k] = anchor_text(r)
    community = collect_community(anchors, max_n=6, seen=seen)
    log(f"      社区风向: {len(community)}（锚点 {len(anchors)} 段）")

    # AI 栏目（2026-12-11 用户拍板「国内源不保底，优先考虑质量」）：中英合并，按质量分 _q 倒序，每个源最多 per_source 条。
    #   旧版是「国内保底 5 条 + 时间倒序」，结果 AI 栏 6 条里 6 条是国内资讯站的厂商稿 / 榜单 / 视频生成，用户全部屏蔽。
    #   现在：深度博客 / 有判断句的文章排前面；量子位这类新闻站要靠判断句密度证明自己。
    def blend_ai(cn_rows, intl_rows, total, per_source=2, per_news=3):
        rows = [x for x in cn_rows + intl_rows]
        for x in rows:
            if not isinstance(x.get("_q"), (int, float)): x["_q"] = 0
        rows.sort(key=lambda r: (-r["_q"], r.get("date", "")), reverse=True)   # 同分时新的在前
        rows.sort(key=lambda r: -r["_q"])
        cnt, picked = {}, []
        for x in rows:
            if len(picked) >= total: break
            src = x.get("source", "")
            cap = per_news if src in INTL_NEWS_SRC else per_source
            if cnt.get(src, 0) >= cap: continue
            cnt[src] = cnt.get(src, 0) + 1
            picked.append(x)
        return picked
    ai_all = blend_ai(ai_cn, ai_intl, a.max_ai, per_source=2, per_news=3)
    # 判断栏目：国内保底 3（用户没说改判断栏的配额；判断栏有 judge_score 质量门槛 + ai_relevance 降权）
    def blend(cn_rows, intl_rows, total, min_cn, per_source=2):
        picked, seen_src, seen_key = [], {}, set()
        def take(rows, cap, quota):
            n = 0
            for x in sorted(rows, key=lambda r: r.get("date", ""), reverse=True):
                if n >= quota or len(picked) >= cap: break
                if x["key"] in seen_key or seen_src.get(x["source"], 0) >= per_source: continue
                seen_key.add(x["key"]); seen_src[x["source"]] = seen_src.get(x["source"], 0) + 1
                picked.append(x); n += 1
        take(cn_rows, total, min_cn)                    # ① 先给国内保底
        take(intl_rows, total, total)                   # ② 再补国际
        take(cn_rows, total, total)                     # ③ 还有多余名额，国内继续补
        take(intl_rows, total, total)
        return picked[:total]
    judge_all = blend(judge_cn, judge_intl, a.max_judge, min_cn=3, per_source=3)
    # 慢源停留：上一轮还没过期、没红心/点过的条目带回来，但新条目优先
    # 已屏蔽（feedback.hidden ∪ me.json 各设备 hidden）：不占「每源最多 N 条」的名额，也不进今日重点
    fb_hidden = set((fb_prev.get("hidden") or []))
    for _d in ((me_all.values() if isinstance(me_all, dict) else [])):
        if isinstance(_d, dict): fb_hidden |= set(_d.get("hidden") or [])
    _arch0 = load_archive()
    _first = {k: (v.get("first") or "") for k, v in _arch0.get("items", {}).items() if isinstance(v, dict)}
    carried = carry_over(prev_groups, now, fb_prev, first_shown=_first, archive=_arch0)
    for k, cap in (("ai", a.max_ai), ("policy", a.max_policy), ("judge", a.max_judge)):
        fresh = {"ai": ai_all, "policy": policy[:a.max_policy], "judge": judge_all}[k]
        fresh_keys = {x["key"] for x in fresh}
        old = [x for x in carried.get(k, []) if x["key"] not in fresh_keys]
        if k == "ai":
            # 停留期带回来的旧 AI 条目：补质量分，否则在 blend_ai 之后的排序里当 0 分
            for x in old:
                if not isinstance(x.get("_q"), (int, float)):
                    x["_q"] = ai_quality(x.get("title", ""), x.get("desc", "")) + (15 if x.get("source") in AI_DEEP_SRC else 0)
        fresh_old = [x for x in old if not x.get("_stale")]
        stale_old = sorted((x for x in old if x.get("_stale")), key=lambda x: x.get("date", ""), reverse=True)
        # 新条目 + 停留期内的旧条目按「发布日期」倒序，一视同仁
        merged = sorted(fresh + fresh_old, key=lambda x: x.get("date", ""), reverse=True)
        # 同一事件、同一出版方连发多篇 → 只留分数最高的一篇（2026-12-13：第一财经对中央经济工作会议一天 3 篇解读）。
        # 已屏蔽的条目不参与合并：否则「屏蔽了 A 稿」会把同事件的 B 稿放出来，屏蔽等于失效。
        merged = merge_events([x for x in merged if x["key"] not in fb_hidden]) + [x for x in merged if x["key"] in fb_hidden]
        # 合并后再套一次「每个源最多 N 条」：blend 只管 fresh，carry 进来的不受限——
        # 否则第一财经一天发 8 篇就能把 Term Sheet / Elad Gil 全挤掉（2026-12-10 实际发生）
        groups_k = _cap_per_source(_dedup_titles(merged), cap, PER_SOURCE.get(k, 99), skip=fb_hidden)
        if k == "judge":
            # 英文教育 / 医疗判断整栏最多 JUDGE_US_SOCIAL_MAX 条（含停留带回来的；fresh 优先）——质量 >> 中国 > 美国
            for x in groups_k:
                if "_us_social" not in x and not re.search(r"[\u4e00-\u9fff]", x.get("title") or ""):
                    x["_us_social"] = is_us_social(x.get("title") or "")
            _n = 0
            groups_k = [x for x in groups_k if not x.get("_us_social") or (_n := _n + 1) <= JUDGE_US_SOCIAL_MAX]
        # 停留期外的旧条目只兜底到 cap 的一半：栏目不空，但也不会整栏都是几天前的东西
        floor = (cap + 1) // 2
        if len(groups_k) < floor:
            groups_k += stale_old[: floor - len(groups_k)]
        if k == "ai": ai_all = groups_k
        elif k == "policy": policy = groups_k
        else: judge_all = groups_k
    for x in ai_all + judge_all:
        # 已展示过的轻微降权（只影响排序）。老 carry 条目没有 _score → 当 0
        if not isinstance(x.get("_score"), (int, float)): x["_score"] = 0
        if x["key"] in st["shown"]: x["_score"] -= 1
        if x["key"] in st["shown"] and isinstance(x.get("_q"), (int, float)): x["_q"] -= 3
    # 彭博并进判断栏（用户 2026-12-10：「判断里面有彭博社」）。彭博条目 type 仍是 bbg（App 里显示紫色 + 作者 + 不抓正文）。
    for x in bbg: x["_score"] = 1
    judge_all = judge_all + bbg
    groups = {
        "repo": repo_items,
        "community": community,
        "ai": ai_all,
        "policy": policy,
        "judge": judge_all,
    }

    all_items = groups["ai"] + groups["judge"] + groups["repo"] + groups["community"]
    apply_enrichment(all_items, enrich)
    need = sum(len(x.get("_need_tr", [])) for x in all_items)
    need_sum = sum(1 for x in groups["repo"] if x.get("_need_sum"))
    log(f"[4/5] 增强缺口：待翻译 {need} 段，待总结项目 {need_sum} 个")
    # GLM 自动补缺（有人工译文的不会被覆盖：哈希命中就不在 _need_* 里）
    if (need or need_sum) and GLM_KEY:
        n_tr, n_sum, n_bad = auto_enrich(all_items, enrich)
        log(f"      GLM 补齐：翻译 {n_tr} 段，总结 {n_sum} 个" + (f"，{n_bad} 段译文未通过核对（不入库，留给人工）" if n_bad else ""))
        if n_tr or n_sum or n_bad:
            save_enrich(enrich)
            # 重新贴一遍：补上的也要显示在本次页面里
            apply_enrichment(all_items, enrich)
            need = sum(len(x.get("_need_tr", [])) for x in all_items)
            need_sum = sum(1 for x in groups["repo"] if x.get("_need_sum"))
    elif (need or need_sum) and not GLM_KEY:
        log("      （未配置 IR_GLM_KEY，缺口留给人工）")
    if need or need_sum:
        log(f"      仍缺：翻译 {need} 段，总结 {need_sum} 个")

    if a.no_write:
        log("(no-write) 结束"); return

    # 红心 / 屏蔽画像：判断栏和 AI 栏在门槛内按画像重排（只改顺序，不改入选）
    fb_hearts = set((fb_prev.get("hearts") or []))
    _arch_p = load_archive()
    prof = interest_profile(fb_hearts, groups, _arch_p, fb_hidden)
    # 归档前先排好序（归档要用 _score，所以 pop 挪到归档之后）
    for k in groups:
        if k not in ("repo",):
            # 判断栏：判断文章按（分数 + 画像偏好）排，彭博（type=bbg）整体保持在后面、内部保持采集时的顺序
            if k == "judge":
                art = personal_rank([x for x in groups[k] if x.get("type") != "bbg"], prof)
                bb = [x for x in groups[k] if x.get("type") == "bbg"]
                groups[k] = art + bb
            elif k == "ai":
                groups[k] = personal_rank(groups[k], prof, field="_q", w=(10.0, 8.0))
            else:
                groups[k] = personal_rank(groups[k], prof)
    # 归档前生成焦点（归档后 _score 会被 pop 掉；focus 只要 key，不需要分数）。不感兴趣的排除。
    focus = build_focus(groups, fb_hearts, hidden=fb_hidden, archive=_arch_p)
    data = {"updated": datetime.now(TZ).isoformat(), "groups": groups, "focus": focus,
            "meta": {"pending_tr": need, "pending_sum": need_sum, "github_pool": len(pool),
                     "star_note": "24h/7d 为两次本地快照之间的 star 净变化；未满一天显示「数据积累中」。"}}
    # 来源可信度（重要度之外的另一个数）：只展示，不改入选。按 source 现算，所以等级表调整后下一轮就生效。
    for k in groups:
        if k not in CRED_TYPES: continue
        for x in groups[k]:
            if x.get("type") == "repo": continue
            x["cred"] = source_cred(x.get("source", ""))
    # 先打上「本次展示时间」再落盘：前端据此显示「停留 N 天」
    for k in groups:
        for x in groups[k]:
            if not x.get("_shown_at"): x["_shown_at"] = now.isoformat()
    write_json(os.path.join(OUT, "data.json"), data)
    feed_events = [x for k in ("repo", "community", "ai", "policy", "judge") for x in groups[k]]
    write_text(os.path.join(OUT, "feed.xml"), build_rss(feed_events, now))
    write_text(os.path.join(OUT, "report.md"), build_report(groups, now))
    # 归档：所有曾入选的条目，按「首次展示日」归档，永久保留（红心/点击记录独立存储，不受影响）
    arch = load_archive()
    today = now.strftime("%Y-%m-%d")
    for k, rows in groups.items():
        for x in rows:
            key = x["key"]
            rec = arch["items"].get(key)
            if rec is None:
                arch["items"][key] = {
                    "type": k, "source": x.get("source", ""), "title": x.get("title", ""),
                    "title_zh": x.get("title_zh", ""), "link": x.get("link", ""),
                    "desc_zh": x.get("desc_zh") or "", "date": x.get("date", ""),
                    "repo": x.get("repo", ""), "summary": x.get("summary") or None,
                    "region": x.get("region", ""), "_score": x.get("_score"), "author": x.get("author", ""),
                    "first": today, "last": today,
                }
                # 周总结要用的热度信号：AI 的质量分 _q、HN 的 points / comments。归档后 _q 会被 pop，所以在这里留一份
                for src_f, dst_f in (("_q", "_q"), ("points", "points"), ("comments", "comments")):
                    v = x.get(src_f)
                    if isinstance(v, (int, float)): arch["items"][key][dst_f] = v
                # 往期按「首次入选日」归档：一条内容只出现在它第一次上页面的那天，不重复
                arch["days"].setdefault(today, []).append(key)
            else:
                rec["last"] = today
                if x.get("title_zh"): rec["title_zh"] = x["title_zh"]
                if x.get("desc_zh"): rec["desc_zh"] = x["desc_zh"]
                if x.get("repo"): rec["repo"] = x["repo"]
                if x.get("summary"): rec["summary"] = x["summary"]
    # days 去重
    for d, keys in arch["days"].items(): arch["days"][d] = sorted(set(keys))
    save_archive(arch)
    # 归档之后再把内部字段清掉（前端不需要）
    for k in groups:
        for x in groups[k]:
            # _rel（HN 匹配度）和 _generic（HN 技术帖标签）是前端要显示的，不清。
            # 2026-12-11 修：之前把 _rel 也 pop 了，App / Web 的「匹配 N%」一直是 0%。
            for f in ("_why", "_readme", "_need_tr", "_need_sum", "_stale", "_from_archive", "_dup_dropped", "_same_event_dropped", "_carried", "_score_rank", "_dt", "_q", "_ai_rel", "_us_social"):
                x.pop(f, None)
            # _corroboration（同一事件有几个出版方在报）是前端要显示的，不清；只有 1 家时不带这个字段
            if x.get("_corroboration") is not None and x["_corroboration"] <= 1: x.pop("_corroboration", None)
            if x.get("_rel") is None: x.pop("_rel", None)
            if not isinstance(x.get("_score"), (int, float)): x.pop("_score", None)
            st["shown"][x["key"]] = now.isoformat()
    write_json(os.path.join(OUT, "data.json"), data)     # 再写一次：去掉内部字段后的版本
    # 保留期必须比最长的采集窗口长（judge 低频源 120 天），否则旧文到期后又变「新条目」
    st["shown"] = {k: v for k, v in st["shown"].items() if v >= (now - timedelta(days=SHOWN_KEEP_DAYS)).isoformat()}
    write_json(STATE, st)
    save_enrich(enrich)
    # 周总结：归档之后算（今天刚上页面的也算进去）。失败不影响采集——周总结只是附加输出。
    # 已经有这一周的完整版就跳过；还没有（周日、周日那轮失败了、新装）才按一周窗口重新收集（联网，约 9 分钟）。
    try:
        update_weekly(load_archive(), now)
    except Exception as e:
        log(f"  [weekly] {type(e).__name__}: {str(e)[:80]}")
    log(f"[5/5] 完成，用时 {int(time.time() - t0)}s；输出 {sum(len(v) for v in groups.values())} 条")

def write_weekly(w):
    write_json(os.path.join(OUT, "weekly.json"), w)

def update_weekly(archive, now, force=False):
    """周总结的调度：**每周日生成一次，之后固定到下一个周日**，周中不随采集 / 红心变化。

    生成和展示是两回事：这里只管生成（服务端不判断星期几，weekly.json 每天都提供）；
    「只在周日当天展示」是客户端按本地时间判断的（App: Weekly.shouldShow；网页: weeklyShown）。
    服务器是 UTC，北京周日早上 07:30 它还是周六，所以不能在服务端按日期藏文件。
    **已知后果**：周日那两轮都失败、或服务器那天宕机时，周一会补建这一期，但周一不展示——
    而下周日生成的又是新一期（同一个文件，会被覆盖），所以补建的那一期用户看不到。改调度要用户定，见 NOTES。

    统计的是上一个完整自然周（周一到周日）。周日的两轮（07:30 / 17:30）里哪一轮先到就生成哪一轮
    （weekly_range 在周日当天统计的就是本周），之后整周都不再动。
    判断依据是 weekly.json 里的 from / to + full：
      * 已经有这一周的**完整版** → 什么都不做（周日生成过一次就不再动；之后六天每轮也都直接跳过）
      * 还没有完整版、今天是周日 → 完整口径：按一周窗口重新收集社区 / AI / 判断，过同一套规则
      * 还没有完整版、今天不是周日（周日那轮失败了、或新装）→ 补建完整口径；联网失败时退回只用往期的版本，
        但不标 full，这样下一轮会再试
    force = True 时无视「已生成」，一定重算完整口径（手动 / 调试用）。"""
    _, _, since, upto = weekly_range(now)
    path = os.path.join(OUT, "weekly.json")
    cur = read_json(path, None)
    if not force and isinstance(cur, dict) and cur.get("from") == since and cur.get("to") == upto and cur.get("full"):
        log("      周总结：这一周已经生成过，不重算")
        return cur
    try:
        w = build_weekly_full(archive, now)
    except Exception as e:
        log(f"      [weekly] 完整口径失败，退回只用往期：{type(e).__name__}: {str(e)[:80]}")
        w = build_weekly(archive, None, now)
        w["full"] = False
        how = "只用往期的版本（下一轮再试完整口径）"
    else:
        w["full"] = True
        how = "完整口径（按一周窗口重新收集）"
    write_weekly(w)
    log("      周总结已更新 · %s · %s ~ %s：" % (how, w["from"], w["to"]) + "  ".join(f"{k} {len(v)}" for k, v in w["sections"].items()))
    return w

def weekly_only(force=False):
    """只重算周总结，按调度规则走（已有这一周的完整版就不重算）。--force 时一定按完整口径重算（联网，约 9 分钟）。"""
    return update_weekly(load_archive(), datetime.now(TZ), force=force)

def regenerate_outputs():
    """不联网：读现有 data.json + enrich_cache → 重新应用译文/总结 → 重写 data.json / feed.xml / report.md。
    供 serve.py 的 /admin/translations 在导入译文后调用，让页面立即生效。返回 True/False。"""
    data_path = os.path.join(OUT, "data.json")
    if not os.path.isfile(data_path): return False
    data = read_json(data_path, None)
    if not data or not isinstance(data.get("groups"), dict): return False
    enrich = load_enrich()
    all_items = [x for rows in data["groups"].values() for x in rows]
    apply_enrichment(all_items, enrich)
    # 口径与 main() 一致：repo 的标题/描述译文由项目总结覆盖，不计入 pending_tr
    need = sum(len(x.get("_need_tr", [])) for x in all_items if x.get("type") != "repo")
    need_sum = sum(1 for x in all_items if x.get("_need_sum"))
    for x in all_items:
        x.pop("_score", None); x.pop("_need_tr", None); x.pop("_need_sum", None)
    data.setdefault("meta", {})["pending_tr"] = need
    data["meta"]["pending_sum"] = need_sum
    data.setdefault("focus", [])   # 导入译文不重算焦点，沿用
    try:
        now = datetime.fromisoformat(data["updated"])
    except Exception:
        now = datetime.now(TZ)
    write_json(data_path, data)
    feed_events = [x for k in ("repo", "community", "ai", "policy", "judge") if k in data["groups"] for x in data["groups"][k]]
    write_text(os.path.join(OUT, "feed.xml"), build_rss(feed_events, now))
    write_text(os.path.join(OUT, "report.md"), build_report(data["groups"], now))
    return True

if __name__ == "__main__":
    main()