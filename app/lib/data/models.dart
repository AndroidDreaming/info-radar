// Info Radar — 数据模型。字段与服务端 /api/list（即 data.json）一一对应。
// 服务端是唯一数据源；App 不做任何选稿/翻译逻辑。

class Item {
  final String type;      // repo | community | ai | policy | judge | bbg
  final String key;
  final String source;
  final String title;
  final String link;
  final String desc;
  final String date;
  final String author;    // bbg：署名作者（RSS dc:creator）
  final String? alt;     // bbg：有全文副本（Yahoo Finance 授权转载）时的副本链接；为空表示只能看导语
  final String? titleZh;
  final String? descZh;
  final RepoSummary? summary;
  // repo
  final String? repo;
  final String? kind;
  final int? stars;
  final int? d24;
  final int? d7;
  final double? span24;
  final double? span7;
  final String? lang;
  // community
  final int? points;
  final int? comments;
  final double? rel;
  final String? hnKind;
  final bool generic;   // HN 非 AI 技术帖（服务端 _generic）：显示「技术」而不是「匹配 0%」
  final SourceCred? cred;        // 来源可信度（重要度之外的另一个数）：只展示，不影响入选
  final int corroboration;       // 同一事件有几个出版方在报（服务端 _corroboration）；≤1 表示没有这个信息

  Item({
    required this.type, required this.key, required this.source, required this.title,
    required this.link, this.desc = '', this.date = '', this.author = '', this.alt, this.titleZh, this.descZh, this.summary,
    this.repo, this.kind, this.stars, this.d24, this.d7, this.span24, this.span7, this.lang,
    this.points, this.comments, this.rel, this.hnKind, this.generic = false, this.cred, this.corroboration = 0,
  });

  factory Item.fromJson(Map<String, dynamic> j, String fallbackType) {
    return Item(
      type: (j['type'] as String?) ?? fallbackType,
      key: (j['key'] as String?) ?? '',
      source: (j['source'] as String?) ?? '',
      title: (j['title'] as String?) ?? '',
      link: (j['link'] as String?) ?? '',
      desc: (j['desc'] as String?) ?? '',
      date: (j['date'] as String?) ?? '',
      author: (j['author'] as String?) ?? '',
      alt: (j['alt'] as String?)?.isNotEmpty == true ? j['alt'] as String? : null,
      titleZh: j['title_zh'] as String?,
      descZh: j['desc_zh'] as String?,
      summary: j['summary'] == null ? null : RepoSummary.fromJson(j['summary']),
      repo: j['repo'] as String?,
      kind: j['kind'] as String?,
      stars: (j['stars'] as num?)?.toInt(),
      d24: (j['d24'] as num?)?.toInt(),
      d7: (j['d7'] as num?)?.toInt(),
      span24: (j['span24'] as num?)?.toDouble(),
      span7: (j['span7'] as num?)?.toDouble(),
      lang: j['lang'] as String?,
      points: (j['points'] as num?)?.toInt(),
      comments: (j['comments'] as num?)?.toInt(),
      rel: (j['_rel'] as num?)?.toDouble(),
      hnKind: j['hn_kind'] as String?,
    generic: j['_generic'] == true,
      cred: SourceCred.fromJson(j['cred']),
      corroboration: (j['_corroboration'] as num?)?.toInt() ?? 0,
    );
  }

  /// 同一条目，带上彭博全文副本的链接（alt）。副本是采集之后才补到的时候，条目上原本没有 alt。
  Item withAlt(String alt) => Item(
    type: type, key: key, source: source, title: title, link: link, desc: desc, date: date, author: author, alt: alt,
    titleZh: titleZh, descZh: descZh, summary: summary, repo: repo, kind: kind, stars: stars, d24: d24, d7: d7,
    span24: span24, span7: span7, lang: lang, points: points, comments: comments, rel: rel, hnKind: hnKind, generic: generic,
    cred: cred, corroboration: corroboration,
  );

