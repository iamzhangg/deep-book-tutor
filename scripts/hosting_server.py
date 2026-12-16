"""Small private hosting gateway. Bind to loopback behind an HTTPS reverse proxy.

SQLite transactions enforce invitations, ownership, storage and daily body budgets.
Only structured learning data is accepted; pages use this installation's assets.
"""
import argparse
import contextlib
import hashlib
import html
import io
import json
import re
import secrets
import sqlite3
import threading
import time
import zipfile
from functools import lru_cache
from collections import deque
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from hosting_common import MAX_REQUEST, base_url, private_write, render, require, slug
import tutor

BRAND = 'Giometry · 几何书屋'
TAGLINE = 'A Reading Room by Gio'
GITHUB = 'https://github.com/iamzhangg/deep-book-tutor'
RECORD_LIMIT = 2 * 1024**2
USER_RECORD_LIMIT = 5 * 1024**2
PUBLIC_FILES = ('LICENSE', 'SKILL.md', 'agents/openai.yaml', 'assets/tutor.js', 'assets/tutor.css',
                'assets/reader.html', 'assets/reader.css', 'scripts/tutor.py', 'scripts/extract_source.py',
                'scripts/hosting_common.py', 'scripts/publish.py', 'scripts/hosting_server.py',
                'references/data-contract.md', 'references/narrative.md', 'references/production.md',
                'references/teaching.md', 'references/hosting.md', 'references/hosting-server.md')
SITE_STYLE = '''*{box-sizing:border-box}html{-webkit-text-size-adjust:100%;color-scheme:light}body{font:17px/1.8 system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#28352f;background:#faf9f5;max-width:900px;margin:auto;padding:28px max(20px,env(safe-area-inset-left))}h1{font-size:clamp(26px,5vw,38px);line-height:1.4}h2{font-size:26px}input,button{font:inherit;display:block;width:100%;min-height:44px;margin:10px 0 20px;padding:10px;border:1px solid #9baba1;border-radius:8px}input{background:white;color:#28352f}button{background:#234d40;color:white;cursor:pointer}a{color:#245e4d;overflow-wrap:anywhere}a:focus-visible,button:focus-visible,input:focus-visible{outline:3px solid #b27e33;outline-offset:3px}form{max-width:560px}p,li,pre{overflow-wrap:anywhere}pre{white-space:pre-wrap;background:#eeeee6;padding:16px;border-radius:8px}nav{display:flex;flex-wrap:wrap;gap:14px;margin:20px 0}nav a{min-height:44px;display:inline-flex;align-items:center}.cards{list-style:none;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(250px,100%),1fr));gap:16px}.cards li{padding:20px;border:1px solid #d3d9cf;border-radius:12px;background:white}.cards a{display:block;padding:8px 0}.muted{color:#5b6a60}small{display:block}'''


class BookNotFound(Exception):
    pass


@lru_cache(maxsize=1)
def skill_archive():
    result = io.BytesIO()
    root = Path(__file__).resolve().parents[1]
    with zipfile.ZipFile(result, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name in PUBLIC_FILES:
            archive.write(root / name, 'deep-book-tutor/' + name)
    return result.getvalue()


def page_payload(page):
    match = re.search(r'<script type="application/json" id="book-data">(.*?)</script>', bytes(page).decode(), re.S)
    require(match is not None, '书籍内容需更新后再同步')
    return json.loads(match.group(1))


def validate_cursor(cursor, book):
    return tutor.validate_reading_cursor(cursor,book)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def email_address(value):
    value = value.strip().lower()
    require(len(value) <= 254 and value.count('@') == 1, '请输入有效的邮箱地址')
    local, domain = value.split('@')
    require(0 < len(local) <= 64 and re.fullmatch(r"[a-z0-9!#$%&'*+/=?^_`{|}~.-]+", local)
            and not local.startswith('.') and not local.endswith('.') and '..' not in local,
            '请输入有效的邮箱地址')
    require('.' in domain and all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part)
                                 for part in domain.split('.')), '请输入有效的邮箱地址')
    return value


def password_hash(password):
    require(6 <= len(password) <= 128, '密码须为 6–128 位')
    salt = secrets.token_hex(16)
    hashed = hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), 600000).hex()
    return 'pbkdf2$600000$' + salt + '$' + hashed


def password_matches(password, stored):
    if len(password) > 128:
        return False
    if stored.startswith('pbkdf2$'):
        _, rounds, salt, hashed = stored.split('$')
        actual = hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), int(rounds)).hex()
        return secrets.compare_digest(actual, hashed)
    return secrets.compare_digest(digest(password), stored)  # Existing random reading keys.


