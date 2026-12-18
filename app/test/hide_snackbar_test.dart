// 「不感兴趣」之后提示条必须自己消失。
// 用户 2026-12-11、2026-12-15 两次报：「不感兴趣后，APP 一直有提示消不掉，关闭 APP 再打开才没了」。
// 2026-12-11 的修法是「等一帧再弹」，没修好。
//
// 重要：用户看到的常驻在本机复现不出来（这里和 release 模拟器都没有）。下面第 3 条用例把这件事固定下来：
// 旧写法在测试环境里提示也会正常消失——所以这个文件不能证明 bug 已修，只能保证「新写法不会把提示弄丢、
// 也不会让它常驻」。真正的确认要靠用户装新包后不再出现。
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:info_radar/data/api.dart';
import 'package:info_radar/data/models.dart';
import 'package:info_radar/data/store.dart';
import 'package:info_radar/widgets/sheet.dart';

const _kKey = 'k-hide-me';

Item _item([String key = _kKey]) => Item(type: 'ai', key: key, source: 'S', title: 'TITLE-TO-HIDE', link: 'https://example.com/$key');

Store _store() {
  final s = Store(Api('http://127.0.0.1:1', 'd_test000000'), null);
  s.data = RadarData(updated: '', meta: const {}, groups: const {}, hearts: {}, read: {}, hidden: {});
  return s;
}

// 真实首页依赖网络和 Store.load；这里只要一个能挂 Scaffold、能长按的页面
class _Home extends StatefulWidget {
  const _Home(this.store, {super.key});
  final Store store;
  @override
  State<_Home> createState() => _HomeState();
}

class _HomeState extends State<_Home> {
  int rebuilds = 0;
  /// 给测试用：模拟首页在菜单返回后的 setState（不直接碰受保护的 setState）
  void rebuildLikeCaller() => setState(() {});
  @override
  Widget build(BuildContext context) {
    rebuilds++;
    return Scaffold(body: Text(widget.store.isHidden(_kKey) ? 'HIDDEN' : 'SHOWN'));
  }
}

/// 长按 → 底部菜单 → 点「不感兴趣」。调用方和首页一致：菜单返回后 setState 重建列表。
Future<void> _hideViaSheet(WidgetTester t, GlobalKey<_HomeState> key) async {
  final st = key.currentState!;
  final ctx = key.currentContext!;
  // 不 await：保留调用方「菜单一返回就 setState」的真实时序
  // ignore: unawaited_futures
  showItemSheet(ctx, st.widget.store, _item()).then((changed) { if (changed) st.rebuildLikeCaller(); });
  await t.pumpAndSettle();                        // 菜单弹出动画
  await t.tap(find.text('不感兴趣'));
}

Widget _app(Store store, GlobalKey<_HomeState> key) => MaterialApp(home: _Home(store, key: key));

void main() {
  testWidgets('列表长按菜单 → 不感兴趣：提示出现，1.8 秒后自动消失，列表同时重建', (WidgetTester t) async {
    final key = GlobalKey<_HomeState>();
    await t.pumpWidget(_app(_store(), key));
    await t.pump();
    final before = key.currentState!.rebuilds;

    await _hideViaSheet(t, key);
    await t.pumpAndSettle();                      // 菜单退出 + 提示入场
    expect(find.text('已隐藏。可以在「我的」里恢复'), findsOneWidget);
    expect(find.text('HIDDEN'), findsOneWidget);
    expect(key.currentState!.rebuilds, greaterThan(before), reason: '调用方的 setState 照常发生');

    await t.pump(const Duration(milliseconds: 1800));
    await t.pumpAndSettle();                      // 提示退场
    expect(find.text('已隐藏。可以在「我的」里恢复'), findsNothing);
  });

  testWidgets('提示还在时对同一条再点「不感兴趣」：不弹第二条，旧的到点照常消失', (WidgetTester t) async {
    final store = _store();
    final key = GlobalKey<_HomeState>();
    await t.pumpWidget(_app(store, key));
    await t.pump();
    final st = key.currentState!;
    final ctx = key.currentContext!;

    await _hideViaSheet(t, key);
    await t.pumpAndSettle();
    expect(find.text('已隐藏。可以在「我的」里恢复'), findsOneWidget);

    // 第一次提示的 1.8 秒还没走完（pumpAndSettle 不等 Timer），这时再点同一条。
    // hide() 对已隐藏的 key 返回 false → showItemSheet 不弹新提示，但返回 true（调用方照样 setState）
    var returned = false;
    // ignore: unawaited_futures
    showItemSheet(ctx, store, _item()).then((changed) { returned = changed; if (changed) st.rebuildLikeCaller(); });
    await t.pumpAndSettle();
    await t.tap(find.text('不感兴趣'));
    await t.pumpAndSettle();
    expect(returned, isTrue);
    expect(find.text('已隐藏。可以在「我的」里恢复'), findsOneWidget, reason: '只有第一次那一条，没有新增');

    // 旧的到点消失（它的计时器没有被第二次操作弄丢）
    await t.pump(const Duration(milliseconds: 1800));
    await t.pumpAndSettle();
    expect(find.text('已隐藏。可以在「我的」里恢复'), findsNothing);
  });

  testWidgets('事实记录：2026-12-11 的旧写法（等一帧）在测试环境里提示也会消失——这里复现不出用户的常驻', (WidgetTester t) async {
    final key = GlobalKey<_HomeState>();
    await t.pumpWidget(_app(_store(), key));
    await t.pump();
    final st = key.currentState!;
    final ctx = key.currentContext!;

    // 复刻旧实现：菜单一返回就等一帧再弹
    // ignore: unawaited_futures
    showModalBottomSheet<String>(
      context: ctx,
      builder: (c) => SafeArea(child: ListTile(title: const Text('不感兴趣'), onTap: () => Navigator.pop(c, 'hide'))),
    ).then((r) {
      if (r != 'hide') return;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        ScaffoldMessenger.of(ctx).showSnackBar(const SnackBar(content: Text('OLD-WAY'), duration: Duration(milliseconds: 1800)));
      });
      st.rebuildLikeCaller();
    });
    await t.pumpAndSettle();
    await t.tap(find.text('不感兴趣'));
    await t.pumpAndSettle();
    expect(find.text('OLD-WAY'), findsOneWidget);

    await t.pump(const Duration(milliseconds: 1800));
    await t.pumpAndSettle();
    // 如果这条开始失败（提示还在），说明测试环境能复现了——那时把它改成真正的回归断言
    expect(find.text('OLD-WAY'), findsNothing);
  });
}
