// Info Radar — 本地状态。
//   * 服务端是红心/已读/不感兴趣的主存储；本地另存一份「上次同步的内容」+ 列表 + 正文 + 译文，启动秒开、离线可读。
//   * 磁盘缓存（应用私有目录/.info-radar/cache/）：
//       cache.json          上次的 /api/list（groups / focus / me）
//       archive.json        上次的往期
//       articles/<h>.json   打开过的正文 + 译文（LRU，最多 MAX_ARTICLES 篇；按需读取，启动不全量加载）
import 'dart:convert';
import 'dart:io';
import 'models.dart';
import 'api.dart';

const MAX_ARTICLES = 300;

class Store {
  final Api api;
  final Directory? dir;          // 缓存目录；null = 不落盘
  RadarData? data;
  Map<String, dynamic>? archiveRaw;
  DateTime? lastLoaded;          // 上次成功联网的时间（5 分钟内不重复拉）
  bool online = true;
  bool fromCache = false;        // 当前显示的是磁盘缓存（还没联网刷到新的）
  String? lastError;
  int _changes = 0;              // 本地改动计数
  bool _dirty = false;           // 有还没确认同步到服务端的本地改动
  Store(this.api, this.dir);

  // ---- 正文 / 译文（内存 + 磁盘） ----
  final Map<String, List<String>> _articleCache = {};            // url -> 段落
  final Map<String, Map<String, String>> _trByArticle = {};      // url -> {英文段落: 中文}
  final Map<String, String> _trCache = {};                       // 英文段落 -> 中文（本会话翻过的，跨文章复用）
  int _persistCount = 0;

  /// 本地缓存过的正文（内存 → 磁盘，按需读）。没有返回 null。
  List<String>? cachedArticle(String url) {
    var c = _articleCache[url];
    if (c == null) {
      final j = _readArticleFile(url);
      if (j == null) return null;
      final paras = j['paras'];
      c = paras is List ? paras.map((e) => e.toString()).toList() : <String>[];
      _articleCache[url] = c;
      final zh = j['zh'];
      if (zh is Map) _trByArticle[url] = zh.map((k, v) => MapEntry(k.toString(), v.toString()));
    }
    _persistArticle(url);        // 算一次「打开」：刷新 LRU 时间
    return c;
  }

  /// 某篇文章本地已有的译文 {英文段落: 中文}
  Map<String, String> trsOf(String url) => _trByArticle[url] ?? const {};

  /// 本会话翻过的段落译文（跨文章也能命中）
  String? cachedTr(String en) => _trCache[en];

  static String _h(String url) {
    var h = 0;
    for (final c in url.codeUnits) { h = (h * 31 + c) & 0x7fffffff; }
    return h.toRadixString(16);
  }

  File? _articleFile(String url) => dir == null ? null : File('${dir!.path}/articles/${_h(url)}.json');

  Map<String, dynamic>? _readArticleFile(String url) {
    final f = _articleFile(url);
    if (f == null) return null;
    try {
      if (!f.existsSync()) return null;
      final j = jsonDecode(f.readAsStringSync());
      // 文件名是 url 的哈希，极小概率撞车：核对里面存的 url
      if (j is Map<String, dynamic> && j['url'] == url) return j;
    } catch (_) {}
    return null;
  }

  /// 正文抓到了：内存 + 落盘
  void cacheArticle(String url, List<String> paras) {
    _articleCache[url] = paras;
    _persistArticle(url);
  }

  /// 译文归到文章下（重进 / 刷新后打开即显示），同时记进本会话的全局索引
  void cacheTrFor(String url, String en, String zh) {
    _trCache[en] = zh;
    if (_articleCache[url] == null) return;      // 正文没缓存就不用落盘
    (_trByArticle[url] ??= {})[en] = zh;
    _persistArticle(url);
  }

  void _persistArticle(String url) {
    final f = _articleFile(url);
    final paras = _articleCache[url];
    if (f == null || paras == null) return;
    try {
      f.parent.createSync(recursive: true);
      final tmp = File('${f.path}.tmp');
      tmp.writeAsStringSync(jsonEncode({
        'url': url, 'paras': paras, 'zh': _trByArticle[url] ?? {},
        'at': DateTime.now().millisecondsSinceEpoch,
      }), flush: true);
      tmp.renameSync(f.path);
      if (++_persistCount % 25 == 1) _evictArticles();
    } catch (_) {}
  }

  /// 正文缓存 LRU：超过 MAX_ARTICLES 篇删最久没打开的（按文件修改时间）
  void _evictArticles() {
    if (dir == null) return;
    try {
      final d = Directory('${dir!.path}/articles');
      if (!d.existsSync()) return;
      final files = d.listSync().whereType<File>().where((f) => f.path.endsWith('.json')).toList();
      if (files.length <= MAX_ARTICLES) return;
      files.sort((a, b) => a.lastModifiedSync().compareTo(b.lastModifiedSync()));
      for (final f in files.take(files.length - MAX_ARTICLES)) { try { f.deleteSync(); } catch (_) {} }
    } catch (_) {}
  }

