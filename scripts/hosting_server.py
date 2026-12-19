"""Small private hosting gateway. Bind to loopback behind an HTTPS reverse proxy.

SQLite transactions enforce invitations, ownership, storage and daily body budgets.
Only structured learning data is accepted; pages use this installation's assets.
"""
import argparse
import contextlib
import hashlib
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
from hosting_common import MAX_REQUEST, base_url, page_payload, private_write, render, require, share_fields, slug
import tutor
import hosting_views as views
from hosting_views import BRAND, TAGLINE, GITHUB

RECORD_LIMIT = 2 * 1024**2
USER_RECORD_LIMIT = 5 * 1024**2
PUBLIC_FILES = ('LICENSE', 'SKILL.md', 'agents/openai.yaml', 'assets/tutor.js', 'assets/tutor.css',
                'assets/room.css', 'assets/room.js', 'assets/room.webp', 'scripts/hosting_views.py',
                'assets/reader.html', 'assets/reader.css', 'scripts/tutor.py', 'scripts/extract_source.py',
                'scripts/hosting_common.py', 'scripts/publish.py', 'scripts/hosting_server.py',
                'references/data-contract.md', 'references/narrative.md', 'references/production.md',
                'references/teaching.md', 'references/hosting.md', 'references/hosting-server.md')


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


