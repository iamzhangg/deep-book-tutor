"""Optional private publishing: existing SSH website or invitation hosting gateway."""
import argparse
import base64
from contextlib import suppress
import hashlib
from http.client import HTTPException
from http.cookiejar import CookieJar
import json
import re
import secrets
import shlex
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from hosting_common import MAX_PAGE, base_url, package_data, page_payload, private_write, render, require, slug


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # Credentials must never follow a provider redirect.


class InterruptedRead(OSError):
    """Only the receipt-bound verifier can use an interrupted response."""
    def __init__(self, response, partial):
        super().__init__('读取中断')
        self.response = response.code, partial, response.headers


def http(url, data=None, headers=None, jar=None, *, method=None):
    handlers = [NoRedirect()]
    if jar is not None:
        handlers.append(urllib.request.HTTPCookieProcessor(jar))
    opener = urllib.request.build_opener(*handlers)
    try:
        req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
        response = opener.open(req, timeout=40)
    except urllib.error.HTTPError as e:
        response = e
    except ValueError:
        # urllib's invalid-header diagnostics may contain an Authorization value.
        raise ValueError('请求地址或请求头无效') from None
    with response:
        body = bytearray()
        deadline = time.monotonic() + 1200
        try:
            while block := response.read1(64 * 1024):
                body.extend(block)
                require(len(body) <= MAX_PAGE, '服务器响应超出大小限制')
                if time.monotonic() > deadline:
                    raise TimeoutError()
        except (OSError, HTTPException):
            raise InterruptedRead(response, bytes(body)) from None
        length = response.headers.get('Content-Length')
        if method != 'HEAD' and length is not None and response.code not in (204, 304) and length != str(len(body)):
            raise InterruptedRead(response, bytes(body))
        return response.code, bytes(body), response.headers


def budget_message(headers):
    scope = {'personal': '个人', 'site': '全站'}.get(headers.get('X-Transfer-Scope'))
    if headers.get('X-Transfer-Limit') == 'too-small':
        return f'{scope or ""}单日流量上限低于本次所需流量，重置后仍不足，请联系管理员，勿反复重试'
    if scope:
        return f'{scope}流量不足，请等待 UTC 00:00（北京时间 08:00）恢复后再验证'
    return 'HTTP 429，请按服务端 Retry-After 等待后再试'


def check_budget(code, headers):
    if code == 429:
        raise ValueError(budget_message(headers))


READ_PART = 1024 * 1024


def valid_receipt(receipt):
    size, sha = receipt.get('bytes'), receipt.get('sha256')
    return (type(size) is int and 0 < size <= MAX_PAGE and isinstance(sha, str)
            and re.fullmatch('[a-f0-9]{64}', sha) is not None)


def readback(url, receipt, headers=None, jar=None, renew=None):
    """Bound proxy read-ahead per GET and append only receipt-bound bytes."""
    require(valid_receipt(receipt), '阅读回执无效')
    return _readback(url, receipt['sha256'], receipt['bytes'], headers, jar, renew)


