// 阅读页：标题 → 正文段落 → 打开即显示服务端已缓存的译文；点「译」翻译剩余段落（中英对照）→ 红心 / 原站 / 字号。
import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';
import '../data/api.dart';
import '../data/models.dart';
import '../data/store.dart';
import '../theme.dart';
import '../widgets/hint.dart';

/// 阅读页副标题里跟在来源名后面的可信度。「这话可信吗」是在阅读页问的，所以这里把类型写全
/// （「署名分析」「官方背景 · 财经媒体」）；来源没登记时什么都不加。
String _credSuffix(Item x) {
  final parts = <String>[];
  if (x.corroboration > 1) parts.add('${x.corroboration} 家都在报');
  final c = x.cred;
  if (c != null && c.fullLabel.isNotEmpty) parts.add(c.fullLabel);
  return parts.isEmpty ? '' : '（${parts.join(' · ')}）';
}

class ReaderScreen extends StatefulWidget {
  final Api api;
  final Store store;
  final Item item;
  /// 当前列表的展示顺序（用于左右滑切上一篇/下一篇）；空 = 不能滑
  final List<Item> sequence;
  final int startIndex;
  const ReaderScreen({super.key, required this.api, required this.store, required this.item, this.sequence = const [], this.startIndex = 0});

  @override
  State<ReaderScreen> createState() => _ReaderState();
}

class _ReaderState extends State<ReaderScreen> {
  // 当前显示的条目（左右滑会变）。_idx 指向 widget.sequence
  late Item _cur;
  late int _idx;
  // 切换文章时的过渡：旧内容滑出、新内容滑入
  List<String>? _paras;
  String? _err;
  bool _loading = true;
  // 段落索引 -> 译文
  final Map<int, String> _zh = {};
  bool _translating = false;
  int _trDone = 0, _trFail = 0;
  double _fontScale = 1.0;
  bool _showEn = true;
  final _scroll = ScrollController();

  Item get x => _cur;
  bool get _isRepo => x.type == 'repo';
  bool _hiddenBetween(int from, int to) {
    final step = from < to ? 1 : -1;
    for (var i = from + step; i != to; i += step) {
      if (!widget.store.isHidden(widget.sequence[i].key)) return false;
    }
    return true;
  }
  bool get _canPrev => _idx > 0 && !_hiddenBetween(_idx, -1);
  bool get _canNext => _idx < widget.sequence.length - 1 && !_hiddenBetween(_idx, widget.sequence.length);
  // 彭博原站正文有付费墙（服务器 403）。采集时对上 Yahoo Finance 授权转载的条目带 alt：照普通文章抓正文 + 翻译；
  // 没对上的（_isBbg）不抓正文：直接显示 RSS 导语 + 去原站
  bool get _isBbg => x.type == 'bbg' && x.alt == null;
  bool get _isZh {
    if (_isRepo || _isBbg) return true;
    if (x.titleZh?.isNotEmpty == true) return false;
    return !x.isEnglish;
  }

  @override
  void initState() {
    super.initState();
    _idx = widget.startIndex;
    _cur = widget.sequence.isNotEmpty ? widget.sequence[_idx] : widget.item;
    _resetFor(_cur);
  }

  @override
  void dispose() {
    _scroll.dispose();
    super.dispose();
  }

  /// 切换到 item：清译文/正文/错误状态，重新加载
  void _resetFor(Item item) {
    _zh.clear(); _paras = null; _err = null; _translating = false; _trDone = 0; _trFail = 0;
    _gen++;
    if (_isBbg) {
      _loading = false;
    } else if (!_isRepo) {
      // 打开即用本地缓存的正文 + 译文（第二次打开 / 离线都是秒开）
      final c = widget.store.cachedArticle(x.link);
      if (c != null && c.isNotEmpty) {
        _paras = c; _loading = false;
        final gen = ++_gen;
        final saved = widget.store.trsOf(x.link);
        for (var i = 0; i < c.length; i++) {
          final z = saved[c[i]];
          if (_zh[i] == null && z != null) _zh[i] = z;
        }
        _loadCachedZh(c, gen);
        _load(gen);
      } else {
        _load();
      }
    } else {
      _loading = false;
    }
    if (_scroll.hasClients) _scroll.jumpTo(0);
  }

