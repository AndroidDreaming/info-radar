// 往期：周日当天顶部是周总结完整版（六栏），其余日子只有往期，按日期 + 类型筛选。已屏蔽（不感兴趣）的条目不显示；长按也可以屏蔽。
import 'package:flutter/material.dart';
import '../data/api.dart';
import '../data/models.dart';
import '../data/store.dart';
import '../theme.dart';
import '../widgets/sheet.dart';
import '../widgets/weekly.dart';
import 'reader.dart';

class ArchiveScreen extends StatefulWidget {
  final Api api;
  final Store store;
  const ArchiveScreen({super.key, required this.api, required this.store});
  @override
  State<ArchiveScreen> createState() => _ArchiveState();
}

class _ArchiveState extends State<ArchiveScreen> with WidgetsBindingObserver {
  Map<String, dynamic>? raw;
  List<ArchiveRecord> rows = [];
  List<String> days = [];
  String day = '', type = 'all';
  bool loading = true;
  // 周总结只在周日显示：这一页开着跨过周日零点时（App 从后台回来），要重建
  final _weeklyVis = WeeklyVisibilityTracker();

  @override
  void initState() { super.initState(); WidgetsBinding.instance.addObserver(this); _load(); }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) return;
    if (!_weeklyVis.onResume()) return;
    if (mounted) setState(() {});
  }

  /// 先用 Store 里的（内存 / 磁盘缓存）立刻渲染，再联网刷新
  Future<void> _load() async {
    raw = widget.store.archiveRaw;
    if (raw != null) { _readDays(); _apply(); if (mounted) setState(() => loading = false); }
    try {
      await widget.store.loadArchive(force: true);
      raw = widget.store.archiveRaw;
      _readDays();
      _apply();
    } catch (_) {} finally { if (mounted) setState(() => loading = false); }
  }

  void _readDays() {
    final d = (raw?['days'] as Map<String, dynamic>? ?? {});
    days = d.keys.toList()..sort((a, b) => b.compareTo(a));
    if (days.isNotEmpty && !days.contains(day)) day = days.first;
  }

  void _apply() {
    final items = (raw?['items'] as Map<String, dynamic>? ?? {});
    final keys = ((raw?['days'] as Map<String, dynamic>? ?? {})[day] as List?) ?? [];
    rows = keys
        .where((k) => !widget.store.isHidden(k as String))
        .map((k) => items[k] == null ? null : ArchiveRecord.fromJson(k as String, items[k] as Map<String, dynamic>))
        .whereType<ArchiveRecord>().toList();
  }

  /// 往期记录 → 阅读页用的条目。彭博稿如果服务端后来补到了全文副本（归档记录里没有 alt），这里补上
  Item _itemOf(ArchiveRecord r) {
    final alt = widget.store.data?.fullTextLinks[r.link];
    return Item(type: r.type, key: r.key, source: r.source, title: r.title, link: r.link, titleZh: r.titleZh, descZh: r.descZh,
      summary: r.summary, repo: r.repo, date: r.date, alt: r.type == 'bbg' ? alt : null, cred: r.cred);
  }

  Future<void> _menu(ArchiveRecord r) async {
    final it = _itemOf(r);
    final changed = await showItemSheet(context, widget.store, it);
    if (changed && mounted) setState(() {});
    _apply();
  }

  void _open(Item it) {
    Navigator.of(context).push(MaterialPageRoute(builder: (_) => ReaderScreen(api: widget.api, store: widget.store, item: it)));
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final ink = t.textTheme.bodyLarge!.color!;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accent = isDark ? T.accentD : T.accent;
    // 固定顺序：和底栏一致（彭博在判断前），原来是按出现顺序
    const order = ['repo', 'community', 'ai', 'policy', 'bbg', 'judge'];   // 政策/彭博仍在往期里（历史数据）
    final types = rows.map((r) => r.type).toSet().toList()
      ..sort((a, b) { final ia = order.indexOf(a); final ib = order.indexOf(b); return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib); });
    final shown = type == 'all' ? rows : rows.where((r) => r.type == type).toList();
    return Scaffold(
      appBar: AppBar(title: Text('往期', style: TextStyle(fontFamily: 'serif', fontSize: 19, fontWeight: FontWeight.w700, color: ink))),
      body: loading
          ? const Center(child: CircularProgressIndicator(color: T.accent, strokeWidth: 2))
          : ListView(padding: const EdgeInsets.fromLTRB(20, 4, 16, 24), children: [
              // 周日当天：顶部是周总结完整版（六栏全放）；下面是往期。其余日子 WeeklyBlock 自己不渲染
              WeeklyBlock(store: widget.store, full: true, onOpen: _open),
              if (days.isEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 26),
                  child: Text('还没有往期', style: t.textTheme.bodyMedium),
                )
              else ...[
                _archiveHeader('往期'),
                Wrap(spacing: 6, runSpacing: 6, children: days.take(14).map((d) => ChoiceChip(
                  label: Text(d.substring(5)), selected: d == day,
                  onSelected: (_) => setState(() { day = d; type = 'all'; _apply(); }),
                )).toList()),
                const SizedBox(height: 8),
                Wrap(spacing: 6, runSpacing: 6, children: [
                  ChoiceChip(label: Text('全部 ${rows.length}'), selected: type == 'all', onSelected: (_) => setState(() => type = 'all')),
                  for (final ty in types) ChoiceChip(
                    label: Text('${T.typeLabel(ty)} ${rows.where((r) => r.type == ty).length}'),
                    selected: type == ty, onSelected: (_) => setState(() => type = ty),
                  ),
                ]),
                const SizedBox(height: 8),
                Divider(color: isDark ? T.ruleD : T.rule, height: 1),
                for (final r in shown) _row(r, ink, isDark, accent),
              ],
            ]),
    );
  }

  Widget _archiveHeader(String label) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final ink = Theme.of(context).textTheme.bodyLarge!.color!;
    final muted = isDark ? T.mutedD : T.muted;
    return Padding(
      padding: const EdgeInsets.only(top: 26, bottom: 8),
      child: Row(children: [
        Container(width: 3, height: 13, color: muted),
        const SizedBox(width: 8),
        Text(label, style: TextStyle(fontFamily: 'sans', fontSize: 12.5, letterSpacing: .04, color: ink, fontWeight: FontWeight.w600)),
      ]),
    );
  }

  Widget _row(ArchiveRecord r, Color ink, bool isDark, Color accent) {
    final muted = isDark ? T.mutedD : T.muted;
    final ink2 = isDark ? T.ink2D : T.ink2;
    final srcColor = T.typeColor(r.type, isDark ? Brightness.dark : Brightness.light);
    return InkWell(
      onLongPress: () => _menu(r),
      onTap: () => _open(_itemOf(r)),
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Text(r.source, style: TextStyle(fontFamily: 'sans', fontSize: 12, fontWeight: FontWeight.w600, color: srcColor)),
            const SizedBox(width: 10),
            if (r.date.length >= 10) Text(r.date.substring(5).replaceFirst('-', '/'), style: TextStyle(fontFamily: 'sans', fontSize: 12, color: muted)),
          ]),
          const SizedBox(height: 6),
          Text(r.displayTitle, style: TextStyle(fontFamily: 'serif', fontSize: 16.5, fontWeight: FontWeight.w700, height: 1.4, color: ink)),
          if (r.repo == null && r.titleZh?.isNotEmpty == true)
            Padding(padding: const EdgeInsets.only(top: 3), child: Text(r.title, style: TextStyle(fontFamily: 'serif', fontSize: 13, color: muted, height: 1.5), maxLines: 2, overflow: TextOverflow.ellipsis)),
          if (r.summary?.what.isNotEmpty == true)
            Padding(padding: const EdgeInsets.only(top: 6), child: Text(r.summary!.what, style: TextStyle(fontFamily: 'serif', fontSize: 14, color: ink2, height: 1.7), maxLines: 3, overflow: TextOverflow.ellipsis))
          else if (r.descZh?.isNotEmpty == true)
            Padding(padding: const EdgeInsets.only(top: 6), child: Text(r.descZh!, style: TextStyle(fontFamily: 'serif', fontSize: 14, color: ink2, height: 1.7), maxLines: 3, overflow: TextOverflow.ellipsis)),
        ]),
      ),
    );
  }
}