  // ---- 列表缓存 ----
  File? get _cacheFile => dir == null ? null : File('${dir!.path}/cache.json');
  File? get _archiveFile => dir == null ? null : File('${dir!.path}/archive.json');

  /// 启动时先读磁盘：有就立刻可用（fromCache=true），随后 load() 联网刷新。返回是否命中。
  bool loadFromDisk() {
    final f = _cacheFile;
    if (f == null) return false;
    try {
      if (!f.existsSync()) return false;
      final j = jsonDecode(f.readAsStringSync());
      if (j is Map<String, dynamic>) {
        data = RadarData.fromJson(j);
        fromCache = true;
        return true;
      }
    } catch (_) {}
    return false;
  }

  void _saveListCache() {
    final f = _cacheFile;
    final d = data;
    if (f == null || d == null) return;
    try {
      f.parent.createSync(recursive: true);
      final tmp = File('${f.path}.tmp');
      tmp.writeAsStringSync(jsonEncode({
        'updated': d.updated,
        'meta': d.meta,
        'groups': d.groups.map((k, v) => MapEntry(k, v.map((x) => x.toRawJson()).toList())),
        'focus': d.focusKeys.map((k) => {'key': k, 'reasons': d.focusReasons[k]?.split(' · ') ?? []}).toList(),
        // 周总结原样存一份：离线 / 启动秒开时也能看到
        'weekly': {'from': d.weekly.from, 'to': d.weekly.to, 'note': d.weekly.note, 'full': d.weekly.full,
          'sections': d.weekly.sections.map((k, v) => MapEntry(k, v.map((r) => {
            'key': r.key, 'type': r.type, 'title': r.title, 'title_zh': r.titleZh, 'link': r.link, 'source': r.source,
            'desc_zh': r.descZh, 'repo': r.repo, 'heart': r.heart, 'why': r.why, 'alt': r.alt,
            if (r.summary != null) 'summary': {'title_zh': r.summary!.titleZh, 'desc_zh': r.summary!.descZh, 'what': r.summary!.what, 'can': r.summary!.can, 'effect': r.summary!.effect},
            if (r.stars != null) 'metric': {'stars': r.stars, 'span_h': r.spanH},
          }).toList()))},
        'bbg_full': d.fullTextLinks,
        'me': {'hearts': d.hearts.toList(), 'read': d.read.toList(), 'hidden': d.hidden.toList()},
      }), flush: true);
      tmp.renameSync(f.path);
    } catch (_) {}
  }

  /// 联网刷新。失败时保留现有内容（磁盘缓存或上次的），只把 online 置 false。
  Future<void> load({bool force = false}) async {
    if (!force && data != null && lastLoaded != null &&
        DateTime.now().difference(lastLoaded!) < const Duration(minutes: 5)) {
      return;
    }
    final old = data;
    try {
      if (api.password.isNotEmpty && !online) await api.login();
      final fresh = await api.list();
      // 有还没确认同步上去的本地改动（离线时点的红心 / 屏蔽等）：本地为准，别被服务端旧状态冲掉
      if (old != null && _dirty) {
        fresh.hearts.addAll(old.hearts);
        fresh.read.addAll(old.read);
        fresh.hidden.addAll(old.hidden);
      }
      data = fresh;
      lastLoaded = DateTime.now();
      online = true;
      lastError = null;
      fromCache = false;
      _saveListCache();
      if (_dirty) _sync();
    } on ApiException catch (e) {
      online = false;
      lastError = e.message;
      if (data == null) rethrow;
    }
  }

  /// 往期：内存 → 磁盘 → 联网。离线时至少能用磁盘上的。
  Future<void> loadArchive({bool force = false}) async {
    if (!force && archiveRaw != null) return;
    final f = _archiveFile;
    if (archiveRaw == null && f != null) {
      try {
        if (f.existsSync()) {
          final j = jsonDecode(f.readAsStringSync());
          if (j is Map<String, dynamic>) archiveRaw = j;
        }
      } catch (_) {}
    }
    try {
      final j = await api.archive();
      archiveRaw = j;
      _archiveIdx = null;
      if (f != null) {
        try {
          f.parent.createSync(recursive: true);
          final tmp = File('${f.path}.tmp');
          tmp.writeAsStringSync(jsonEncode(j), flush: true);
          tmp.renameSync(f.path);
        } catch (_) {}
      }
    } catch (_) {
      if (archiveRaw == null) rethrow;
    }
  }

  /// archive 里的记录（所有曾入选的条目，永久保留），按 key 索引
  Map<String, dynamic>? _archiveIdx;
  Map<String, dynamic> get _archiveItems {
    if (_archiveIdx == null) {
      final m = <String, dynamic>{};
      final items = (archiveRaw?['items'] as Map<String, dynamic>? ?? {});
      items.forEach((k, v) { if (v is Map<String, dynamic>) m[k] = v; });
      _archiveIdx = m;
    }
    return _archiveIdx!;
  }

