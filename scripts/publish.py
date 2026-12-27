"""Optional private publishing: existing SSH website or invitation hosting gateway."""
import argparse
import base64
from contextlib import suppress
import hashlib
from http.cookiejar import CookieJar
import json
import re
import secrets
import shlex
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from hosting_common import MAX_PAGE, base_url, package_data, page_payload, private_write, render, require, slug


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # Credentials must never follow a provider redirect.


def http(url, data=None, headers=None, jar=None):
    handlers = [NoRedirect()]
    if jar is not None:
        handlers.append(urllib.request.HTTPCookieProcessor(jar))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        response = opener.open(req, timeout=40)
    except urllib.error.HTTPError as e:
        response = e
    with response:
        body = response.read(MAX_PAGE + 1)
        require(len(body) <= MAX_PAGE, '服务器响应超出大小限制')
        return response.code, body, response.headers


def api(profile, route, value=None, authenticated=True):
    url = base_url(profile['base_url'], profile.get('dev_local', False)) + route
    headers = {'Content-Type': 'application/json'}
    if authenticated:
        headers['Authorization'] = 'Bearer ' + profile['token']
    code, raw, _ = http(url, json.dumps(value, ensure_ascii=False).encode() if value is not None else None, headers)
    try:
        result = json.loads(raw)
    except ValueError:
        raise ValueError(f'托管服务返回非预期响应（HTTP {code}）') from None
    require(code == 200, str(result.get('error', f'HTTP {code}')))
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


def publish_api(profile, name, data):
    capability(profile)
    status = api(profile, 'v1/status')
    result = api(profile, 'v1/books/' + slug(name), data)
    base = base_url(profile['base_url'], profile.get('dev_local', False))
    expected = base + 'books/' + name + '/'
    require(result['url'] == expected, '服务器返回了非预期阅读地址')
    code, _, _ = http(expected)
    require(code in (303, 401, 403), '阅读地址没有私人访问保护')
    jar = CookieJar()
    try:
        if 'reader_password' in profile:
            login = urllib.parse.urlencode({'user': status['user_id'], 'password': profile['reader_password']}).encode()
            code, _, _ = http(base + 'login', login, {'Content-Type': 'application/x-www-form-urlencoded'}, jar)
            require(code == 303, '已上传，但阅读登录验证失败')
        else:
            code, _, _ = http(base + 'v1/reading-session', b'{}',
                              {'Authorization': 'Bearer ' + profile['token'], 'Content-Type': 'application/json'}, jar)
            require(code == 200, '已上传，但发布校验会话创建失败')
        code, body, _ = http(expected, jar=jar)
        require(code == 200 and hashlib.sha256(body).hexdigest() == result['sha256'], '已上传，但阅读内容哈希验证失败')
        payload = page_payload(body)
        empty = {'schema_version': 1, 'book_id': data['book']['book']['id'], 'events': []}
        require(payload['book'] == data['book'] and payload['source_reader'] == data.get('source_reader') and payload['session'] == empty,
                '阅读内容不一致或包含学习记录')
    finally:
        if jar:
            # A transport error during logout must not hide a verification failure.
            with suppress(OSError, ValueError):
                http(base + 'logout', b'logout=1', {'Content-Type': 'application/x-www-form-urlencoded'}, jar)
    return {'published': True, **result, 'reader_user': status['user_id']}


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
                result = (publish_ssh if profile['kind'] == 'ssh' else publish_api)(profile, args.slug, data)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as e:
        # Do not echo URLs containing credentials or raw provider responses.
        print('ERROR:', str(e) if isinstance(e, ValueError) else '配置、文件或连接失败；本地学习包保持不变。')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
