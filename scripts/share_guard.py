"""Owner-scoped work identities and moderation history, independent of snapshot retention."""
import hashlib
import json
import re
import secrets
import time
import unicodedata

from hosting_common import page_payload, require


def schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS work_keys(
        owner TEXT, fingerprint TEXT, work TEXT NOT NULL, PRIMARY KEY(owner,fingerprint))""")
    c.execute("""CREATE TABLE IF NOT EXISTS work_events(
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, work TEXT, state TEXT NOT NULL,
        title TEXT, created INTEGER NOT NULL)""")
    c.execute("CREATE INDEX IF NOT EXISTS work_history ON work_events(owner,work,state)")
    # Never depend on an uncollected snapshot surviving the withdrawal transaction.
    for action, condition in (('DELETE', ''), ('UPDATE OF visible', 'WHEN NEW.visible=0')):
        c.execute(f"""CREATE TRIGGER IF NOT EXISTS work_on_{action.split()[0]} AFTER {action}
            ON shares {condition} BEGIN
            UPDATE work_events SET state='withdrawn' WHERE id=OLD.id AND state='live';
            END""")
    c.execute("""CREATE TRIGGER IF NOT EXISTS work_owner_deleted AFTER DELETE ON users BEGIN
        DELETE FROM work_keys WHERE owner=OLD.id;
        DELETE FROM work_events WHERE owner=OLD.id;
        END""")
    for row in c.execute("""SELECT id,owner,title,data,visible FROM shares s WHERE NOT EXISTS
                            (SELECT 1 FROM work_events WHERE id=s.id)"""):
        _legacy(c, *row)


def _keys(book):
    # Snapshot IDs, presentation metadata, locators and private authoring fields
    # may differ across deliveries. Compare the actual teaching text instead.
    keys = set()
    source = book.get('book', {}).get('source_sha256')
    if isinstance(source, str) and re.fullmatch('[0-9a-f]{64}', source):
        keys.add('source/' + source)
    parts = []
    for lesson in book.get('lessons', []):
        parts.extend((lesson.get('question'), lesson.get('takeaway')))
        for item in lesson.get('sections', []) + lesson.get('examples', []):
            parts.extend(item.get('paragraphs', []))
        parts.extend(lesson.get('boundaries', []))
        check = lesson.get('check') or {}
        parts.extend(check.get(k) for k in ('question', 'hint', 'answer'))
    text = ''.join(p for p in parts if isinstance(p, str))
    text = ''.join(unicodedata.normalize('NFKC', text).casefold().split())
    if text:
        keys.add('teaching/' + hashlib.sha256(text.encode()).hexdigest())
    return keys


def _matches(c, owner, keys):
    return {row[0] for key in keys for row in c.execute(
        'SELECT work FROM work_keys WHERE owner=? AND fingerprint=?', (owner, key))}


def _remember(c, owner, keys):
    require(keys, '无法核对作品版本，请先复核')
    known = _matches(c, owner, keys)
    work = known.pop() if known else secrets.token_hex(16)
    # A revision can connect two previously independent sets of evidence.
    for prior in known:
        for table in ('work_keys', 'work_events'):
            c.execute(f'UPDATE {table} SET work=? WHERE owner=? AND work=?', (work, owner, prior))
    c.executemany('INSERT OR IGNORE INTO work_keys VALUES(?,?,?)', ((owner, k, work) for k in keys))
    return work


def link(c, owner, old_page, book):
    """Called only for an actual revision of an existing private book."""
    old = page_payload(old_page)['book']
    _remember(c, owner, _keys(old) | _keys(book))


def _legacy(c, ident, owner, title, raw, visible):
    try:
        keys = _keys(json.loads(raw)['book'])
    except (ValueError, TypeError, KeyError, AttributeError):
        keys = set()
    work = _remember(c, owner, keys) if keys else None
    # Retained pre-upgrade withdrawals have no reliable record of the actor.
    # Require an administrator to review them before allowing a fresh post.
    state = 'live' if visible else 'admin'
    c.execute('INSERT INTO work_events VALUES(?,?,?,?,?,?)',
              (ident, owner, work, state, title, time.time_ns()))


def check(c, owner, book, automatic=False):
    keys = _keys(book)
    require(keys, '作品版本不明，请先复核')
    unknown = {r[0] for r in c.execute(
        'SELECT state FROM work_events WHERE owner=? AND work IS NULL', (owner,))}
    require('admin' not in unknown, '历史下架作品无法核实，请联系管理员复核')
    require(not automatic or not unknown - {'cleared'}, '历史作品无法核实，请改为人工复核')
    for work in _matches(c, owner, keys):
        states = {r[0] for r in c.execute(
            'SELECT state FROM work_events WHERE owner=? AND work=?', (owner, work))}
        require('admin' not in states, '该作品已由管理员下架，禁止再次分享')
        if automatic:
            require('live' not in states, '已有相同作品在架，不能自动重复分享')
            require(not states.intersection(('withdrawn', 'rejected')), '该作品曾被拒绝或撤下，不能自动分享')


def published(c, owner, book, ident):
    work = _remember(c, owner, _keys(book))
    c.execute("INSERT INTO work_events VALUES(?,?,?,'live',?,?)",
              (ident, owner, work, book['book']['title'], time.time_ns()))


def reject(c, owner, book):
    work = _remember(c, owner, _keys(book))
    c.execute("INSERT INTO work_events VALUES(?,?,?,'rejected',NULL,?)",
              (secrets.token_hex(16), owner, work, time.time_ns()))


def withdraw(c, ident, admin=False):
    if not c.execute('SELECT 1 FROM work_events WHERE id=?', (ident,)).fetchone():
        row = c.execute('SELECT id,owner,title,data FROM shares WHERE id=?', (ident,)).fetchone()
        require(row, '未找到分享记录')
        _legacy(c, *row, visible=True)  # This transaction knows who is withdrawing it.
    # A delayed owner action must never downgrade an administrator's hold.
    c.execute("UPDATE work_events SET state=? WHERE id=? AND state IN ('live','withdrawn')",
              ('admin' if admin else 'withdrawn', ident))


def blocks(c):
    return [dict(id=ident, title=title or '历史作品') for ident, title in c.execute(
        "SELECT id,title FROM work_events WHERE state='admin' ORDER BY created DESC")]


def unblock(c, ident):
    require(c.execute("UPDATE work_events SET state='cleared' WHERE id=? AND state='admin'",
                      (ident,)).rowcount, '禁发记录已变化，请刷新')