  /// 序列化回服务端格式（磁盘缓存再读回来用）。只存列表展示需要的字段。
  Map<String, dynamic> toRawJson() => {
    'type': type, 'key': key, 'source': source, 'title': title, 'link': link, 'desc': desc, 'date': date, 'author': author, 'alt': alt,
    'title_zh': titleZh, 'desc_zh': descZh, 'repo': repo, 'kind': kind, 'stars': stars, 'd24': d24, 'd7': d7,
    'span24': span24, 'span7': span7, 'lang': lang, 'points': points, 'comments': comments, '_rel': rel, 'hn_kind': hnKind, if (generic) '_generic': true,
    if (corroboration > 1) '_corroboration': corroboration,
    if (cred != null) 'cred': {'tier': cred!.tier, 'kind': cred!.kind, 'bias': cred!.bias, 'bias_label': cred!.biasLabel},
    if (summary != null) 'summary': {'title_zh': summary!.titleZh, 'desc_zh': summary!.descZh, 'what': summary!.what, 'can': summary!.can, 'effect': summary!.effect},
  };

  /// 列表卡显示用标题：中文优先
  String get displayTitle {
    if (repo != null && repo!.isNotEmpty) return repo!;
    if (titleZh != null && titleZh!.isNotEmpty) return titleZh!;
    return title;
  }

  bool get isEnglish {
    final t = titleZh == null || titleZh!.isEmpty;
    return t && _looksEnglish(title);
  }

  static bool _looksEnglish(String s) {
    if (s.isEmpty) return false;
    var han = 0, letters = 0;
    for (final c in s.codeUnits) {
      if (c >= 0x4e00 && c <= 0x9fff) han++;
      else if (c < 128 && _isAsciiLetter(c)) letters++;
    }
    if (han >= 6) return false;
    return letters > (s.length * 0.3 > 8 ? s.length * 0.3 : 8);
  }

  static bool _isAsciiLetter(int c) => (c >= 65 && c <= 90) || (c >= 97 && c <= 122);
}

/// 来源可信度。服务端按来源登记表现算（SOURCE_TIERS）；tier 0 = 未登记。
/// 它回答「这个来源说话有多可靠」，和「这条值不值得看」是两个数——只用来展示，不参与选稿。
class SourceCred {
  final int tier;
  final String kind;        // 给人看的类型：央行研究 / 署名分析 / 财经媒体 / 科技媒体 / 官方发布 / 社区投票
  final String bias;        // first-party | cn-state | none
  final String biasLabel;   // 利益相关 / 官方背景 / ''
  SourceCred({required this.tier, required this.kind, required this.bias, required this.biasLabel});

  static SourceCred? fromJson(dynamic j) {
    if (j is! Map<String, dynamic> || j['tier'] is! num) return null;
    final tier = (j['tier'] as num).toInt();
    if (tier <= 0) return null;
    return SourceCred(tier: tier, kind: (j['kind'] as String?) ?? '', bias: (j['bias'] as String?) ?? 'none', biasLabel: (j['bias_label'] as String?) ?? '');
  }

  /// 列表里只标「有立场」的；中性类型（署名分析 / 科技媒体）只在阅读页写出来。
  String? get listLabel => biasLabel.isEmpty ? null : (kind.isEmpty ? biasLabel : '$biasLabel · $kind');
  String get fullLabel => biasLabel.isEmpty ? kind : '$biasLabel · $kind';
}

class RepoSummary {
  final String titleZh;
  final String descZh;
  final String what;
  final String can;
  final String effect;
  RepoSummary({this.titleZh = '', this.descZh = '', this.what = '', this.can = '', this.effect = ''});
  factory RepoSummary.fromJson(Map<String, dynamic> j) => RepoSummary(
    titleZh: (j['title_zh'] as String?) ?? '', descZh: (j['desc_zh'] as String?) ?? '',
    what: (j['what'] as String?) ?? '', can: (j['can'] as String?) ?? '', effect: (j['effect'] as String?) ?? '',
  );
}

