// 列表卡片：来源色标 + 标题（中文优先）+ EN 原文（可折叠）+ 摘要/项目总结 + 红心。
import 'package:flutter/material.dart';
import '../data/models.dart';
import '../theme.dart';

class ItemCard extends StatefulWidget {
  final Item item;
  final bool read;
  final bool hearted;
  final VoidCallback onOpen;
  final VoidCallback onHeart;
  /// 长按：弹操作菜单（关注 / 不感兴趣）
  final VoidCallback onMenu;
  /// true = 左滑（红心）；false = 右滑（标已读）
  final void Function(bool left) onSwipe;
  const ItemCard({super.key, required this.item, required this.read, required this.hearted, required this.onOpen, required this.onHeart, required this.onMenu, required this.onSwipe});

  @override
  State<ItemCard> createState() => _ItemCardState();
}

class _ItemCardState extends State<ItemCard> {
  bool _enOpen = false;
  bool _sumOpen = false;

  @override
  Widget build(BuildContext context) {
    final x = widget.item;
    final t = Theme.of(context);
    final ink = t.textTheme.bodyLarge!.color!;
    final ink2 = t.textTheme.bodyMedium!.color!;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final rule = isDark ? T.ruleD : T.rule;
    final accent = isDark ? T.accentD : T.accent;
    final muted = isDark ? T.mutedD : T.muted;
    final srcColor = T.typeColor(x.type, Theme.of(context).brightness);
    final opacity = widget.read ? 0.55 : 1.0;

    final isRepo = x.type == 'repo';
    final hasEnTitle = !isRepo && x.titleZh != null && x.titleZh!.isNotEmpty;

    return Opacity(
      opacity: opacity,
      child: Material(
        color: Colors.transparent,
        child: GestureDetector(
          // 左滑 → 红心；右滑 → 标已读（已读的右滑取消不了，已读是单向的）
          onHorizontalDragEnd: (d) => widget.onSwipe((d.primaryVelocity ?? 0) < 0),
          child: InkWell(
          onLongPress: widget.onMenu,
          onTap: widget.onOpen,
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                // 来源行
                Row(
                  children: [
                    Text(x.source, style: TextStyle(fontFamily: 'sans', fontSize: 12.5, fontWeight: FontWeight.w600, color: srcColor, letterSpacing: .02)),
                    if (x.author.isNotEmpty) ...[
                      const SizedBox(width: 8),
                      Flexible(child: Text(x.author, style: TextStyle(fontFamily: 'sans', fontSize: 12, color: muted), overflow: TextOverflow.ellipsis)),
                    ],
                    if (x.date.isNotEmpty) ...[
                      const SizedBox(width: 10),
                      Text(x.date.length >= 10 ? x.date.substring(5).replaceFirst('-', '/') : x.date, style: TextStyle(fontFamily: 'sans', fontSize: 12, color: muted)),
                    ],
                    if (isRepo && (x.lang ?? '').isNotEmpty) ...[
                      const SizedBox(width: 10),
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
                        decoration: BoxDecoration(border: Border.all(color: muted.withValues(alpha: .6)), borderRadius: BorderRadius.circular(3)),
                        child: Text(x.lang!, style: TextStyle(fontFamily: 'sans', fontSize: 11, color: ink2)),
                      ),
                    ],
                    const Spacer(),
                    _heart(accent, muted),
                  ],
                ),
                // 来源可信度（重要度之外的另一个数）：只在「有立场」或「几家都在报」时才多这一行，
                // 中性类型（署名分析 / 科技媒体）只在阅读页写出来——每张卡片都写一遍就是噪音。
                if (_credLine(x).isNotEmpty) ...[
                  const SizedBox(height: 5),
                  Text(_credLine(x), style: TextStyle(fontFamily: 'sans', fontSize: 11, height: 1.3, color: x.cred?.biasLabel.isNotEmpty == true ? srcColor : muted)),
                ],
                const SizedBox(height: 8),
                // 标题
                Text(
                  isRepo ? x.repo! : (x.titleZh?.isNotEmpty == true ? x.titleZh! : x.title),
                  style: TextStyle(fontFamily: 'serif', fontSize: isRepo ? 18 : 17, fontWeight: FontWeight.w700, height: 1.4, color: ink),
                ),
                if (isRepo && (x.summary?.titleZh.isNotEmpty == true || (x.titleZh ?? '').isNotEmpty))
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: Text(x.summary?.titleZh.isNotEmpty == true ? x.summary!.titleZh : x.titleZh!, style: TextStyle(fontFamily: 'serif', fontSize: 15, height: 1.55, color: ink2)),
                  ),
                // 英文原文（标题）
                if (hasEnTitle) _enBlock('EN', x.title, ink2, muted, rule, open: _enOpen, onToggle: () => setState(() => _enOpen = !_enOpen)),
                if (!isRepo && x.titleZh == null && x.isEnglish) _pendingTr(muted),
                // 摘要 / 项目总结
                if (isRepo) _repoBody(x, ink, ink2, muted, rule, accent) else _articleBody(x, ink2, muted, rule),
              ],
            ),
          ),
        ),
        ),
      ),
    );
  }

  /// 列表卡片上的可信度一行。空串 = 不占位。
  /// 多个出版方都在报（corroboration > 1）优先；否则只在来源有立场时显示「利益相关 · 官方发布」。
  static String _credLine(Item x) {
    if (x.corroboration > 1) return '${x.corroboration} 家都在报';
    final c = x.cred;
    return c == null ? '' : (c.listLabel ?? '');
  }

  Widget _heart(Color accent, Color muted) {
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: widget.onHeart,
      child: Padding(
        padding: const EdgeInsets.all(6),
        child: Icon(widget.hearted ? Icons.favorite_rounded : Icons.favorite_border_rounded, size: 22, color: widget.hearted ? accent : muted),
      ),
    );
  }

  Widget _enBlock(String label, String text, Color ink2, Color muted, Color rule, {required bool open, required VoidCallback onToggle}) {
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: onToggle,
      child: Padding(
        padding: const EdgeInsets.only(top: 4),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text.rich(TextSpan(children: [
              TextSpan(text: '$label ', style: TextStyle(fontFamily: 'sans', fontSize: 11.5, letterSpacing: .08, color: muted)),
              TextSpan(text: text, style: TextStyle(fontFamily: 'serif', fontSize: 13.5, height: 1.65, color: muted)),
            ]), maxLines: open ? null : 2, overflow: TextOverflow.ellipsis),
          ],
        ),
      ),
    );
  }

  Widget _pendingTr(Color muted) {
    return Padding(
      padding: const EdgeInsets.only(top: 6),
      child: Text('待翻译', style: TextStyle(fontFamily: 'sans', fontSize: 11.5, color: T.accent)),
    );
  }

  Widget _articleBody(Item x, Color ink2, Color muted, Color rule) {
    final children = <Widget>[];
    if (x.desc.isNotEmpty) {
      children.add(Padding(
        padding: const EdgeInsets.only(top: 8),
        child: Text(x.descZh?.isNotEmpty == true ? x.descZh! : x.desc, style: TextStyle(fontFamily: 'serif', fontSize: 15, height: 1.8, color: ink2)),
      ));
    }
    if (x.descZh?.isNotEmpty == true && x.desc.isNotEmpty) {
      children.add(_enBlock('EN', x.desc, ink2, muted, rule, open: _enOpen, onToggle: () => setState(() => _enOpen = !_enOpen)));
    }
    if (x.type == 'community' && (x.points ?? 0) > 0) {
      children.add(Padding(
        padding: const EdgeInsets.only(top: 8),
        child: Text('▲ ${x.points}  ·  评论 ${x.comments ?? 0}${x.generic ? '  ·  技术' : '  ·  匹配 ${(x.rel ?? 0) * 100}%'}${x.hnKind != null && x.hnKind != 'story' ? '  ·  ${x.hnKind}' : ''}', style: TextStyle(fontFamily: 'sans', fontSize: 12.5, color: muted)),
      ));
    }
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: children);
  }

  Widget _repoBody(Item x, Color ink, Color ink2, Color muted, Color rule, Color accent) {
    final s = x.summary;
    final children = <Widget>[];
    if (x.desc.isNotEmpty) {
      children.add(_enBlock('EN', x.desc, ink2, muted, rule, open: _enOpen, onToggle: () => setState(() => _enOpen = !_enOpen)));
    }
    if (s != null && s.what.isNotEmpty) {
      final rows = <(String, String)>[('是什么', s.what), if (s.can.isNotEmpty) ('能做什么', s.can), if (s.effect.isNotEmpty) ('效果证据', s.effect)];
      children.add(Padding(
        padding: const EdgeInsets.only(top: 10, left: 12),
        child: Container(
          decoration: BoxDecoration(border: Border(left: BorderSide(color: rule == T.rule ? T.rule2 : T.rule2D, width: 3))),
          padding: const EdgeInsets.only(left: 12),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              for (var i = 0; i < rows.length; i++)
                if (i == 0 || _sumOpen)
                  Padding(
                    padding: EdgeInsets.only(top: i == 0 ? 0 : 8),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(rows[i].$1, style: TextStyle(fontFamily: 'sans', fontSize: 12.5, color: muted)),
                        const SizedBox(height: 2),
                        Text(rows[i].$2, style: TextStyle(fontFamily: 'serif', fontSize: 14.5, height: 1.75, color: ink), maxLines: i == 0 && !_sumOpen ? 3 : null, overflow: TextOverflow.ellipsis),
                      ],
                    ),
                  ),
              if (rows.length > 1)
                GestureDetector(
                  behavior: HitTestBehavior.opaque,
                  onTap: () => setState(() => _sumOpen = !_sumOpen),
                  child: Padding(
                    padding: const EdgeInsets.only(top: 6),
                    child: Text(_sumOpen ? '收起' : '展开 能做什么 / 效果证据', style: TextStyle(fontFamily: 'sans', fontSize: 12, color: accent)),
                  ),
                ),
            ],
          ),
        ),
      ));
    } else {
      children.add(Padding(
        padding: const EdgeInsets.only(top: 8),
        child: Text('待总结', style: TextStyle(fontFamily: 'sans', fontSize: 11.5, color: accent)),
      ));
    }
    // star 指标
    final m = <String>[];
    if (x.d24 != null) m.add('+${_fmt(x.d24!) }★/24h');
    if (x.d7 != null) m.add('+${_fmt(x.d7!)}★/7d');
    if (x.stars != null) m.add('总 ${_fmt(x.stars!)}★');
    if (m.isNotEmpty) {
      children.add(Padding(
        padding: const EdgeInsets.only(top: 10),
        child: Text(m.join('   '), style: TextStyle(fontFamily: 'sans', fontSize: 12.5, color: muted)),
      ));
    }
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: children);
  }

  static String _fmt(int n) {
    final s = n.toString();
    final b = StringBuffer();
    for (var i = 0; i < s.length; i++) {
      if (i > 0 && (s.length - i) % 3 == 0) b.write(',');
      b.write(s[i]);
    }
    return b.toString();
  }
}
