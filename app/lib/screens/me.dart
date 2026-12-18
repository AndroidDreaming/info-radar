// 「我的」：红心列表 + 最近读过 + 已屏蔽（可恢复）+ 同步状态。
// 三个列表都分页：每页 PAGE 条，底部「加载更多」（手机上点一下追加，比跳页顺手）。
import 'package:flutter/material.dart';
import '../data/api.dart';
import '../data/models.dart';
import '../data/store.dart';
import '../theme.dart';
import 'reader.dart';

const PAGE = 10;

class MeScreen extends StatefulWidget {
  final Api api;
  final Store store;
  final dynamic cfgFile;
  const MeScreen({super.key, required this.api, required this.store, this.cfgFile});

  @override
  State<MeScreen> createState() => _MeState();
}

class _MeState extends State<MeScreen> {
  int _nHeart = PAGE, _nRead = PAGE, _nHidden = PAGE;

  @override
  void initState() {
    super.initState();
    // 「我的」里的红心/已读可能已经滚出当前页面 → 拉一次往期做补全（archive 永久保留）
    widget.store.loadArchive().then((_) { if (mounted) setState(() {}); }).catchError((_) {});
  }

  Widget _sectionTitle(String label, Color ink, {String? note, Color? muted}) => Row(children: [
    Text(label, style: TextStyle(fontFamily: 'sans', fontSize: 14.5, color: ink)),
    if (note != null && note.isNotEmpty) ...[
      const SizedBox(width: 6),
      Text(note, style: TextStyle(fontFamily: 'sans', fontSize: 12, color: muted ?? T.muted)),
    ],
  ]);