  /// 下一篇 / 上一篇：跳过已被屏蔽的
  void _go(int delta) {
    var n = _idx + delta;
    while (n >= 0 && n < widget.sequence.length && widget.store.isHidden(widget.sequence[n].key)) { n += delta; }
    if (n < 0 || n >= widget.sequence.length) return;
    setState(() { _idx = n; _cur = widget.sequence[n]; });
    widget.store.markRead(_cur.key);
    _resetFor(_cur);
    setState(() {});
  }

  int _gen = 0;   // 正文代数：每次 _load 递增，丢弃过期的异步结果

  Future<void> _load([int? gen]) async {
    gen ??= ++_gen;
    final hadCache = _paras != null;
    setState(() { _loading = !hadCache; _err = null; });
    try {
      final p = await widget.api.article(x.link);
      if (gen != _gen || !mounted) return;
      if (p.isEmpty) {
        // 抓取失败/空：如果本地有旧正文就保留，别把已经显示出来的内容清掉
        setState(() { if (!hadCache) _paras = []; _loading = false; });
        return;
      }
      widget.store.cacheArticle(x.link, p);
      final same = hadCache && _sameParas(_paras!, p);
      setState(() { _paras = p; _loading = false; });
      // 打开即显示：服务端已翻过的段落直接贴上（不触发翻译）。
      // 正文没变时 initState 已经查过一次，这里跳过，避免重复请求。
      if (!same) await _loadCachedZh(p);
    } catch (e) {
      if (!mounted) return;
      setState(() { _err = e.toString(); _loading = false; });
    }
  }

  static bool _sameParas(List<String> a, List<String> b) {
    if (a.length != b.length) return false;
    if (a.isEmpty) return true;
    return a.first == b.first && a.last == b.last && a[a.length ~/ 2] == b[b.length ~/ 2];
  }

  /// 只取服务端已缓存的译文（POST /api/trm，不触发翻译），贴到对应段落上。
  Future<void> _loadCachedZh(List<String> paras, [int? gen]) async {
    gen ??= _gen;
    // 先用 App 内存里上次翻过的（同一会话内重进秒显示）
    var changed = false;
    for (var i = 0; i < paras.length; i++) {
      if (_zh[i] != null) continue;
      final c = widget.store.cachedTr(paras[i]);
      if (c != null) { _zh[i] = c; changed = true; }
    }
    if (changed && mounted) setState(() {});
    try {
      final m = await widget.api.cachedTranslations(paras);
      if (!mounted || m.isEmpty) return;
      // 防止用户已切到别的文章
      if (_gen != gen) return;   // 期间重新加载过正文，丢弃过期结果
      setState(() {
        for (var i = 0; i < paras.length; i++) {
          final zh = m[paras[i]];
          if (zh != null && zh.isNotEmpty && _zh[i] == null) {
            _zh[i] = zh;
            widget.store.cacheTrFor(x.link, paras[i], zh);
          }
        }
      });
    } catch (_) {/* 取不到缓存就按未翻译处理 */}
  }

  Future<void> _translateAll() async {
    if (_translating || _paras == null) return;
    final paras = _paras!;
    setState(() { _translating = true; _trDone = 0; _trFail = 0; });
    // 第一步：先把能命中的缓存全贴上（服务端批量 + 本地内存），剩下的才送翻
    await _loadCachedZh(paras);
    if (!mounted) return;
    final pending = <int>[];
    for (var i = 0; i < paras.length; i++) {
      if (_zh[i] == null) pending.add(i);
    }
    if (pending.isEmpty) {
      setState(() { _translating = false; _trDone = _zh.length; });
      return;
    }
    // 2 路并发翻译未命中的段落
    var cursor = 0;
    Future<void> worker() async {
      while (cursor < pending.length) {
        final i = pending[cursor++];
        try {
          final zh = await widget.api.translate(paras[i]);
          if (zh != null) {
            widget.store.cacheTrFor(x.link, paras[i], zh);
            if (mounted) setState(() { _zh[i] = zh; _trDone++; });
          } else {
            if (mounted) setState(() => _trFail++);
          }
        } catch (_) {
          if (mounted) setState(() => _trFail++);
        }
      }
    }
    await Future.wait([worker(), worker()]);
    if (mounted) setState(() => _translating = false);
  }