class Store:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()
        self.config = json.loads((self.directory / 'config.json').read_text())
        self.database = self.directory / 'hosting.sqlite'
        if self.database.exists():
            with self.db() as c:
                users = {r['name'] for r in c.execute('PRAGMA table_info(users)')}
                if users and 'email' not in users:
                    c.execute('ALTER TABLE users ADD COLUMN email TEXT')
                if users:
                    c.execute('CREATE UNIQUE INDEX IF NOT EXISTS users_email ON users(email)')
                    c.execute('''CREATE TABLE IF NOT EXISTS learning_records(
                        user TEXT, book_id TEXT, session TEXT, cursor TEXT, cursor_version INTEGER, size INTEGER,
                        PRIMARY KEY(user,book_id))''')
                columns = {r['name'] for r in c.execute('PRAGMA table_info(books)')}
                if columns and 'first_uploaded' not in columns:
                    # Historical first-upload times cannot be reconstructed.
                    c.execute('ALTER TABLE books ADD COLUMN first_uploaded INTEGER')

    def storage_policy(self):
        policy = self.config.get('storage_policy', 'reject')
        require(policy in ('oldest', 'reject'), '存储策略无效')
        return policy

    @contextlib.contextmanager
    def db(self):
        conn = sqlite3.connect(self.database, timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute('BEGIN IMMEDIATE')
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def new_user(self, conn, token, reader_key, quota, books):
        require(len(token) >= 32 and len(reader_key) >= 32, '凭据强度不足')
        require(conn.execute('SELECT count(*) FROM users').fetchone()[0] < self.config['max_users'], '邀请空间人数已满')
        user = 'u' + secrets.token_hex(12)
        conn.execute('INSERT INTO users(id,token,reader,quota,books,active) VALUES(?,?,?,?,?,1)', (user, digest(token), digest(reader_key), quota, books))
        return user

    def register(self, email, password, confirmation, code):
        email = email_address(email)
        require(password == confirmation, '两次输入的密码不一致')
        require(32 <= len(code) <= 200, '邀请码无效')
        hashed = password_hash(password)
        with self.db() as c:
            invite = c.execute('SELECT * FROM invites WHERE code=?', (digest(code),)).fetchone()
            require(invite is not None and not invite['revoked'], '邀请码不可用')
            require(not invite['user'], '邀请码已使用；如已注册，请直接登录')
            require(invite['expires'] > time.time(), '邀请码已过期')
            require(not c.execute('SELECT 1 FROM users WHERE email=?', (email,)).fetchone(), '该邮箱已注册，请直接登录')
            user = self.new_user(c, secrets.token_urlsafe(32), secrets.token_urlsafe(32), invite['quota'], invite['books'])
            c.execute('UPDATE users SET email=?,reader=? WHERE id=?', (email, hashed, user))
            c.execute('UPDATE invites SET user=? WHERE code=?', (user, digest(code)))
        return user

    def connection_profile(self, user, password):
        with self.db() as c:
            row = c.execute('SELECT * FROM users WHERE id=? AND active=1', (user,)).fetchone()
            require(row and password_matches(password, row['reader']), '密码不正确或账户已停用')
            token = secrets.token_urlsafe(32)
            c.execute('UPDATE users SET token=? WHERE id=?', (digest(token), user))
        return {'kind': 'api', 'base_url': self.config['base_url'], 'token': token,
                'reader_user': row['email'] or user, 'dev_local': self.config['dev']}

    def invite(self, hours, quota, books):
        require(0 < hours <= 720 and 0 < quota <= self.config['total_bytes'] and 0 < books <= 1000, '邀请有效期或配额无效')
        code = secrets.token_urlsafe(32)
        with self.db() as c:
            c.execute('INSERT INTO invites VALUES(?,?,?,?,NULL,0)', (digest(code), time.time() + hours * 3600, quota, books))
        return code

    def redeem(self, value):
        code, token, key = value['invite'], value['token'], value['reader_key']
        require(all(isinstance(s, str) and 32 <= len(s) <= 200 for s in (code, token, key)), '邀请码或凭据无效')
        with self.db() as c:
            invite = c.execute('SELECT * FROM invites WHERE code=?', (digest(code),)).fetchone()
            require(invite is not None and not invite['revoked'], '邀请码不可用；可改用自己的空间或本地学习包')
            if invite['user']:
                row = c.execute('SELECT * FROM users WHERE id=?', (invite['user'],)).fetchone()
                require(row and row['active'] and row['token'] == digest(token) and row['reader'] == digest(key), '邀请码已使用')
                return row['id']  # Retry after a lost response, without consuming another slot.
            require(invite['expires'] > time.time(), '邀请码已过期')
            user = self.new_user(c, token, key, invite['quota'], invite['books'])
            c.execute('UPDATE invites SET user=? WHERE code=?', (user, digest(code)))
            return user

    def token_user(self, token):
        with self.db() as c:
            row = c.execute('SELECT * FROM users WHERE token=? AND active=1', (digest(token),)).fetchone()
            return dict(row) if row else None

    def sync_records(self, user, name, value=None):
        with self.db() as c:
            require(c.execute('SELECT 1 FROM users WHERE id=? AND active=1',(user,)).fetchone(), '账户已停用')
            row=c.execute('SELECT page,book_id FROM books WHERE user=? AND slug=?',(user,slug(name))).fetchone()
            if not row:
                raise BookNotFound('书目不存在')
            book=page_payload(row['page'])['book']
            record=c.execute('SELECT * FROM learning_records WHERE user=? AND book_id=?',(user,row['book_id'])).fetchone()
            state=json.loads(record['session']) if record else tutor.empty_session(book)
            cursor=json.loads(record['cursor']) if record and record['cursor'] else None
            version=record['cursor_version'] if record else 0
            conflict=False
            if value is not None:
                require(isinstance(value,dict) and set(value)<= {'session','cursor','cursor_version'}, '同步请求无效')
                incoming=value['session']
                require(isinstance(incoming,dict) and len(incoming.get('events',[]))<=10000, '学习记录过多，请先导出备份')
                state=tutor.merge_sessions(book,state,incoming)
                state.pop('reading_cursor',None)  # Cursor writes use an explicit optimistic version below.
                require(len(state['events'])<=10000, '学习记录过多，请先导出备份')
                candidate=value.get('cursor')
                if candidate is not None:
                    validate_cursor(candidate,book)
                    require(type(value.get('cursor_version')) is int and value['cursor_version']>=0, '位置版本无效')
                    if cursor and candidate==cursor:
                        pass  # Retry after a lost response is idempotent.
                    elif value['cursor_version']==version and candidate['revision']==tutor.revision(book):
                        cursor=candidate
                        version+=1
                    else:
                        conflict=True
                raw=json.dumps(state,ensure_ascii=False,separators=(',',':'))
                position=json.dumps(cursor,ensure_ascii=False,separators=(',',':')) if cursor else None
                size=len(raw.encode())+len((position or '').encode())
                require(size<=RECORD_LIMIT,'本书记录达到 2MB 上限；请导出备份，本地记录仍保留')
                used=c.execute('SELECT coalesce(sum(size),0) FROM learning_records WHERE user=?',(user,)).fetchone()[0]
                require(used+size-(record['size'] if record else 0)<=USER_RECORD_LIMIT, '账号学习记录达到 5MB 上限；请导出备份')
                c.execute('INSERT INTO learning_records VALUES(?,?,?,?,?,?) ON CONFLICT(user,book_id) DO UPDATE SET session=excluded.session,cursor=excluded.cursor,cursor_version=excluded.cursor_version,size=excluded.size',
                          (user,row['book_id'],raw,position,version,size))
            return {'session':state,'cursor':cursor,'cursor_version':version,'cursor_conflict':conflict,
                    'revision':tutor.revision(book),'account':user}

    def session_user(self, cookie):
        with self.db() as c:
            row = c.execute('SELECT users.* FROM users JOIN sessions ON users.id=sessions.user WHERE sessions.key=? AND sessions.expires>? AND users.active=1',
                            (digest(cookie), time.time())).fetchone()
            return dict(row) if row else None

    def login(self, user, password):
        user = user.strip().lower()
        with self.db() as c:
            row = c.execute('SELECT * FROM users WHERE (id=? OR email=?) AND active=1', (user, user)).fetchone()
            require(row is not None and password_matches(password, row['reader']), '登录信息不正确')
            return self.new_session(c, row['id'])

    def new_session(self, conn, user, seconds=604800):
        conn.execute('DELETE FROM sessions WHERE expires<?', (time.time(),))
        require(conn.execute('SELECT count(*) FROM sessions WHERE user=?', (user,)).fetchone()[0] < 50, '登录设备过多')
        token = secrets.token_urlsafe(32)
        conn.execute('INSERT INTO sessions VALUES(?,?,?)', (digest(token), user, time.time() + seconds))
        return token

    def publishing_session(self, token):
        with self.db() as c:
            row = c.execute('SELECT id FROM users WHERE token=? AND active=1', (digest(token),)).fetchone()
            require(row is not None, '发布凭据无效或已撤销')
            return self.new_session(c, row['id'], seconds=300)

    def publish(self, user, name, value):
        name = slug(name)
        page = render(value, user['id'], cloud_sync=True)
        meta = value['book']['book']
        with self.db() as c:
            owner = c.execute('SELECT * FROM users WHERE id=? AND active=1', (user['id'],)).fetchone()
            require(owner is not None, '账户已停用')
            old = c.execute('SELECT * FROM books WHERE user=? AND slug=?', (user['id'], name)).fetchone()
            require(not old or old['book_id'] == meta['id'], '此路径已属于另一本书，请更换路径')
            used, count = c.execute('SELECT coalesce(sum(size),0),count(*) FROM books WHERE user=?', (user['id'],)).fetchone()
            total = c.execute('SELECT coalesce(sum(size),0) FROM books').fetchone()[0]
            delta = len(page) - (old['size'] if old else 0)
            require(len(page) <= owner['quota'], '单本超过个人存储额度；未删除任何旧书')
            victims, freed = [], 0
            if used + delta > owner['quota']:
                require(self.storage_policy() == 'oldest', '个人存储额度不足')
                candidates = c.execute('SELECT slug,title,size,first_uploaded FROM books WHERE user=? AND slug<>? ORDER BY first_uploaded,slug',
                                       (user['id'], name)).fetchall()
                require(all(r['first_uploaded'] is not None for r in candidates),
                        '旧书库缺少首次上传时间，不能自动淘汰；请管理员先处理，未删除旧书')
                for row in candidates:
                    if used + delta - freed <= owner['quota']:
                        break
                    victims.append({'slug': row['slug'], 'title': row['title'], 'bytes': row['size']})
                    freed += row['size']
            require(used + delta - freed <= owner['quota'], '个人存储额度不足')
            require(old or count - len(victims) < owner['books'], '书目数量达到上限')
            require(total + delta - freed <= self.config['total_bytes'], '托管空间总容量不足；未删除旧书')
            for row in victims:
                c.execute('DELETE FROM books WHERE user=? AND slug=?', (user['id'], row['slug']))
            if old:
                c.execute('UPDATE books SET title=?,page=?,size=?,sha=? WHERE user=? AND slug=?',
                          (meta['title'], page, len(page), digest(page.decode()), user['id'], name))
            else:
                latest = c.execute('SELECT coalesce(max(first_uploaded),0) FROM books').fetchone()[0]
                first_uploaded = max(time.time_ns(), latest + 1)
                c.execute('INSERT INTO books(user,slug,book_id,title,page,size,sha,first_uploaded) VALUES(?,?,?,?,?,?,?,?)',
                          (user['id'], name, meta['id'], meta['title'], page, len(page), digest(page.decode()), first_uploaded))
        return {'url': self.config['base_url'] + 'books/' + name + '/', 'sha256': hashlib.sha256(page).hexdigest(),
                'bytes': len(page), 'evicted': victims}

    def budget(self, size, user='*'):
        day = time.strftime('%Y-%m-%d', time.gmtime())
        with self.db() as c:
            c.execute('DELETE FROM traffic WHERE day<>?', (day,))
            for who, limit in [('*', self.config['daily_bytes'])] + ([(user, self.config['user_daily_bytes'])] if user != '*' else []):
                used = c.execute('SELECT bytes FROM traffic WHERE day=? AND user=?', (day, who)).fetchone()
                require((used[0] if used else 0) + size <= limit, '今日阅读流量额度已用完，请稍后再试')
                c.execute('INSERT INTO traffic VALUES(?,?,?) ON CONFLICT(day,user) DO UPDATE SET bytes=bytes+excluded.bytes', (day, who, size))


def initialize(directory, url, max_users=20, total_mb=500, daily_mb=256, user_daily_mb=64, dev=False, storage_policy='oldest'):
    require(1 <= max_users <= 1000 and min(total_mb, daily_mb, user_daily_mb) > 0, '服务配额必须大于零')
    require(storage_policy in ('oldest', 'reject'), '存储策略无效')
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    require(not (directory / 'hosting.sqlite').exists(), '数据目录已存在')
    private_write(directory / 'config.json', {'base_url': base_url(url, dev), 'max_users': max_users,
                  'total_bytes': total_mb * 1024**2, 'daily_bytes': daily_mb * 1024**2,
                  'user_daily_bytes': user_daily_mb * 1024**2, 'dev': dev, 'storage_policy': storage_policy})
    store = Store(directory)
    with store.db() as c:
        c.executescript('''
        CREATE TABLE users(id TEXT PRIMARY KEY, token TEXT UNIQUE, reader TEXT, quota INTEGER, books INTEGER, active INTEGER, email TEXT);
        CREATE UNIQUE INDEX users_email ON users(email);
        CREATE TABLE invites(code TEXT PRIMARY KEY, expires REAL, quota INTEGER, books INTEGER, user TEXT, revoked INTEGER);
        CREATE TABLE sessions(key TEXT PRIMARY KEY, user TEXT, expires REAL);
        CREATE TABLE books(user TEXT, slug TEXT, book_id TEXT, title TEXT, page BLOB, size INTEGER, sha TEXT, first_uploaded INTEGER, PRIMARY KEY(user,slug));
        CREATE TABLE traffic(day TEXT, user TEXT, bytes INTEGER, PRIMARY KEY(day,user));
        CREATE TABLE learning_records(user TEXT, book_id TEXT, session TEXT, cursor TEXT, cursor_version INTEGER, size INTEGER, PRIMARY KEY(user,book_id));
        ''')
    store.database.chmod(0o600)
    return store


def handler(store):
    prefix = urlsplit(store.config['base_url']).path.rstrip('/')
    origin = urlsplit(store.config['base_url'])
    expected_origin = origin.scheme + '://' + origin.netloc
    attempts, lock = deque(), threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        server_version = 'Giometry/1'

        def log_message(self, *_):
            pass  # Never log credentials, query strings or book titles.

        def setup(self):
            super().setup()
            self.connection.settimeout(20)

        def send(self, status, body, mime='application/json', extra=None, user='*'):
            if isinstance(body, dict):
                body = json.dumps(body, ensure_ascii=False).encode()
            if isinstance(body, str):
                body = body.encode()
            try:
                store.budget(len(body), user)
            except ValueError:
                status, body, mime = 429, b'Daily transfer budget reached.', 'text/plain'
                extra = None
            self.send_response(status)
            self.send_header('Content-Type', mime + '; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'private, no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'same-origin')
            self.send_header('X-Robots-Tag', 'noindex, nofollow, noarchive')
            self.send_header('Content-Security-Policy', "default-src 'none'; connect-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(body)

        def path_only(self):
            p = urlsplit(self.path)
            require(not p.query and not p.fragment and p.path.startswith(prefix + '/'), '地址无效')
            return p.path[len(prefix):]

        def body(self, limit=MAX_REQUEST):
            require(not self.headers.get('Transfer-Encoding'), '不支持分块上传')
            n = int(self.headers.get('Content-Length', '0'))
            require(0 < n <= limit, '请求为空或超过大小限制')
            raw = self.rfile.read(n)
            require(len(raw) == n, '上传不完整')
            return raw

        def throttle(self):
            with lock:
                now = time.monotonic()
                while attempts and attempts[0] < now - 60:
                    attempts.popleft()
                require(len(attempts) < 30, '尝试过于频繁，请一分钟后重试')
                attempts.append(now)

        def api_user(self):
            auth = self.headers.get('Authorization', '')
            return store.token_user(auth[7:]) if auth.startswith('Bearer ') else None

        def reader(self):
            cookie = SimpleCookie()
            try:
                cookie.load(self.headers.get('Cookie', ''))
            except Exception:
                return None
            token = cookie.get('dbt_session')
            return store.session_user(token.value) if token else None

        def form_page(self, title, content, status=200, user='*'):
            self.send(status, f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{BRAND} · {title}</title>
            <style>{SITE_STYLE}</style><h1>{BRAND}</h1><p lang="en">{TAGLINE}</p><nav><a href="{prefix}/">我的书架</a><a href="{prefix}/skill">了解与安装 Skill</a></nav><h2>{title}</h2>{content}</html>''', 'text/html',user=user)

        def records_user(self):
            user=self.reader()
            require(user is not None, '登录已过期，请重新登录后同步；本地记录保留')
            require(self.headers.get('X-Reading-Account')==user['id'], '当前登录账号已变化，请重新打开本人书籍')
            return user

        def do_GET(self):
            try:
                p = self.path_only()
                if p == '/v1/capabilities':
                    return self.send(200, {'protocol': 'deep-book-tutor-hosting/1', 'private': True, 'max_request_bytes': MAX_REQUEST,
                                           'storage_policy': store.storage_policy(), 'web_registration': True, 'record_sync': True})
                record_route=re.fullmatch(r'/v1/books/([a-z0-9-]+)/records',p)
                if record_route:
                    user=self.records_user()
                    result=store.sync_records(user['id'],record_route[1])
                    etag='"'+digest(json.dumps(result,sort_keys=True))+'"'
                    if self.headers.get('If-None-Match')==etag:
                        return self.send(304,b'',extra={'ETag':etag},user=user['id'])
                    return self.send(200,result,extra={'ETag':etag},user=user['id'])
                if p == '/skill/download':
                    return self.send(200,skill_archive(),'application/zip',{'Content-Disposition':'attachment; filename="deep-book-tutor.zip"'})
                if p == '/skill':
                    return self.form_page('在学习包里逐步读懂一本书', f'''<p>Deep Book Tutor 让 Agent 阅读原书并制作完整学习包，把老师式讲解、提示、自查参考思路和回顾写在包内。交付后直接在学习包里学，无需再次打开 Agent 陪读或持续调用模型。几何书屋让你在电脑、手机和平板上接着读。</p>
                    <nav><a href="{prefix}/skill/download">下载当前 Skill（ZIP）</a><a href="{GITHUB}" rel="noopener noreferrer">查看 Gio 的 GitHub 项目</a></nav>
                    <h3>一、在电脑上安装</h3><p>下载并解压，保留完整 deep-book-tutor 文件夹，不要只复制 SKILL.md。将文件夹交给支持 Skill 和本地文件的 Agent，告诉它：</p><pre>请安装这个 deep-book-tutor Skill，并检查 Python 运行环境。</pre>
                    <p>支持项目技能的 Agent 可放入项目的 .agents/skills/deep-book-tutor/；其他 Agent 按其技能安装方式操作。安装后在新对话中确认技能可用。GitHub 提供源码和说明，本站 ZIP 是当前书屋配套版本。</p>
                    <h3>二、把原书交给 Agent</h3><pre>使用 deep-book-tutor 沿原书主线制作完整学习包，把讲解、提示和回顾写在包内。交付入口即可，我会在包内逐步学习。我需要在几何书屋跨设备阅读。</pre>
                    <p>第一次交书时，如果你没有说明阅读设备，Agent 会问“你需要在手机、平板等其他移动设备上阅读吗？”选择“需要”后才逐步询问邀请码或自己的空间，每次只问当前所需的一题；选择电脑阅读或以后再说，就先制作本地学习包。路径确定后，还会问这次选择是“保存为以后默认”还是“仅用于这本书”。</p>
                    <p>保存默认后，下本书会说明正在沿用的阅读方式，不会自动重问。想临时改变，可说“这本书改用电脑阅读”；选择“仅用于这本书”会保留之前的默认。若从未保存默认，下本书会重新询问。也可随时说“查看阅读偏好”“以后都改用电脑阅读”或“清除阅读偏好，以后重新问我”。偏好保存在电脑的私人目录，换电脑不会自动同步；保存阅读方式不代表以后每本书都自动上传。</p>
                    <h3>三、连接自己的书架</h3><p>用邀请码注册，登录后点击“连接读书 Skill”，下载个人发布配置并私下交给电脑 Agent。然后让它上传已制作的学习包。配置含个人权限，不要公开分享。</p>
                    <h3>四、在学习包里开始与继续</h3><p>交付后只有一个学习入口：使用书屋时打开本书链接，离线使用时打开“书名-学习包.html”。制作时的数据和校验文件由 Agent 保留，无需你逐个处理。</p><p>打开书籍后点击“开始 / 继续学习”，阅读每讲的讲解与回顾，按需展开提示和参考思路，用“下一讲”前进，也可回看和记笔记。最后一讲提供全书或本包回顾及目标自查，日常学习不需要把记录交回 Agent。</p>
                    <p>在其他设备的浏览器登录同一账号，打开同一本书。联网时笔记、阅读标记和上次位置自动同步；看到“已同步到书屋”后再换设备。断网时已打开页面可继续记录，恢复网络后重试；首次打开网页仍需联网。</p>
                    <p>手机和平板无需安装 Skill。支持现代浏览器与触控、横竖屏；旧版浏览器或受限的应用内浏览器可改用系统浏览器。只有主动需要额外答疑或修订时，才再次联系制作学习包的 Agent。</p>
                    <nav><a href="{prefix}/register">有邀请码，注册账号</a><a href="{prefix}/login">登录书屋</a></nav>''')
                if p == '/v1/status':
                    user = self.api_user()
                    if not user:
                        return self.send(401, {'error': '发布凭据无效或已撤销'})
                    with store.db() as c:
                        used, count = c.execute('SELECT coalesce(sum(size),0),count(*) FROM books WHERE user=?', (user['id'],)).fetchone()
                    return self.send(200, {'user_id': user['id'], 'bytes_used': used, 'bytes_limit': user['quota'], 'books': count,
                                           'book_limit': user['books'], 'storage_policy': store.storage_policy()})
                if p == '/login':
                    action = html.escape(prefix + '/login', quote=True)
                    return self.form_page('登录', f'''<form method="post" action="{action}"><label>邮箱或原有账号<input name="user" autocomplete="username" maxlength="254" required></label><label>密码<input name="password" type="password" autocomplete="current-password" maxlength="128" required></label><button>登录</button></form><a href="{prefix}/register">有邀请码？注册账号</a>''')
                if p == '/register':
                    return self.form_page('邀请码注册', f'''<p>邮箱仅作为登录账号，目前不验证邮箱归属，也不发送邮件。</p><form method="post" action="{prefix}/register">
                    <label>邮箱<input type="email" name="email" autocomplete="username" maxlength="254" required></label>
                    <label>密码（至少 6 位）<input type="password" name="password" autocomplete="new-password" minlength="6" maxlength="128" required></label>
                    <label>确认密码<input type="password" name="confirmation" autocomplete="new-password" minlength="6" maxlength="128" required></label>
                    <label>邀请码<input name="invite" autocomplete="off" maxlength="200" required></label><button>注册</button></form><a href="{prefix}/login">已有账号，去登录</a>''')
                user = self.reader()
                if not user:
                    return self.send(303, '', extra={'Location': prefix + '/login'})
                if p == '/connect':
                    return self.form_page('连接读书 Skill', f'''<p>下载个人发布配置，私下交给电脑上装有 Skill 的 Agent，便可上传学习包到你的书架。文件含上传权限，请勿分享给其他人。</p>
                    <p>每次生成会使旧发布配置失效；阅读账号和书籍不变。下载失败可重新生成。</p><form method="post" action="{prefix}/connect"><label>确认登录密码<input type="password" name="password" autocomplete="current-password" maxlength="128" required></label><button>生成并下载发布配置</button></form><a href="{prefix}/">返回书架</a>''')
                if p == '/':
                    with store.db() as c:
                        rows = c.execute('SELECT slug,title FROM books WHERE user=? ORDER BY title', (user['id'],)).fetchall()
                    links = ''.join(f'<li><a href="{prefix}/books/{r["slug"]}/">{html.escape(r["title"])}</a></li>' for r in rows)
                    capacity = ('空间不足时，上传新书会自动移除最早上传的旧书；更新不改变先后顺序。请保留电脑上的学习包和导出的笔记。'
                                if store.storage_policy() == 'oldest' else '空间满后停止上传，保留现有书籍。')
                    return self.form_page('我的书架',f'''<p>{capacity}</p><ul class="cards">{links}</ul><p>登录同一账号后，笔记、阅读标记与上次阅读位置可跨设备同步。记录仍保留本地副本，也可导出备份；首次打开需要联网。</p><nav><a href="{prefix}/connect">连接读书 Skill</a></nav><form method="post" action="{prefix}/logout"><button>退出登录</button></form>''',user=user['id'])
                if p.startswith('/books/') and p.endswith('/'):
                    name = slug(p[7:-1])
                    with store.db() as c:
                        row = c.execute('SELECT page FROM books WHERE user=? AND slug=?', (user['id'], name)).fetchone()
                    if row:
                        return self.send(200, bytes(row['page']), 'text/html', user=user['id'])
                self.send(404, {'error': '书目不存在'})
            except BookNotFound:
                self.send(404, {'error':'书目不存在'})
            except (ValueError, KeyError, TypeError):
                self.send(400, {'error': '请求无效'})

        def do_HEAD(self):
            self.do_GET()

        def do_POST(self):
            try:
                p = self.path_only()
                require(not self.headers.get('Origin') or self.headers['Origin'] == expected_origin, '来源不匹配')
                record_route=re.fullmatch(r'/v1/books/([a-z0-9-]+)/records',p)
                if record_route:
                    require(self.headers.get('Origin')==expected_origin, '请从本站网页同步')
                    user=self.records_user()
                    return self.send(200,store.sync_records(user['id'],record_route[1],json.loads(self.body(RECORD_LIMIT))),user=user['id'])
                if p in ('/register', '/connect'):
                    require(self.headers.get('Origin') == expected_origin, '请从本站网页提交')
                    self.throttle()
                    values = parse_qs(self.body().decode(), max_num_fields=4)
                    if p == '/register':
                        store.register(values['email'][0], values['password'][0], values['confirmation'][0], values['invite'][0].strip())
                        return self.form_page('注册成功', f'<p>请使用刚才的邮箱和密码登录。登录后可在书架中连接读书 Skill。</p><a href="{prefix}/login">前往登录</a>')
                    user = self.reader()
                    require(user is not None, '请先登录')
                    profile = store.connection_profile(user['id'], values['password'][0])
                    return self.send(200, profile, extra={'Content-Disposition': 'attachment; filename="giometry-profile.json"'}, user=user['id'])
                if p in ('/login', '/logout'):
                    if p == '/logout':
                        cookie = SimpleCookie(self.headers.get('Cookie', ''))
                        if cookie.get('dbt_session'):
                            with store.db() as c:
                                c.execute('DELETE FROM sessions WHERE key=?', (digest(cookie['dbt_session'].value),))
                        return self.send(303, '', extra={'Location': prefix + '/login', 'Set-Cookie': f'dbt_session=; Path={prefix or "/"}; Max-Age=0; HttpOnly; SameSite=Strict'})
                    self.throttle()
                    values = parse_qs(self.body().decode(), max_num_fields=4)
                    token = store.login(values['user'][0], values['password'][0])
                    secure = '' if store.config['dev'] else '; Secure'
                    return self.send(303, '', extra={'Location': prefix + '/', 'Set-Cookie': f'dbt_session={token}; Path={prefix or "/"}; Max-Age=604800; HttpOnly; SameSite=Strict{secure}'})
                if p == '/v1/redeem':
                    self.throttle()
                    value = json.loads(self.body())
                    user = store.redeem(value)
                    return self.send(200, {'user_id': user})
                if p == '/v1/reading-session':
                    self.throttle()
                    auth = self.headers.get('Authorization', '')
                    require(auth.startswith('Bearer '), '缺少发布凭据')
                    token = store.publishing_session(auth[7:])
                    secure = '' if store.config['dev'] else '; Secure'
                    return self.send(200, {'expires_in': 300}, extra={'Set-Cookie': f'dbt_session={token}; Path={prefix or "/"}; Max-Age=300; HttpOnly; SameSite=Strict{secure}'})
                if p.startswith('/v1/books/'):
                    user = self.api_user()
                    if not user:
                        return self.send(401, {'error': '发布凭据无效或已撤销'})
                    return self.send(200, store.publish(user, p[len('/v1/books/'):], json.loads(self.body())))
                self.send(404, {'error': '接口不存在'})
            except BookNotFound:
                self.send(404, {'error':'书目不存在'})
            except (ValueError, KeyError, TypeError, IndexError, RecursionError) as e:
                message = str(e) if isinstance(e, ValueError) and not isinstance(e, json.JSONDecodeError) else '请求数据无效'
                if urlsplit(self.path).path in (prefix + '/login', prefix + '/logout', prefix + '/register', prefix + '/connect'):
                    back = '/register' if urlsplit(self.path).path == prefix + '/register' else '/login'
                    self.form_page('操作未完成', '<p>' + html.escape(message) + '</p><p>请检查输入；若当前应用隐藏了网页来源，请在 Safari 或系统浏览器中打开。</p><a href="' + html.escape(prefix + back, quote=True) + '">返回</a>', status=400)
                else:
                    self.send(400, {'error': message})
            except sqlite3.IntegrityError:
                self.send(409, {'error': '凭据或账户冲突'})

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, *args, **kwargs):
        self.slots = threading.BoundedSemaphore(16)
        super().__init__(*args, **kwargs)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data', required=True)
    sub = p.add_subparsers(dest='command', required=True)
    init = sub.add_parser('init')
    init.add_argument('--base-url', required=True)
    init.add_argument('--dev-local', action='store_true')
    init.add_argument('--storage-policy', choices=('oldest', 'reject'), default='oldest')
    for name, default in [('max-users', 20), ('total-mb', 500), ('daily-mb', 256), ('user-daily-mb', 64)]:
        init.add_argument('--' + name, type=int, default=default)
    for command in ('invite', 'owner'):
        q = sub.add_parser(command)
        q.add_argument('--out', required=True)
        q.add_argument('--quota-mb', type=int, default=50)
        q.add_argument('--books', type=int, default=25)
        if command == 'invite':
            q.add_argument('--hours', type=int, default=72)
    q = sub.add_parser('revoke'); q.add_argument('--user', required=True)
    q = sub.add_parser('revoke-invite'); q.add_argument('--file', required=True)
    q = sub.add_parser('serve'); q.add_argument('--port', type=int, default=8791)
    args = p.parse_args()
    try:
        if args.command == 'init':
            initialize(args.data, args.base_url, args.max_users, args.total_mb, args.daily_mb, args.user_daily_mb, args.dev_local, args.storage_policy)
        else:
            store = Store(args.data)
            if args.command in ('invite', 'owner'):
                require(not Path(args.out).exists(), '输出文件已存在')
                require(0 < args.quota_mb * 1024**2 <= store.config['total_bytes'] and 0 < args.books <= 1000, '配额无效')
            if args.command == 'invite':
                private_write(args.out, {'base_url': store.config['base_url'], 'invite': store.invite(args.hours, args.quota_mb * 1024**2, args.books)})
            elif args.command == 'owner':
                token, key = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
                with store.db() as c:
                    user = store.new_user(c, token, key, args.quota_mb * 1024**2, args.books)
                    private_write(args.out, {'kind': 'api', 'base_url': store.config['base_url'], 'token': token,
                                            'reader_user': user, 'reader_password': key, 'dev_local': store.config['dev']})
            elif args.command == 'revoke':
                with store.db() as c:
                    require(c.execute('UPDATE users SET active=0 WHERE id=?', (args.user,)).rowcount == 1, '账户不存在')
                    c.execute('DELETE FROM sessions WHERE user=?', (args.user,))
            elif args.command == 'revoke-invite':
                code = json.loads(Path(args.file).read_text())['invite']
                with store.db() as c:
                    require(c.execute('UPDATE invites SET revoked=1 WHERE code=?', (digest(code),)).rowcount == 1, '邀请码不存在')
            elif args.command == 'serve':
                Server(('127.0.0.1', args.port), handler(store)).serve_forever()
        print('完成；凭据仅写入指定本机文件，不在终端显示。')
        return 0
    except (ValueError, OSError, KeyError) as e:
        print('ERROR:', str(e))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