  /// 「已显示 n / total · 加载更多」按钮；全部显示完就不出
  Widget _more(int shown, int total, VoidCallback onTap, Color accent, Color muted) {
    if (shown >= total) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(top: 2, bottom: 4),
      child: Center(child: TextButton.icon(
        onPressed: onTap,
        icon: const Icon(Icons.expand_more_rounded, size: 18),
        label: Text('加载更多（已显示 $shown / $total）', style: const TextStyle(fontFamily: 'sans', fontSize: 13)),
        style: TextButton.styleFrom(foregroundColor: accent),
      )),
    );
  }

  Widget _row(Item h, Color ink, Color muted, {Widget? trailing, VoidCallback? onTap}) => ListTile(
    contentPadding: EdgeInsets.zero,
    dense: true,
    onTap: onTap ?? () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => ReaderScreen(api: widget.api, store: widget.store, item: h))),
    title: Text(h.displayTitle, style: TextStyle(fontFamily: 'serif', fontSize: 15, color: ink, height: 1.5)),
    subtitle: Text(T.typeLabel(h.type), style: TextStyle(fontFamily: 'sans', fontSize: 11.5, color: muted)),
    trailing: trailing,
  );

  Widget _tip(String s, Color muted) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 10),
    child: Text(s, style: TextStyle(fontFamily: 'serif', fontSize: 14.5, color: muted)),
  );

  @override
  Widget build(BuildContext context) {
    final store = widget.store;
    final t = Theme.of(context);
    final ink = t.textTheme.bodyLarge!.color!;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accent = isDark ? T.accentD : T.accent;
    final muted = isDark ? T.mutedD : T.muted;
    final d = store.data;
    final hearts = d?.hearts.toList() ?? <String>[];
    // 之前只查当前页面 → 滚出页面的红心被丢掉（「赞 14 个，列表只有 5 个」）。现在补查 archive。
    final heartItems = hearts.map((k) => store.itemByKey(k)).whereType<Item>().toList();
    final missing = hearts.length - heartItems.length;   // archive 里也找不到的（如测试 key）
    final heartShown = heartItems.reversed.take(_nHeart).toList();
    final byType = <String, int>{};
    for (final h in heartItems) {
      byType[h.type] = (byType[h.type] ?? 0) + 1;
    }
    // 项目 → 社区 → AI → 判断（彭博在判断栏里，排最后）
    const order = ['repo', 'community', 'ai', 'judge', 'policy', 'bbg'];
    final byTypeSorted = Map.fromEntries(byType.entries.toList()..sort((a, b) { final ia = order.indexOf(a.key); final ib = order.indexOf(b.key); return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib); }));
    final readItems = store.readItems().reversed.toList();
    final readShown = readItems.take(_nRead).toList();
    final hiddenItems = store.hiddenItems();
    final hiddenShown = hiddenItems.take(_nHidden).toList();
    final hiddenTotal = d?.hidden.length ?? 0;
    return SafeArea(
      child: ListView(
        padding: const EdgeInsets.fromLTRB(20, 24, 20, 32),
        children: [
          Text.rich(TextSpan(children: [
            TextSpan(text: 'Info ', style: TextStyle(fontFamily: 'serif', fontSize: 22, fontWeight: FontWeight.w700, color: ink)),
            TextSpan(text: 'Radar', style: TextStyle(fontFamily: 'serif', fontSize: 22, fontWeight: FontWeight.w700, color: accent)),
          ])),
          const SizedBox(height: 24),
          Row(children: [
            _stat('我的关注', '${hearts.length}', accent),
            _stat('已读', '${d?.read.length ?? 0}', ink),
            Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('状态同步', style: TextStyle(fontFamily: 'sans', fontSize: 12, color: muted)),
              const SizedBox(height: 6),
              Text(store.online ? '在线' : '离线（仅本机）', style: TextStyle(fontFamily: 'sans', fontSize: 13, color: store.online ? ink : accent)),
            ])),
          ]),
          if (byType.isNotEmpty) ...[
            const SizedBox(height: 16),
            Wrap(spacing: 8, runSpacing: 6, children: byTypeSorted.entries.map((e) => Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
              decoration: BoxDecoration(border: Border.all(color: isDark ? T.rule2D : T.rule2), borderRadius: BorderRadius.circular(999)),
              child: Text('${T.typeLabel(e.key)} ${e.value}', style: TextStyle(fontFamily: 'sans', fontSize: 12.5, color: isDark ? T.ink2D : T.ink2)),
            )).toList()),
          ],
          const SizedBox(height: 28),
          _sectionTitle('红心', ink, note: missing > 0 ? '（$missing 条已不在往期里）' : null, muted: muted),
          const SizedBox(height: 6),
          if (heartItems.isEmpty)
            _tip('点卡片右上角的 ♡ 收藏。', muted)
          else ...[
            ...heartShown.map((h) => _row(h, ink, muted)),
            _more(heartShown.length, heartItems.length, () => setState(() => _nHeart += PAGE), accent, muted),
          ],
          const SizedBox(height: 24),
          _sectionTitle('最近读过', ink),
          const SizedBox(height: 6),
          if (readItems.isEmpty)
            _tip('还没有点开过文章。', muted)
          else ...[
            ...readShown.map((h) => _row(h, ink, muted)),
            _more(readShown.length, readItems.length, () => setState(() => _nRead += PAGE), accent, muted),
          ],
          if (hiddenTotal > 0) ...[
            const SizedBox(height: 24),
            _sectionTitle('已屏蔽', ink, note: hiddenItems.length < hiddenTotal ? '${hiddenTotal - hiddenItems.length} 条是往期里的旧内容' : null, muted: muted),
            const SizedBox(height: 6),
            if (hiddenShown.isEmpty)
              _tip('屏蔽的都是往期里的旧内容，不再显示。', muted)
            else ...[
              ...hiddenShown.map((h) => _row(h, ink, muted,
                trailing: Icon(Icons.undo_rounded, size: 20, color: accent),
                onTap: () => setState(() => store.hide(h.key, val: false)),
              )),
              _more(hiddenShown.length, hiddenItems.length, () => setState(() => _nHidden += PAGE), accent, muted),
            ],
          ],
          const SizedBox(height: 24),
          Text('关注、已读、屏蔽记录都保存在你自己的服务器上，不会上传到任何第三方。', style: TextStyle(fontFamily: 'sans', fontSize: 12, color: muted, height: 1.6)),
        ],
      ),
    );
  }

  Widget _stat(String k, String v, Color c) => SizedBox(
    width: 96,
    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Text(k, style: const TextStyle(fontFamily: 'sans', fontSize: 12, color: T.muted)),
      const SizedBox(height: 4),
      Text(v, style: TextStyle(fontFamily: 'serif', fontSize: 34, fontWeight: FontWeight.w700, color: c, height: 1.1)),
    ]),
  );
}