  /// 按 key 找条目：先查当前页面（groups），没有再查往期（archive）。
  Item? itemByKey(String key) {
    final d = data;
    if (d != null) {
      for (final rows in d.groups.values) {
        for (final r in rows) { if (r.key == key) return r; }
      }
    }
    final j = _archiveItems[key];
    if (j == null) return null;
    return _withFullText(Item.fromJson(j, (j['type'] as String?) ?? 'ai'));
  }

  /// 彭博条目：服务端库里有全文副本、但条目上还没带 alt 时补上（副本常是采集之后才补到的）。
  /// 阅读页只看 alt 有没有：有 → 抓正文；没有 → 只显示导语。
  Item _withFullText(Item x) {
    final alt = data?.fullTextLinks[x.link];
    return (x.type == 'bbg' && x.alt == null && alt != null) ? x.withAlt(alt) : x;
  }

  List<Item> readItems() {
    final d = data;
    if (d == null) return [];
    return d.read.map((k) => itemByKey(k)).whereType<Item>().where((x) => !isHidden(x.key)).toList();
  }

  /// 已屏蔽的条目（能找到原文的）
  List<Item> hiddenItems() {
    final d = data;
    if (d == null) return [];
    return d.hidden.map((k) => itemByKey(k)).whereType<Item>().toList();
  }

  bool isHeart(String key) => data?.hearts.contains(key) ?? false;
  bool isRead(String key) => data?.read.contains(key) ?? false;
  bool isHidden(String key) => data?.hidden.contains(key) ?? false;

  // ---- 本地改动：立刻生效 + 落盘 + 上报 ----
  void _changed() { _dirty = true; _changes++; }

  /// 把红心/已读/屏蔽整份同步到服务端；成功且期间没有新改动 → 清脏标记
  Future<void> _sync() async {
    final d = data;
    if (d == null) return;
    final c = _changes;
    final ok = await api.syncMe(d.hearts, d.read, hidden: d.hidden);
    if (ok && c == _changes) _dirty = false;
  }

  /// 不感兴趣：隐藏 + 上报。val=false = 恢复。返回这次是否真的改了状态（已隐藏的再隐藏 → false，调用方不必提示）
  bool hide(String key, {bool val = true}) {
    final d = data;
    if (d == null) return false;
    if (val) {
      if (!d.hidden.add(key)) return false;
      d.hearts.remove(key);          // 屏蔽和关注是矛盾的
    } else {
      if (!d.hidden.remove(key)) return false;
    }
    _changed();
    api.track('hide', key, val ? 1 : 0);
    _saveListCache();
    _sync();
    return true;
  }

  void toggleHeart(String key) {
    final d = data;
    if (d == null) return;
    if (!d.hearts.remove(key)) d.hearts.add(key);
    _changed();
    api.track('heart', key, d.hearts.contains(key) ? 1 : 0);
    _saveListCache();
    _sync();
  }

  void markRead(String key) {
    final d = data;
    if (d == null) return;
    if (!d.read.add(key)) return;
    _changed();
    api.track('click', key);
    _saveListCache();
    _sync();
  }

  static const briefOrder = ['repo', 'community', 'ai', 'judge'];

  /// 过滤掉不感兴趣的
  List<T> _vis<T>(Iterable<T> rows, String Function(T) keyOf) => rows.where((x) => !isHidden(keyOf(x))).toList();

  /// 「今日重点」：服务端 focus（生成时已排除 hidden；这里再过滤一次，屏蔽立即生效）→ 兜底按规则算
  List<Item> focusItems() {
    final d = data;
    if (d == null) return [];
    if (d.focusKeys.isNotEmpty) {
      final out = <Item>[];
      for (final k in d.focusKeys) {
        if (isHidden(k)) continue;
        final it = itemByKey(k);
        if (it != null && !out.any((x) => x.key == k)) out.add(it);
      }
      return out;
    }
    final judge = (d.groups['judge'] ?? []).where((x) => !isHidden(x.key)).toList();
    final ai = (d.groups['ai'] ?? []).where((x) => !isHidden(x.key)).toList();
    return [
      ...judge.where((x) => x.type != 'bbg').take(2),
      ...judge.where((x) => x.type == 'bbg').take(2),
      ...ai.take(2),
    ];
  }

  List<Item> briefPreview(String k) => _vis((data?.groups[k] ?? const <Item>[]), (x) => x.key).toList().take(2).toList();

  List<Item> itemsOf(String tab) {
    final d = data;
    if (d == null) return [];
    Iterable<Item> rows;
    if (tab == 'all') {
      rows = [for (final k in ['repo', 'community', 'ai', 'judge']) ...(d.groups[k] ?? [])];
    } else {
      rows = d.groups[tab] ?? [];
    }
    return _vis(rows, (x) => x.key);
  }
}