  /// 不感兴趣：隐藏当前这篇 → 自动切到下一篇（没有就回列表）
  void _hideCurrent() {
    if (!widget.store.hide(x.key)) { Navigator.of(context).pop(); return; }   // 已经是隐藏状态（上次操作过）：直接回列表，不提示
    final msg = ScaffoldMessenger.of(context);    // 先拿到：pop 之后这个 context 就卸载了
    // 2026-12-11：SnackBar 不能在路由 / sheet 过渡期间注册。阅读页里 _go(1) 只是 setState，没有路由动画，可以立刻显示；
    //   最后一篇要 pop 回列表，等本页退出动画走完再显示（2026-12-15：之前只等一帧，没等到）。
    void show() {
      msg.hideCurrentSnackBar();
      msg.showSnackBar(SnackBar(content: const Text('已隐藏，可在「我的」里恢复', style: TextStyle(fontFamily: 'sans', fontSize: 13.5)), duration: const Duration(milliseconds: 1800)));
    }
    if (_canNext) { show(); _go(1); return; }
    if (_canPrev) { show(); _go(-1); return; }
    afterThisPagePops(context, show);
    Navigator.of(context).pop();
  }

  Future<void> _openOriginal() async {
    final uri = Uri.tryParse(x.link);
    if (uri == null) return;
    try { await launchUrl(uri, mode: LaunchMode.externalApplication); } catch (_) {}
  }

  @override
  Widget build(BuildContext context) {
    final ink = Theme.of(context).textTheme.bodyLarge!.color!;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accent = isDark ? T.accentD : T.accent;
    final hearted = widget.store.isHeart(x.key);
    final title = x.repo?.isNotEmpty == true ? (x.summary?.titleZh.isNotEmpty == true ? x.summary!.titleZh : x.repo!) : (x.titleZh?.isNotEmpty == true ? x.titleZh! : x.title);
    return Scaffold(
      appBar: AppBar(
        leading: IconButton(icon: const Icon(Icons.arrow_back_ios_new_rounded, size: 20), onPressed: () => Navigator.of(context).pop()),
        titleSpacing: 0,
        title: Text('${x.source}${x.date.isNotEmpty ? ' · ${x.date.substring(0, 10)}' : ''}', style: TextStyle(fontFamily: 'sans', fontSize: 12.5, color: isDark ? T.mutedD : T.muted), overflow: TextOverflow.ellipsis),
        actions: [
          if (!_isRepo && !_isZh)
            Padding(
              padding: const EdgeInsets.only(right: 4),
              child: TextButton.icon(
                onPressed: _translating ? null : _translateAll,
                icon: _translating
                    ? const SizedBox(width: 14, height: 14, child: CircularProgressIndicator(strokeWidth: 2, color: T.accent))
                    : const Icon(Icons.translate_rounded, size: 18),
                label: Text(_trLabel(), style: const TextStyle(fontFamily: 'sans', fontSize: 13)),
                style: TextButton.styleFrom(foregroundColor: _trDone > 0 || _zh.isNotEmpty ? accent : (isDark ? T.ink2D : T.ink2)),
              ),
            ),
          IconButton(
            icon: Icon(hearted ? Icons.favorite_rounded : Icons.favorite_border_rounded, color: hearted ? accent : null),
            onPressed: () { widget.store.toggleHeart(x.key); setState(() {}); },
          ),
          IconButton(
            tooltip: '不感兴趣',
            icon: const Icon(Icons.visibility_off_outlined),
            onPressed: _hideCurrent,
          ),
          IconButton(
            tooltip: '字号',
            icon: const Icon(Icons.text_fields_rounded),
            onPressed: () => setState(() { _fontScale = _fontScale >= 1.2 ? 1.0 : _fontScale + 0.1; }),
          ),
          IconButton(
            tooltip: '去原站',
            icon: const Icon(Icons.open_in_new_rounded, size: 20),
            onPressed: _openOriginal,
          ),
          const SizedBox(width: 4),
        ],
      ),
      body: Column(children: [
        Expanded(
          child: GestureDetector(
            // 左右滑切文章：水平位移 > 60 且比垂直位移大才触发，避免和滚动冲突
            onHorizontalDragEnd: (d) {
              final v = d.primaryVelocity ?? 0;
              if (v < -400) {
                _go(1);                       // 左滑 → 下一篇
              } else if (v > 400) {
                _go(-1);                      // 右滑 → 上一篇
              }
            },
            child: _buildBody(context, ink, isDark, accent, title),
          ),
        ),
        if (widget.sequence.length > 1) _navBar(isDark, accent, isDark ? T.mutedD : T.muted),
      ]),
    );
  }

