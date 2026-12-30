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
import socket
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
import accounts
import resources
import agent_room
import agent_sharing
import share_guard
from accounts import digest, email_address, password_hash, password_matches
import hosting_views as views
import onboarding
from hosting_views import BRAND, TAGLINE, GITHUB

RECORD_LIMIT = 2 * 1024**2
USER_RECORD_LIMIT = 5 * 1024**2
PUBLIC_FILES = ('LICENSE', 'SKILL.md', 'agents/openai.yaml', 'assets/tutor.js', 'assets/tutor.css',
                'assets/demo.json', 'assets/tour.css', 'scripts/onboarding.py',
                'assets/tour/lesson.webp', 'assets/tour/source.webp', 'assets/tour/quiz.webp',
                'assets/tour/notes.webp', 'assets/tour/review.webp', 'assets/tour/register.webp',
                'assets/tour/plaza.webp', 'assets/tour/detail.webp', 'assets/tour/shelf.webp',
                'assets/tour/install.webp', 'assets/tour/connect.webp', 'assets/tour/agents.webp',
                'assets/tour/authorize.webp', 'assets/tour/share.webp', 'assets/tour/profile.webp', 'assets/tour/policy.webp',
                'assets/agent-protocol.txt', 'scripts/agent_archive.py', 'scripts/room_backup.py', 'references/recovery.md',
                'assets/room.css', 'assets/room.js', 'assets/room.webp', 'scripts/hosting_views.py', 'scripts/accounts.py', 'scripts/resources.py', 'scripts/agent_room.py', 'scripts/agent_sharing.py', 'scripts/share_guard.py',
                'assets/reader.html', 'assets/reader.css', 'assets/typography.css', 'scripts/tutor.py', 'scripts/extract_source.py',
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


INVITE_DIGITS = {'reader': (1, 2), 'advanced': (3, 4), 'owner': (5,)}


def generate_invite_code(role):
    digits = secrets.choice(INVITE_DIGITS[role])
    chars = [secrets.choice('23456789') for _ in range(digits)]
    chars.extend(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ') for _ in range(6 - digits))
    secrets.SystemRandom().shuffle(chars)
    return ''.join(chars)


def check_invite_code(code):
    # Existing short and long codes retain their stored role regardless of digit count.
    require(isinstance(code, str) and (32 <= len(code) <= 200 or
            (re.fullmatch(r'[A-Z0-9]{6}', code) and not code.isalpha() and not code.isdigit())),
            '邀请码应为 6 位大写字母和数字的组合')


def plaza_schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS shares(
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, slug TEXT NOT NULL, title TEXT, author TEXT,
        model TEXT, created INTEGER, original INTEGER, visible INTEGER, data BLOB, size INTEGER)""")
    c.execute('CREATE UNIQUE INDEX IF NOT EXISTS live_share ON shares(owner,slug) WHERE visible=1')
    c.execute("""CREATE TABLE IF NOT EXISTS favorites(
        user TEXT, share TEXT, added INTEGER, PRIMARY KEY(user,share))""")
    c.execute('CREATE INDEX IF NOT EXISTS favorite_count ON favorites(share)')
    accounts.schema(c)
    resources.schema(c)
    agent_room.schema(c)
    agent_sharing.schema(c)
    if not any(r['name'] == 'updated' for r in c.execute('PRAGMA table_info(books)')):
        c.execute('ALTER TABLE books ADD COLUMN updated INTEGER')
    # Older confirmations promised anonymity. Only new shares opt into public attribution.
    if not any(r['name'] == 'attributed' for r in c.execute('PRAGMA table_info(shares)')):
        c.execute('ALTER TABLE shares ADD COLUMN attributed INTEGER NOT NULL DEFAULT 0')
    # Index only card fields. Keep historical HTML, hashes and snapshot identities intact.
    for table, column in (('books', 'page'), ('shares', 'data')):
        if not any(r['name'] == 'catalog' for r in c.execute(f'PRAGMA table_info({table})')):
            c.execute(f'ALTER TABLE {table} ADD COLUMN catalog TEXT')
            for row in c.execute(f'SELECT rowid,{column} FROM {table}'):
                try:
                    data = page_payload(row[column]) if table == 'books' else json.loads(row[column])
                    card = catalog(data)
                except (ValueError, TypeError, KeyError, AttributeError):
                    continue  # An unreadable legacy package must not block other readers.
                c.execute(f'UPDATE {table} SET catalog=? WHERE rowid=?', (card, row['rowid']))


def catalog(data):
    meta = data['book']['book']
    tags = meta.get('tags')
    return json.dumps(dict(author=meta['author'], genre=meta['genre'],
                           tags=tags if isinstance(tags, list) and all(isinstance(t,str) for t in tags) else [],
                           original=bool(data.get('source_reader'))), ensure_ascii=False)


def card_row(row):
    result = dict(row)
    result['info'] = json.loads(row['catalog'] or '{}')
    result['nickname'] = accounts.public_name(row) if row['attributed'] else '匿名读者'
    if not row['attributed']:
        result.update(avatar='', bio='', agent_name='', agent_id='', maker_name='')
    return result



SHARE_ACCESS = """WHERE id=? AND
    (visible=1 OR EXISTS(SELECT 1 FROM favorites WHERE share=shares.id AND user=?))"""


ROLES = {'reader': '普通会员', 'advanced': '进阶会员', 'owner': '主账号'}
PUBLISHERS = ('advanced', 'owner')


def membership_schema(c):
    for table in ('users', 'invites'):
        if not any(r['name'] == 'role' for r in c.execute(f'PRAGMA table_info({table})')):
            c.execute(f"""ALTER TABLE {table} ADD COLUMN role TEXT NOT NULL DEFAULT 'advanced'
                          CHECK(role IN ('reader','advanced','owner'))""")
    if not any(r['name'] == 'verify_only' for r in c.execute('PRAGMA table_info(sessions)')):
        # Legacy five-minute publishing sessions cannot be distinguished from expiring logins.
        c.execute('DELETE FROM sessions WHERE expires<=?', (time.time() + 300,))
        c.execute('ALTER TABLE sessions ADD COLUMN verify_only INTEGER NOT NULL DEFAULT 0')
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS single_owner ON users(role) WHERE role='owner'")


def shared_data(c, ident, user):
    require(c.execute('SELECT 1 FROM users WHERE id=? AND active=1', (user,)).fetchone(), '请先登录')
    row = c.execute("SELECT data FROM shares " + SHARE_ACCESS, (ident, user)).fetchone()
    if not row:
        raise BookNotFound()
    return json.loads(row['data'])


def detail_data(c, route, ident, uid):
    shared = route == 'shared'
    if shared:
        row = c.execute("""SELECT owner, data, created, visible, attributed, agent_id,agent_name,maker_name,
                         (SELECT count(*) FROM favorites WHERE share=shares.id) AS stars,
                         EXISTS(SELECT 1 FROM favorites WHERE share=shares.id AND user=?) AS saved
                         FROM shares """ + SHARE_ACCESS, (uid, ident, uid)).fetchone()
    else:
        row = c.execute("SELECT user AS owner,page,updated,first_uploaded AS created FROM books WHERE user=? AND slug=?",
                        (uid, slug(ident))).fetchone()
    if not row:
        raise BookNotFound()
    data = json.loads(row['data']) if shared else page_payload(row['page'])
    book = data['book']
    author = c.execute('SELECT id,nickname,avatar FROM users WHERE id=?', (row['owner'],)).fetchone()
    key = book['book']['id']
    readers = c.execute("""SELECT count(*) FROM learning_records WHERE book_id=?
                           AND user LIKE 'shared:%' AND cursor IS NOT NULL""", (key,)).fetchone()[0] if shared else 0
    record = c.execute('SELECT cursor,session FROM learning_records WHERE user=? AND book_id=?',
                       ('shared:' + uid if shared else uid, key)).fetchone() if uid else None
    progress = '开始阅读'
    if record:
        revision = tutor.revision(book)
        reviews = {}
        if record['cursor'] and json.loads(record['cursor'])['revision'] == revision:
            progress = '继续阅读'
        for event in json.loads(record['session'])['events']:
            if event['revision'] == revision:
                if event['type'] == 'review':
                    reviews[event['lesson_id']] = event['value']
                elif event['type'] == 'position':
                    progress = '继续阅读'
        if all(reviews.get(lesson['id']) for lesson in book['lessons']):
            progress = '重新阅读'
    attributed = not shared or row['attributed']
    credits = {k: row[k] if shared and attributed else '' for k in ('agent_id','agent_name','maker_name')}
    return dict(**credits, attributed=attributed, book=book, original=bool(data.get('source_reader')), progress=progress,
                nickname=accounts.public_name(author) if attributed else '匿名读者', avatar=author['avatar'] if attributed else '', created=row['created'],
                updated=None if shared else row['updated'], mine=uid == row['owner'], stars=row['stars'] if shared else 0, readers=readers,
                saved=shared and row['saved'], visible=not shared or row['visible'])


def share_draft(c, user, name, original=False, sha=None):
    require(c.execute("SELECT 1 FROM users WHERE id=? AND active=1 AND role IN ('advanced','owner')",
                      (user,)).fetchone(), '没有分享权限')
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
                    membership_schema(c)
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
        # Old deployments may still have "oldest" in config.json.
        return 'reject'

    def upload_limit(self):
        with self.db(readonly=True) as c:
            return resources.settings(c, self.config)['upload_mb'] * resources.MIB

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

    def new_user(self, conn, token, reader_key, quota, books, role='advanced', custom=1):
        require(len(token) >= 32 and len(reader_key) >= 32, '凭据强度不足')
        require(conn.execute('SELECT count(*) FROM users').fetchone()[0] < resources.settings(conn, self.config)['max_users'], '邀请空间人数已满')
        user = 'u' + secrets.token_hex(12)
        conn.execute('INSERT INTO users(id,token,reader,quota,books,active,role,custom) VALUES(?,?,?,?,?,1,?,?)',
                     (user, digest(token), digest(reader_key), quota, books, role, custom))
        return user

    @staticmethod
    def unused_invite(c, code):
        check_invite_code(code)
        invite = c.execute('SELECT * FROM invites WHERE code=?', (digest(code),)).fetchone()
        require(invite is not None and not invite['revoked'], '邀请码不可用')
        require(not invite['user'], '邀请码已使用；如已注册，请直接登录')
        require(invite['expires'] > time.time(), '邀请码已过期')
        return invite

    def upgrade(self, user, code):
        with self.db() as c:
            invite = self.unused_invite(c, code)
            require(invite['role'] == 'advanced', '请使用进阶会员邀请码')
            require(c.execute("""UPDATE users SET role='advanced',quota=?,books=?,custom=?
                                 WHERE id=? AND active=1 AND role='reader'""",
                              (invite['quota'], invite['books'], invite['custom'], user)).rowcount, '仅普通会员可升级')
            c.execute('UPDATE invites SET user=? WHERE code=?', (user, invite['code']))

    def register(self, email, password, confirmation, code):
        email = email_address(email)
        require(password == confirmation, '两次输入的密码不一致')
        check_invite_code(code)
        hashed = password_hash(password)
        with self.db() as c:
            invite = self.unused_invite(c, code)
            require(not c.execute('SELECT 1 FROM users WHERE email=?', (email,)).fetchone(), '该邮箱已注册，请直接登录')
            user = self.new_user(c, secrets.token_urlsafe(32), secrets.token_urlsafe(32),
                                 invite['quota'], invite['books'], invite['role'], invite['custom'])
            c.execute('UPDATE users SET email=?,reader=? WHERE id=?', (email, hashed, user))
            c.execute('UPDATE invites SET user=? WHERE code=?', (user, digest(code)))
        return user

    def connection_profile(self, user, password):
        with self.db() as c:
            row = c.execute('SELECT * FROM users WHERE id=? AND active=1', (user,)).fetchone()
            require(row and password_matches(password, row['reader']), '密码不正确或账户已停用')
            require(row['role'] in PUBLISHERS, '普通会员不能上传学习包')
            token = secrets.token_urlsafe(32)
            c.execute('UPDATE users SET token=? WHERE id=?', (digest(token), user))
        return {'kind': 'api', 'base_url': self.config['base_url'], 'token': token,
                'reader_user': row['email'] or user, 'dev_local': self.config['dev']}

    def invite(self, hours, quota=None, books=None, role='advanced'):
        require(role in ROLES, '无效会员类型')
        require(0 < hours <= 720, '邀请有效期无效')
        with self.db() as c:
            quota, books, custom = resources.invitation(c, self.config, role, quota, books)
            if role == 'owner':
                require(not c.execute("SELECT 1 FROM users WHERE role='owner'").fetchone(), '主账号已存在')
                require(not c.execute("""SELECT 1 FROM invites WHERE role='owner' AND user IS NULL
                                         AND revoked=0 AND expires>?""", (time.time(),)).fetchone(),
                        '已有有效主账号邀请码，请先撤销旧码')
            for _ in range(16):
                code = generate_invite_code(role)
                if c.execute('''INSERT INTO invites(code,expires,quota,books,role,custom,revoked)
                                VALUES(?,?,?,?,?,?,0) ON CONFLICT(code) DO NOTHING''',
                             (digest(code), time.time() + hours * 3600, quota, books, role, custom)).rowcount:
                    return code
            raise ValueError('暂时无法生成唯一邀请码，请重试')

    def redeem(self, value):
        code, token, key = value['invite'], value['token'], value['reader_key']
        check_invite_code(code)
        require(all(isinstance(s, str) and 32 <= len(s) <= 200 for s in (token, key)), '邀请码或凭据无效')
        with self.db() as c:
            invite = c.execute('SELECT * FROM invites WHERE code=?', (digest(code),)).fetchone()
            require(invite is not None and not invite['revoked'], '邀请码不可用；可改用自己的空间或本地学习包')
            require(invite['role'] == 'advanced', '此邀请码仅可通过书屋网页注册')
            if invite['user']:
                row = c.execute('SELECT * FROM users WHERE id=?', (invite['user'],)).fetchone()
                require(row and row['active'] and row['token'] == digest(token) and row['reader'] == digest(key), '邀请码已使用')
                return row['id']  # Retry after a lost response, without consuming another slot.
            require(invite['expires'] > time.time(), '邀请码已过期')
            user = self.new_user(c, token, key, invite['quota'], invite['books'], custom=invite['custom'])
            c.execute('UPDATE invites SET user=? WHERE code=?', (user, digest(code)))
            return user

    def token_user(self, token):
        with self.db(readonly=True) as c:
            row = c.execute('SELECT * FROM users WHERE token=? AND active=1', (digest(token),)).fetchone()
            return dict(row) if row and row['role'] in PUBLISHERS else None

    @staticmethod
    def check_session(c, uid, key):
        require(c.execute('''SELECT 1 FROM sessions JOIN users ON users.id=sessions.user
                             WHERE user=? AND key=? AND expires>? AND verify_only=0 AND active=1''',
                          (uid, key, time.time())).fetchone(), '登录已失效，请重新登录')

    @staticmethod
    def maker(c, user, name, sha):
        found = c.execute('''SELECT a.name FROM agent_jobs j JOIN room_agents a ON a.id=j.agent
                             WHERE j.owner=? AND j.page_sha=? AND 'ga-'||j.plan||'-'||j.number=?''',
                          (user, sha, name)).fetchone()
        return found[0] if found else ''

    def share(self, user, name, original, sha, *, session_key=None, credit=False):
        with self.db() as c:
            if session_key is not None:
                self.check_session(c, user, session_key)
            return self.snapshot(c, user, name, original, sha, credit=credit)

    draft = staticmethod(share_draft)

    def snapshot(self, c, user, name, original, sha, *, agent=None, credit=False):
        data, source_sha, _ = share_draft(c, user, name, original, sha)
        share_guard.check(c, user, data['book'], automatic=agent is not None)
        require(not c.execute('SELECT 1 FROM shares WHERE owner=? AND slug=? AND visible=1',
                              (user, name)).fetchone(), '已分享，请先撤下旧版本。')
        ident = secrets.token_hex(16)
        meta = data['book']['book']
        # Distinct identity for local storage, exported notes and cloud sync.
        meta['id'] = 'shared-' + ident
        render(data, user, cloud_sync=True, shared=True)
        raw = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode()
        c.execute('INSERT INTO shares(id,owner,slug,title,author,model,created,original,visible,data,size,catalog,attributed,source_sha) VALUES(?,?,?,?,?,?,?,?,1,?,?,?,1,?)',
                  (ident, user, name, meta['title'], meta['author'], meta.get('generated_by'),
                   time.time_ns(), int(original), raw, len(raw), catalog(data), source_sha))
        maker = self.maker(c, user, name, source_sha)
        if maker and not credit:
            maker = '（未署名）'
        if maker:
            c.execute('UPDATE shares SET agent_id=?,agent_name=?,maker_name=? WHERE id=?',
                      (agent['id'] if agent else '',agent['name'] if agent else '',maker,ident))
        share_guard.published(c, user, data['book'], ident)
        resources.check_public(c, self.config, resources.storage(c, self.config))
        return ident

    def change_share(self, user, ident, action, *, admin=False, session_key=None):
        with self.db() as c:
            if session_key is not None:
                self.check_session(c, user, session_key)
            if admin:
                resources.require_owner(c, user)
            if action == 'collect':
                require(c.execute('SELECT 1 FROM users WHERE id=? AND active=1', (user,)).fetchone(), '账户已停用')
                if not c.execute('SELECT 1 FROM shares WHERE id=? AND visible=1 AND owner<>?',
                                 (ident, user)).fetchone():
                    raise BookNotFound()
                c.execute('INSERT OR IGNORE INTO favorites VALUES(?,?,?)', (user, ident, time.time_ns()))
            elif action == 'withdraw':
                if not c.execute("""UPDATE shares SET visible=0 WHERE id=? AND visible=1 AND EXISTS(
                        SELECT 1 FROM users WHERE id=? AND active=1 AND
                        (role='owner' OR (role='advanced' AND id=shares.owner)))""", (ident, user)).rowcount:
                    raise BookNotFound()
                own = c.execute('SELECT owner FROM shares WHERE id=?',(ident,)).fetchone()[0] == user
                share_guard.withdraw(c, ident, admin=admin or not own)
                anonymous = c.execute('SELECT 1 FROM shares WHERE id=? AND owner=? AND attributed=0',
                                      (ident, user)).fetchone()
                resources.audit(c, '匿名读者' if anonymous else user, '撤下分享 · ' + ident)
            elif action == 'remove':
                c.execute('DELETE FROM favorites WHERE user=? AND share=?', (user, ident))
            c.execute("""DELETE FROM shares WHERE id=? AND visible=0
                         AND NOT EXISTS(SELECT 1 FROM favorites WHERE share=shares.id)""", (ident,))

    def unpublish(self, uid, name, sha, *, session_key):
        with self.db() as c:
            self.check_session(c, uid, session_key)
            require(not c.execute('SELECT 1 FROM shares WHERE owner=? AND slug=? AND visible=1',
                                  (uid, name)).fetchone(), '请先撤下当前分享')
            require(c.execute('''DELETE FROM books WHERE user=? AND slug=? AND sha=? AND EXISTS
                              (SELECT 1 FROM users WHERE id=? AND active=1 AND role IN ('owner','advanced'))''',
                              (uid, name, sha, uid)).rowcount, '书籍已变更，请刷新后重试')
            agent_sharing.invalidate(c, uid, name)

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

    def session_user(self, cookie, *, allow_verification=False):
        with self.db(readonly=True) as c:
            row = c.execute('SELECT users.* FROM users JOIN sessions ON users.id=sessions.user WHERE sessions.key=? AND sessions.expires>? AND users.active=1 AND (sessions.verify_only=0 OR ?)',
                            (digest(cookie), time.time(), allow_verification)).fetchone()
            return dict(row) if row else None

    def login(self, user, password, device=''):
        user = user.strip().lower()
        with self.db() as c:
            row = c.execute('SELECT * FROM users WHERE (id=? OR email=?) AND active=1', (user, user)).fetchone()
            require(row is not None and password_matches(password, row['reader']), '登录信息不正确')
            return self.new_session(c, row['id'], device=device)

    def new_session(self, conn, user, seconds=604800, *, verify_only=False, device=''):
        conn.execute('DELETE FROM sessions WHERE expires<?', (time.time(),))
        require(conn.execute('SELECT count(*) FROM sessions WHERE user=?', (user,)).fetchone()[0] < 50, '登录设备过多')
        token = secrets.token_urlsafe(32)
        conn.execute('INSERT INTO sessions(key,user,expires,verify_only,device) VALUES(?,?,?,?,?)', (digest(token), user, time.time() + seconds, verify_only, device))
        return token

    def publishing_session(self, token):
        with self.db() as c:
            row = c.execute('SELECT id,role FROM users WHERE token=? AND active=1', (digest(token),)).fetchone()
            require(row and row['role'] in PUBLISHERS, '发布凭据无效或已撤销')
            return self.new_session(c, row['id'], seconds=300, verify_only=True)

    def publish(self, user, name, value, *, request_bytes=None):
        name = slug(name)
        page = render(value, user['id'], cloud_sync=True)
        sha = hashlib.sha256(page).hexdigest()
        with self.db() as c:
            owner = c.execute('SELECT * FROM users WHERE id=? AND active=1', (user['id'],)).fetchone()
            require(owner is not None, '账户已停用')
            require(owner['role'] in PUBLISHERS, '普通会员不能上传学习包')
            require(owner['token'] == user.get('token'), '发布凭据已变更，请重新连接')
            self.write_private(c, owner, name, value, page, sha, request_bytes)
        return {'url': self.config['base_url'] + 'books/' + name + '/', 'sha256': sha,
                'bytes': len(page), 'evicted': []}

    def write_private(self, c, owner, name, value, page, sha, request_bytes):
        meta = value['book']['book']
        old = c.execute('SELECT book_id,size,page,sha FROM books WHERE user=? AND slug=?', (owner['id'], name)).fetchone()
        require(not old or old['book_id'] == meta['id'], '此路径已属于另一本书，请更换路径')
        if not old and re.fullmatch(r'ga-[a-f0-9]{32}-[1-9][0-9]*', meta['id']):
            require(name == meta['id'], 'Agent 书籍标识只能用于对应路径')
        cfg = resources.settings(c, self.config)
        if request_bytes is None:
            request_bytes = len(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode())
        require(request_bytes <= cfg['upload_mb'] * resources.MIB, '学习包超过单次上传限制')
        before = resources.usage(c, owner['id'])
        previous = resources.storage(c, self.config)
        if old:
            c.execute('UPDATE books SET title=?,page=?,size=?,sha=?,updated=? WHERE user=? AND slug=?',
                      (meta['title'], page, len(page), sha, time.time_ns(), owner['id'], name))
        else:
            latest = c.execute('SELECT coalesce(max(first_uploaded),0) FROM books').fetchone()[0]
            first_uploaded = max(time.time_ns(), latest + 1)
            c.execute('INSERT INTO books(user,slug,book_id,title,page,size,sha,first_uploaded) VALUES(?,?,?,?,?,?,?,?)',
                      (owner['id'], name, meta['id'], meta['title'], page, len(page), sha, first_uploaded))
        c.execute('UPDATE books SET catalog=? WHERE user=? AND slug=?', (catalog(value), owner['id'], name))
        resources.check_upload(c, self.config, owner, before, previous)
        if old and old['sha'] != sha:
            agent_sharing.invalidate(c, owner['id'], name)
            share_guard.link(c, owner['id'], old['page'], value['book'])

    def budget(self, size, user='*', *, minimum=0):
        """Commit both reservations before sending headers. Never hold a lock during I/O."""
        needed = max(size, minimum)
        with self.db() as c:
            now = time.time()
            day = time.strftime('%Y-%m-%d', time.gmtime(now))
            c.execute('DELETE FROM traffic WHERE day<>?', (day,))
            limits = resources.limits(c, self.config)
            accounts = [('*', limits['daily'])] + ([(user, limits['user_daily'])] if user != '*' else [])
            for who, limit in accounts:
                if needed > limit:
                    raise TransferLimit(who == '*', None)
            for who, limit in accounts:
                used = c.execute('SELECT bytes FROM traffic WHERE day=? AND user=?', (day, who)).fetchone()
                if (used[0] if used else 0) + needed > limit:
                    raise TransferLimit(who == '*', 86400 - int(now) % 86400)
                c.execute('INSERT INTO traffic VALUES(?,?,?) ON CONFLICT(day,user) DO UPDATE SET bytes=bytes+excluded.bytes', (day, who, size))
        return day

    def release_unsent(self, day, user, size):
        # A rolled-over day must never be recreated or charged to today's counters.
        with self.db() as c:
            c.execute("UPDATE traffic SET bytes=bytes-? WHERE day=? AND user IN ('*',?) AND bytes>=?",
                      (size, day, user, size))


class TransferLimit(ValueError):
    def __init__(self, site, retry):
        self.scope = 'site' if site else 'personal'
        self.retry = retry
        label = '全站' if site else '个人'
        reason = ('每日流量上限不足以完成本次传输，重置后仍不足，请联系管理员。' if retry is None else
                  '今日剩余流量不足，请在北京时间上午 8 点（UTC 00:00）重置后再试。')
        super().__init__(label + reason + '已上传的书无需重传。')

    def headers(self):
        result = {'X-Transfer-Scope': self.scope}
        if self.retry is None:
            result['X-Transfer-Limit'] = 'too-small'
        else:
            result['Retry-After'] = str(self.retry)
        return result


WRITE_BLOCK = 16 * 1024
# A loopback peer may wait for several MiB of receive space before updating its
# advertised window. At 32 KiB/s a 5 MiB window alone can take 160 s to drain.
WRITE_TIMEOUT = 240


def page_interval(value, size):
    """One inclusive byte interval. Ignore unknown units, reject unsupported multipart."""
    if not value.lower().startswith('bytes='):
        return None
    match = re.fullmatch(r'([0-9]*)-([0-9]*)', value[6:].strip())
    if not match or not any(match.groups()):
        raise ValueError
    # Cap huge decimal inputs without depending on interpreter integer string limits.
    def number(text):
        return int((text.lstrip('0') or '0')[:12])
    first, last = match.groups()
    start = number(first) if first else max(0, size - number(last))
    end = min(size - 1, number(last)) if first and last else size - 1
    if start > end:
        raise ValueError
    return start, end


def initialize(directory, url, max_users=10, total_mb=4096, daily_mb=256, user_daily_mb=64, dev=False, storage_policy='reject'):
    require(1 <= max_users <= 1000 and min(total_mb, daily_mb, user_daily_mb) > 0, '服务配额必须大于零')
    require(storage_policy == 'reject', '存储策略无效')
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
        membership_schema(c)
        plaza_schema(c)
    store.database.chmod(0o600)
    return store


def handler(store, *, agent_zip=None, tutor_zip=None):
    tutor_download = None
    if tutor_zip is not None:
        from agent_archive import validate_tutor_zip
        tutor_download = validate_tutor_zip(tutor_zip, PUBLIC_FILES)
    agent_download = None
    if agent_zip is not None:
        from agent_archive import validate_agent_zip
        agent_download = validate_agent_zip(Path(agent_zip))
    prefix = urlsplit(store.config['base_url']).path.rstrip('/')
    origin = urlsplit(store.config['base_url'])
    expected_origin = origin.scheme + '://' + origin.netloc
    attempts, owner_attempts, lock = deque(), deque(), threading.Lock()

    tutor_sha = hashlib.sha256(tutor_download).hexdigest() if tutor_download else None
    agent_sha = hashlib.sha256(agent_download).hexdigest() if agent_download else None

    class Handler(BaseHTTPRequestHandler):
        server_version = 'Giometry/1'

        def log_message(self, *_):
            pass  # Never log credentials, query strings or book titles.

        def setup(self):
            super().setup()
            self.connection.settimeout(20)

        def send_page(self, page, mime, user):
            # Only called after resolving this principal's current representation.
            tag = '"' + hashlib.sha256(page).hexdigest() + '"'
            headers = {'ETag': tag, 'Accept-Ranges': 'bytes'}
            matches = self.headers.get_all('If-Match', [])
            if matches and not any(item.strip() in ('*', tag) for field in matches for item in field.split(',')):
                return self.send(412, b'', mime, headers, user)
            for field in self.headers.get_all('If-None-Match', []):
                if any(item.strip() in ('*', tag, 'W/' + tag) for item in field.split(',')):
                    return self.send(304, b'', mime, headers, user)
            ranges = self.headers.get_all('Range', [])
            if (self.command == 'GET' and ranges and
                    self.headers.get_all('If-Range', [tag]) == [tag]):
                try:
                    bounds = page_interval(','.join(ranges), len(page))
                except ValueError:
                    headers['Content-Range'] = f'bytes */{len(page)}'
                    return self.send(416, b'', mime, headers, user)
                if bounds:
                    start, end = bounds
                    headers['Content-Range'] = f'bytes {start}-{end}/{len(page)}'
                    # A verifier needs every byte. Check the whole representation
                    # at admission, but only reserve (and possibly refund) this part.
                    verify = (start == 0 and matches == [tag] and
                              self.headers.get_all('X-Verify-Remaining') == ['1'])
                    return self.send(206, memoryview(page)[start:end+1], mime, headers, user,
                                     minimum=len(page) if verify else 0)
            return self.send(200, page, mime, headers, user)

        def send(self, status, body, mime='application/json', extra=None, user='*', room=False, control=False,
                 receipt=False, minimum=0):
            if isinstance(body, dict):
                body = json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode()
            if isinstance(body, str):
                body = body.encode()
            day = None
            if body and not control and self.command != 'HEAD':
                try:
                    day = store.budget(len(body), user, minimum=minimum)
                except ValueError as exc:
                    # Do not hide a committed upload behind a quota error.
                    if not (receipt and len(body) <= 4096):
                        status, body, mime = 429, str(exc).encode(), 'text/plain'
                        extra = exc.headers() if isinstance(exc, TransferLimit) else None
            attempted = 0
            try:
                if len(body) >= 128 * 1024 and self.command != 'HEAD':
                    self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 65536)
                self.connection.settimeout(WRITE_TIMEOUT)
                self.response_headers(status, body, mime, extra, room)
                if self.command != 'HEAD':
                    view = memoryview(body)
                    for offset in range(0, len(view), WRITE_BLOCK):
                        attempted = min(offset + WRITE_BLOCK, len(view))
                        self.wfile.write(view[offset:attempted])
            except OSError as exc:
                # sendall cannot report the partial count. Charge the in-flight block too.
                self.close_connection = True
                settlement = ''
                if day and attempted < len(body):
                    try:
                        store.release_unsent(day, user, len(body) - attempted)
                    except sqlite3.Error:
                        settlement = ' settlement failed: reservation retained'
                with contextlib.suppress(OSError, ValueError):
                    print(f'transfer interrupted: {type(exc).__name__} attempted={attempted} total={len(body)}{settlement}',
                          flush=True)

        def response_headers(self, status, body, mime, extra, room):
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

        def path_only(self):
            p = urlsplit(self.path)
            filter_query = p.path == prefix + '/plaza' and p.query in ('kind=agent','kind=human')
            require((not p.query or filter_query) and not p.fragment and p.path.startswith(prefix + '/'), '地址无效')
            return p.path[len(prefix):]

        def body(self, limit=MAX_REQUEST):
            require(not self.headers.get('Transfer-Encoding'), '不支持分块上传')
            n = int(self.headers.get('Content-Length', '0'))
            require(0 < n <= limit, '请求为空或超过大小限制')
            raw = self.rfile.read(n)
            require(len(raw) == n, '上传不完整')
            return raw

        def throttle(self, *, owner_code=False):
            history, seconds, limit = (owner_attempts, 600, 5) if owner_code else (attempts, 60, 30)
            with lock:
                now = time.monotonic()
                while history and history[0] <= now - seconds:
                    history.popleft()
                require(len(history) < limit, f'尝试过于频繁，请 {seconds // 60} 分钟后重试')
                history.append(now)

        def limit_owner_code(self, code):
            if isinstance(code, str) and len(code) == 6 and sum(ch.isdigit() for ch in code) == 5:
                self.throttle(owner_code=True)

        def api_user(self):
            auth = self.headers.get('Authorization', '')
            return store.token_user(auth[7:]) if auth.startswith('Bearer ') else None

        def reader(self, *, allow_verification=False):
            cookie = SimpleCookie()
            try:
                cookie.load(self.headers.get('Cookie', ''))
            except Exception:
                return None
            token = cookie.get('dbt_session')
            return store.session_user(token.value, allow_verification=allow_verification) if token else None

        def session_key(self):
            return digest(SimpleCookie(self.headers.get('Cookie', ''))['dbt_session'].value)

        def room(self, body, status=200, user='*'):
            self.send(status, body, 'text/html', user=user, room=True)

        def account(self, path, user, values=None):
            if path == '/account' and not user:
                return self.send(303, '', extra={'Location': prefix + '/login'})
            cookie = SimpleCookie(self.headers.get('Cookie', '')).get('dbt_session')
            status, body, headers = accounts.handle(store, prefix, user, path, values, cookie.value if cookie else '')
            return self.send(status, body, 'text/html', extra=headers, room=True, user=user['id'] if user else '*')

        def agent_token(self):
            auth = self.headers.get('Authorization', '')
            require(auth.startswith('Bearer '), '需要设备凭据')
            return auth[7:]

        def manage_agents(self, fields=None):
            user = self.reader()
            if not user:
                return self.send(303, '', extra={'Location': prefix + '/login'})
            if user['role'] not in PUBLISHERS:
                return self.room(views.notice(prefix, '进阶会员和主账号可管理私人投递。'), status=403)
            model = agent_room.dashboard(store, user['id'], self.session_key(), fields)
            model['private_enabled'] = agent_room.capabilities(store)['agent_private']
            # Keep consent controls available to signed-in owners even when their
            # transfer budget is exhausted. Book previews remain metered.
            return self.send(200, views.agents(prefix, **model), 'text/html', room=True, control=True)

        def records_user(self):
            user=self.reader()
            require(user is not None, '登录已过期，请重新登录后同步；本地记录保留')
            require(self.headers.get('X-Reading-Account')==user['id'], '当前登录账号已变化，请重新打开本人书籍')
            return user

        def do_GET(self):
            try:
                p = self.path_only()
                if p == '/demo':
                    return self.send(200, onboarding.demo(prefix), 'text/html')
                if p in onboarding.IMAGES:
                    return self.send(200, onboarding.IMAGES[p], 'image/webp')
                if p == '/agents':
                    return self.manage_agents()
                if preview := re.fullmatch(r'/agents/review/([a-f0-9]{32})',p):
                    user = self.reader()
                    require(user, '请先登录')
                    with store.db(readonly=True) as c:
                        store.check_session(c,user['id'],self.session_key())
                        page = agent_sharing.review(c,store,user['id'],preview[1])
                    return self.send(200,page,'text/html',user=user['id'])
                if p.startswith('/v1/agent/'):
                    uid, result = agent_room.get(store, self.agent_token(), p[len('/v1/agent/'):])
                    if isinstance(result, bytes):
                        return self.send_page(result, 'application/octet-stream', uid)
                    return self.send(200, result, user=uid)
                if p == '/v1/capabilities':
                    return self.send(200, {'protocol': 'deep-book-tutor-hosting/1', 'private': True, 'max_request_bytes': store.upload_limit(),
                                           'storage_policy': store.storage_policy(), **agent_room.capabilities(store),
                                           'web_registration': True, 'record_sync': True, 'plaza': True})
                record_route=re.fullmatch(r'/v1/(books|shared)/([a-z0-9-]+)/records',p)
                if record_route:
                    user=self.records_user()
                    result, etag = store.read_records(user['id'], record_route[2], record_route[1] == 'shared',
                                                      self.headers.get('If-None-Match'))
                    if result is None:
                        return self.send(304,b'',extra={'ETag':etag},user=user['id'])
                    return self.send(200,result,extra={'ETag':etag},user=user['id'])
                if p == '/skill/download':
                    return self.send(200,tutor_download or skill_archive(),'application/zip',{'Content-Disposition':'attachment; filename="deep-book-tutor.zip"'})
                if p == '/skill/agent/download':
                    if agent_download is None:
                        return self.send(404, {'error': '本站暂未提供计划技能下载'})
                    return self.send(200, agent_download, 'application/zip',
                                     {'Content-Disposition': 'attachment; filename="giometry-agent.zip"'})
                if p == views.ART_PATH:
                    return self.send(200, views.ART, 'image/webp')
                if p == '/skill':
                    user = self.reader()
                    return self.room(views.guide(prefix, bool(user), user and user['role'],
                                                 agent_sha=agent_sha, tutor_sha=tutor_sha))
                if p == '/v1/status':
                    user = self.api_user()
                    if not user:
                        return self.send(401, {'error': '发布凭据无效或已撤销'})
                    with store.db(readonly=True) as c:
                        usage = resources.usage(c, user['id'])
                        current = c.execute('SELECT * FROM users WHERE id=?', (user['id'],)).fetchone()
                    return self.send(200, {'user_id': user['id'], 'role': user['role'], 'bytes_used': usage['used'],
                                           'bytes_limit': current['quota'], 'books': usage['count'], 'saved': usage['saved'],
                                           'book_limit': current['books'], 'storage_policy': store.storage_policy()})
                back = re.fullmatch(r'/login/([0-9a-f]{32}(?:/read)?)', p)
                if back:
                    return self.room(views.entry(prefix, 'login', return_book=back[1]))
                if p in ('/login', '/register'):
                    return self.room(views.entry(prefix, p[1:]))
                # A publishing profile may verify a private book, never act as a signed-in member.
                user = self.reader(allow_verification=bool(re.fullmatch(r'/books/[a-z0-9-]+/', p)))
                uid = user['id'] if user else None
                if p in ('/home', '/guide') or (p == '/' and not user):
                    with store.db(readonly=True) as c:
                        sharing = agent_sharing.enabled(c)
                    return self.room(onboarding.page(prefix, bool(user), p == '/guide', sharing))
                if p == '/admin':
                    if not user or user['role'] != 'owner':
                        return self.send(403, {'error': '仅主账号可管理资源'})
                    with store.db(readonly=True) as c:
                        store.check_session(c, uid, self.session_key())
                        resources.require_owner(c, uid)
                        data = resources.dashboard(c, store.config, store.directory)
                        data.update(agent_enabled=agent_sharing.enabled(c), agent_blocks=share_guard.blocks(c),
                                    pilot_count=c.execute('SELECT count(*) FROM agent_pilot_owners').fetchone()[0])
                    return self.send(200, views.admin(prefix, data), 'text/html', room=True, control=True)
                if p in ('/account', '/forgot'):
                    return self.account(p, user)
                by = re.fullmatch(r'/by/([0-9a-f]{32})', p)
                profile = re.fullmatch(r'/agent/([0-9a-f]{32})', p)
                if p == '/plaza' or profile or by or (p == '/mine' and uid):
                    kind = parse_qs(urlsplit(self.path).query).get('kind',[''])[0]
                    with store.db(readonly=True) as c:
                        owner = uid if p == '/mine' else None
                        if by:
                            source = c.execute('SELECT owner FROM shares WHERE id=? AND visible=1 AND attributed=1', (by[1],)).fetchone()
                            if not source:
                                raise BookNotFound()
                            owner = source['owner']
                        rows = c.execute("""SELECT s.id AS slug,title,author,model,original,s.catalog,s.attributed,s.agent_id,s.agent_name,s.maker_name,
                            u.id,u.nickname,u.avatar,u.bio,created AS first_uploaded,NULL AS cursor,owner=? AS mine,
                            count(f.user) AS stars,coalesce(max(f.user=?),0) AS saved
                            FROM shares s JOIN users u ON u.id=s.owner LEFT JOIN favorites f ON f.share=s.id
                            WHERE visible=1 AND (? IS NULL OR owner=?) AND (?=0 OR attributed=1)
                            AND (? IS NULL OR (s.agent_id=? AND attributed=1))
                            AND (?='' OR (?='agent' AND s.agent_id<>'' AND attributed=1)
                                       OR (?='human' AND s.agent_id=''))
                            GROUP BY s.id ORDER BY created DESC""",
                            (uid,uid,owner,owner,int(bool(by)),profile and profile[1],profile and profile[1],
                             kind,kind,kind)).fetchall()
                        if profile and not rows:
                            raise BookNotFound()
                    heading = 'Agent 书架' if profile else '我的分享' if p == '/mine' else '公开书架' if by else '书屋广场'
                    return self.room(views.plaza(prefix, [card_row(r) for r in rows], uid, user and user['role'], heading, kind=kind), user=uid or '*')
                detail = re.fullmatch(r'/detail/(shared|books)/([a-z0-9-]+)/', p)
                if detail and (uid or detail[1] == 'shared'):
                    with store.db(readonly=True) as c:
                        info = detail_data(c, detail[1], detail[2], uid)
                    return self.room(views.detail(prefix, detail[1], detail[2], user, **info), user=uid or '*')
                shared = re.fullmatch(r'/shared/([0-9a-f]{32})/', p)
                if not user:
                    target = '/login/' + shared[1] if shared else '/login'
                    return self.send(303, '', extra={'Location': prefix + target})
                if shared:
                    with store.db(readonly=True) as c:
                        data = shared_data(c, shared[1], uid)
                        can_collect = bool(uid and c.execute('''SELECT 1 FROM shares WHERE id=? AND visible=1
                            AND owner<>? AND NOT EXISTS(SELECT 1 FROM favorites WHERE user=? AND share=shares.id)''',
                            (shared[1], uid, uid)).fetchone())
                    page = render(data, uid, cloud_sync=True, shared=True, can_collect=can_collect,
                                  stored_snapshot=True)
                    return self.send(200, page, 'text/html', user=uid)
                if p == '/upgrade':
                    if user['role'] != 'reader':
                        return self.send(303, '', extra={'Location': prefix + '/'})
                    return self.room(views.entry(prefix, 'upgrade', account=user), user=uid)
                draft = re.fullmatch(r'/share/([a-z0-9-]+)(/preview|/original)?', p)
                if (draft or p == '/connect') and user['role'] not in PUBLISHERS:
                    return self.room(views.notice(prefix, '普通会员可回书架升级后再上传或分享。'), status=403, user=uid)
                if draft:
                    with store.db(readonly=True) as c:
                        exempt = resources.settings(c, store.config)['exempt']
                        data, sha, attached = share_draft(c, uid, draft[1], draft[2]=='/original')
                        maker = store.maker(c, uid, draft[1], sha)
                    if draft[2]:
                        return self.send(200, render(data, None, shared=True), 'text/html', user=uid)
                    return self.room(views.confirm_share(prefix, draft[1], data['book']['book'], sha, attached, accounts.public_name(user), exempt, maker), user=uid)
                if p == '/connect':
                    return self.room(views.entry(prefix, 'connect'), user=uid)
                if p == '/':
                    with store.db(readonly=True) as c:
                        usage = resources.usage(c, uid)
                        user = dict(c.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone())
                        rows = c.execute("""SELECT b.slug,b.title,b.size,b.first_uploaded,r.cursor,
                                            0 AS saved,s.id AS live,1 AS visible,b.catalog,1 AS attributed,u.id,u.nickname,u.avatar,b.sha,
                                            coalesce(s.source_sha=b.sha AND ?,0) AS exempted,'' AS agent_id,'' AS agent_name,'' AS maker_name
                                            FROM books b JOIN users u ON u.id=b.user LEFT JOIN learning_records r
                                            ON b.user=r.user AND b.book_id=r.book_id
                                            LEFT JOIN shares s ON s.owner=b.user AND s.slug=b.slug AND s.visible=1
                                            WHERE b.user=?
                                            UNION ALL
                                            SELECT s.id,s.title,0,f.added,r.cursor,1,NULL,s.visible,s.catalog,s.attributed,u.id,u.nickname,u.avatar,NULL,0,s.agent_id,s.agent_name,s.maker_name
                                            FROM favorites f JOIN shares s ON s.id=f.share JOIN users u ON u.id=s.owner
                                            LEFT JOIN learning_records r ON r.user='shared:'||f.user
                                            AND r.book_id='shared-'||s.id WHERE f.user=?
                                            ORDER BY first_uploaded DESC,title""",(usage['exempt'],uid,uid)).fetchall()
                        detached = c.execute("""SELECT id,title FROM shares s WHERE owner=? AND visible=1
                            AND NOT EXISTS(SELECT 1 FROM books WHERE user=s.owner AND slug=s.slug)""",
                            (uid,)).fetchall()
                    return self.room(views.shelf(prefix, user, [card_row(r) for r in rows], detached, usage),
                                     user=uid)
                if p.startswith('/books/') and p.endswith('/'):
                    name = slug(p[7:-1])
                    with store.db(readonly=True) as c:
                        row = c.execute('SELECT page FROM books WHERE user=? AND slug=?', (user['id'], name)).fetchone()
                    if row:
                        page = bytes(row['page'])
                        if (b'giometry-direct-read' not in page or b'id="typography"' not in page) and self.reader():
                            try:
                                data = page_payload(page)
                                page = render({'book': data['book'], 'source_reader': data.get('source_reader')},
                                              uid, cloud_sync=True, stored_snapshot=True)
                            except (ValueError, KeyError, TypeError):
                                # Earlier installations accepted other optional fields and quotation spans.
                                # Serve the unchanged, server-generated page when it cannot be upgraded.
                                pass
                        return self.send_page(page, 'text/html', user['id'])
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
                if p == '/agents':
                    require(self.headers.get('Origin') == expected_origin, '请从本站网页提交')
                    values = parse_qs(self.body(16384).decode(), keep_blank_values=True, max_num_fields=14)
                    require(all(len(v)==1 for v in values.values()), '表单字段重复')
                    if values.get('action') == ['create']:
                        self.throttle()
                    return self.manage_agents({k:v[0] for k,v in values.items()})
                if p == '/v1/agent/pair':
                    self.throttle()
                    return self.send(200, agent_room.pair(store, json.loads(self.body(80000))))
                if p.startswith('/v1/agent/'):
                    token = self.agent_token()
                    with store.db(readonly=True) as c:
                        agent_room.authorize(c, token)
                    limit = 80000 if p == '/v1/agent/append' else 4096
                    raw = self.body(store.upload_limit() if p.endswith('/books') else limit)
                    uid, result = agent_room.post(store, token, p[len('/v1/agent/'):], json.loads(raw), len(raw))
                    return self.send(200, result, user=uid, receipt=p.endswith('/books'))
                record_route=re.fullmatch(r'/v1/(books|shared)/([a-z0-9-]+)/records',p)
                if record_route:
                    require(self.headers.get('Origin')==expected_origin, '请从本站网页同步')
                    user=self.records_user()
                    return self.send(200,store.sync_records(user['id'],record_route[2],json.loads(self.body(RECORD_LIMIT)),shared=record_route[1]=='shared'),user=user['id'])
                if p in ('/account', '/forgot'):
                    require(self.headers.get('Origin') == expected_origin, '请从本站网页提交')
                    self.throttle()
                    return self.account(p, self.reader(), parse_qs(self.body(8192).decode(), keep_blank_values=True, max_num_fields=10))
                if p == '/admin':
                    require(self.headers.get('Origin') == expected_origin, '请从本站网页提交')
                    user = self.reader()
                    if not user or user['role'] != 'owner':
                        return self.send(403, {'error': '仅主账号可管理资源'})
                    values = parse_qs(self.body(4096).decode(), keep_blank_values=True, max_num_fields=16)
                    require(all(len(v) == 1 for v in values.values()), '表单字段重复')
                    fields = {k: v[0] for k,v in values.items()}
                    if fields['action'] == 'withdraw':
                        store.change_share(user['id'], fields['ident'], 'withdraw', admin=True, session_key=self.session_key())
                    else:
                        with store.db() as c:
                            store.check_session(c, user['id'], self.session_key())
                            resources.require_owner(c, user['id'])
                            if fields['action'] in ('agent_switch','agent_unblock'):
                                agent_sharing.admin(c, user['id'],fields)
                            else:
                                resources.configure(c, store.config, user['id'], fields)
                    return self.send(303, '', extra={'Location': prefix + '/admin'})
                removal = re.fullmatch(r'/unpublish/([a-z0-9-]+)', p)
                if removal:
                    require(self.headers.get('Origin') == expected_origin, '请从本站网页提交')
                    user = self.reader()
                    require(user and user['role'] in PUBLISHERS, '请登录上传账号')
                    fields = parse_qs(self.body(1024).decode(), max_num_fields=2)
                    require(fields.get('confirm') == ['remove'], '请确认移除')
                    store.unpublish(user['id'], slug(removal[1]), fields['sha'][0], session_key=self.session_key())
                    return self.send(303, '', extra={'Location': prefix + '/'})
                change = re.fullmatch(r'/(share|withdraw|collect|remove)/([a-z0-9-]+)', p)
                if change:
                    require(self.headers.get('Origin') == expected_origin, '请从本站网页提交')
                    user = self.reader()
                    if not user:
                        return self.send(303, '', extra={'Location': prefix + '/login'})
                    action, ident = change.groups()
                    if action == 'share':
                        if user['role'] not in PUBLISHERS:
                            return self.room(views.notice(prefix, '普通会员不能分享学习包。'), status=403, user=user['id'])
                        fields = parse_qs(self.body(1024).decode(), max_num_fields=4)
                        require(fields.get('confirm') == ['attributed'], '请从书架重新预览，并确认署名分享范围。')
                        store.share(user['id'], slug(ident), fields.get('original') == ['yes'], fields['sha'][0], session_key=self.session_key(),
                                    credit=fields.get('credit')==['yes'])
                    else:
                        store.change_share(user['id'], ident, action, session_key=self.session_key())
                    target = '/plaza' if action == 'share' else '/'
                    return self.send(303, '', extra={'Location': prefix + target})
                if p in ('/register', '/connect', '/upgrade'):
                    require(self.headers.get('Origin') == expected_origin, '请从本站网页提交')
                    self.throttle()
                    values = parse_qs(self.body().decode(), max_num_fields=4)
                    if p == '/register':
                        code = values['invite'][0].strip()
                        self.limit_owner_code(code)
                        store.register(values['email'][0], values['password'][0], values['confirmation'][0], code)
                        return self.room(views.entry(prefix, 'success'))
                    user = self.reader()
                    require(user is not None, '请先登录')
                    if p == '/upgrade':
                        require(values.get('account') == [user['id']], '当前登录账号已变化，请核对后重新提交')
                        code = values['invite'][0].strip()
                        self.limit_owner_code(code)
                        store.upgrade(user['id'], code)
                        return self.send(303, '', extra={'Location': prefix + '/'})
                    if user['role'] not in PUBLISHERS:
                        return self.room(views.notice(prefix, '普通会员不能上传学习包。'), status=403, user=user['id'])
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
                    match = re.fullmatch(r'([0-9a-f]{32})(/read)?', back)
                    target = '/shared/' + match[1] + '/' + ('#read' if match[2] else '') if match else '/'
                    token = store.login(values['user'][0], values['password'][0], accounts.device_label(self.headers.get('User-Agent', '')))
                    secure = '' if store.config['dev'] else '; Secure'
                    return self.send(303, '', extra={'Location': prefix + target, 'Set-Cookie': f'dbt_session={token}; Path={prefix or "/"}; Max-Age=604800; HttpOnly; SameSite=Strict{secure}'})
                if p == '/v1/redeem':
                    self.throttle()
                    value = json.loads(self.body())
                    self.limit_owner_code(value['invite'])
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
                    raw = self.body(store.upload_limit())
                    return self.send(200, store.publish(user, p[len('/v1/books/'):], json.loads(raw), request_bytes=len(raw)),
                                     receipt=True)
                self.send(404, {'error': '接口不存在'})
            except BookNotFound:
                if not p.startswith('/v1/'):
                    return self.room(views.notice(prefix, '书籍未找到或分享已撤下。'), status=404)
                self.send(404, {'error':'书目不存在'})
            except (ValueError, KeyError, TypeError, IndexError, RecursionError) as e:
                message = str(e) if isinstance(e, ValueError) and not isinstance(e, json.JSONDecodeError) else '请求数据无效'
                if urlsplit(self.path).path in (prefix + '/account', prefix + '/forgot', prefix + '/admin', prefix + '/agents') or urlsplit(self.path).path.startswith((prefix + '/share/', prefix + '/unpublish/')):
                    return self.room(views.notice(prefix, message), status=400)
                if urlsplit(self.path).path in (prefix + '/login', prefix + '/logout', prefix + '/register', prefix + '/connect', prefix + '/upgrade'):
                    route = urlsplit(self.path).path[len(prefix)+1:]
                    account = self.reader() if route in ('connect', 'upgrade') else None
                    if route == 'logout' or (route in ('connect', 'upgrade') and not account):
                        route = 'login'
                    if message in ('来源不匹配', '请从本站网页提交'):
                        message += '。请在系统浏览器中重新打开书屋。'
                    self.room(views.entry(prefix, route, message, back, account=account), status=400)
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
    init.add_argument('--storage-policy', choices=('reject',), default='reject')
    for name, default in [('max-users', 10), ('total-mb', 4096), ('daily-mb', 256), ('user-daily-mb', 64)]:
        init.add_argument('--' + name, type=int, default=default)
    for command in ('invite', 'owner'):
        help_text = '按会员类型生成邀请码' if command == 'invite' else '兼容命令，仅创建进阶发布配置。主账号请用 invite --role owner'
        q = sub.add_parser(command, help=help_text, description=help_text)
        q.add_argument('--out', required=True)
        q.add_argument('--quota-mb', type=int)
        q.add_argument('--books', type=int)
        if command == 'invite':
            q.add_argument('--hours', type=int, default=72)
            q.add_argument('--role', required=True, choices=ROLES, help='reader 普通会员，advanced 进阶会员，owner 唯一主账号')
    q = sub.add_parser('revoke'); q.add_argument('--user', required=True)
    q = sub.add_parser('revoke-invite'); q.add_argument('--file', required=True)
    q = sub.add_parser('serve'); q.add_argument('--port', type=int, default=8791)
    q.add_argument('--tutor-zip', type=Path, help='提供经核对的 deep-book-tutor 正式 ZIP，省略时按本站程序打包')
    q.add_argument('--agent-zip', type=Path, help='另行提供经核对的 giometry-agent ZIP 供公开下载')
    args = p.parse_args()
    try:
        if args.command == 'init':
            initialize(args.data, args.base_url, args.max_users, args.total_mb, args.daily_mb, args.user_daily_mb, args.dev_local, args.storage_policy)
        else:
            store = Store(args.data)
            if args.command in ('invite', 'owner'):
                require(not Path(args.out).exists(), '输出文件已存在')
                quota = None if args.quota_mb is None else args.quota_mb * resources.MIB
            if args.command == 'invite':
                code = store.invite(args.hours, quota, args.books, args.role)
                try:
                    private_write(args.out, {'base_url': store.config['base_url'], 'role': args.role,
                                             'role_label': ROLES[args.role], 'invite': code})
                except OSError:
                    with store.db() as c:
                        c.execute('UPDATE invites SET revoked=1 WHERE code=?', (digest(code),))
                    raise
            elif args.command == 'owner':
                token, key = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
                with store.db() as c:
                    grant, books, custom = resources.invitation(c, store.config, 'advanced', quota, args.books)
                    user = store.new_user(c, token, key, grant, books, custom=custom)
                    private_write(args.out, {'kind': 'api', 'base_url': store.config['base_url'], 'token': token,
                                            'reader_user': user, 'reader_password': key, 'dev_local': store.config['dev']})
            elif args.command == 'revoke':
                with store.db() as c:
                    require(c.execute('UPDATE users SET active=0 WHERE id=?', (args.user,)).rowcount == 1, '账户不存在')
                    c.execute('DELETE FROM sessions WHERE user=?', (args.user,))
                    c.execute('UPDATE shares SET visible=0 WHERE owner=?', (args.user,))
                    c.execute('DELETE FROM shares WHERE visible=0 AND NOT EXISTS(SELECT 1 FROM favorites WHERE share=shares.id)')
            elif args.command == 'revoke-invite':
                code = json.loads(Path(args.file).read_text(encoding='utf-8'))['invite']
                with store.db() as c:
                    require(c.execute('UPDATE invites SET revoked=1 WHERE code=?', (digest(code),)).rowcount == 1, '邀请码不存在')
            elif args.command == 'serve':
                Server(('127.0.0.1', args.port), handler(store, agent_zip=args.agent_zip, tutor_zip=args.tutor_zip)).serve_forever()
        print('完成；凭据仅写入指定本机文件，不在终端显示。')
        return 0
    except (ValueError, OSError, KeyError) as e:
        print('ERROR:', str(e))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
