"""Transactional storage accounting and owner-managed resource limits."""
import json
import shutil
import time

from hosting_common import MAX_REQUEST, require

MIB = 2**20
MATCH = """LEFT JOIN shares s ON s.owner=b.user AND s.slug=b.slug
           AND s.visible=1 AND s.source_sha=b.sha"""


def schema(c):
    # Existing personal limits are explicit grants. Never infer version identity from a slug.
    for table, column, definition in (
        ('users', 'custom', 'INTEGER NOT NULL DEFAULT 1'),
        ('invites', 'custom', 'INTEGER NOT NULL DEFAULT 1'),
        ('shares', 'source_sha', 'TEXT'),
    ):
        if not any(r['name'] == column for r in c.execute(f'PRAGMA table_info({table})')):
            c.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')
            if column == 'custom':
                c.execute(f"UPDATE {table} SET custom=0 WHERE role='reader'")
    c.execute('CREATE TABLE IF NOT EXISTS resource_settings(id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL)')
    c.execute('CREATE TABLE IF NOT EXISTS resource_log(at INTEGER, actor TEXT, detail TEXT)')


def overrides(c):
    row = c.execute('SELECT value FROM resource_settings WHERE id=1').fetchone()
    return json.loads(row[0]) if row else {}


def settings(c, config):
    total = config['total_bytes'] // MIB
    return dict(total_mb=total, max_users=config['max_users'], advanced_books=20,
                owner_mb=min(total, 500), owner_books=1000, reserve_mb=min(860, total // 4),
                upload_mb=MAX_REQUEST // MIB, daily_mb=config['daily_bytes'] // MIB,
                user_daily_mb=config['user_daily_bytes'] // MIB, exempt=1, revision=0) | overrides(c)


def limits(c, config):
    # Preserve byte precision of a deployment's original limits until explicitly configured.
    values = overrides(c)
    return {name: values[name + '_mb'] * MIB if name + '_mb' in values else config[name + '_bytes']
            for name in ('total', 'daily', 'user_daily')}


def defaults(cfg, role):
    if role == 'owner':
        return cfg['owner_mb'] * MIB, cfg['owner_books']
    if role == 'reader':
        return 0, 0
    return 0, cfg['advanced_books']


def invitation(c, config, role, quota=None, books=None):
    cfg = settings(c, config)
    if role != 'advanced' or (quota is None and books is None):
        return (*defaults(cfg, role), 0)
    quota = 0 if quota is None else quota
    books = cfg['advanced_books'] if books is None else books
    require(0 <= quota <= limits(c, config)['total'] and 1 <= books <= 1000, '邀请配额无效')
    return quota, books, 1


def usage(c, uid, *, attributed_only=False):
    enabled = overrides(c).get('exempt', 1)
    size, count, discount, saved = c.execute(f"""
        SELECT coalesce(sum(b.size),0),count(*),
               coalesce(sum(CASE WHEN s.id IS NOT NULL THEN b.size ELSE 0 END),0),count(s.id)
        FROM books b {MATCH} WHERE b.user=?""", (uid,)).fetchone()
    public_count = c.execute('''SELECT count(*) FROM shares WHERE owner=? AND visible=1
                                AND (?=0 OR attributed=1)''', (uid, attributed_only)).fetchone()[0]
    return dict(used=size-enabled*discount, count=count-enabled*saved, saved=enabled*saved,
                shared=public_count,
                favorites=c.execute('SELECT count(*) FROM favorites WHERE user=?', (uid,)).fetchone()[0],
                exempt=enabled)


def storage(c, config):
    cfg = settings(c, config)
    books, discounted = c.execute(f"""SELECT coalesce(sum(b.size),0),
        coalesce(sum(CASE WHEN s.id IS NOT NULL THEN b.size ELSE 0 END),0)
        FROM books b {MATCH}""").fetchone()
    snapshots, retained = c.execute("""SELECT coalesce(sum(size),0),
        coalesce(sum(CASE WHEN visible=0 THEN size ELSE 0 END),0) FROM shares""").fetchone()
    private = books - discounted * cfg['exempt']
    public = snapshots + books - private
    total = limits(c, config)['total']
    return dict(private=private, public=public, retained=retained,
                available=max(0, total - max(private, cfg['reserve_mb'] * MIB) - public))


def check_public(c, config, current):
    reserve = settings(c, config)['reserve_mb'] * MIB
    require(current['public'] + max(current['private'], reserve) <= limits(c, config)['total'],
            '书屋空间不足，公共空间已满，操作未完成。')


def check_upload(c, config, owner, before, previous):
    after = usage(c, owner['id'])
    total = limits(c, config)['total']
    current = storage(c, config)
    require(current['private'] + current['public'] <= max(total, previous['private'] + previous['public']),
            '托管空间总容量不足，未删除旧书')
    if current['public'] > previous['public']:
        # A re-upload may restore the exact version of a still-visible snapshot.
        check_public(c, config, current)
    require(after['count'] <= max(owner['books'], before['count']),
            '私人书籍数量达到上限，请先分享或移除书籍')
    if owner['quota']:
        require(after['used'] <= max(before['used'], owner['quota']), '个人存储额度不足，请先分享或移除书籍')
    if before['count'] > owner['books'] or (owner['quota'] and before['used'] > owner['quota']):
        require(after['count'] <= before['count'] and after['used'] <= before['used'], '个人额度已超限，请先分享或移除书籍')


def audit(c, actor, detail):
    c.execute('INSERT INTO resource_log VALUES(?,?,?)', (int(time.time()), actor, detail))


def dashboard(c, config, directory):
    cfg = settings(c, config)
    members = [dict(r) | usage(c, r['id'], attributed_only=True) for r in c.execute("""
        SELECT id,nickname,email,avatar,role,active,books,quota,custom FROM users ORDER BY role,id""")]
    shares = [dict(r) for r in c.execute("""
        SELECT s.id,s.title,CASE WHEN s.attributed THEN s.owner ELSE '' END AS owner,
               CASE WHEN s.attributed THEN u.nickname ELSE '匿名读者' END AS nickname,s.size,
               coalesce(b.size,0)*? AS original_size,
               (SELECT count(*) FROM favorites WHERE share=s.id) AS favorites
        FROM shares s JOIN users u ON s.owner=u.id
        LEFT JOIN books b ON b.user=s.owner AND b.slug=s.slug AND b.sha=s.source_sha
        WHERE s.visible=1 ORDER BY s.created DESC""", (cfg['exempt'],))]
    logs = [dict(r) for r in c.execute('SELECT * FROM resource_log ORDER BY rowid DESC LIMIT 100')]
    row = c.execute("SELECT bytes FROM traffic WHERE day=? AND user='*'",
                    (time.strftime('%Y-%m-%d', time.gmtime()),)).fetchone()
    stats = storage(c, config)
    stats.update(users=len(members), free=shutil.disk_usage(directory).free, traffic=row[0] if row else 0)
    return dict(settings=cfg, stats=stats, members=members, shares=shares, logs=logs)


def configure(c, config, actor, fields):
    def number(name, low=1, high=1048576):
        raw = fields.get(name, '')
        require(raw.isascii() and raw.isdecimal() and len(raw) <= 10 and low <= int(raw) <= high,
                f'{name} 需要填写 {low} 到 {high} 之间的整数')
        return int(raw)

    cfg = settings(c, config)
    require(number('revision', 0, 2147483647) == cfg['revision'], '配置已更新，请刷新后重新提交')
    action = fields['action']
    if action == 'settings':
        total = number('total_mb')
        updated = dict(total_mb=total, reserve_mb=number('reserve_mb', 0, total),
                       max_users=number('max_users', 1, 1000), advanced_books=number('advanced_books', 1, 1000),
                       owner_books=number('owner_books', 1, 1000), owner_mb=number('owner_mb', 1, total),
                       daily_mb=number('daily_mb'), user_daily_mb=number('user_daily_mb'),
                       upload_mb=number('upload_mb', 1, MAX_REQUEST // MIB), exempt=number('exempt', 0, 1))
        labels = dict(total_mb='全站 MiB', reserve_mb='私人预留 MiB', max_users='账号数',
                      advanced_books='进阶本数', owner_books='主账号本数', owner_mb='主账号 MiB',
                      daily_mb='每日 MiB', user_daily_mb='个人每日 MiB', upload_mb='单次上传 MiB', exempt='分享减免')
        changes = [f'{labels[k]} {cfg[k]} → {v}' for k,v in updated.items() if cfg[k] != v]
        cfg.update(updated)
        for table in ('users', 'invites'):
            for role in ('owner', 'advanced'):
                c.execute(f'UPDATE {table} SET quota=?,books=? WHERE custom=0 AND role=?',
                          (*defaults(cfg, role), role))
        detail = '调整全站配置 · ' + ('，'.join(changes) or '无变更')
    else:
        require(action in ('member', 'reset'), '操作无效')
        uid = fields['uid']
        row = c.execute("SELECT * FROM users WHERE id=? AND role IN ('owner','advanced')", (uid,)).fetchone()
        require(row, '此会员不可调整')
        custom = int(action == 'member')
        quota, books = defaults(cfg, row['role'])
        if custom:
            books = number('books', 1, 1000)
            quota = row['quota'] if fields['quota_mb'] == '' else number('quota_mb', 0, cfg['total_mb']) * MIB
        c.execute('UPDATE users SET quota=?,books=?,custom=? WHERE id=?', (quota, books, custom, uid))
        label = '独立额度' if custom else '恢复默认'
        detail = f"{label} · {uid} · {row['books']} → {books} 本，{row['quota']/MIB:g} → {quota/MIB:g} MiB"
    if action != 'settings':
        cfg = overrides(c)
    cfg['revision'] = cfg.get('revision', 0) + 1
    c.execute('INSERT OR REPLACE INTO resource_settings VALUES(1,?)', (json.dumps(cfg),))
    audit(c, actor, detail)


def require_owner(c, uid):
    require(c.execute("SELECT 1 FROM users WHERE id=? AND role='owner' AND active=1", (uid,)).fetchone(),
            '仅主账号可管理资源')
