// 主页：底部导航（简报/项目/社区/AI/判断/我的）+ 列表 + 下拉刷新 + 点卡片推入阅读页。
// 2026-12-10：政策（更新频率低，用户暂时不要）和彭博（并进判断栏）从底栏去掉，8 → 6 个。
// 「简报」是「全部」的改造：今日重点 + 每栏目 2 条紧凑行，30 秒扫完全貌。
import 'dart:convert';
import 'dart:io';
import 'package:flutter/material.dart';
import '../data/api.dart';
import '../data/models.dart';
import '../data/store.dart';
import '../theme.dart';
import '../widgets/card.dart';
import '../widgets/brief.dart';
import '../widgets/sheet.dart';
import 'reader.dart';
import 'me.dart';
import 'settings.dart';
import 'archive.dart';

class HomeScreen extends StatefulWidget {
  final String base;
  final String device;
  final String password;
  final File cfgFile;
  final Directory? dataDir;
  const HomeScreen({super.key, required this.base, required this.device, required this.password, required this.cfgFile, this.dataDir});

  @override
  State<HomeScreen> createState() => _HomeState();
}

class _HomeState extends State<HomeScreen> with WidgetsBindingObserver {
  late final Api api;
  late final Store store;
  String tab = 'all';
  bool loading = true;
  String? error;
  // 周总结只在周日显示，App 常常在后台挂好几天：回到前台时如果跨过了周日零点的边界，要重建界面，
  // 否则周一打开看到的还是周日那一屏。平时回到前台不动界面（滚动位置、阅读位置都不受影响）
  final _weeklyVis = WeeklyVisibilityTracker();
  // 每个 tab 一个 ScrollController：切 tab 时 widget 树保持挂载（IndexedStack），滚动位置不丢
  final Map<String, ScrollController> _scrolls = {};
  ScrollController _scrollOf(String k) => _scrolls.putIfAbsent(k, () => ScrollController());
  // 简报页用的 GlobalKey：用于「点当前 tab 回到顶部」
  final _briefKey = GlobalKey();