/// 周总结里的一条。字段与服务端 weekly.json 的 section 条目一一对应。
class WeeklyRow {
  final String key;
  final String type;
  final String title;
  final String titleZh;
  final String link;
  final String source;
  final String descZh;
  final String repo;
  final RepoSummary? summary;
  final bool heart;
  final String why;          // 这一栏的热度信号（「star +8,875」「2,785 分 · 1,302 评论」「质量分 73」「判断分 44」）
  final int? stars;          // 项目：统计区间内的 star 净增
  final double? spanH;       // 项目：实际统计了多少小时（快照只留 9 天，可能不足 7 天）
  final String? alt;         // 彭博：有全文副本（雅虎授权转载）时的副本链接；为空表示只能看导语
  final SourceCred? cred;    // 来源可信度：只展示
  final int corroboration;   // 同一事件有几个出版方在报；≤1 表示没有这个信息
  WeeklyRow({this.key = '', this.type = '', this.title = '', this.titleZh = '', this.link = '', this.source = '',
    this.descZh = '', this.repo = '', this.summary, this.heart = false, this.why = '', this.stars, this.spanH, this.alt,
    this.cred, this.corroboration = 0});
  factory WeeklyRow.fromJson(Map<String, dynamic> j) {
    final m = j['metric'];
    return WeeklyRow(
      key: (j['key'] as String?) ?? '', type: (j['type'] as String?) ?? '',
      title: (j['title'] as String?) ?? '', titleZh: (j['title_zh'] as String?) ?? '',
      link: (j['link'] as String?) ?? '', source: (j['source'] as String?) ?? '',
      descZh: (j['desc_zh'] as String?) ?? '', repo: (j['repo'] as String?) ?? '',
      summary: j['summary'] is Map<String, dynamic> ? RepoSummary.fromJson(j['summary'] as Map<String, dynamic>) : null,
      heart: j['heart'] == true, why: (j['why'] as String?) ?? '',
      stars: m is Map && m['stars'] is num ? (m['stars'] as num).toInt() : null,
      spanH: m is Map && m['span_h'] is num ? (m['span_h'] as num).toDouble() : null,
      alt: (j['alt'] as String?)?.isNotEmpty == true ? j['alt'] as String? : null,
      cred: SourceCred.fromJson(j['cred']),
      corroboration: j['corroboration'] is num ? (j['corroboration'] as num).toInt() : 0,
    );
  }
  /// 同一条，带上彭博全文副本的链接（alt）。副本是采集之后才补到的时候，行上原本没有 alt。
  WeeklyRow withAlt(String alt) => WeeklyRow(key: key, type: type, title: title, titleZh: titleZh, link: link, source: source,
    descZh: descZh, repo: repo, summary: summary, heart: heart, why: why, stars: stars, spanH: spanH, alt: alt,
    cred: cred, corroboration: corroboration);
  String get displayTitle => repo.isNotEmpty ? repo : (titleZh.isNotEmpty ? titleZh : title);
}