def plaza_schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS shares(
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, slug TEXT NOT NULL, title TEXT, author TEXT,
        model TEXT, created INTEGER, original INTEGER, visible INTEGER, data BLOB, size INTEGER)""")
    c.execute('CREATE UNIQUE INDEX IF NOT EXISTS live_share ON shares(owner,slug) WHERE visible=1')
    c.execute("""CREATE TABLE IF NOT EXISTS favorites(
        user TEXT, share TEXT, added INTEGER, PRIMARY KEY(user,share))""")
    c.execute('CREATE INDEX IF NOT EXISTS favorite_count ON favorites(share)')


SHARE_ACCESS = """WHERE id=? AND
    (visible=1 OR EXISTS(SELECT 1 FROM favorites WHERE share=shares.id AND user=?))"""


def shared_data(c, ident, user):
    row = c.execute("SELECT data FROM shares " + SHARE_ACCESS, (ident, user)).fetchone()
    if not row:
        raise BookNotFound()
    return json.loads(row['data'])


def share_draft(c, user, name, original=False, sha=None):
    row = c.execute('SELECT page,sha FROM books WHERE user=? AND slug=?', (user, name)).fetchone()
    if not row:
        raise BookNotFound()
    require(sha is None or sha == row['sha'], '私人包已更新，请重新预览后分享。')
    payload = page_payload(row['page'])
    reader = payload.get('source_reader')
    require(not original or reader, '此学习包没有附带原文。')
    # Redact before both preview and snapshot creation. Existing immutable snapshots
    # keep their original revision so collectors' records remain usable.
    book = share_fields(payload['book'])
    book['book']['scope_note'] = '分享版'
    for chapter in book['chapters']:
        if chapter['coverage'] in ('covered', 'reviewed'):
            chapter['coverage_note'] = '已覆盖' if chapter['coverage'] == 'covered' else '已核对'
    shared_reader = {uid: share_fields(unit, 'unit') for uid, unit in reader.items()} if original else None
    return {'book': book, 'source_reader': shared_reader}, row['sha'], bool(reader)


def share_bytes(c):
    return c.execute('SELECT coalesce(sum(size),0) FROM shares').fetchone()[0]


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
                    plaza_schema(c)
                    c.execute('CREATE UNIQUE INDEX IF NOT EXISTS users_email ON users(email)')
                    c.execute('''CREATE TABLE IF NOT EXISTS learning_records(
                        user TEXT, book_id TEXT, session TEXT, cursor TEXT, cursor_version INTEGER, size INTEGER,
                        PRIMARY KEY(user,book_id))''')
                    if not any(r['name'] == 'sync_token' for r in c.execute('PRAGMA table_info(learning_records)')):
                        c.execute('ALTER TABLE learning_records ADD COLUMN sync_token TEXT')
                columns = {r['name'] for r in c.execute('PRAGMA table_info(books)')}
                if columns and 'first_uploaded' not in columns:
                    # Historical first-upload times cannot be reconstructed.
                    c.execute('ALTER TABLE books ADD COLUMN first_uploaded INTEGER')

    def storage_policy(self):
        policy = self.config.get('storage_policy', 'reject')
        require(policy in ('oldest', 'reject'), '存储策略无效')
        return policy

    @contextlib.contextmanager
    def db(self, *, readonly=False):
        conn = sqlite3.connect(self.database, timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            if readonly:
                conn.execute('PRAGMA query_only = ON')
            conn.execute('BEGIN' if readonly else 'BEGIN IMMEDIATE')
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
        with self.db(readonly=True) as c:
            row = c.execute('SELECT * FROM users WHERE token=? AND active=1', (digest(token),)).fetchone()
            return dict(row) if row else None

    def share(self, user, name, original, sha):
        with self.db() as c:
            data, _, _ = share_draft(c, user, name, original, sha)
            require(not c.execute('SELECT 1 FROM shares WHERE owner=? AND slug=? AND visible=1',
                                  (user, name)).fetchone(), '已分享，请先撤下旧版本。')
            ident = secrets.token_hex(16)
            meta = data['book']['book']
            # Distinct identity for local storage, exported notes and cloud sync.
            meta['id'] = 'shared-' + ident
            render(data, user, cloud_sync=True, shared=True)
            raw = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode()
            used = c.execute('SELECT coalesce(sum(size),0) FROM books').fetchone()[0]
            require(used + share_bytes(c) + len(raw) <= self.config['total_bytes'], '书屋空间不足，分享未完成。')
            c.execute('INSERT INTO shares VALUES(?,?,?,?,?,?,?,?,1,?,?)',
                      (ident, user, name, meta['title'], meta['author'], meta.get('generated_by'),
                       time.time_ns(), int(original), raw, len(raw)))
            return ident

    def change_share(self, user, ident, action):
        with self.db() as c:
            if action == 'collect':
                if not c.execute('SELECT 1 FROM shares WHERE id=? AND visible=1 AND owner<>?',
                                 (ident, user)).fetchone():
                    raise BookNotFound()
                c.execute('INSERT OR IGNORE INTO favorites VALUES(?,?,?)', (user, ident, time.time_ns()))
            elif action == 'withdraw':
                if not c.execute('UPDATE shares SET visible=0 WHERE id=? AND owner=? AND visible=1',
                                 (ident, user)).rowcount:
                    raise BookNotFound()
            elif action == 'remove':
                c.execute('DELETE FROM favorites WHERE user=? AND share=?', (user, ident))
            c.execute("""DELETE FROM shares WHERE id=? AND visible=0
                         AND NOT EXISTS(SELECT 1 FROM favorites WHERE share=shares.id)""", (ident,))

    def sync_records(self, user, name, value=None, shared=False):
        result, _ = self._sync_records(user, name, value, shared, None)
        return result

    def read_records(self, user, name, shared, if_none_match):
        return self._sync_records(user, name, None, shared, if_none_match)

    def _sync_records(self, user, name, value, shared, if_none_match):
        with self.db(readonly=value is None) as c:
            require(c.execute('SELECT 1 FROM users WHERE id=? AND active=1',(user,)).fetchone(), '账户已停用')
            if shared:
                # Share IDs identify immutable snapshots. Recheck access even on 304.
                if not c.execute("SELECT 1 FROM shares " + SHARE_ACCESS, (name, user)).fetchone():
                    raise BookNotFound()
                record_key = ('shared:' + user, 'shared-' + name)
                identity = name
            else:
                row = c.execute('SELECT book_id,sha FROM books WHERE user=? AND slug=?', (user, slug(name))).fetchone()
                if not row:
                    raise BookNotFound()
                record_key = (user, row['book_id'])
                identity = row['sha']
            etag = None
            if value is None:
                token = c.execute('SELECT sync_token FROM learning_records WHERE user=? AND book_id=?', record_key).fetchone()
                # Legacy rows have a NULL token until their first write.
                version_key = token[0] if token else 'empty'
                etag = '"' + digest(json.dumps([record_key, identity, version_key])) + '"'
                if if_none_match == etag:
                    return None, etag
            if shared:
                book = shared_data(c, name, user)['book']
            else:
                page = c.execute('SELECT page FROM books WHERE user=? AND slug=?', (user, name)).fetchone()
                book = page_payload(page['page'])['book']
            revision = tutor.revision(book)
            record=c.execute('SELECT * FROM learning_records WHERE user=? AND book_id=?',record_key).fetchone()
            state=json.loads(record['session']) if record else tutor.empty_session(book)
            cursor=json.loads(record['cursor']) if record and record['cursor'] else None
            version=record['cursor_version'] if record else 0
            conflict=False
            if value is not None:
                require(isinstance(value,dict) and set(value)<= {'session','cursor','cursor_version'}, '同步请求无效')
                incoming=value['session']
                require(isinstance(incoming,dict) and len(incoming.get('events',[]))<=10000, '学习记录过多，请先导出备份')
                state=tutor.merge_sessions(book,state,incoming,current=revision)
                state.pop('reading_cursor',None)  # Cursor writes use an explicit optimistic version below.
                require(len(state['events'])<=10000, '学习记录过多，请先导出备份')
                candidate=value.get('cursor')
                if candidate is not None:
                    tutor.validate_reading_cursor(candidate,book,current=revision)
                    require(type(value.get('cursor_version')) is int and value['cursor_version']>=0, '位置版本无效')
                    if cursor and candidate==cursor:
                        pass  # Retry after a lost response is idempotent.
                    elif value['cursor_version']==version and candidate['revision']==revision:
                        cursor=candidate
                        version+=1
                    else:
                        conflict=True
                raw=json.dumps(state,ensure_ascii=False,separators=(',',':'))
                position=json.dumps(cursor,ensure_ascii=False,separators=(',',':')) if cursor else None
                size=len(raw.encode())+len((position or '').encode())
                require(size<=RECORD_LIMIT,'本书记录达到 2MB 上限；请导出备份，本地记录仍保留')
                used=c.execute('SELECT coalesce(sum(size),0) FROM learning_records WHERE user IN (?,?)',(user,'shared:'+user)).fetchone()[0]
                require(used+size-(record['size'] if record else 0)<=USER_RECORD_LIMIT, '账号学习记录达到 5MB 上限；请导出备份')
                c.execute("""INSERT INTO learning_records(user,book_id,session,cursor,cursor_version,size,sync_token)
                             VALUES(?,?,?,?,?,?,?) ON CONFLICT(user,book_id) DO UPDATE SET
                             session=excluded.session,cursor=excluded.cursor,cursor_version=excluded.cursor_version,
                             size=excluded.size,sync_token=excluded.sync_token
                             WHERE learning_records.session IS NOT excluded.session
                                OR learning_records.cursor IS NOT excluded.cursor""",
                          (*record_key, raw, position, version, size, secrets.token_hex(16)))
            return {'session': state, 'cursor': cursor, 'cursor_version': version, 'cursor_conflict': conflict,
                    'revision': revision, 'account': user}, etag

    def session_user(self, cookie):
        with self.db(readonly=True) as c:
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
        sha = hashlib.sha256(page).hexdigest()
        meta = value['book']['book']
        with self.db() as c:
            owner = c.execute('SELECT * FROM users WHERE id=? AND active=1', (user['id'],)).fetchone()
            require(owner is not None, '账户已停用')
            old = c.execute('SELECT book_id,size FROM books WHERE user=? AND slug=?', (user['id'], name)).fetchone()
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
            require(total + share_bytes(c) + delta - freed <= self.config['total_bytes'], '托管空间总容量不足；未删除旧书')
            for row in victims:
                c.execute('DELETE FROM books WHERE user=? AND slug=?', (user['id'], row['slug']))
            if old:
                c.execute('UPDATE books SET title=?,page=?,size=?,sha=? WHERE user=? AND slug=?',
                          (meta['title'], page, len(page), sha, user['id'], name))
            else:
                latest = c.execute('SELECT coalesce(max(first_uploaded),0) FROM books').fetchone()[0]
                first_uploaded = max(time.time_ns(), latest + 1)
                c.execute('INSERT INTO books(user,slug,book_id,title,page,size,sha,first_uploaded) VALUES(?,?,?,?,?,?,?,?)',
                          (user['id'], name, meta['id'], meta['title'], page, len(page), sha, first_uploaded))
        return {'url': self.config['base_url'] + 'books/' + name + '/', 'sha256': sha,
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
        CREATE TABLE learning_records(user TEXT, book_id TEXT, session TEXT, cursor TEXT, cursor_version INTEGER, size INTEGER, sync_token TEXT, PRIMARY KEY(user,book_id));
        ''')
        plaza_schema(c)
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

        def send(self, status, body, mime='application/json', extra=None, user='*', room=False):
            if isinstance(body, dict):
                body = json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode()
            if isinstance(body, str):
                body = body.encode()
            try:
                if body:
                    store.budget(len(body), user)
            except ValueError:
                status, body, mime = 429, b'Daily transfer budget reached.', 'text/plain'
                extra = None
            self.send_response(status)
            self.send_header('Content-Type', mime if mime in ('image/webp', 'application/zip') else mime + '; charset=utf-8')
            if status != 304:
                self.send_header('Content-Length', str(len(body)))
            art = mime == 'image/webp'
            self.send_header('Cache-Control', 'public, max-age=31536000, immutable' if art else 'private, no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'same-origin')
            self.send_header('X-Robots-Tag', 'noindex, nofollow, noarchive')
            images = "data: 'self'" if mime == 'text/html' and room else "data:"
            self.send_header('Content-Security-Policy', f"default-src 'none'; connect-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src {images}; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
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

        def room(self, body, status=200, user='*'):
            self.send(status, body, 'text/html', user=user, room=True)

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
                                           'storage_policy': store.storage_policy(), 'web_registration': True, 'record_sync': True, 'plaza': True})
                record_route=re.fullmatch(r'/v1/(books|shared)/([a-z0-9-]+)/records',p)
                if record_route:
                    user=self.records_user()
                    result, etag = store.read_records(user['id'], record_route[2], record_route[1] == 'shared',
                                                      self.headers.get('If-None-Match'))
                    if result is None:
                        return self.send(304,b'',extra={'ETag':etag},user=user['id'])
                    return self.send(200,result,extra={'ETag':etag},user=user['id'])
                if p == '/skill/download':
                    return self.send(200,skill_archive(),'application/zip',{'Content-Disposition':'attachment; filename="deep-book-tutor.zip"'})
                if p == views.ART_PATH:
                    return self.send(200, views.ART, 'image/webp')
                if p == '/skill':
                    return self.room(views.guide(prefix, bool(self.reader())))
                if p == '/v1/status':
                    user = self.api_user()
                    if not user:
                        return self.send(401, {'error': '发布凭据无效或已撤销'})
                    with store.db(readonly=True) as c:
                        used, count = c.execute('SELECT coalesce(sum(size),0),count(*) FROM books WHERE user=?', (user['id'],)).fetchone()
                    return self.send(200, {'user_id': user['id'], 'bytes_used': used, 'bytes_limit': user['quota'], 'books': count,
                                           'book_limit': user['books'], 'storage_policy': store.storage_policy()})
                back = re.fullmatch(r'/login/([0-9a-f]{32})', p)
                if back:
                    return self.room(views.entry(prefix, 'login', return_book=back[1]))
                if p in ('/login', '/register'):
                    return self.room(views.entry(prefix, p[1:]))
                user = self.reader()
                uid = user['id'] if user else None
                if p == '/plaza':
                    with store.db(readonly=True) as c:
                        rows = c.execute("""SELECT s.id AS slug,title,author,model,original,
                            created AS first_uploaded,NULL AS cursor,owner=? AS mine,
                            count(f.user) AS stars,coalesce(max(f.user=?),0) AS saved
                            FROM shares s LEFT JOIN favorites f ON f.share=s.id
                            WHERE visible=1 GROUP BY s.id ORDER BY created DESC""",(uid,uid)).fetchall()
                    return self.room(views.plaza(prefix, rows, uid), user=uid or '*')
                shared = re.fullmatch(r'/shared/([0-9a-f]{32})/', p)
                if shared:
                    with store.db(readonly=True) as c:
                        data = shared_data(c, shared[1], uid)
                        can_collect = bool(uid and c.execute('''SELECT 1 FROM shares WHERE id=? AND visible=1
                            AND owner<>? AND NOT EXISTS(SELECT 1 FROM favorites WHERE user=? AND share=shares.id)''',
                            (shared[1], uid, uid)).fetchone())
                    page = render(data, uid, cloud_sync=bool(uid), shared=True, can_collect=can_collect,
                                  stored_snapshot=True)
                    return self.send(200, page, 'text/html', user=uid or '*')
                if not user:
                    return self.send(303, '', extra={'Location': prefix + '/login'})
                draft = re.fullmatch(r'/share/([a-z0-9-]+)(/preview|/original)?', p)
                if draft:
                    with store.db(readonly=True) as c:
                        data, sha, attached = share_draft(c, uid, draft[1], draft[2]=='/original')
                    if draft[2]:
                        return self.send(200, render(data, None, shared=True), 'text/html', user=uid)
                    return self.room(views.confirm_share(prefix, draft[1], data['book']['book'], sha, attached), user=uid)
                if p == '/connect':
                    return self.room(views.entry(prefix, 'connect'), user=uid)
                if p == '/':
                    with store.db(readonly=True) as c:
                        rows = c.execute("""SELECT b.slug,b.title,b.size,b.first_uploaded,r.cursor,
                                            0 AS saved,s.id AS live,1 AS visible
                                            FROM books b LEFT JOIN learning_records r
                                            ON b.user=r.user AND b.book_id=r.book_id
                                            LEFT JOIN shares s ON s.owner=b.user AND s.slug=b.slug AND s.visible=1
                                            WHERE b.user=?
                                            UNION ALL
                                            SELECT s.id,s.title,0,f.added,r.cursor,1,NULL,s.visible
                                            FROM favorites f JOIN shares s ON s.id=f.share
                                            LEFT JOIN learning_records r ON r.user='shared:'||f.user
                                            AND r.book_id='shared-'||s.id WHERE f.user=?
                                            ORDER BY first_uploaded DESC,title""",(uid,uid)).fetchall()
                        detached = c.execute("""SELECT id,title FROM shares s WHERE owner=? AND visible=1
                            AND NOT EXISTS(SELECT 1 FROM books WHERE user=s.owner AND slug=s.slug)""",
                            (uid,)).fetchall()
                    return self.room(views.shelf(prefix, user, rows, store.storage_policy() == 'oldest', detached),
                                     user=uid)
                if p.startswith('/books/') and p.endswith('/'):
                    name = slug(p[7:-1])
                    with store.db(readonly=True) as c:
                        row = c.execute('SELECT page FROM books WHERE user=? AND slug=?', (user['id'], name)).fetchone()
                    if row:
                        return self.send(200, bytes(row['page']), 'text/html', user=user['id'])
                    return self.room(views.entry(prefix, 'missing'), status=404, user=user['id'])
                self.send(404, {'error': '书目不存在'})
            except BookNotFound:
                if not p.startswith('/v1/'):
                    return self.room(views.notice(prefix, '书籍未找到或分享已撤下。'), status=404)
                self.send(404, {'error':'书目不存在'})
            except (ValueError, KeyError, TypeError):
                self.send(400, {'error': '请求无效'})

        def do_HEAD(self):
            self.do_GET()

        def do_POST(self):
            back = ''
            try:
                p = self.path_only()
                require(not self.headers.get('Origin') or self.headers['Origin'] == expected_origin, '来源不匹配')
                record_route=re.fullmatch(r'/v1/(books|shared)/([a-z0-9-]+)/records',p)
                if record_route:
                    require(self.headers.get('Origin')==expected_origin, '请从本站网页同步')
                    user=self.records_user()
                    return self.send(200,store.sync_records(user['id'],record_route[2],json.loads(self.body(RECORD_LIMIT)),shared=record_route[1]=='shared'),user=user['id'])
                change = re.fullmatch(r'/(share|withdraw|collect|remove)/([a-z0-9-]+)', p)
                if change:
                    require(self.headers.get('Origin') == expected_origin, '请从本站网页提交')
                    user = self.reader()
                    if not user:
                        return self.send(303, '', extra={'Location': prefix + '/login'})
                    action, ident = change.groups()
                    if action == 'share':
                        fields = parse_qs(self.body(1024).decode(), max_num_fields=3)
                        require(fields.get('confirm') == ['yes'], '请先确认分享范围。')
                        store.share(user['id'], slug(ident), fields.get('original') == ['yes'], fields['sha'][0])
                    else:
                        store.change_share(user['id'], ident, action)
                    target = '/plaza' if action == 'share' else '/'
                    return self.send(303, '', extra={'Location': prefix + target})
                if p in ('/register', '/connect'):
                    require(self.headers.get('Origin') == expected_origin, '请从本站网页提交')
                    self.throttle()
                    values = parse_qs(self.body().decode(), max_num_fields=4)
                    if p == '/register':
                        store.register(values['email'][0], values['password'][0], values['confirmation'][0], values['invite'][0].strip())
                        return self.room(views.entry(prefix, 'success'))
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
                    back = values.get('return_book', [''])[0]
                    target = '/shared/' + back + '/' if re.fullmatch('[0-9a-f]{32}', back) else '/'
                    token = store.login(values['user'][0], values['password'][0])
                    secure = '' if store.config['dev'] else '; Secure'
                    return self.send(303, '', extra={'Location': prefix + target, 'Set-Cookie': f'dbt_session={token}; Path={prefix or "/"}; Max-Age=604800; HttpOnly; SameSite=Strict{secure}'})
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
                if not p.startswith('/v1/'):
                    return self.room(views.notice(prefix, '书籍未找到或分享已撤下。'), status=404)
                self.send(404, {'error':'书目不存在'})
            except (ValueError, KeyError, TypeError, IndexError, RecursionError) as e:
                message = str(e) if isinstance(e, ValueError) and not isinstance(e, json.JSONDecodeError) else '请求数据无效'
                if urlsplit(self.path).path.startswith(prefix + '/share/'):
                    return self.room(views.notice(prefix, message), status=400)
                if urlsplit(self.path).path in (prefix + '/login', prefix + '/logout', prefix + '/register', prefix + '/connect'):
                    route = urlsplit(self.path).path[len(prefix)+1:]
                    if route == 'logout' or (route == 'connect' and not self.reader()):
                        route = 'login'
                    if message in ('来源不匹配', '请从本站网页提交'):
                        message += '。请在系统浏览器中重新打开书屋。'
                    self.room(views.entry(prefix, route, message, back), status=400)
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
                    c.execute('UPDATE shares SET visible=0 WHERE owner=?', (args.user,))
                    c.execute('DELETE FROM shares WHERE visible=0 AND NOT EXISTS(SELECT 1 FROM favorites WHERE share=shares.id)')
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
