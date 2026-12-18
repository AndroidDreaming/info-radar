// 周总结的行与区块。简报页顶部放精简版（每栏前 3 条），往期页顶部放完整版（六栏全放），与 Web 一致。
// 口径：把每天选稿的时间窗口扩大到一周，过每日同一套规则，再按各栏自己的热度排。跟红心、点击无关。
// 只在周日当天展示（Weekly.shouldShow），周一到周六两处都不出现。
import 'package:flutter/material.dart';
import '../data/models.dart';
import '../data/store.dart';
import '../theme.dart';

/// 1234 -> "1,234"
String fmtStars(int n) {
  final s = n.toString();
  final buf = StringBuffer();
  for (var i = 0; i < s.length; i++) {
    if (i > 0 && (s.length - i) % 3 == 0) buf.write(',');
    buf.write(s[i]);
  }
  return buf.toString();
}

String _clip(String s, int n) {
  s = s.replaceAll(RegExp(r'\s+'), ' ').trim();
  if (s.length <= n) return s;
  final cut = s.substring(0, n).replaceFirst(RegExp(r'[，。、；,.!?！？;:\s]+$'), '');
  return '$cut…';
}

/// 周总结的条目已经滚出当前页面、往期里也找不到时，用周总结里的字段拼一个 Item（够阅读页用）
Item itemOfRow(WeeklyRow r) => Item(
  type: r.type, key: r.key, source: r.source, title: r.title, link: r.link,
  titleZh: r.titleZh.isNotEmpty ? r.titleZh : null, descZh: r.descZh.isNotEmpty ? r.descZh : null,
  summary: r.summary, repo: r.repo.isNotEmpty ? r.repo : null, alt: r.alt,
  cred: r.cred, corroboration: r.corroboration,
);

/// 周总结的一行：标题 + 副文 + 原因（「star +8,875」「2,785 分 · 1,302 评论」「质量分 73」「判断分 44」）+ ♡
class WeeklyRowView extends StatelessWidget {
  final Store store;
  final WeeklyRow row;
  final void Function(Item) onOpen;
  final void Function(WeeklyRow) onToggleHeart;
  const WeeklyRowView({super.key, required this.store, required this.row, required this.onOpen, required this.onToggleHeart});

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final ink = t.bodyLarge!.color!;
    final muted = isDark ? T.mutedD : T.muted;
    final accent = isDark ? T.accentD : T.accent;
    final r = row;
    final it = store.itemByKey(r.key);
    final sub = it != null
        ? _clip('${it.source} · ${(it.type == 'repo'
            ? (it.summary?.what.isNotEmpty == true ? it.summary!.what : (it.descZh ?? it.desc))
            : (it.descZh?.isNotEmpty == true ? it.descZh! : it.desc))}', 88)
        : _clip(r.summary?.titleZh.isNotEmpty == true ? r.summary!.titleZh : r.descZh, 88);
    final srcColor = T.typeColor(r.type, Theme.of(context).brightness);
    final hearted = r.heart || store.isHeart(r.key);
    final read = store.isRead(r.key);
    return Opacity(
      opacity: read ? 0.5 : 1,
      child: InkWell(
        onTap: () => onOpen(it ?? itemOfRow(r)),
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: 10),
          child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Container(width: 8, height: 8, margin: const EdgeInsets.only(top: 7, right: 10),
              decoration: BoxDecoration(color: srcColor, shape: BoxShape.circle)),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(r.displayTitle, maxLines: 2, overflow: TextOverflow.ellipsis,
                  style: TextStyle(fontFamily: 'serif', fontSize: 15.5, fontWeight: FontWeight.w700, height: 1.4, color: ink)),
                if (sub.isNotEmpty) ...[
                  const SizedBox(height: 3),
                  Text(sub, maxLines: 2, overflow: TextOverflow.ellipsis, style: TextStyle(fontFamily: 'sans', fontSize: 12, height: 1.45, color: muted)),
                ],
                // 项目行的 star 数已经在右边显示了，不再重复一行
                if (r.why.isNotEmpty && r.stars == null)
                  Padding(
                    padding: const EdgeInsets.only(top: 3),
                    child: Text(r.why, maxLines: 1, overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontFamily: 'sans', fontSize: 11, height: 1.4, color: accent.withValues(alpha: .85))),
                  ),
              ]),
            ),
            if (r.stars != null)
              Padding(
                padding: const EdgeInsets.only(top: 3, right: 2),
                child: Text('star +${fmtStars(r.stars!)}', style: TextStyle(fontFamily: 'sans', fontSize: 12, color: accent)),
              ),
            GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTap: () => onToggleHeart(r),
              child: Padding(
                padding: const EdgeInsets.only(left: 6, top: 2),
                child: Icon(hearted ? Icons.favorite_rounded : Icons.favorite_border_rounded, size: 20, color: hearted ? accent : muted),
              ),
            ),
          ]),
        ),
      ),
    );
  }
}