/// 周总结（一个自然周，周一到周日）。sections 的键：repo / community / ai / judge / bbg / policy。
/// 与 Web 一致：把每天选稿的时间窗口扩大到一周，过每日同一套规则，再按各栏自己的热度排。跟红心、点击无关。
/// [full]：true = 周日生成的完整版；false = 只用往期的兜底版（下一轮采集会重试完整口径）。老版本服务端没有这个字段 → 当 false。
/// 展示与它无关：周总结只在周日当天显示（Weekly.shouldShow）。
class Weekly {
  final String from;
  final String to;
  final String note;
  final bool full;
  final Map<String, List<WeeklyRow>> sections;
  const Weekly({this.from = '', this.to = '', this.note = '', this.full = false, this.sections = const {}});
  static const empty = Weekly();
  factory Weekly.fromJson(dynamic j) {
    if (j is! Map<String, dynamic>) return empty;
    final s = <String, List<WeeklyRow>>{};
    final raw = j['sections'];
    if (raw is Map<String, dynamic>) {
      raw.forEach((k, v) {
        if (v is List) s[k] = v.whereType<Map<String, dynamic>>().map(WeeklyRow.fromJson).toList();
      });
    }
    return Weekly(from: (j['from'] as String?) ?? '', to: (j['to'] as String?) ?? '', note: (j['note'] as String?) ?? '',
      full: j['full'] == true, sections: s);
  }
  /// 有没有任何可总结的内容
  bool get isEmpty => sections.values.every((v) => v.isEmpty);
  static const order = ['repo', 'community', 'ai', 'judge', 'bbg', 'policy'];
  static const label = {'repo': '项目与 Skill', 'community': '社区风向', 'ai': 'AI 动向', 'judge': '方向与判断', 'bbg': '彭博', 'policy': '政策文件'};
  /// 「MM/DD – MM/DD」
  String get range => (from.length >= 10 && to.length >= 10) ? '${from.substring(5)} – ${to.substring(5)}' : '';
  /// 精简版每栏放几条
  static const compactN = 3;

  /// 今天（手机本地时间）是不是周日。周总结只在周日当天展示，其余六天不出现
  /// （用户 2026-12-14：「周总结不需要每天展示，我说过是每周日」）。
  /// 服务端照常提供 weekly.json，由客户端判断——服务器是 UTC，北京周日早上它还是周六。
  /// [now] 只为测试传入。
  static bool isSunday({DateTime? now}) => (now ?? DateTime.now()).weekday == DateTime.sunday;

  /// 现在该不该显示周总结：是周日，并且有内容
  bool shouldShow({DateTime? now}) => !isEmpty && isSunday(now: now);
}

/// 周总结「该不该显示」在跨过周日零点时会变（周六夜 → 周日出现，周日夜 → 周一消失）。
/// App 常常在后台挂好几天，回到前台时要重新判断。这个类只记住「上次判断时是不是周日」，
/// 变了才让界面重建；逻辑单独拿出来是为了能测（时钟可注入）。
class WeeklyVisibilityTracker {
  final DateTime Function() _clock;
  late bool _wasSunday;
  WeeklyVisibilityTracker({DateTime Function()? clock}) : _clock = clock ?? DateTime.now {
    _wasSunday = Weekly.isSunday(now: _clock());
  }

  /// 回到前台时调用。返回 true 表示跨过了周日零点的边界，界面需要重建。
  bool onResume() {
    final now = Weekly.isSunday(now: _clock());
    if (now == _wasSunday) return false;
    _wasSunday = now;
    return true;
  }
}

class ArchiveRecord {
  final String key;
  final String type;
  final String source;
  final String title;
  final String link;
  final String? titleZh;
  final String? descZh;
  final String? repo;
  final RepoSummary? summary;
  final String date;
  final SourceCred? cred;    // 服务端按来源登记表现算；只展示
  ArchiveRecord({required this.key, required this.type, required this.source, required this.title,
    required this.link, this.titleZh, this.descZh, this.repo, this.summary, this.date = '', this.cred});
  factory ArchiveRecord.fromJson(String key, Map<String, dynamic> j) => ArchiveRecord(
    key: key, type: (j['type'] as String?) ?? 'ai', source: (j['source'] as String?) ?? '',
    title: (j['title'] as String?) ?? '', link: (j['link'] as String?) ?? '',
    titleZh: j['title_zh'] as String?, descZh: j['desc_zh'] as String?,
    repo: j['repo'] as String?, date: (j['date'] as String?) ?? '',
    summary: j['summary'] == null ? null : RepoSummary.fromJson(j['summary']),
    cred: SourceCred.fromJson(j['cred']),
  );
  String get displayTitle => (repo != null && repo!.isNotEmpty) ? repo! : (titleZh?.isNotEmpty == true ? titleZh! : title);
}