  /// 底部「上一篇 / 第 n/N 篇 / 下一篇」
  Widget _navBar(bool isDark, Color accent, Color muted) {
    final b = BorderSide(color: isDark ? T.ruleD : T.rule, width: .8);
    return Container(
      decoration: BoxDecoration(border: Border(top: b), color: isDark ? T.bgD : T.bg),
      child: SafeArea(
        top: false,
        child: SizedBox(
          height: 48,
          child: Row(children: [
            TextButton.icon(
              onPressed: _canPrev ? () => _go(-1) : null,
              icon: const Icon(Icons.chevron_left_rounded, size: 20),
              label: const Text('上一篇', style: TextStyle(fontFamily: 'sans', fontSize: 13)),
              style: TextButton.styleFrom(foregroundColor: _canPrev ? accent : muted.withValues(alpha: .5)),
            ),
            Expanded(
              child: Text('${_idx + 1} / ${widget.sequence.length}', textAlign: TextAlign.center,
                style: TextStyle(fontFamily: 'sans', fontSize: 12, color: muted)),
            ),
            TextButton.icon(
              onPressed: _canNext ? () => _go(1) : null,
              icon: const Text('下一篇', style: TextStyle(fontFamily: 'sans', fontSize: 13)),
              label: const Icon(Icons.chevron_right_rounded, size: 20),
              style: TextButton.styleFrom(foregroundColor: _canNext ? accent : muted.withValues(alpha: .5)),
            ),
          ]),
        ),
      ),
    );
  }

  String _trLabel() {
    final total = _paras?.length ?? 0;
    if (_translating) return '翻译中 ${_zh.length}/$total';
    if (total > 0 && _zh.length >= total) return '已翻译';
    if (_zh.isNotEmpty) return '继续翻译';      // 打开即显示了一部分，剩下的点了才翻
    if (_trFail > 0 && _trDone == 0) return '翻译不可用';
    return '译';
  }

