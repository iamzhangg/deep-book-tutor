"""Plan-scoped private delivery. Agent credentials never represent web sessions."""
import hashlib
import json
import re
import secrets
import time

import agent_sharing as sharing
import resources
import tutor
from hosting_common import render, require, share_fields


def schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS room_agents(
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, created REAL NOT NULL,
        state TEXT NOT NULL, expires REAL NOT NULL, code TEXT UNIQUE, token TEXT UNIQUE,
        plan TEXT, device TEXT, original INTEGER, version INTEGER NOT NULL DEFAULT 1)""")
    c.execute("CREATE INDEX IF NOT EXISTS owned_agents ON room_agents(owner, plan)")
    c.execute("""CREATE TABLE IF NOT EXISTS agent_jobs(
        owner TEXT, plan TEXT, number INTEGER, source TEXT NOT NULL, lease TEXT, deadline REAL,
        agent TEXT, page_sha TEXT, revision TEXT, size INTEGER, submitted REAL,
        PRIMARY KEY(owner,plan,number))""")
    if not any(r['name'] == 'dynamic' for r in c.execute('PRAGMA table_info(room_agents)')):
        c.execute('ALTER TABLE room_agents ADD COLUMN dynamic TEXT')
    if not any(r['name'] == 'superseded' for r in c.execute('PRAGMA table_info(agent_jobs)')):
        c.execute('ALTER TABLE agent_jobs ADD COLUMN superseded INTEGER NOT NULL DEFAULT 0')
    c.execute("""CREATE TRIGGER IF NOT EXISTS agent_owner_deleted AFTER DELETE ON users BEGIN
        DELETE FROM agent_jobs WHERE owner=OLD.id;
        DELETE FROM room_agents WHERE owner=OLD.id;
        END""")
    c.execute("""CREATE TRIGGER IF NOT EXISTS agent_owner_reset AFTER UPDATE OF reader,active,email ON users
        WHEN NEW.active=0 OR NEW.reader IS NOT OLD.reader OR NEW.email IS NOT OLD.email BEGIN
        UPDATE room_agents SET state='revoked',code=NULL,token=NULL,version=version+1 WHERE owner=NEW.id;
        END""")


    c.execute("""CREATE TABLE IF NOT EXISTS agent_access(
        id INTEGER PRIMARY KEY, private INTEGER NOT NULL, dynamic INTEGER NOT NULL)""")
    if c.execute('INSERT OR IGNORE INTO agent_access VALUES(1,0,0)').rowcount:
        # No prior station-wide opt-in, including upgrades from the pilot.
        set_access(c, False, False)


def set_access(c, private, dynamic):
    require(private or not dynamic, '请先启用私人投递')
    c.execute('UPDATE agent_access SET private=?,dynamic=? WHERE id=1', (private, dynamic))
    if not private or not dynamic:
        c.execute("""UPDATE room_agents SET state='revoked',code=NULL,token=NULL,version=version+1
                     WHERE state!='revoked' AND (?=0 OR dynamic IS NOT NULL)""", (private,))
        c.execute("""UPDATE agent_jobs SET lease=NULL,deadline=NULL
                     WHERE agent IN (SELECT id FROM room_agents WHERE state='revoked')""")
    if not private and c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_pilot'").fetchone():
        c.execute('UPDATE agent_pilot SET enabled=0 WHERE id=1')


def access(c, dynamic=False):
    private, watch = c.execute('SELECT private,dynamic FROM agent_access WHERE id=1').fetchone()
    require(private and (not dynamic or watch), '本站已停用私人投递或动态书源')


def capabilities(store):
    with store.db(readonly=True) as c:
        private, watch = c.execute('SELECT private,dynamic FROM agent_access WHERE id=1').fetchone()
        return dict(agent_private=private, agent_dynamic=watch, agent_sharing=private)


def hashed(value):
    return hashlib.sha256(value.encode()).hexdigest()


def label(value, maximum):
    require(isinstance(value, str) and value.isprintable() and 0 < len(value.strip()) <= maximum,
            '名称为空、过长或含特殊控制字符')
    return value.strip()


def publisher(c, uid):
    owner = c.execute("SELECT * FROM users WHERE id=? AND active=1", (uid,)).fetchone()
    require(owner and owner['role'] in ('advanced', 'owner'), '需要有效的进阶会员或主账号')
    return owner


def capacity(c, config, owner):
    stats = resources.usage(c, owner['id'])
    space = resources.storage(c, config)
    available = (stats['count'] < owner['books'] and
                 (not owner['quota'] or stats['used'] < owner['quota']) and
                 space['private'] + space['public'] < resources.limits(c, config)['total'])
    return dict(count=stats['count'], books=owner['books'], bytes=stats['used'],
                quota=owner['quota'], available=available)


def state(row):
    if row['state'] != 'revoked' and row['expires'] <= time.time():
        return 'expired'
    return row['state']


def identity(plan, number):
    return f'ga-{plan}-{number}'


def job_state(saved, actual):
    if not saved:
        return 'waiting'
    if not actual:
        return 'removed'
    return 'uploaded' if saved == actual else 'changed'


def dashboard(store, uid, key, fields=None):
    code = message = ''
    with store.db(readonly=fields is None) as c:
        store.check_session(c, uid, key)
        owner = publisher(c, uid)
        if fields is not None:
            action = fields['action']
            now = time.time()
            if action == 'policy':
                message = sharing.configure(c, uid, fields)
            elif action in ('accept','reject'):
                require(action=='reject' or fields.get('confirm')=='yes', '请先预览并确认署名分享')
                message = sharing.review(c, store, uid, fields['key'], action)
            elif action == 'pause_all':
                c.execute("UPDATE room_agents SET state='paused',version=version+1 WHERE owner=? AND state='active'", (uid,))
                c.execute('UPDATE agent_jobs SET lease=NULL,deadline=NULL WHERE owner=? AND page_sha IS NULL', (uid,))
                message = '全部 Agent 已暂停，已分享作品仍保留'
            elif action == 'create':
                access(c)
                name = label(fields['name'], 32)
                count = c.execute("""SELECT count(*) FROM room_agents WHERE owner=?
                    AND state!='revoked' AND expires>?""", (uid, now)).fetchone()[0]
                require(count < 32, '请先撤销不用的设备授权')
                code = secrets.token_hex(12)
                c.execute("""INSERT INTO room_agents(id,owner,name,created,state,expires,code)
                             VALUES(?,?,?,?,'pairing',?,?)""",
                          (secrets.token_hex(16), uid, name, now, now+600, hashed(code)))
            else:
                row = c.execute('SELECT * FROM room_agents WHERE owner=? AND id=?',
                                (uid, fields['id'])).fetchone()
                require(row is not None, '未找到此授权')
                old = state(row)
                transitions = {('pending', 'approve'): 'active', ('active', 'pause'): 'paused',
                               ('paused', 'resume'): 'active'}
                new = 'revoked' if action == 'revoke' else transitions.get((old, action))
                require(new and old != 'revoked', '授权状态已变更，请刷新')
                expiry = now + 30*86400 if action == 'approve' else row['expires']
                c.execute("""UPDATE agent_jobs SET lease=NULL,deadline=NULL
                             WHERE agent=? AND page_sha IS NULL""", (row['id'],))
                c.execute("""UPDATE room_agents SET state=?,expires=?,version=version+1,code=NULL,
                             token=CASE WHEN ?='revoked' THEN NULL ELSE token END WHERE id=?""",
                          (new, expiry, new, row['id']))
                message = {'approve': '已启用私人投递', 'pause': '已暂停私人投递',
                           'resume': '已恢复私人投递', 'revoke': '授权已撤销'}[action]
        rows = []
        for row in c.execute("SELECT * FROM room_agents WHERE owner=? ORDER BY created DESC", (uid,)):
            items = []
            for job in c.execute("""SELECT j.number,j.source,j.page_sha,j.superseded,b.title,b.slug,b.sha,a.name AS maker
                    FROM agent_jobs j LEFT JOIN room_agents a ON j.agent=a.id LEFT JOIN books b ON b.user=j.owner
                    AND b.slug='ga-'||j.plan||'-'||j.number AND j.page_sha IS NOT NULL
                    WHERE j.owner=? AND j.plan=? ORDER BY j.number""", (uid, row['plan'])):
                op = sharing.latest(c, row['id'], job['number'])
                items.append(dict(maker=job['maker'] or '', decision=sharing.result(c, store, row, op, job['sha']), number=job['number'], sha=job['source'], title=job['title'] or '',
                                  slug=job['slug'] or '', superseded=bool(job['superseded']),
                                  status=job_state(job['page_sha'], job['sha'])))
            rows.append(dict(policy=sharing.policy(c, row), public_id=row['id'], id=row['id'], name=row['name'], state=state(row), expires=row['expires'],
                             plan=row['plan'] or '', count=len(items), original=bool(row['original']),
                             dynamic=json.loads(row['dynamic']) if row['dynamic'] else None,
                             uploaded=sum(i['status']!='waiting' for i in items), device=row['device'] or '',
                             created=row['created'], items=items))
        return dict(enabled=sharing.enabled(c, uid), role=owner['role'], rows=rows, usage=capacity(c, store.config, owner),
                    code=code, message=message, base_url=store.config['base_url'])


def check_sources(sources, maximum, allow_empty=False):
    require(isinstance(sources, list) and (allow_empty or sources) and len(sources) <= maximum
            and all(isinstance(s, str) and re.fullmatch('[a-f0-9]{64}', s) for s in sources)
            and len(set(sources)) == len(sources), '请核对来源指纹、重复项和授权书目上限')


def registered(c, uid, plan):
    return [r[0] for r in c.execute('SELECT source FROM agent_jobs WHERE owner=? AND plan=? ORDER BY number',
                                    (uid, plan))]


def insert_sources(c, uid, plan, sources, offset=0):
    c.executemany('INSERT INTO agent_jobs(owner,plan,number,source) VALUES(?,?,?,?)',
                  [(uid, plan, n, sha) for n, sha in enumerate(sources[offset:], offset+1)])


def pair(store, data):
    require(isinstance(data, dict), '配对请求无效')
    plan, sources, original = data['plan'], data['sources'], data['original']
    device = label(data['device'], 64)
    require(re.fullmatch('[a-f0-9]{32}', plan) and type(original) is bool,
            '计划或来源清单无效')
    dynamic = None
    if 'dynamic' in data:
        options = data['dynamic']
        require(isinstance(options, dict) and set(options) == {'scope', 'limit'}
                and type(options['limit']) is int and 1 <= options['limit'] <= 1000,
                '监听授权需要来源说明和 1 至 1000 本的累计上限')
        scope = label(options['scope'], 120)
        require('/' not in scope and '\\' not in scope, '请用文字描述监听范围，勿填写私人路径')
        dynamic = dict(scope=scope, limit=options['limit'])
    check_sources(sources, dynamic['limit'] if dynamic else 1000, bool(dynamic))
    code = data['code']
    require(re.fullmatch('[0-9a-f]{24}', code), '配对码无效')
    token = secrets.token_urlsafe(32)
    with store.db() as c:
        access(c, bool(dynamic))
        row = c.execute('SELECT * FROM room_agents WHERE code=?', (hashed(code),)).fetchone()
        require(row and state(row) == 'pairing', '配对码已失效，请回书屋重新创建')
        uid = row['owner']
        publisher(c, uid)
        owner_tag = hashed(uid + '/' + plan)
        require(data.get('owner_tag', owner_tag) == owner_tag, '更换设备时不能更换目标账号')
        prior = c.execute("SELECT * FROM room_agents WHERE owner=? AND plan=?", (uid, plan)).fetchall()
        if prior:
            require(all(state(r) in ('revoked','expired') for r in prior), '该计划已有授权，请先在书屋撤销')
            saved = registered(c, uid, plan)
            require((sources[:len(saved)] == saved if dynamic else sources == saved) and original == prior[0]['original']
                    and (json.loads(prior[0]['dynamic']) if prior[0]['dynamic'] else None) == dynamic,
                    '重配时不能修改已绑定书单、监听授权或原文范围')
            insert_sources(c, uid, plan, sources, len(saved))
            c.execute('UPDATE agent_jobs SET lease=NULL,deadline=NULL WHERE owner=? AND plan=?', (uid, plan))
        else:
            insert_sources(c, uid, plan, sources)
        c.execute("""UPDATE room_agents SET plan=?,device=?,original=?,dynamic=?,token=?,code=NULL,
                     state='pending',expires=? WHERE id=?""",
                  (plan, device, original, json.dumps(dynamic) if dynamic else None,
                   hashed(token), time.time()+86400, row['id']))
        return dict(token=token, agent_id=row['id'], plan=plan, state='pending',
                    name=row['name'], owner_tag=owner_tag, **({'dynamic': dynamic} if dynamic else {}))


def authorize(c, token, active=True):
    require(token and re.fullmatch(r'[A-Za-z0-9_-]{43}', token), '需要设备凭据')
    row = c.execute('SELECT * FROM room_agents WHERE token=?', (hashed(token),)).fetchone()
    require(row is not None, '设备凭据无效或已撤销')
    owner = publisher(c, row['owner'])
    if active:
        access(c, bool(row['dynamic']))
        require(state(row) == 'active', '计划未启用、已暂停或已过期')
    return row, owner


def job(c, row, n):
    item = c.execute('SELECT * FROM agent_jobs WHERE owner=? AND plan=? AND number=?',
                     (row['owner'], row['plan'], n)).fetchone()
    require(item is not None, '不在授权书单内')
    return item


def receipt(c, store, item, page=False):
    name = identity(item['plan'], item['number'])
    current = c.execute('SELECT sha FROM books WHERE user=? AND slug=?',
                        (item['owner'], name)).fetchone()
    status = job_state(item['page_sha'], current and current['sha'])
    if page:
        require(status == 'uploaded', '原投递版本已变化或不存在，不能回读')
        return c.execute('SELECT page FROM books WHERE user=? AND slug=?',
                         (item['owner'], name)).fetchone()[0]
    if status == 'waiting':
        return dict(state=status)
    return dict(state=status, url=store.config['base_url']+'books/'+name+'/', book_id=name,
                sha256=item['page_sha'], revision=item['revision'], source_sha256=item['source'],
                bytes=item['size'])


def get(store, token, path):
    with store.db(readonly=True) as c:
        row, owner = authorize(c, token, active=path != 'status')
        if path == 'status':
            total, uploaded = c.execute("""SELECT count(*),count(page_sha) FROM agent_jobs
                                           WHERE owner=? AND plan=?""", (row['owner'], row['plan'])).fetchone()
            result = dict(agent_id=row['id'], plan=row['plan'], name=row['name'], state=state(row),
                          original=bool(row['original']), count=total,
                          expires=row['expires'], version=row['version'])
            if row['dynamic']:
                result['dynamic'] = json.loads(row['dynamic'])
            if result['state'] == 'active':
                result.update(policy=sharing.policy(c, row, public=True), uploaded=uploaded, capacity=capacity(c, store.config, owner))
        elif match := re.fullmatch(r'jobs/([1-9][0-9]{0,3})/decision', path):
            result = sharing.decision(c, store, row, job(c,row,int(match[1])))
        else:
            match = re.fullmatch(r'jobs/([1-9][0-9]{0,3})(/page)?', path)
            require(match, '接口不存在')
            result = receipt(c, store, job(c, row, int(match[1])), bool(match[2]))
        return owner['id'], result


def post(store, token, path, data, size):
    if path == 'append' or (match := re.fullmatch(r'jobs/([1-9][0-9]{0,3})/supersede', path)):
        with store.db() as c:
            row, owner = authorize(c, token)
            require(row['dynamic'] and isinstance(data, dict) and type(data.get('version')) is int
                    and data['version'] == row['version'], '未授权监听或授权版本已变化')
            uid, plan = row['owner'], row['plan']
            if path == 'append':
                require(set(data) == {'version', 'sources'} and size <= 80000, '追加书单参数无效')
                sources = data['sources']
                check_sources(sources, json.loads(row['dynamic'])['limit'], allow_empty=True)
                prior = registered(c, uid, plan)
                require(sources[:len(prior)] == prior, '仅可追加，不能删改或重排已登记书目')
                insert_sources(c, uid, plan, sources, len(prior))
                return uid, dict(count=len(sources), version=row['version'])
            require(set(data) == {'version'}, '修订参数无效')
            n = int(match[1])
            item = job(c, row, n)
            if not item['superseded']:
                c.execute('UPDATE agent_jobs SET superseded=1 WHERE owner=? AND plan=? AND number=?',
                          (uid, plan, n))
                sharing.invalidate(c, uid, identity(plan, n), reason='监听来源已有修订，旧版审核已失效')
            return uid, dict(state='superseded', number=n, version=row['version'])
    if match := re.fullmatch(r'jobs/([1-9][0-9]{0,3})/(renew|share-claim|decision)', path):
        require(isinstance(data, dict) and size <= 4096, '操作请求无效')
        with store.db() as c:
            row, owner = authorize(c, token)
            item = job(c, row, int(match[1]))
            if match[2] == 'renew':
                return owner['id'], sharing.renew(c,row,item,token,data)
            return owner['id'], sharing.process(c,store,row,item,token,match[2],data)
    match = re.fullmatch(r'jobs/([1-9][0-9]{0,3})/(claim|books)', path)
    require(match and isinstance(data, dict), '投递请求无效')
    n = int(match[1])
    if match[2] == 'books':
        with store.db(readonly=True) as c:
            row, owner = authorize(c, token)
            item = job(c, row, n)
            package = data['package']
            name = identity(row['plan'], n)
            meta = package['book']['book']
            require(meta['id']==name and meta['source_sha256']==item['source'], '书籍与授权来源不一致')
            require(bool(row['original']) == (package.get('source_reader') is not None),
                    '与批准的原文范围不一致')
            book = package['book']
            filtered = share_fields(book)
            # Check citations are private production metadata, never a public field.
            for lesson, clean in zip(book['lessons'], filtered['lessons']):
                check = lesson.get('check')
                if isinstance(check, dict) and 'source_spans' in check:
                    tutor.validate_spans(check)
                    clean['check']['source_spans'] = share_fields(check['source_spans'], 'source_spans')
            require(filtered == book,
                    '学习包含非阅读字段，请移除私人数据')
            if row['original']:
                reader = package['source_reader']
                require(isinstance(reader, dict) and reader and all(
                    share_fields(unit, 'unit') == unit for unit in reader.values()),
                    '原文不能含附加数据')
        page = render(package, owner['id'], cloud_sync=True)
        sha = hashlib.sha256(page).hexdigest()
        revision = tutor.revision(package['book'])
    with store.db() as c:
        row, owner = authorize(c, token)
        item = job(c, row, n)
        # Independent sharing changes do not invalidate a private handoff. Pause and
        # revocation clear outstanding leases or invalidate the credential itself.
        expected = row['version'] if match[2]=='claim' else item['claim_version'] or row['version']
        require(type(data['version']) is int and expected==data['version'], '授权版本已变化')
        now = time.time()
        keys = (owner['id'], row['plan'], n)
        if match[2] == 'claim':
            require(not item['page_sha'], '该书已投递，请先核对回执')
            require(capacity(c, store.config, owner)['available'], '私人额度已满，请先处理空间')
            lease = secrets.token_urlsafe(32)
            c.execute("""UPDATE agent_jobs SET lease=?,deadline=?,agent=?,seq=seq+1,claim_version=?
                         WHERE owner=? AND plan=? AND number=?""", (hashed(lease), now+300, row['id'], row['version'], *keys))
            return owner['id'], dict(lease=lease, version=row['version'], seq=item['seq']+1, expires=now+300)
        require(item['agent']==row['id'] and isinstance(data['lease'], str)
                and item['lease']==hashed(data['lease']), '本次投递已被替代')
        if item['page_sha']:
            require(item['page_sha']==sha, '相同任务的内容不一致，未覆盖')
            return owner['id'], receipt(c, store, item)
        require(item['deadline'] > now, '投递授权已超时，请重新领取')
        require(not c.execute('SELECT 1 FROM books WHERE user=? AND (slug=? OR book_id=?)',
                              (owner['id'], name, name)).fetchone(), '已有同路径或同标识的书籍，未覆盖')
        store.write_private(c, owner, name, package, page, sha, size)
        c.execute("""UPDATE agent_jobs SET page_sha=?,revision=?,size=?,submitted=?
                     WHERE owner=? AND plan=? AND number=?""", (sha, revision, len(page), now, *keys))
        return owner['id'], receipt(c, store, job(c, row, n))

