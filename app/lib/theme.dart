// Info Radar — 视觉系统。沿用网页的「米色纸感 + 衬线标题 + 朱砂红强调」。
import 'package:flutter/material.dart';

abstract class T {
  // 浅色
  static const bg = Color(0xFFF4F2EC);
  static const paper = Color(0xFFFFFDF8);
  static const ink = Color(0xFF1C1B19);
  static const ink2 = Color(0xFF4A4741);
  static const muted = Color(0xFF8A847A);
  static const rule = Color(0xFFE3DED2);
  static const rule2 = Color(0xFFCFC8B8);
  static const accent = Color(0xFFB5452C);
  // 深色
  static const bgD = Color(0xFF14140F);
  static const paperD = Color(0xFF1C1B16);
  static const inkD = Color(0xFFEBE7DC);
  static const ink2D = Color(0xFFC5C0B4);
  static const mutedD = Color(0xFF8F897C);
  static const ruleD = Color(0xFF2C2A23);
  static const rule2D = Color(0xFF3D3A30);
  static const accentD = Color(0xFFE07A5F);
  // 栏目色
  static const repo = Color(0xFF2F5D8A);
  static const community = Color(0xFF0F7D8A);
  static const ai = Color(0xFF2E7D4F);
  static const policy = Color(0xFF9A6B12);
  static const judge = Color(0xFFA23A6B);
  static const repoD = Color(0xFF86B6E6);
  static const communityD = Color(0xFF6CC5D1);
  static const aiD = Color(0xFF7FCF9F);
  static const policyD = Color(0xFFE0B45A);
  static const judgeD = Color(0xFFE58AB0);
  static const bbg = Color(0xFF6B4FA0);
  static const bbgD = Color(0xFFB79CF0);

  static Color typeColor(String type, Brightness b) {
    final d = b == Brightness.dark;
    switch (type) {
      case 'repo': return d ? repoD : repo;
      case 'community': return d ? communityD : community;
      case 'ai': return d ? aiD : ai;
      case 'policy': return d ? policyD : policy;
      case 'judge': return d ? judgeD : judge;
      case 'bbg': return d ? bbgD : bbg;
      default: return d ? ink2D : ink2;
    }
  }

  static String typeLabel(String type) {
    switch (type) {
      case 'repo': return '项目与 Skill';
      case 'community': return '社区风向';
      case 'ai': return 'AI 动向';
      case 'policy': return '政策文件';
      case 'judge': return '方向与判断';
      case 'bbg': return '彭博快览';
      case 'all': return '全部';
      case 'archive': return '往期';
      case 'me': return '我的';
      default: return type;
    }
  }
}

ThemeData buildTheme(Brightness b) {
  final d = b == Brightness.dark;
  final bg = d ? T.bgD : T.bg;
  final ink = d ? T.inkD : T.ink;
  final ink2 = d ? T.ink2D : T.ink2;
  final muted = d ? T.mutedD : T.muted;
  final rule = d ? T.ruleD : T.rule;
  final accent = d ? T.accentD : T.accent;
  final paper = d ? T.paperD : T.paper;

  final serif = TextStyle(fontFamily: 'serif', color: ink, height: 1.5, fontWeight: FontWeight.w700);
  final base = TextTheme(
    titleLarge: serif.copyWith(fontSize: 17.5, height: 1.4),
    titleMedium: serif.copyWith(fontSize: 16, height: 1.45),
    bodyLarge: TextStyle(fontFamily: 'serif', color: ink, fontSize: 16, height: 1.85),
    bodyMedium: TextStyle(fontFamily: 'serif', color: ink2, fontSize: 15, height: 1.8),
    bodySmall: TextStyle(fontFamily: 'sans', color: muted, fontSize: 12, height: 1.4),
    labelSmall: TextStyle(fontFamily: 'sans', color: muted, fontSize: 11.5, height: 1.3, letterSpacing: .02),
  );
  return ThemeData(
    useMaterial3: true,
    brightness: b,
    scaffoldBackgroundColor: bg,
    colorScheme: ColorScheme.fromSeed(seedColor: accent, brightness: b, surface: bg),
    textTheme: base,
    dividerColor: rule,
    splashFactory: InkSparkle.splashFactory,
    pageTransitionsTheme: const PageTransitionsTheme(builders: {
      TargetPlatform.android: PredictiveBackPageTransitionsBuilder(),
    }),
    appBarTheme: AppBarTheme(backgroundColor: bg, foregroundColor: ink, elevation: 0, scrolledUnderElevation: 0),
    bottomSheetTheme: BottomSheetThemeData(backgroundColor: paper, surfaceTintColor: Colors.transparent),
    chipTheme: ChipThemeData(
      backgroundColor: Colors.transparent, side: BorderSide(color: rule), labelStyle: TextStyle(fontFamily: 'sans', fontSize: 12.5, color: ink2),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(999)), padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
    ),
    snackBarTheme: SnackBarThemeData(behavior: SnackBarBehavior.floating, backgroundColor: ink, contentTextStyle: TextStyle(fontFamily: 'sans', color: bg, fontSize: 13.5)),
  );
}