def _readback(url, sha, size, headers=None, jar=None, renew=None):
    # A saved digest can refer to an older template. Discover its length from
    # the first useful GET: pre-Range gateways charge a full page even for HEAD.
    etag = f'"{sha}"'
    body = bytearray()
    segmented = size is None or size > 2 * READ_PART
    failures = 0
    next_request = 0
    # Each successful request advances by a full part. Renewals also cost a retry.
    while failures <= 2:
        start = len(body)
        end = min(size or MAX_PAGE, start + READ_PART) if segmented else size
        request = {**(headers or {}), 'Accept-Encoding': 'identity', 'If-Match': etag}
        if segmented or start:
            request.update({'Range': f'bytes={start}-{end - 1}', 'If-Range': etag})
            if not start:
                request['X-Verify-Remaining'] = '1'
        delay = next_request - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        next_request = time.monotonic() + .22
        try:
            code, raw, meta = http(url, None, request, jar)
        except InterruptedRead as exc:
            code, raw, meta = exc.response
        except (OSError, HTTPException):
            # M7 charges before writing the status line. Without a validated
            # prefix we cannot distinguish a failed dial from a paid GET.
            if not start:
                raise ValueError('未收到首个回读响应头，可能已扣流量，已停止自动重试') from None
            failures += 1
            continue
        check_budget(code, meta)
        require(code != 412, '在架版本已变化，哈希不匹配，停止续传，请核对原回执')
        if code in (303, 401) and renew and start and failures < 2:
            failures += 1
            renew()
            continue
        require(meta.get('Content-Encoding', 'identity').lower() == 'identity', '回读响应发生编码转换')
        if size is None:
            total = meta.get('Content-Range', '').rpartition('/')[2] if code == 206 else meta.get('Content-Length', '')
            require(re.fullmatch('[1-9][0-9]{0,7}', total) and int(total) <= MAX_PAGE, '未确认在架版本长度')
            size = int(total)
            end = min(end, size)
            require('Content-Length' in meta, '未确认回读响应长度')
        if code == 206:
            require('Range' in request and meta.get('ETag') == etag
                    and meta.get('Content-Range') == f'bytes {start}-{end - 1}/{size}', '续传区间或版本不一致')
        else:
            # Protocol 1 servers predating ranges may ignore the very first Range.
            require(code == 200 and not start and 'Content-Range' not in meta, '阅读访问失败，未取得完整版本')
            require(meta.get('ETag', etag) == etag, '阅读版本哈希不匹配')
            end = size
        require(meta.get('Content-Length', str(end - start)) == str(end - start)
                and len(raw) <= end - start, '阅读内容长度或哈希不匹配')
        body.extend(raw)
        if len(body) == size:
            require(hashlib.sha256(body).hexdigest() == sha, '阅读内容哈希验证失败')
            return bytes(body)
        if len(body) < end:
            require(meta.get('ETag') == etag and meta.get('Accept-Ranges') == 'bytes',
                    '回读中断，服务端未提供安全续传')
            failures += 1
    raise ValueError('回读中断，未完成全文验证')


def api(profile, route, value=None, authenticated=True):
    url = base_url(profile['base_url'], profile.get('dev_local', False)) + route
    headers = {'Content-Type': 'application/json'}
    if authenticated:
        headers['Authorization'] = 'Bearer ' + profile['token']
    try:
        code, raw, meta = http(url, json.dumps(value, ensure_ascii=False).encode() if value is not None else None, headers)
    except InterruptedRead as exc:
        code, _, meta = exc.response
        if code < 400:
            raise
        raw = b''  # Preserve status and quota scope, never parse a truncated error body.
    upload = route.startswith('v1/books/') and value is not None
    if upload and (code in (408, 429) or code >= 500):
        reason = '，' + budget_message(meta) if code == 429 else ''
        raise ValueError(f'HTTP {code}{reason}。上传结果未确认，请先用 --verify-only 核对，勿重复上传')
    check_budget(code, meta)
    try:
        result = json.loads(raw)
    except ValueError:
        result = None
    if not isinstance(result, dict):
        hint = '。上传结果未确认，请先用 --verify-only 核对，勿重复上传' if upload else ''
        raise ValueError(f'托管服务返回非预期响应（HTTP {code}）{hint}')
    if code != 200:
        message = result.get('error')
        # Retain ordinary validation messages without echoing reflected credentials.
        sensitive = [profile.get('token'), profile.get('reader_password')]
        if isinstance(value, dict):
            sensitive += [value.get(key) for key in ('invite', 'reader_key', 'token', 'code', 'lease')]
        if (not isinstance(message, str) or len(message) > 200 or
                any(isinstance(item, str) and item and item in message for item in sensitive)):
            message = f'托管服务请求失败（HTTP {code}）'
        raise ValueError(message)
    return result


def capability(profile):
    result = api(profile, 'v1/capabilities', authenticated=False)
    require(result.get('protocol') == 'deep-book-tutor-hosting/1' and result.get('private') is True,
            '不是兼容的几何书屋服务；可改用自己的空间或本地学习包')


