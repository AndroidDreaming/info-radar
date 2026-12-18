// 周总结只在周日当天展示，其余六天两处都不出现。
// 用户 2026-12-14 纠正过：「周总结不需要每天展示，我说过是每周日」。
// 第一版把「每周日生成」做成了「生成后一直放到下一个周日」，没有为这条写测试——这里补上。
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:info_radar/data/api.dart';
import 'package:info_radar/data/models.dart';
import 'package:info_radar/data/store.dart';
import 'package:info_radar/widgets/weekly.dart';

final _weekly = Weekly(
  from: '2026-12-07', to: '2026-12-13', full: true,
  sections: {
    'ai': [WeeklyRow(key: 'k1', type: 'ai', title: 'TITLE-IN-WEEKLY', source: 'S', why: '质量分 80')],
  },
);

Store _store(Weekly w) => Store(Api('http://127.0.0.1:1', 'd_test000000'), null)
  ..data = RadarData(updated: '', meta: const {}, groups: const {}, weekly: w, hearts: const {}, read: const {});

Widget _block(Weekly w, DateTime now) => MaterialApp(
      home: Scaffold(body: WeeklyBlock(store: _store(w), full: false, now: now, onOpen: (_) {})),
    );

void main() {
  // 2026-12-13 是周日，12-14 是周一
  final sun = DateTime(2026, 12, 13, 9);
  final mon = DateTime(2026, 12, 14, 9);

  group('Weekly.shouldShow', () {
    test('周日当天展示', () => expect(_weekly.shouldShow(now: sun), isTrue));
    test('周日 00:01 就展示', () => expect(_weekly.shouldShow(now: DateTime(2026, 12, 13, 0, 1)), isTrue));
    test('周日 23:59 还展示', () => expect(_weekly.shouldShow(now: DateTime(2026, 12, 13, 23, 59)), isTrue));
    test('周一 00:00 起不展示', () => expect(_weekly.shouldShow(now: DateTime(2026, 12, 14, 0, 0)), isFalse));
    test('周一到周六都不展示', () {
      for (var d = 14; d <= 19; d++) {
        expect(_weekly.shouldShow(now: DateTime(2026, 12, d, 12)), isFalse, reason: '12-$d');
      }
    });
    test('下一个周日又展示', () => expect(_weekly.shouldShow(now: DateTime(2026, 12, 20, 12)), isTrue));
    test('没有内容时周日也不展示空区块', () => expect(Weekly.empty.shouldShow(now: sun), isFalse));
  });

  group('WeeklyBlock', () {
    testWidgets('周日：渲染出周总结标题和条目', (tester) async {
      await tester.pumpWidget(_block(_weekly, sun));
      expect(find.text('周总结'), findsOneWidget);
      expect(find.text('TITLE-IN-WEEKLY'), findsOneWidget);
    });

    testWidgets('周一：整个区块不渲染，什么都不留', (tester) async {
      await tester.pumpWidget(_block(_weekly, mon));
      expect(find.text('周总结'), findsNothing);
      expect(find.text('TITLE-IN-WEEKLY'), findsNothing);
      expect(find.textContaining('每周日更新'), findsNothing);
      expect(find.textContaining('还没有可总结'), findsNothing);
    });

    testWidgets('周六 23:59：同样不渲染', (tester) async {
      await tester.pumpWidget(_block(_weekly, DateTime(2026, 12, 19, 23, 59)));
      expect(find.text('周总结'), findsNothing);
    });
  });

  // 用户 2026-12-14 周一打开 App 还看到周总结：App 是周日渲染的，在后台挂了一夜。
  // 回到前台时要重新判断「是不是周日」，变了才重建。
  group('WeeklyVisibilityTracker（App 从后台回到前台）', () {
    test('周日渲染，挂到后台，周一回到前台 → 要重建（周总结消失）', () {
      var now = sun;
      final t = WeeklyVisibilityTracker(clock: () => now);
      now = mon;
      expect(t.onResume(), isTrue);
    });

    test('周六渲染，周日回到前台 → 要重建（周总结出现）', () {
      var now = DateTime(2026, 12, 12, 23);
      final t = WeeklyVisibilityTracker(clock: () => now);
      now = DateTime(2026, 12, 13, 9);
      expect(t.onResume(), isTrue);
    });

    test('同一天内回到前台 → 不重建（滚动位置不受影响）', () {
      var now = mon;
      final t = WeeklyVisibilityTracker(clock: () => now);
      now = DateTime(2026, 12, 14, 20);
      expect(t.onResume(), isFalse);
    });

    test('跨过边界重建一次之后，再回到前台不再重建', () {
      var now = sun;
      final t = WeeklyVisibilityTracker(clock: () => now);
      now = mon;
      expect(t.onResume(), isTrue);
      now = DateTime(2026, 12, 15, 9);
      expect(t.onResume(), isFalse);
    });

    test('周日 00:00 整跨过去的瞬间也算', () {
      var now = DateTime(2026, 12, 12, 23, 59, 59);
      final t = WeeklyVisibilityTracker(clock: () => now);
      now = DateTime(2026, 12, 13, 0, 0, 0);
      expect(t.onResume(), isTrue);
    });

    test('周一到周六之间来回（挂好几天）→ 不重建', () {
      var now = DateTime(2026, 12, 14, 9);
      final t = WeeklyVisibilityTracker(clock: () => now);
      now = DateTime(2026, 12, 18, 9);
      expect(t.onResume(), isFalse);
    });
  });
}
