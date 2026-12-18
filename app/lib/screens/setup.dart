// 首次设置：填服务器地址（http://192.168.x.x:8788），点「测试并进入」验证 /health 通了才保存。
import 'dart:convert';
import 'dart:io';
import 'package:flutter/material.dart';
import '../data/api.dart';
import '../theme.dart';
import 'home.dart';

class SetupScreen extends StatefulWidget {
  final File cfgFile;
  final String device;
  final Directory? dataDir;
  const SetupScreen({super.key, required this.cfgFile, required this.device, this.dataDir});

  @override
  State<SetupScreen> createState() => _SetupState();
}

class _SetupState extends State<SetupScreen> {
  final _ctl = TextEditingController();
  final _pw = TextEditingController();
  String? _err;
  bool _testing = false;

  Future<void> _test() async {
    final base = _ctl.text.trim().replaceAll(RegExp(r'/+$'), '');
    if (base.isEmpty) { setState(() => _err = '请输入地址'); return; }
    if (!RegExp(r'^https?://').hasMatch(base)) { setState(() => _err = '地址需要以 http:// 或 https:// 开头'); return; }
    final pw = _pw.text;
    setState(() { _testing = true; _err = null; });
    try {
      final api = Api(base, widget.device, password: pw);
      await api.health();
      await api.login();
      await widget.cfgFile.writeAsString(jsonEncode({'base': base, 'device': widget.device, 'password': pw}), flush: true);
      if (!mounted) return;
      Navigator.of(context).pushReplacement(MaterialPageRoute(
        builder: (_) => HomeScreen(base: base, device: widget.device, password: pw, cfgFile: widget.cfgFile, dataDir: widget.dataDir),
      ));
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() { _testing = false; _err = e.message; });
    } catch (e) {
      if (!mounted) return;
      setState(() { _testing = false; _err = '失败：$e'; });
    }
  }

  @override
  void dispose() { _ctl.dispose(); _pw.dispose(); super.dispose(); }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final ink = t.textTheme.bodyLarge!.color!;
    final accent = T.accent;
    return Scaffold(
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(28, 48, 28, 24),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text.rich(TextSpan(children: [
                TextSpan(text: 'Info ', style: TextStyle(fontFamily: 'serif', fontSize: 30, fontWeight: FontWeight.w700, color: ink, letterSpacing: .04)),
                TextSpan(text: 'Radar', style: TextStyle(fontFamily: 'serif', fontSize: 30, fontWeight: FontWeight.w700, color: accent, letterSpacing: .04)),
              ])),
              const SizedBox(height: 8),
              Text('低噪音个人信息流', style: t.textTheme.bodyMedium),
              const SizedBox(height: 40),
              Text('服务器地址', style: t.textTheme.labelSmall!.copyWith(letterSpacing: .08)),
              const SizedBox(height: 8),
              TextField(
                controller: _ctl,
                keyboardType: TextInputType.url,
                autocorrect: false,
                style: t.textTheme.bodyLarge!.copyWith(fontSize: 16),
                decoration: InputDecoration(
                  hintText: 'http://192.168.1.10:8788',
                  hintStyle: TextStyle(fontFamily: 'sans', color: T.muted, fontSize: 15),
                  filled: true,
                  fillColor: T.paper,
                  border: OutlineInputBorder(borderRadius: BorderRadius.circular(6), borderSide: BorderSide(color: T.rule2)),
                  enabledBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(6), borderSide: BorderSide(color: T.rule2)),
                  focusedBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(6), borderSide: BorderSide(color: accent, width: 1.5)),
                ),
              ),
              const SizedBox(height: 14),
              Text('访问口令（公网部署才有；局域网留空）', style: t.textTheme.labelSmall!.copyWith(letterSpacing: .08)),
              const SizedBox(height: 8),
              TextField(
                controller: _pw,
                obscureText: true,
                style: t.textTheme.bodyLarge!.copyWith(fontSize: 16),
                decoration: InputDecoration(
                  hintText: '留空 = 局域网模式',
                  hintStyle: TextStyle(fontFamily: 'sans', color: T.muted, fontSize: 15),
                  filled: true, fillColor: T.paper,
                  border: OutlineInputBorder(borderRadius: BorderRadius.circular(6), borderSide: BorderSide(color: T.rule2)),
                  enabledBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(6), borderSide: BorderSide(color: T.rule2)),
                  focusedBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(6), borderSide: BorderSide(color: T.accent, width: 1.5)),
                ),
              ),
              const SizedBox(height: 10),
              Text('电脑和手机需在同一 Wi-Fi；部署到服务器后改成域名即可。', style: t.textTheme.bodySmall),
              if (_err != null) ...[
                const SizedBox(height: 14),
                Text(_err!, style: TextStyle(fontFamily: 'sans', color: accent, fontSize: 13)),
              ],
              const Spacer(),
              SizedBox(
                width: double.infinity,
                child: FilledButton(
                  onPressed: _testing ? null : _test,
                  style: FilledButton.styleFrom(
                    backgroundColor: ink, foregroundColor: T.bg,
                    padding: const EdgeInsets.symmetric(vertical: 16),
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(6)),
                  ),
                  child: Text(_testing ? '连接中…' : '测试并进入', style: const TextStyle(fontFamily: 'sans', fontSize: 15)),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