def redeem(url, invite_file, profile_file, dev=False):
    url = base_url(url, dev)
    invite = json.loads(Path(invite_file).read_text(encoding='utf-8'))
    require(base_url(invite['base_url'], dev) == url, '邀请码的服务地址与目标不一致')
    path = Path(profile_file)
    profile = {'kind': 'api', 'base_url': url, 'dev_local': dev}
    capability(profile)
    if path.exists():
        profile = json.loads(path.read_text(encoding='utf-8'))
        require(profile.get('base_url') == url and profile.get('pending_invite') == hashlib.sha256(invite['invite'].encode()).hexdigest(),
                '此配置已属于其他连接；请使用新的配置文件')
    else:
        profile.update(token=secrets.token_urlsafe(32), reader_password=secrets.token_urlsafe(32),
                       pending_invite=hashlib.sha256(invite['invite'].encode()).hexdigest())
        private_write(path, profile)  # Persist first so network failure can be retried safely.
    result = api(profile, 'v1/redeem', {'invite': invite['invite'], 'token': profile['token'], 'reader_key': profile['reader_password']}, authenticated=False)
    # The immutable profile can recover the user id via /status on every later use.
    require(result['user_id'] == api(profile, 'v1/status')['user_id'], '兑换状态不一致')
    return {'connected': True, 'reader_user': result['user_id'], 'reading_url': url,
            'credentials_file': str(path.resolve()), 'note': '阅读密码在本机配置中；邀请码无需再次使用。'}


SSH_PROGRAM = r'''
import base64,fcntl,hashlib,json,os,re,tempfile
from pathlib import Path
import sys
def check(ok, message='invalid publishing destination'):
 if not ok: raise ValueError(message)
x=json.load(sys.stdin)
root=Path(x['root'])
check(root.is_absolute() and root.is_dir() and not root.is_symlink())
check(re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', x['slug']))
check(not (root/'.dbt-publish.lock').is_symlink())
with (root/'.dbt-publish.lock').open('a') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX)
 target=root/x['slug']
 check(not target.is_symlink())
 target.mkdir(exist_ok=True)
 check(target.resolve().parent==root.resolve())
 marker=target/'.dbt-book.json'
 check(not marker.is_symlink() and not (target/'index.html').is_symlink())
 if marker.exists():
  check(json.loads(marker.read_text())['book_id']==x['book_id'], 'path belongs to another book')
 else:
  check(not any(target.iterdir()), 'unmanaged nonempty destination')
 data=base64.b64decode(x['page'],validate=True)
 check(hashlib.sha256(data).hexdigest()==x['sha256'], 'checksum mismatch')
 def atomic(path,data):
  fd,temp=tempfile.mkstemp(dir=target)
  try:
   with os.fdopen(fd,'wb') as f:
    f.write(data);f.flush();os.fsync(f.fileno())
   os.chmod(temp,0o644);os.replace(temp,path)
  finally:
   if os.path.exists(temp):os.unlink(temp)
 atomic(marker,json.dumps({'book_id':x['book_id']}).encode())
 atomic(target/'index.html',data)
 print(json.dumps({'sha256':hashlib.sha256((target/'index.html').read_bytes()).hexdigest()}))
'''


