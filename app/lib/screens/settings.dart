// 设置：改服务器地址 / 清除缓存。
import 'dart:convert';
import 'dart:io';
import 'package:flutter/material.dart';
import '../data/api.dart';
import '../theme.dart';

class SettingsScreen extends StatefulWidget {
  final File cfgFile;
  final String base;
  final String device;
  const SettingsScreen({super.key, required this.cfgFile, required this.base, required this.device});
  @override
  State<SettingsScreen> createState() => _SettingsState();
}

class _SettingsState extends State<SettingsScreen> {
  late final _ctl = TextEditingController(text: widget.base);
  final _pw = TextEditingController();
  String? _err;
  bool _testing = false;

  Future<void> _save() async {
    final base = _ctl.text.trim().replaceAll(RegExp(r'/+$'), '');
    if (!RegExp(r'^https?://').hasMatch(base)) { setState(() => _err = '地址需要以 http:// 或 https:// 开头'); return; }
    setState(() { _testing = true; _err = null; });
    try {
      final pw = _pw.text;
      final api = Api(base, widget.device, password: pw);
      await api.health();
      await api.login();
      await widget.cfgFile.writeAsString(jsonEncode({'base': base, 'device': widget.device, 'password': pw}), flush: true);
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() { _testing = false; _err = e.message; });
    }
  }

  @override
  void dispose() { _ctl.dispose(); _pw.dispose(); super.dispose(); }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final ink = t.textTheme.bodyLarge!.color!;
    return Scaffold(
      appBar: AppBar(title: Text('设置', style: TextStyle(fontFamily: 'serif', fontSize: 19, fontWeight: FontWeight.w700, color: ink))),
      body: Padding(
        padding: const EdgeInsets.all(20),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('服务器地址', style: t.textTheme.labelSmall!.copyWith(letterSpacing: .08)),
          const SizedBox(height: 8),
          TextField(
            controller: _ctl,
            keyboardType: TextInputType.url,
            autocorrect: false,
            style: t.textTheme.bodyLarge!.copyWith(fontSize: 16),
            decoration: InputDecoration(
              filled: true, fillColor: T.paper,
              border: OutlineInputBorder(borderRadius: BorderRadius.circular(6), borderSide: BorderSide(color: T.rule2)),
              enabledBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(6), borderSide: BorderSide(color: T.rule2)),
              focusedBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(6), borderSide: const BorderSide(color: T.accent, width: 1.5)),
            ),
          ),
          const SizedBox(height: 14),
          Text('访问口令（公网部署才有；留空 = 局域网）', style: t.textTheme.labelSmall!.copyWith(letterSpacing: .08)),
          const SizedBox(height: 8),
          TextField(
            controller: _pw,
            obscureText: true,
            style: t.textTheme.bodyLarge!.copyWith(fontSize: 16),
            decoration: InputDecoration(
              filled: true, fillColor: T.paper,
              border: OutlineInputBorder(borderRadius: BorderRadius.circular(6), borderSide: BorderSide(color: T.rule2)),
              enabledBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(6), borderSide: BorderSide(color: T.rule2)),
              focusedBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(6), borderSide: BorderSide(color: T.accent, width: 1.5)),
            ),
          ),
          if (_err != null) Padding(padding: const EdgeInsets.only(top: 10), child: Text(_err!, style: TextStyle(fontFamily: 'sans', color: T.accent, fontSize: 13))),
          const SizedBox(height: 16),
          FilledButton(
            onPressed: _testing ? null : _save,
            style: FilledButton.styleFrom(backgroundColor: ink, foregroundColor: T.bg, padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 14), shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(6))),
            child: Text(_testing ? '连接中…' : '测试并保存', style: const TextStyle(fontFamily: 'sans', fontSize: 14.5)),
          ),
          const Spacer(),
          Text('设备 ID：${widget.device}', style: t.textTheme.bodySmall),
          const SizedBox(height: 4),
          const Text('Info Radar · 纯客户端，数据全部来自你的服务器', style: TextStyle(fontFamily: 'sans', fontSize: 12, color: T.muted)),
        ]),
      ),
    );
  }
}
