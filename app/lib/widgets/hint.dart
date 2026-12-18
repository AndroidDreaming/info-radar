// 提示条（SnackBar）在弹层 / 页面过渡之后弹的时机，统一从这里走。
//   背景：用户 2026-12-11、2026-12-15 两次报「点不感兴趣后提示一直不消失，重启 App 才没」。
//   12-11 的修法是「等一帧再弹」，没修好。相关事实（Flutter 3.32.8 scaffold.dart）：
//   ScaffoldMessenger 只在「自己重新 build」且「当前路由就是本页」时才给提示条建自动消失计时器；
//   底部菜单、页面路由关闭时 await / pop 在退出动画期间就返回了。
//   本机（单元测试 + release 模拟器）复现不出常驻，所以这里不猜时长：等本页真的回到「当前路由」再弹，
//   这是逻辑上唯一确定的时机。
import 'dart:async';
import 'package:flutter/material.dart';

/// 等到 [context] 所在的路由重新成为当前路由（没有弹层盖着、也没有路由过渡在进行）后，执行 [show]。
///
/// 判定用 [ModalRoute.isCurrent]：弹层关闭动画期间它是 false，动画走完才恢复 true。
/// 拿不到路由就直接执行（没有 Navigator 的场景本来就没有弹层）。
/// 兜底：等了 [timeout] 还没恢复（不该发生）也执行——宁可冒一次「提示不消失」，也不要把提示吞掉。
/// [context] 在等待期间卸载了就不执行。
void whenTopmostThenShow(BuildContext context, VoidCallback show, {Duration timeout = const Duration(seconds: 2)}) {
  final route = ModalRoute.of(context);
  if (!context.mounted) return;
  if (route == null || route.isCurrent) { show(); return; }

  Timer? fallback;
  var done = false;
  void finish() {
    if (done) return;
    done = true;
    fallback?.cancel();
    if (context.mounted) show();
  }

  // 每帧看一次 isCurrent：过渡只有十几帧，轮询开销可以忽略。不用 NavigatorObserver，
  // 那要改 App 根部的 MaterialApp 配置，三处调用点各自传 context 更直接。
  void tick(void _) {
    if (done) return;
    if (!context.mounted) { done = true; fallback?.cancel(); return; }
    if (route.isCurrent) { finish(); return; }
    WidgetsBinding.instance.addPostFrameCallback(tick);
  }

  fallback = Timer(timeout, finish);
  WidgetsBinding.instance.addPostFrameCallback(tick);
}

/// 本页即将被 pop（或已经调用 pop）时用：等**本页的退出动画结束**后，执行 [show]。
///
/// 和 [whenTopmostThenShow] 的区别：那边等的是「盖在本页上面的东西走开」，本页还活着；
/// 这边是本页自己要走了，[context] 随之卸载，所以 [show] 里不能再碰本页的 context，
/// 只能用事先取好的 ScaffoldMessenger（根 messenger 不随本页卸载）。
/// 信号取 [ModalRoute.animation] 的 `dismissed`：这是退出动画走完的准确时刻，比猜时长可靠。
/// 等不到（没有动画 / 超时）也执行。
void afterThisPagePops(BuildContext context, VoidCallback show, {Duration timeout = const Duration(seconds: 2)}) {
  final route = ModalRoute.of(context);
  final anim = route?.animation;
  if (route == null || anim == null) { show(); return; }

  Timer? fallback;
  var done = false;
  late final AnimationStatusListener listener;
  void finish() {
    if (done) return;
    done = true;
    fallback?.cancel();
    anim.removeStatusListener(listener);
    show();
  }

  listener = (AnimationStatus s) { if (s == AnimationStatus.dismissed) finish(); };
  fallback = Timer(timeout, finish);
  anim.addStatusListener(listener);
}
