// Info Radar — API 客户端。只依赖 dart:io / dart:convert，不引第三方包（减少首次构建拉依赖的失败面）。
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'models.dart';

class ApiException implements Exception {
  final String message;
  ApiException(this.message);
  @override
  String toString() => message;
}

class Api {
  final String base;          // 例如 http://192.168.1.10:8788（无尾斜杠）
  final String device;        // 设备 ID，服务端 DEVICE_RE: ^d_[a-z0-9_]{6,40}$
  String password;            // 公网模式的访问口令；局域网模式留空
  String? _cookie;            // 登录后的 Cookie（ir_auth=...）
  Api(this.base, this.device, {this.password = ''});

  Uri _u(String path, [Map<String, String>? q]) {
    final b = base.endsWith('/') ? base.substring(0, base.length - 1) : base;
    return Uri.parse('$b$path').replace(queryParameters: q);
  }

  void _attachCookie(HttpClientRequest req) {
    if (_cookie != null && _cookie!.isNotEmpty) req.headers.set(HttpHeaders.cookieHeader, _cookie!);
  }

  /// 公网模式：用口令换 Cookie。局域网模式（无口令）直接返回 ok。
  Future<void> login() async {
    if (password.isEmpty) { _cookie = null; return; }
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 8);
    try {
      final req = await client.postUrl(_u('/login')).timeout(const Duration(seconds: 20));
      // 不自动跟随 303：Set-Cookie 只在 303 那一跳上，Dart 跟随后会丢掉它
      req.followRedirects = false;
      req.headers.contentType = ContentType('application', 'x-www-form-urlencoded');
      // 必须显式设 Content-Length：不设的话 Dart 会用 chunked 发送，
      // 服务端按 Content-Length 读 body 会得到空串 → 口令被当成空 → 401
      final body = 'pw=${Uri.encodeQueryComponent(password)}';
      req.headers.contentLength = utf8.encode(body).length;
      req.write(body);
      final res = await req.close().timeout(const Duration(seconds: 20));
      await res.drain<void>();
      if (res.statusCode == 429) throw ApiException('尝试次数过多，请 10 分钟后再试');
      if (res.statusCode != 303 && res.statusCode != 200) {
        throw ApiException(res.statusCode == 401 ? '口令不对' : '登录失败（HTTP ${res.statusCode}）');
      }
      final sc = res.headers[HttpHeaders.setCookieHeader];
      _cookie = (sc == null || sc.isEmpty) ? null : sc.first.split(';').first;
      if (_cookie == null) throw ApiException('服务器没有返回登录 Cookie');
    } on TimeoutException {
      throw ApiException('连接超时：检查服务器地址');
    } on SocketException catch (e) {
      throw ApiException('无法连接：${e.message}');
    } finally {
      client.close(force: true);
    }
  }

  Future<Map<String, dynamic>> _getJson(Uri uri, {Duration timeout = const Duration(seconds: 20), bool retried = false}) async {
    try {
      final client = HttpClient()..connectionTimeout = const Duration(seconds: 8);
      try {
        final req = await client.getUrl(uri).timeout(timeout);
        req.headers.set(HttpHeaders.acceptHeader, 'application/json');
        _attachCookie(req);
        var res = await req.close().timeout(timeout);
        if (res.statusCode == 401 && password.isNotEmpty && !retried) {
          await res.drain<void>();
          await login();
          return _getJson(uri, timeout: timeout, retried: true);
        }
        if (res.statusCode == 401) throw ApiException('未登录或口令已失效');
        if (res.statusCode != 200) {
          throw ApiException('HTTP ${res.statusCode}');
        }
        final body = await res.transform(utf8.decoder).join().timeout(timeout);
        return json.decode(body) as Map<String, dynamic>;
      } finally {
        client.close(force: true);
      }
    } on TimeoutException {
      throw ApiException('连接超时：检查服务器地址 / 是否同一 Wi-Fi');
    } on SocketException catch (e) {
      throw ApiException('无法连接：${e.message}');
    } on FormatException {
      throw ApiException('服务器返回了非 JSON（地址可能填成了网页路径）');
    } on ApiException {
      rethrow;
    } catch (e) {
      throw ApiException('请求失败：$e');
    }
  }

  /// 启动一次拉全：groups + meta + 本设备的红心/已读
  Future<RadarData> list() async {
    final j = await _getJson(_u('/api/list', {'device': device}));
    return RadarData.fromJson(j);
  }

  /// 正文段落（服务端实时抓取 + 缓存）
  Future<List<String>> article(String url) async {
    final j = await _getJson(_u('/api/article', {'url': url}), timeout: const Duration(seconds: 40));
    final p = (j['paras'] as List?) ?? [];
    return p.map((e) => e.toString()).where((s) => s.trim().isNotEmpty).toList();
  }

  /// 批量取已缓存的译文（不触发翻译）。返回 {原文: 中文}，只含命中的。
  Future<Map<String, String>> cachedTranslations(List<String> paras) async {
    if (paras.isEmpty) return {};
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 8);
    try {
      final req = await client.postUrl(_u('/api/trm')).timeout(const Duration(seconds: 20));
      _attachCookie(req);
      req.headers.contentType = ContentType.json;
      final body = jsonEncode({'paras': paras});
      req.headers.contentLength = utf8.encode(body).length;
      req.write(body);
      var res = await req.close().timeout(const Duration(seconds: 20));
      if (res.statusCode == 401 && password.isNotEmpty) {
        await res.drain<void>(); await login();
        return cachedTranslations(paras);
      }
      final txt = await res.transform(utf8.decoder).join().timeout(const Duration(seconds: 20));
      final j = json.decode(txt) as Map<String, dynamic>;
      return ((j['zh'] as Map?) ?? {}).map((k, v) => MapEntry(k.toString(), v.toString()));
    } catch (_) {
      return {};
    } finally {
      client.close(force: true);
    }
  }

  /// 翻译一段英文 → 中文（服务端缓存；失败返回 null）
  Future<String?> translate(String text, {Duration? timeout}) async {
    final j = await _getJson(_u('/api/tr', {'q': text}), timeout: timeout ?? const Duration(seconds: 25));
    final zh = j['zh'] as String?;
    return (zh == null || zh.isEmpty) ? null : zh;
  }

  Future<void> track(String kind, String key, [int? val]) async {
    final q = {'kind': kind, 'key': key, if (val != null) 'val': '$val'};
    try {
      final client = HttpClient();
      try {
        final req = await client.getUrl(_u('/track', q));
        _attachCookie(req);
        await req.close().timeout(const Duration(seconds: 8));
      } finally {
        client.close(force: true);
      }
    } catch (_) {/* 埋点失败无所谓 */}
  }

  /// 红心/已读/屏蔽同步（POST /me）。返回是否成功（失败的话调用方保留「未同步」标记，下次再试）
  Future<bool> syncMe(Set<String> hearts, Set<String> read, {Set<String>? hidden}) async {
    try {
      final client = HttpClient();
      try {
        final req = await client.postUrl(_u('/me'));
        _attachCookie(req);
        req.headers.contentType = ContentType.json;
        final body = jsonEncode({
          'device': device,
          'hearts': hearts.toList(),
          'read': read.toList().reversed.take(500).toList(),
          if (hidden != null) 'hidden': hidden.toList(),
          'updated': DateTime.now().millisecondsSinceEpoch,
        });
        req.headers.contentLength = utf8.encode(body).length;   // 同 login()：不用 chunked
        req.write(body);
        final res = await req.close().timeout(const Duration(seconds: 8));
        if (res.statusCode == 401 && password.isNotEmpty) {
          await res.drain<void>();
          await login();
          return syncMe(hearts, read, hidden: hidden);
        }
        await res.drain<void>().timeout(const Duration(seconds: 8));
        return res.statusCode == 200;
      } finally {
        client.close(force: true);
      }
    } catch (_) { return false; /* 同步失败下次再试 */ }
  }

  /// 往期归档
  Future<Map<String, dynamic>> archive() async => _getJson(_u('/archive.json'), timeout: const Duration(seconds: 20));

  Future<String> health() async {
    final j = await _getJson(_u('/health'));
    return (j['app'] as String?) ?? 'ok';
  }
}