/// 「周总结」区块。精简版（简报页）每栏放前 3 条；完整版（往期页）六栏全放。
/// 只在周日当天展示，其余日子整个区块不出现；周日的某一栏没有内容时显示一行说明，不整块消失。
class WeeklyBlock extends StatelessWidget {
  final Store store;
  final bool full;
  final VoidCallback? onOpenFull;
  final void Function(Item) onOpen;
  final DateTime? now;   // 只为测试传入
  const WeeklyBlock({super.key, required this.store, required this.full, this.onOpenFull, required this.onOpen, this.now});

  @override
  Widget build(BuildContext context) {
    final wk = store.data?.weekly ?? Weekly.empty;
    if (!wk.shouldShow(now: now)) return const SizedBox.shrink();
    final t = Theme.of(context).textTheme;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final ink = t.bodyLarge!.color!;
    final ink2 = t.bodyMedium!.color!;
    final muted = isDark ? T.mutedD : T.muted;
    final rule = isDark ? T.ruleD : T.rule;
    final accent = isDark ? T.accentD : T.accent;
    final header = Padding(
      padding: const EdgeInsets.only(top: 4, bottom: 6),
      child: Row(children: [
        Container(width: 3, height: 15, color: accent),
        const SizedBox(width: 8),
        Text('周总结', style: TextStyle(fontFamily: 'serif', fontSize: 16, fontWeight: FontWeight.w700, color: ink)),
        if (wk.range.isNotEmpty) ...[
          const SizedBox(width: 8),
          // full：完整版（社区 / AI / 判断按一周窗口重新收集过）；不是 full：重新收集失败时的备用版，下次采集会自动重试
          Text('${wk.range} · ${wk.full ? '每周日更新' : '内容不完整 · 下次采集时重试'}',
            style: TextStyle(fontFamily: 'sans', fontSize: 11.5, color: muted)),
        ],
        const Spacer(),
        if (!full && onOpenFull != null && !wk.isEmpty)
          GestureDetector(
            behavior: HitTestBehavior.opaque,
            onTap: onOpenFull,
            child: Padding(
              padding: const EdgeInsets.symmetric(vertical: 4),
              child: Text('完整 ›', style: TextStyle(fontFamily: 'sans', fontSize: 12.5, color: accent, fontWeight: FontWeight.w600)),
            ),
          ),
      ]),
    );

    final children = <Widget>[header];
    if (wk.isEmpty) {
      children.add(Padding(
        padding: const EdgeInsets.only(bottom: 10),
        child: Text('这一周还没有可总结的内容（每周日更新）。', style: TextStyle(fontFamily: 'sans', fontSize: 12.5, height: 1.5, color: muted)),
      ));
    } else {
      if (wk.note.isNotEmpty) {
        children.add(Padding(
          padding: const EdgeInsets.only(bottom: 6),
          child: Text(wk.note, maxLines: 2, overflow: TextOverflow.ellipsis, style: TextStyle(fontFamily: 'sans', fontSize: 11.5, height: 1.45, color: muted)),
        ));
      }
      for (final k in Weekly.order) {
        final rows = (wk.sections[k] ?? const <WeeklyRow>[]).take(full ? 99 : Weekly.compactN).toList();
        if (rows.isEmpty) continue;
        children.add(Padding(
          padding: const EdgeInsets.only(top: 8, bottom: 2),
          child: Text(Weekly.label[k] ?? k, style: TextStyle(fontFamily: 'sans', fontSize: 12, letterSpacing: .04, color: ink2, fontWeight: FontWeight.w500)),
        ));
        for (var i = 0; i < rows.length; i++) {
          children.add(WeeklyRowView(
            store: store, row: rows[i], onOpen: onOpen,
            onToggleHeart: (r) => store.toggleHeart(r.key),
          ));
          if (i < rows.length - 1) children.add(Divider(height: 1, color: rule));
        }
        children.add(Divider(height: 1, color: rule));
      }
    }
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: children);
  }
}