  static const _tabs = [
    ('all', '简报', Icons.auto_awesome_mosaic_outlined),
    ('repo', '项目', Icons.diamond_outlined),
    ('community', '社区', Icons.change_history_outlined),
    ('ai', 'AI', Icons.circle_outlined),
    ('judge', '判断', Icons.change_history_rounded),
    ('me', '我的', Icons.favorite_border_rounded),
  ];

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    api = Api(widget.base, widget.device, password: widget.password);
    Directory? cacheDir;
    try {
      if (widget.dataDir != null) {
        cacheDir = Directory('${widget.dataDir!.path}/cache');
        if (!cacheDir.existsSync()) cacheDir.createSync(recursive: true);
      }
    } catch (_) { cacheDir = null; }
    store = Store(api, cacheDir);
    store.loadFromDisk();      // 先用磁盘缓存秒开，再联网刷新
    loading = store.data == null;
    _load(force: true);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  /// 回到前台：只在跨过周日零点的边界时重建（周六夜 → 周日出现，周日夜 → 周一消失）。
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) return;
    if (!_weeklyVis.onResume()) return;
    if (mounted) setState(() {});
  }

  Future<void> _load({bool force = false}) async {
    setState(() { loading = true; error = null; });
    try {
      await store.load(force: force);
    } catch (e) {
      error = e.toString();
    }
    if (mounted) setState(() => loading = false);
  }

  /// 列表滑动：左滑红心、右滑标已读。用 SnackBar 给反馈，不打断阅读。
  void _menu(Item it) async {
    final changed = await showItemSheet(context, store, it);
    if (changed && mounted) setState(() {});
  }

  void _swipe(Item it, bool left) {
    if (left) {
      store.toggleHeart(it.key);
      final on = store.isHeart(it.key);
      setState(() {});
      _toast(on ? '已关注' : '已取消关注');
    } else if (!store.isRead(it.key)) {
      store.markRead(it.key);
      setState(() {});
      _toast('已标记为已读');
    }
  }

  void _toast(String msg) {
    final m = ScaffoldMessenger.of(context);
    m.hideCurrentSnackBar();
    m.showSnackBar(SnackBar(content: Text(msg, style: const TextStyle(fontFamily: 'sans', fontSize: 13.5)), duration: const Duration(milliseconds: 1200)));
  }

  void _switch(String k) {
    if (k == tab) {
      // 再点一次当前 tab：回到顶部
      final c = _scrolls[k];
      if (c != null && c.hasClients) {
        c.animateTo(0, duration: const Duration(milliseconds: 260), curve: Curves.easeOutCubic);
      } else if (k == 'all') {
        final ctx = _briefKey.currentContext;
        if (ctx != null) Scrollable.maybeOf(ctx)?.position.animateTo(0, duration: const Duration(milliseconds: 260), curve: Curves.easeOutCubic);
      }
      return;
    }
    setState(() => tab = k);
  }

  void _open(Item item) {
    store.markRead(item.key);
    setState(() {});
    // 阅读页左右滑切：按当前 tab 的展示顺序（简报页用「今日重点 + 各栏目」的顺序）
    final seq = tab == 'all' ? store.focusItems() : store.itemsOf(tab);
    final idx = seq.indexWhere((x) => x.key == item.key);
    Navigator.of(context).push(PageRouteBuilder(
      transitionDuration: const Duration(milliseconds: 320),
      reverseTransitionDuration: const Duration(milliseconds: 260),
      pageBuilder: (_, __, ___) => ReaderScreen(api: api, store: store, item: item, sequence: idx >= 0 ? seq : [item], startIndex: idx < 0 ? 0 : idx),
      transitionsBuilder: (_, anim, __, child) {
        final curved = CurvedAnimation(parent: anim, curve: Curves.easeOutCubic, reverseCurve: Curves.easeInCubic);
        return SlideTransition(position: Tween(begin: const Offset(1, 0), end: Offset.zero).animate(curved), child: child);
      },
    ));
  }

  @override
  Widget build(BuildContext context) {
    final ink = Theme.of(context).textTheme.bodyLarge!.color!;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final counts = <String, int>{
      for (final k in ['repo', 'community', 'ai', 'judge']) k: store.itemsOf(k).length,
      'all': store.itemsOf('all').length,
    };
    return Scaffold(
      appBar: tab == 'me' ? null : _buildAppBar(Theme.of(context).textTheme, ink, isDark),
      body: IndexedStack(
      index: _tabs.indexWhere((e) => e.$1 == tab),
      children: [
        for (final t in _tabs)
          t.$1 == 'me'
              ? MeScreen(api: api, store: store, cfgFile: widget.cfgFile)
              : (t.$1 == 'all' ? _buildBrief(key: _briefKey) : _buildBody(store.itemsOf(t.$1), Theme.of(context).textTheme, t.$1)),
      ],
    ),
      bottomNavigationBar: _buildNav(ink, isDark, counts),
    );
  }

  PreferredSizeWidget _buildAppBar(TextTheme t, Color ink, bool isDark) {
    final meta = store.data?.meta ?? {};
    final updated = store.data?.updated ?? '';
    final pend = <String>[];
    if ((meta['pending_tr'] as num? ?? 0) > 0) pend.add('${meta['pending_tr']} 段待翻译');
    if ((meta['pending_sum'] as num? ?? 0) > 0) pend.add('${meta['pending_sum']} 个项目待总结');
    return AppBar(
      titleSpacing: 16,
      toolbarHeight: 64,
      title: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text.rich(TextSpan(children: [
            TextSpan(text: 'Info ', style: TextStyle(fontFamily: 'serif', fontSize: 21, fontWeight: FontWeight.w700, color: ink, letterSpacing: .04)),
            TextSpan(text: 'Radar', style: TextStyle(fontFamily: 'serif', fontSize: 21, fontWeight: FontWeight.w700, color: isDark ? T.accentD : T.accent, letterSpacing: .04)),
          ])),
          if (updated.isNotEmpty)
            Text((store.online ? '' : '离线 · ') + _fmtUpdated(updated) + (pend.isEmpty ? '' : ' · ${pend.join('，')}'), style: t.bodySmall!.copyWith(fontSize: 11.5, color: store.online ? null : (isDark ? T.accentD : T.accent))),
        ],
      ),
      actions: [
        IconButton(
          tooltip: '往期',
          icon: const Icon(Icons.history_rounded),
          onPressed: _openArchive,
        ),
        IconButton(
          tooltip: '设置',
          icon: const Icon(Icons.settings_outlined),
          onPressed: () async {
            final changed = await Navigator.of(context).push<bool>(MaterialPageRoute(builder: (_) => SettingsScreen(cfgFile: widget.cfgFile, base: widget.base, device: widget.device)));
            if (changed == true && mounted) {
              // 服务器地址改了：重启 App 的方式最简单可靠
              final cfg = await _readCfg(widget.cfgFile);
              if ((cfg['base'] != widget.base || cfg['password'] != widget.password) && mounted) {
                Navigator.of(context).pushAndRemoveUntil(MaterialPageRoute(builder: (_) => HomeScreen(base: cfg['base'] ?? '', device: widget.device, password: cfg['password'] ?? '', cfgFile: widget.cfgFile, dataDir: widget.dataDir)), (_) => false);
              }
            }
          },
        ),
        const SizedBox(width: 4),
      ],
    );
  }

  Widget _buildBrief({Key? key}) {
    if (loading && store.data == null) {
      return const Center(child: CircularProgressIndicator(color: T.accent, strokeWidth: 2));
    }
    if (error != null && store.data == null) {
      return _buildBody(const [], Theme.of(context).textTheme, 'all');
    }
    return BriefPage(key: key, store: store, onOpen: _open, onOpenTab: _switch, onPull: () => _load(force: true), controller: _scrollOf('all'), onSwipe: _swipe, onMenu: (it) => () => _menu(it), onOpenWeekly: _openArchive);
  }

  /// 往期页：周日当天顶部是周总结完整版，下面是往期；其余日子只有往期
  void _openArchive() {
    Navigator.of(context).push(MaterialPageRoute(builder: (_) => ArchiveScreen(api: api, store: store)));
  }

  Widget _buildBody(List<Item> items, TextTheme t, String tabKey) {
    if (loading && store.data == null) {
      return const Center(child: CircularProgressIndicator(color: T.accent, strokeWidth: 2));
    }
    if (error != null && store.data == null) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(28),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Text('连不上服务器', style: t.titleMedium),
            const SizedBox(height: 8),
            Text(error!, textAlign: TextAlign.center, style: t.bodySmall!.copyWith(color: T.accent)),
            const SizedBox(height: 20),
            OutlinedButton(onPressed: () => _load(force: true), child: const Text('重试')),
          ]),
        ),
      );
    }
    if (items.isEmpty) {
      return Center(child: Text('这一栏暂时没有内容', style: t.bodyMedium!.copyWith(color: T.muted)));
    }
    return RefreshIndicator(
      color: T.accent,
      onRefresh: () => _load(force: true),
      child: ListView.builder(
        controller: _scrollOf(tabKey),
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(16, 4, 16, 24),
        itemCount: items.length + (store.online ? 0 : 1),
        itemBuilder: (_, i) {
          if (i == items.length) {
            return Padding(
              padding: const EdgeInsets.only(top: 16),
              child: Text('离线：显示的是缓存内容，联网后自动刷新', textAlign: TextAlign.center, style: t.bodySmall!.copyWith(color: T.accent)),
            );
          }
          final it = items[i];
          return ItemCard(
            item: it,
            read: store.isRead(it.key),
            hearted: store.isHeart(it.key),
            onOpen: () => _open(it),
            onHeart: () { store.toggleHeart(it.key); setState(() {}); },
            onMenu: () => _menu(it),
            onSwipe: (left) => _swipe(it, left),
          );
        },
      ),
    );
  }

  Widget _buildNav(Color ink, bool isDark, Map<String, int> counts) {
    return Container(
      decoration: BoxDecoration(
        color: isDark ? T.bgD : T.bg,
        border: Border(top: BorderSide(color: isDark ? T.rule2D : T.rule2, width: .8)),
      ),
      child: SafeArea(
        top: false,
        child: SizedBox(
          height: 60,
          child: Row(
            children: _tabs.map((e) {
              final (k, label, icon) = e;
              final on = tab == k;
              final color = on ? (isDark ? T.accentD : T.accent) : T.muted;
              final n = counts[k] ?? 0;
              return Expanded(
                child: InkWell(
                  onTap: () => _switch(k),
                  child: Column(mainAxisAlignment: MainAxisAlignment.center, children: [
                    Stack(clipBehavior: Clip.none, children: [
                      Icon(icon, size: 22, color: color),
                      if (n > 0 && k != 'all' && k != 'me')
                        Positioned(
                          right: -14, top: -4,
                          child: Container(
                            padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 1),
                            decoration: BoxDecoration(color: isDark ? T.accentD : T.accent, borderRadius: BorderRadius.circular(999)),
                            child: Text('$n', style: TextStyle(fontFamily: 'sans', fontSize: 9.5, color: isDark ? T.bgD : T.paper, height: 1.3, fontWeight: FontWeight.w600)),
                          ),
                        ),
                    ]),
                    const SizedBox(height: 2),
                    Text(label, style: TextStyle(fontFamily: 'sans', fontSize: 10.5, color: color, height: 1.2)),
                  ]),
                ),
              );
            }).toList(),
          ),
        ),
      ),
    );
  }

  static String _fmtUpdated(String iso) {
    try {
      // 服务端给的是带时区的 ISO（+08:00）；DateTime.parse 后是 UTC，必须 toLocal() 才是本地时间，
      // 否则手机上显示的是 UTC 小时（08:00 → 00:00）
      final d = DateTime.parse(iso).toLocal();
      return '更新于 ${d.month}/${d.day} ${d.hour.toString().padLeft(2, '0')}:${d.minute.toString().padLeft(2, '0')}';
    } catch (_) { return ''; }
  }
}

Future<Map<String, dynamic>> _readCfg(File f) async {
  try {
    if (await f.exists()) {
      final j = jsonDecode(await f.readAsString());
      if (j is Map<String, dynamic>) return j;
    }
  } catch (_) {}
  return {};
}
