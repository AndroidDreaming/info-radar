// 简报页：「全部」tab 的改造。30 秒扫完今天全貌：
//   今日重点（判断 2 + 彭博 2 + AI 2，服务端规则）→ 每栏目 2 条紧凑行 → 点栏目标题切到该 tab。
import 'package:flutter/material.dart';
import '../data/models.dart';
import '../data/store.dart';
import '../theme.dart';
import 'weekly.dart';

class BriefPage extends StatelessWidget {
  final Store store;
  final void Function(Item) onOpen;
  final void Function(String tab) onOpenTab;
  final Future<void> Function() onPull;
  final ScrollController? controller;
  /// true = 左滑（红心）；false = 右滑（标已读）
  final void Function(Item item, bool left) onSwipe;
  final VoidCallback Function(Item item) onMenu;
  /// 「周总结」头上的「完整 ›」
  final VoidCallback? onOpenWeekly;
  const BriefPage({super.key, required this.store, required this.onOpen, required this.onOpenTab, required this.onPull, this.controller, required this.onSwipe, required this.onMenu, this.onOpenWeekly});

  static String _clip(String s, int n) {
    s = s.replaceAll(RegExp(r'\s+'), ' ').trim();
    if (s.length <= n) return s;
    final cut = s.substring(0, n).replaceFirst(RegExp(r'[，。、；,.!?！？;:\s]+$'), '');
    return '$cut…';
  }

  /// 紧凑行副文：repo 用「是什么」；其他用中文摘要，没有就英文
  static String oneLine(Item x) {
    if (x.type == 'repo') {
      final s = x.summary;
      if (s != null && s.what.isNotEmpty) return s.what;
      return x.descZh ?? x.desc;
    }
    return x.descZh?.isNotEmpty == true ? x.descZh! : x.desc;
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final ink = t.bodyLarge!.color!;
    final ink2 = t.bodyMedium!.color!;
    final muted = isDark ? T.mutedD : T.muted;
    final rule = isDark ? T.ruleD : T.rule;
    final accent = isDark ? T.accentD : T.accent;
    final focus = store.focusItems();
    final order = Store.briefOrder.where((k) => store.briefPreview(k).isNotEmpty).toList();

    Widget sectionHeader(String label, int n, {VoidCallback? onTap, bool primary = false, double? top, String? countText}) {
      return Padding(
        padding: EdgeInsets.fromLTRB(0, top ?? (primary ? 4 : 22), 0, 6),
        child: Row(children: [
          Container(width: 3, height: 13, color: primary ? accent : muted),
          const SizedBox(width: 8),
          Text(label, style: TextStyle(fontFamily: 'sans', fontSize: 12.5, letterSpacing: .04, color: primary ? ink : ink2, fontWeight: primary ? FontWeight.w600 : FontWeight.w500)),
          const SizedBox(width: 6),
          Text(countText ?? '$n', style: TextStyle(fontFamily: 'sans', fontSize: 11.5, color: muted)),
          const Spacer(),
          if (onTap != null)
            GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTap: onTap,
              child: Padding(
                padding: const EdgeInsets.symmetric(vertical: 4),
                child: Text('全部 ›', style: TextStyle(fontFamily: 'sans', fontSize: 12.5, color: muted)),
              ),
            ),
        ]),
      );
    }

    Widget row(Item x, {bool focusRow = false}) {
      final srcColor = T.typeColor(x.type, Theme.of(context).brightness);
      final read = store.isRead(x.key);
      final hearted = store.isHeart(x.key);
      // 服务端给的推荐理由（「常看 第一财经 · 主题 agent」），只在今日重点行上显示
      final reason = focusRow ? (store.data?.focusReasons[x.key] ?? '') : '';
      final title = x.type == 'repo' ? (x.repo?.isNotEmpty == true ? x.repo! : x.title) : (x.titleZh?.isNotEmpty == true ? x.titleZh! : x.title);
      final sub = x.type == 'repo'
          ? _clip(x.summary?.titleZh.isNotEmpty == true ? x.summary!.titleZh : '', 48)
          : _clip('${x.source} · ${oneLine(x)}', 88);
      return Opacity(
        opacity: read ? 0.5 : 1,
        child: GestureDetector(
          onHorizontalDragEnd: (d) => onSwipe(x, (d.primaryVelocity ?? 0) < 0),
          child: InkWell(
          onTap: () => onOpen(x),
          onLongPress: () => onMenu(x),
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 10),
            child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Container(
                width: 8, height: 8, margin: const EdgeInsets.only(top: 7, right: 10),
                decoration: BoxDecoration(color: srcColor, shape: BoxShape.circle),
              ),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(title, maxLines: focusRow ? 3 : 2, overflow: TextOverflow.ellipsis,
                    style: TextStyle(fontFamily: 'serif', fontSize: focusRow ? 16 : 15, fontWeight: focusRow ? FontWeight.w700 : FontWeight.w500, height: 1.4, color: ink)),
                  const SizedBox(height: 3),
                  Text(sub, maxLines: 2, overflow: TextOverflow.ellipsis, style: TextStyle(fontFamily: 'sans', fontSize: 12, height: 1.45, color: muted)),
                  if (reason.isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.only(top: 3),
                      child: Text('推荐：$reason', maxLines: 1, overflow: TextOverflow.ellipsis,
                        style: TextStyle(fontFamily: 'sans', fontSize: 11, height: 1.4, color: accent.withValues(alpha: .85))),
                    ),
                ]),
              ),
              GestureDetector(
                behavior: HitTestBehavior.opaque,
                onTap: () => store.toggleHeart(x.key),
                child: Padding(
                  padding: const EdgeInsets.only(left: 6, top: 2),
                  child: Icon(hearted ? Icons.favorite_rounded : Icons.favorite_border_rounded, size: 20, color: hearted ? accent : muted),
                ),
              ),
            ]),
          ),
        ),
        ),
      );
    }

    final children = <Widget>[];

    // 周总结：放最上面，与 Web 一致，只在周日当天出现。这里只放精简版（每栏前 3 条），「完整 ›」去往期页看六栏全貌。
    final showWeekly = (store.data?.weekly ?? Weekly.empty).shouldShow();
    if (showWeekly) children.add(WeeklyBlock(store: store, full: false, onOpenFull: onOpenWeekly, onOpen: onOpen));

    children.add(sectionHeader('今日重点', focus.length, primary: true, top: showWeekly ? 22 : 4));
    if (focus.isEmpty) {
      children.add(Text('今天还没有重点条目', style: TextStyle(fontFamily: 'sans', fontSize: 13, color: muted)));
    } else {
      for (var i = 0; i < focus.length; i++) {
        children.add(row(focus[i], focusRow: true));
        if (i < focus.length - 1) children.add(Divider(height: 1, color: rule));
      }
    }
    for (final k in order) {
      final rows = store.briefPreview(k);
      children.add(sectionHeader(T.typeLabel(k), store.itemsOf(k).length, onTap: () => onOpenTab(k)));
      for (var i = 0; i < rows.length; i++) {
        children.add(row(rows[i]));
        if (i < rows.length - 1) children.add(Divider(height: 1, color: rule));
      }
    }
    children.add(Padding(padding: const EdgeInsets.only(top: 20), child: Text('长按条目或点 ♡ 关注；点「全部 ›」看整个栏目', textAlign: TextAlign.center, style: TextStyle(fontFamily: 'sans', fontSize: 11.5, color: muted))));

    return RefreshIndicator(
      color: accent,
      onRefresh: onPull,
      child: ListView(
        controller: controller,
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(20, 4, 16, 24),
        children: children,
      ),
    );
  }
}