def ssh_profile(value):
    require(value.get('kind') == 'ssh', '不是 SSH 配置')
    base_url(value['base_url'])
    require(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]*', value['host']), 'SSH 主机名无效')
    require(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', value['user']), 'SSH 用户名无效')
    require(isinstance(value['port'], int) and 1 <= value['port'] <= 65535, 'SSH 端口无效')
    require(re.fullmatch(r'/[A-Za-z0-9/_-]+', value['root']) and '..' not in value['root'] and value['root'] != '/', '请指定独立的绝对网站目录')
    require(Path(value['identity_file']).is_file() and Path(value['reading_auth_file']).is_file(), '密钥或阅读认证文件不存在')
    return value


def basic_header(profile):
    auth = json.loads(Path(profile['reading_auth_file']).read_text(encoding='utf-8'))
    return {'Authorization': 'Basic ' + base64.b64encode((auth['username'] + ':' + auth['password']).encode()).decode()}


def publish_ssh(profile, name, data):
    ssh_profile(profile)
    url = base_url(profile['base_url']) + slug(name) + '/'
    # Auth must already protect the exact destination before any book is written.
    require(http(url)[0] in (401, 403), '目标路径没有确认私人访问保护；未上传任何内容')
    page = render(data, 'ssh-' + hashlib.sha256(profile['base_url'].encode()).hexdigest()[:20])
    request = {'root': profile['root'], 'slug': name, 'book_id': data['book']['book']['id'],
               'page': base64.b64encode(page).decode(), 'sha256': hashlib.sha256(page).hexdigest()}
    command = ['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'IdentitiesOnly=yes',
               '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
               '-p', str(profile['port']), '-i', profile['identity_file'], profile['user'] + '@' + profile['host'],
               'python3 -c ' + shlex.quote(SSH_PROGRAM)]
    completed = subprocess.run(command, input=json.dumps(request).encode(), capture_output=True, timeout=180)
    require(completed.returncode == 0, 'SSH 发布失败；检查目录权限、主机身份与 Python 3。不要关闭主机校验或扩大权限。')
    result = json.loads(completed.stdout)
    require(result['sha256'] == request['sha256'], '远端文件哈希不匹配')
    require(http(url)[0] in (401, 403), '发布后的访问保护验证失败；不能作为私人链接交付')
    code, body, _ = http(url, headers=basic_header(profile))
    require(code == 200 and hashlib.sha256(body).hexdigest() == request['sha256'],
            '已上传，但 HTTPS 阅读验证失败；保留本地包，检查路由与阅读凭据后重试')
    return {'published': True, 'url': url, 'sha256': request['sha256']}


def publish_api(profile, name, data, *, verify_only=False, sha256=None):
    slug(name)
    require(sha256 is None or (verify_only and re.fullmatch('[a-f0-9]{64}', sha256)),
            '--sha256 仅用于 --verify-only，须为原上传回执的 64 位小写十六进制摘要')
    capability(profile)
    status = api(profile, 'v1/status')
    base = base_url(profile['base_url'], profile.get('dev_local', False))
    expected = base + 'books/' + name + '/'
    if not verify_only:
        try:
            result = api(profile, 'v1/books/' + name, data)
        except (OSError, HTTPException):
            raise ValueError('未收到完整上传回执，请先用 --verify-only 核对，勿重复上传') from None
        require(result.get('url') == expected and valid_receipt(result),
                '上传结果未确认，回执地址或格式不符，请先用 --verify-only 核对，勿重复上传')
    jar = CookieJar()

    def login_reader():
        if 'reader_password' in profile:
            login = urllib.parse.urlencode({'user': status['user_id'], 'password': profile['reader_password']}).encode()
            code, _, meta = http(base + 'login', login, {'Content-Type': 'application/x-www-form-urlencoded'}, jar)
            check_budget(code, meta)
            require(code == 303, '阅读登录验证失败')
        else:
            code, _, meta = http(base + 'v1/reading-session', b'{}',
                                 {'Authorization': 'Bearer ' + profile['token'], 'Content-Type': 'application/json'}, jar)
            check_budget(code, meta)
            require(code == 200, '发布校验会话创建失败')

    try:
        code, _, meta = http(expected)
        check_budget(code, meta)
        require(code in (303, 401, 403), '阅读地址没有私人访问保护')
        login_reader()
        renew = login_reader if 'reader_password' not in profile else None
        if verify_only and sha256 is not None:
            body = _readback(expected, sha256, None, jar=jar, renew=renew)
            result = dict(url=expected, sha256=sha256, bytes=len(body))
        else:
            if verify_only:
                local = render(data, status['user_id'], cloud_sync=True)
                result = dict(url=expected, sha256=hashlib.sha256(local).hexdigest(), bytes=len(local))
                del local
            body = readback(expected, result, jar=jar, renew=renew)
        payload = page_payload(body)
        empty = {'schema_version': 1, 'book_id': data['book']['book']['id'], 'events': []}
        require(payload['book'] == data['book'] and payload['source_reader'] == data.get('source_reader')
                and payload['session'] == empty and payload['storage_namespace'] == status['user_id']
                and payload['cloud_sync'] is True and payload['shared'] is False,
                '阅读内容不一致或包含学习记录')
    except (ValueError, KeyError, TypeError, OSError, HTTPException) as exc:
        state = '仅复验，未提交书籍' if verify_only else '已上传'
        reason = str(exc) if type(exc) is ValueError else '连接或响应异常'
        saved_sha = sha256 if verify_only else result['sha256']
        retry = '--verify-only' + (f' --sha256 {saved_sha}' if saved_sha else '')
        raise ValueError(f'{state}，验证未完成。{reason}。请用 {retry} 复验，勿重复上传') from None
    finally:
        if jar:
            # A transport error during logout must not hide a verification failure.
            with suppress(OSError, ValueError, HTTPException):
                http(base + 'logout', b'logout=1', {'Content-Type': 'application/x-www-form-urlencoded'}, jar)
    return {**result, 'published': True, 'verified': True, 'verify_only': verify_only, 'reader_user': status['user_id']}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    q = sub.add_parser('configure-ssh')
    for field in ('host', 'user', 'root', 'base-url', 'identity-file', 'reading-auth-file', 'profile'):
        q.add_argument('--' + field, required=True)
    q.add_argument('--port', type=int, default=22)
    q = sub.add_parser('redeem')
    for field in ('base-url', 'invite-file', 'profile'):
        q.add_argument('--' + field, required=True)
    q.add_argument('--dev-local', action='store_true')
    for mode in ('status', 'publish'):
        q = sub.add_parser(mode)
        q.add_argument('--profile', required=True)
        if mode == 'publish':
            q.add_argument('package')
            q.add_argument('--slug', required=True)
            q.add_argument('--include-source', action='store_true')
            q.add_argument('--verify-only', action='store_true', help='仅验证书屋已上传的学习包，不重新上传')
            q.add_argument('--sha256', help='仅复验时可指定原上传回执的 SHA-256，默认按本机模板计算')
    args = p.parse_args()
    try:
        if args.command == 'configure-ssh':
            profile = {k: getattr(args, k) for k in ('host', 'user', 'root', 'port')}
            profile.update(kind='ssh', base_url=base_url(args.base_url), identity_file=str(Path(args.identity_file).expanduser().resolve()),
                           reading_auth_file=str(Path(args.reading_auth_file).expanduser().resolve()))
            ssh_profile(profile)
            private_write(args.profile, profile)
            result = {'configured': True, 'note': '配置已保存；尚未上传，实际发布会检查 SSH 与私人阅读权限。'}
        elif args.command == 'redeem':
            result = redeem(args.base_url, args.invite_file, args.profile, args.dev_local)
        else:
            profile = json.loads(Path(args.profile).read_text(encoding='utf-8'))
            if args.command == 'status':
                if profile['kind'] == 'api':
                    capability(profile)
                    result = api(profile, 'v1/status')
                else:
                    ssh_profile(profile)
                    require(http(profile['base_url'])[0] in (401, 403), '未确认私人访问保护')
                    result = {'kind': 'ssh', 'private_http_challenge': True, 'note': 'SSH 写入和阅读内容校验在发布时执行'}
            else:
                data = package_data(args.package, args.include_source)
                require(profile['kind'] in ('ssh', 'api'), '未知托管类型')
                if profile['kind'] == 'ssh':
                    require(not args.verify_only and args.sha256 is None, '仅书屋 API 支持 --verify-only 和 --sha256')
                    result = publish_ssh(profile, args.slug, data)
                else:
                    result = publish_api(profile, args.slug, data, verify_only=args.verify_only, sha256=args.sha256)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, KeyError, TypeError, OSError, HTTPException, subprocess.SubprocessError) as e:
        # Do not echo URLs containing credentials or raw provider responses.
        print('ERROR:', str(e) if isinstance(e, ValueError) else '配置、文件或连接失败；本地学习包保持不变。')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