  Widget _buildBody(BuildContext ctx, Color ink, bool isDark, Color accent, String title) {
    final t = Theme.of(ctx).textTheme;
    if (_isRepo) return _repoBody(ctx, ink, isDark, accent, title);
    if (_isBbg) return _bbgBody(ctx, ink, isDark, t, title);
    if (_loading) {
      return Center(child: Column(mainAxisSize: MainAxisSize.min, children: [
        const CircularProgressIndicator(color: T.accent, strokeWidth: 2),
        const SizedBox(height: 12),
        Text('正在抓取正文…', style: t.bodySmall),
      ]));
    }
    if (_err != null) {
      return Center(child: Padding(
        padding: const EdgeInsets.all(28),
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          Text('正文抓取失败', style: t.titleMedium),
          const SizedBox(height: 8),
          Text(_err!, textAlign: TextAlign.center, style: t.bodySmall!.copyWith(color: accent)),
          const SizedBox(height: 16),
          OutlinedButton(onPressed: () => _load(), child: const Text('重试')),
        ]),
      ));
    }
    final paras = _paras ?? [];
    final children = <Widget>[
      Text(title, style: TextStyle(fontFamily: 'serif', fontSize: 23 * _fontScale, fontWeight: FontWeight.w700, height: 1.4, color: ink)),
      const SizedBox(height: 6),
      Text('${x.source}${_credSuffix(x)}  ·  ${x.date.isNotEmpty ? x.date.substring(0, 10) : ''}  ·  ${paras.length} 段', style: t.bodySmall),
      const SizedBox(height: 20),
    ];
    if (paras.isEmpty) {
      // 兜底：摘要
      if (x.desc.isNotEmpty) {
        children.add(Text(x.descZh?.isNotEmpty == true ? x.descZh! : x.desc, style: TextStyle(fontFamily: 'serif', fontSize: 16 * _fontScale, height: 1.85, color: ink)));
      } else {
        children.add(Text('这个页面抓不到正文（可能是 PDF / 付费墙 / 反爬）。', style: t.bodyMedium));
      }
    } else {
      for (var i = 0; i < paras.length; i++) {
        final p = paras[i];
        final zh = _zh[i];
        children.add(Padding(
          padding: const EdgeInsets.only(bottom: 18),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (_showEn || zh == null)
                Text(p, style: TextStyle(fontFamily: 'serif', fontSize: (_isZh ? 16.5 : 15.5) * _fontScale, height: 1.85, color: _isZh ? ink : (isDark ? T.ink2D : T.ink2))),
              if (zh != null) ...[
                SizedBox(height: (_showEn ? 8 : 0)),
                Text(zh, style: TextStyle(fontFamily: 'serif', fontSize: 16.5 * _fontScale, height: 1.9, color: ink)),
              ],
            ],
          ),
        ));
      }
    }
    children.add(Padding(
      padding: const EdgeInsets.only(top: 12),
      child: Row(children: [
        TextButton.icon(
          onPressed: _openOriginal,
          icon: const Icon(Icons.open_in_new_rounded, size: 16),
          label: const Text('去原站看', style: TextStyle(fontFamily: 'sans', fontSize: 13)),
        ),
        if (_zh.isNotEmpty)
          TextButton(
            onPressed: () => setState(() => _showEn = !_showEn),
            child: Text(_showEn ? '只看中文' : '中英对照', style: const TextStyle(fontFamily: 'sans', fontSize: 13)),
          ),
      ]),
    ));
    return ListView(
      controller: _scroll,
      padding: EdgeInsets.fromLTRB(20, 16, 20, 40 + MediaQuery.of(context).padding.bottom),
      children: children,
    );
  }

  /// 彭博快览：正文在原站（付费墙），这里只放导语 + 作者 + 一个明显的「去原站」按钮。
  Widget _bbgBody(BuildContext ctx, Color ink, bool isDark, TextTheme t, String title) {
    final accent = isDark ? T.accentD : T.accent;
    final children = <Widget>[
      Text(title, style: TextStyle(fontFamily: 'serif', fontSize: 23 * _fontScale, fontWeight: FontWeight.w700, height: 1.4, color: ink)),
      const SizedBox(height: 6),
      Text(
        [x.source + _credSuffix(x), if (x.author.isNotEmpty) x.author, if (x.date.isNotEmpty) x.date].join('  ·  '),
        style: t.bodySmall,
      ),
      const SizedBox(height: 20),
      if (x.descZh?.isNotEmpty == true)
        Text(x.descZh!, style: TextStyle(fontFamily: 'serif', fontSize: 16.5 * _fontScale, height: 1.9, color: ink)),
      if (x.descZh?.isNotEmpty == true) const SizedBox(height: 10),
      Text(x.desc, style: TextStyle(fontFamily: 'serif', fontSize: 15.5 * _fontScale, height: 1.85, color: isDark ? T.ink2D : T.ink2)),
      const SizedBox(height: 24),
      Container(
        padding: const EdgeInsets.all(14),
        decoration: BoxDecoration(
          color: isDark ? T.paperD : T.paper,
          border: Border.all(color: isDark ? T.ruleD : T.rule),
          borderRadius: BorderRadius.circular(10),
        ),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('全文在彭博原站', style: TextStyle(fontFamily: 'sans', fontSize: 13, fontWeight: FontWeight.w600, color: ink)),
          const SizedBox(height: 4),
          Text('彭博有免费文章额度，点下面打开原文。这里只显示导语。', style: t.bodySmall!.copyWith(height: 1.5)),
        ]),
      ),
      const SizedBox(height: 16),
      FilledButton.icon(
        onPressed: _openOriginal,
        icon: const Icon(Icons.open_in_new_rounded, size: 18),
        label: const Text('去彭博原站阅读', style: TextStyle(fontFamily: 'sans', fontSize: 14.5)),
        style: FilledButton.styleFrom(backgroundColor: accent, foregroundColor: isDark ? T.bgD : T.paper, padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 14)),
      ),
    ];
    return ListView(
      controller: _scroll,
      padding: EdgeInsets.fromLTRB(20, 16, 20, 40 + MediaQuery.of(context).padding.bottom),
      children: children,
    );
  }

  Widget _repoBody(BuildContext ctx, Color ink, bool isDark, Color accent, String title) {
    final t = Theme.of(ctx).textTheme;
    final s = x.summary;
    final children = <Widget>[
      Text(x.repo ?? title, style: TextStyle(fontFamily: 'serif', fontSize: 23 * _fontScale, fontWeight: FontWeight.w700, height: 1.4, color: ink)),
      if (s?.titleZh.isNotEmpty == true) Padding(
        padding: const EdgeInsets.only(top: 6),
        child: Text(s!.titleZh, style: TextStyle(fontFamily: 'serif', fontSize: 16 * _fontScale, height: 1.55, color: isDark ? T.ink2D : T.ink2)),
      ),
      const SizedBox(height: 6),
      Text('${x.source}${_credSuffix(x)}  ·  ${x.date.isNotEmpty ? x.date.substring(0, 10) : ''}', style: t.bodySmall),
      const SizedBox(height: 20),
    ];
    if (x.desc.isNotEmpty) {
      children.add(Text(x.desc, style: TextStyle(fontFamily: 'serif', fontSize: 15 * _fontScale, height: 1.8, color: isDark ? T.mutedD : T.muted)));
      const SizedBox(height: 14);
    }
    if (s != null) {
      for (final (k, v) in [('是什么', s.what), ('能做什么', s.can), ('效果证据', s.effect)]) {
        if (v.isEmpty) continue;
        children.add(Padding(
          padding: const EdgeInsets.only(bottom: 16),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(k, style: TextStyle(fontFamily: 'sans', fontSize: 12.5, color: isDark ? T.mutedD : T.muted, letterSpacing: .04)),
            const SizedBox(height: 4),
            Text(v, style: TextStyle(fontFamily: 'serif', fontSize: 16 * _fontScale, height: 1.85, color: ink)),
          ]),
        ));
      }
    }
    final m = <String>[];
    if (x.d24 != null) m.add('24h +${x.d24}★');
    if (x.d7 != null) m.add('7d +${x.d7}★');
    if (x.stars != null) m.add('总 ${x.stars}★');
    if (m.isNotEmpty) children.add(Text(m.join('   '), style: t.bodySmall!.copyWith(fontSize: 13)));
    children.add(Padding(
      padding: const EdgeInsets.only(top: 16),
      child: TextButton.icon(
        onPressed: _openOriginal,
        icon: const Icon(Icons.open_in_new_rounded, size: 16),
        label: const Text('去 GitHub 看', style: TextStyle(fontFamily: 'sans', fontSize: 13)),
      ),
    ));
    return ListView(padding: EdgeInsets.fromLTRB(20, 16, 20, 40 + MediaQuery.of(context).padding.bottom), children: children);
  }
}