class RadarData {
  final String updated;
  final Map<String, dynamic> meta;
  final Map<String, List<Item>> groups;
  /// 「今日重点」的 key 列表（服务端生成：判断前 2 + 彭博前 2 + AI 前 2；红心的优先入选并提前）。老版本服务端没有 → 空
  final List<String> focusKeys;
  /// 服务端给的重点理由（key → 「常看 第一财经 · 主题 agent」），没有就空
  final Map<String, String> focusReasons;
  /// 周总结（服务端采集时生成）。老版本服务端没有 → Weekly.empty
  final Weekly weekly;
  /// 服务端库里有全文副本的彭博条目：{原站链接: 副本链接}（/api/list 的 bbg_full）。副本可能是采集之后才补到的，
  /// 往期 / 周总结里的彭博条目靠它知道「这篇能读全文」。老版本服务端没有 → 空
  final Map<String, String> fullTextLinks;
  final Set<String> hearts;
  final Set<String> read;
  /// 不感兴趣的条目 key（本设备 + 服务端合并）。列表 / 简报 / 往期都不显示
  final Set<String> hidden;
  RadarData({required this.updated, required this.meta, required this.groups, this.focusKeys = const [], this.focusReasons = const {}, this.weekly = Weekly.empty,
    this.fullTextLinks = const {}, required this.hearts, required this.read, this.hidden = const {}});
  factory RadarData.fromJson(Map<String, dynamic> j) {
    // 彭博全文副本：{原站链接: 副本链接}。副本常是采集之后才补到的（雅虎转载晚于 RSS），所以条目 / 周总结行上
    // 可能还没带 alt。新版服务端会在 /api/list 里补；这里再按 bbg_full 兜底一次，老版本服务端也不漏。
    final full = <String, String>{};
    final bbgFull = j['bbg_full'];
    if (bbgFull is Map) {
      bbgFull.forEach((k, v) { if (k is String && v is String && v.isNotEmpty) full[k] = v; });
    }
    final g = <String, List<Item>>{};
    final raw = j['groups'] as Map<String, dynamic>? ?? {};
    raw.forEach((k, v) {
      g[k] = (v as List).map((e) {
        final x = Item.fromJson(e as Map<String, dynamic>, k);
        return (x.type == 'bbg' && x.alt == null && full[x.link] != null) ? x.withAlt(full[x.link]!) : x;
      }).toList();
    });
    final me = j['me'] as Map<String, dynamic>? ?? {};
    final reasons = <String, String>{};
    for (final e in (j['focus'] as List? ?? [])) {
      if (e is Map && e['key'] != null && e['reasons'] is List && (e['reasons'] as List).isNotEmpty) {
        reasons[e['key'].toString()] = (e['reasons'] as List).join(' · ');
      }
    }
    final w = Weekly.fromJson(j['weekly']);
    final wSections = <String, List<WeeklyRow>>{};
    w.sections.forEach((k, rows) {
      wSections[k] = rows.map((r) => (r.type == 'bbg' && r.alt == null && full[r.link] != null) ? r.withAlt(full[r.link]!) : r).toList();
    });
    final weekly = (full.isEmpty || w.isEmpty) ? w : Weekly(from: w.from, to: w.to, note: w.note, full: w.full, sections: wSections);
    return RadarData(
      updated: (j['updated'] as String?) ?? '',
      meta: (j['meta'] as Map<String, dynamic>? ?? {}),
      groups: g,
      focusKeys: ((j['focus'] as List?) ?? []).map((e) => (e is Map ? e['key'] : e).toString()).where((k) => k.isNotEmpty).toList(),
      focusReasons: reasons,
      weekly: weekly,
      fullTextLinks: full,
      hearts: ((me['hearts'] as List?) ?? []).cast<String>().toSet(),
      read: ((me['read'] as List?) ?? []).cast<String>().toSet(),
      hidden: ((me['hidden'] as List?) ?? []).cast<String>().toSet(),
    );
  }
  int get total => groups.values.fold(0, (a, b) => a + b.length);
}
