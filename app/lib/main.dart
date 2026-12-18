// Info Radar — 入口。首次启动 → 填服务器地址；之后直接进主页。
import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'package:flutter/material.dart';
import 'package:path_provider/path_provider.dart';
import 'screens/setup.dart';
import 'screens/home.dart';
import 'theme.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final dir = await _appDir();
  final cfgFile = File('${dir.path}/config.json');
  var cfg = <String, dynamic>{};
  try {
    if (await cfgFile.exists()) {
      final j = jsonDecode(await cfgFile.readAsString());
      if (j is Map<String, dynamic>) cfg = j;
    }
  } catch (_) {}
  final device = (cfg['device'] as String?) ?? _newDevice();
  final base = (cfg['base'] as String?) ?? '';
  final password = (cfg['password'] as String?) ?? '';
  if (cfg['device'] != device) {
    cfg['device'] = device;
    await cfgFile.writeAsString(jsonEncode(cfg), flush: true);
  }
  runApp(RadarApp(base: base, device: device, password: password, cfgFile: cfgFile, dataDir: dir));
}

Future<Directory> _appDir() async {
  // 应用私有目录：Android = /data/data/<pkg>/app_flutter；桌面 = 用户目录下的 .info-radar
  Directory base;
  try {
    base = await getApplicationSupportDirectory();
  } catch (_) {
    final env = Platform.environment;
    base = Directory(env['HOME'] ?? env['USERPROFILE'] ?? '.');
  }
  final dir = Directory('${base.path}/.info-radar');
  if (!await dir.exists()) await dir.create(recursive: true);
  return dir;
}

String _newDevice() {
  const abc = 'abcdefghijklmnopqrstuvwxyz0123456789';
  final r = Random.secure();
  final sb = StringBuffer('d_app');
  for (var i = 0; i < 10; i++) sb.write(abc[r.nextInt(abc.length)]);
  return sb.toString();
}

class RadarApp extends StatelessWidget {
  final String base;
  final String device;
  final String password;
  final File cfgFile;
  final Directory dataDir;
  const RadarApp({super.key, required this.base, required this.device, required this.password, required this.cfgFile, required this.dataDir});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Info Radar',
      debugShowCheckedModeBanner: false,
      theme: buildTheme(Brightness.light),
      darkTheme: buildTheme(Brightness.dark),
      themeMode: ThemeMode.system,
      home: base.isEmpty
          ? SetupScreen(cfgFile: cfgFile, device: device)
          : HomeScreen(base: base, device: device, password: password, cfgFile: cfgFile, dataDir: dataDir),
    );
  }
}
