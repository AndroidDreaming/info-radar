// 长按条目的操作菜单：关注 / 不感兴趣。所有列表共用。
import 'package:flutter/material.dart';
import '../data/models.dart';
import '../data/store.dart';
import '../theme.dart';
import 'hint.dart';

/// 返回 true = 用户做了操作（调用方要 setState）
Future<bool> showItemSheet(BuildContext context, Store store, Item x, {VoidCallback? onChanged}) async {
  final isDark = Theme.of(context).brightness == Brightness.dark;
  final ink = isDark ? T.inkD : T.ink;
  final muted = isDark ? T.mutedD : T.muted;
  final accent = isDark ? T.accentD : T.accent;
  final hearted = store.isHeart(x.key);
  final r = await showModalBottomSheet<String>(
    context: context,
    backgroundColor: isDark ? T.paperD : T.paper,
    shape: const RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(14))),
    builder: (ctx) => SafeArea(
      top: false,
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(20, 16, 20, 6),
          child: Text(x.displayTitle, maxLines: 2, overflow: TextOverflow.ellipsis,
            style: TextStyle(fontFamily: 'serif', fontSize: 15, height: 1.45, color: ink)),
        ),
        ListTile(
          leading: Icon(hearted ? Icons.favorite_rounded : Icons.favorite_border_rounded, color: hearted ? accent : null),
          title: Text(hearted ? '取消关注' : '关注', style: TextStyle(fontFamily: 'sans', fontSize: 15, color: ink)),
          onTap: () => Navigator.pop(ctx, 'heart'),
        ),
        ListTile(
          leading: const Icon(Icons.visibility_off_outlined),
          title: Text('不感兴趣', style: TextStyle(fontFamily: 'sans', fontSize: 15, color: ink)),
          subtitle: Text('以后不再显示这条', style: TextStyle(fontFamily: 'sans', fontSize: 12, color: muted)),
          onTap: () => Navigator.pop(ctx, 'hide'),
        ),
        const SizedBox(height: 6),
      ]),
    ),
  );
  if (r == 'heart') { store.toggleHeart(x.key); onChanged?.call(); return true; }
  if (r == 'hide') {
    // 已隐藏的再隐藏：hide() 直接返回 false，什么都不用做（之前照样弹「已隐藏」，是误导）
    if (!store.hide(x.key)) return true;
    onChanged?.call();
    // 用户 2026-12-11 报过「点不感兴趣后提示一直不消失」，12-15 又报（「关闭 APP 再打开才没了」）。
    // 12-11 的修法是「等一帧再弹」，没修好。本机（单元测试 + release 模拟器）复现不出来，所以这次不猜时长：
    // 等本页真的回到「当前路由」（菜单完全走掉）再弹，这是逻辑上唯一确定的时机；机制和兜底见 hint.dart。
    if (!context.mounted) return true;
    final m = ScaffoldMessenger.maybeOf(context);    // 先拿到：回调里不再碰 context
    if (m != null) {
      whenTopmostThenShow(context, () {
        m.hideCurrentSnackBar();
        m.showSnackBar(SnackBar(
          content: const Text('已隐藏。可以在「我的」里恢复', style: TextStyle(fontFamily: 'sans', fontSize: 13.5)),
          duration: const Duration(milliseconds: 1800),
          action: SnackBarAction(label: '撤销', onPressed: () { store.hide(x.key, val: false); onChanged?.call(); }),
        ));
      });
    }
    return true;
  }
  return false;
}
