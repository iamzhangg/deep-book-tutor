"""Version-bound consent, review and delivery of immutable plaza snapshots."""
import hashlib
import hmac
import json
import re
import time

import agent_room as room
import share_guard
import resources
from hosting_common import require, render, share_evidence


MODES = ('never', 'review', 'auto', 'conditional', 'autonomous')


def schema(c):
    share_guard.schema(c)
    for name in ('agent_id', 'agent_name', 'maker_name'):
        if not any(r['name'] == name for r in c.execute('PRAGMA table_info(shares)')):
            c.execute(f"ALTER TABLE shares ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
    c.execute('CREATE TABLE IF NOT EXISTS agent_pilot(id INTEGER PRIMARY KEY,enabled INTEGER NOT NULL)')
    c.execute('INSERT OR IGNORE INTO agent_pilot VALUES(1,0)')
    # Keep the restriction after account deletion. An empty table means site-wide.
    c.execute('CREATE TABLE IF NOT EXISTS agent_pilot_owners(owner TEXT PRIMARY KEY)')
    c.execute('''CREATE TABLE IF NOT EXISTS agent_rules(
        agent TEXT PRIMARY KEY, rules TEXT NOT NULL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS agent_operations(
        key TEXT PRIMARY KEY, agent TEXT NOT NULL, number INTEGER NOT NULL, version INTEGER NOT NULL,
        page_sha TEXT NOT NULL, seq INTEGER NOT NULL, deadline REAL NOT NULL, request TEXT,
        state TEXT, reason TEXT, expires REAL, share_id TEXT, created REAL NOT NULL)''')
    c.execute('CREATE INDEX IF NOT EXISTS operation_job ON agent_operations(agent,number,seq)')
    c.execute('''CREATE TABLE IF NOT EXISTS agent_renewals(
        agent TEXT, number INTEGER, request TEXT, target TEXT, seq INTEGER, deadline REAL,
        PRIMARY KEY(agent,request))''')
    c.execute('''CREATE TRIGGER IF NOT EXISTS purge_agent_data AFTER DELETE ON room_agents BEGIN
        DELETE FROM agent_operations WHERE agent=OLD.id;
        DELETE FROM agent_renewals WHERE agent=OLD.id;
        DELETE FROM agent_rules WHERE agent=OLD.id;
        END''')
    if not any(r['name'] == 'seq' for r in c.execute('PRAGMA table_info(agent_jobs)')):
        c.execute('ALTER TABLE agent_jobs ADD COLUMN seq INTEGER NOT NULL DEFAULT 0')
    if not any(r['name'] == 'claim_version' for r in c.execute('PRAGMA table_info(agent_jobs)')):
        c.execute('ALTER TABLE agent_jobs ADD COLUMN claim_version INTEGER')


def enabled(c, owner=None):
    if not c.execute('SELECT enabled FROM agent_pilot WHERE id=1').fetchone()[0]:
        return False
    return owner is None or bool(c.execute('''SELECT NOT EXISTS(SELECT 1 FROM agent_pilot_owners)
        OR EXISTS(SELECT 1 FROM agent_pilot_owners WHERE owner=?)''', (owner,)).fetchone()[0])


def policy(c, row, public=False):
    saved = c.execute('SELECT rules FROM agent_rules WHERE agent=?', (row['id'],)).fetchone()
    rules = json.loads(saved[0]) if saved else dict(mode='never', live=False, allowed=[],
                                                   limit=1, fallback=False, basis='')
    if public:
        rules.pop('basis')
    return dict(rules, enabled=enabled(c, row['owner']), version=row['version'])


def admin(c, user, fields):
    resources.require_owner(c, user)
    if fields['action'] == 'agent_switch':
        require(fields['enabled'] in ('yes', 'no'), '开关无效')
        on = fields['enabled'] == 'yes'
        if on:
            room.access(c)
        if on != enabled(c):
            c.execute('UPDATE agent_pilot SET enabled=? WHERE id=1', (on,))
            for record in c.execute('''SELECT agent,rules FROM agent_rules
                    JOIN room_agents a ON a.id=agent
                    WHERE NOT EXISTS(SELECT 1 FROM agent_pilot_owners)
                       OR a.owner IN (SELECT owner FROM agent_pilot_owners)'''):
                if json.loads(record['rules'])['live']:
                    c.execute("UPDATE room_agents SET version=version+1 WHERE id=? AND state='active'",
                              (record['agent'],))
            resources.audit(c, user, '启用 Agent 自动分享' if on else '暂停 Agent 自动分享')
    else:
        require(fields['action'] == 'agent_unblock', '操作无效')
        share_guard.unblock(c, fields['ident'])
        resources.audit(c, user, '解除禁发 · ' + fields['ident'])


def parse_allowed(value, count):
    items = set()
    for part in value.replace('，', ',').split(','):
        match = re.fullmatch(r'([1-9]\d{0,3})(?:\s*-\s*([1-9]\d{0,3}))?', part.strip())
        require(match, '请填写允许的书目序号，例如 1,3-5')
        start, end = int(match[1]), int(match[2] or match[1])
        require(start <= end <= count, '书目序号超出本计划')
        items.update(range(start, end+1))
    return sorted(items)


def configure(c, uid, fields):
    row = c.execute('SELECT * FROM room_agents WHERE owner=? AND id=?', (uid, fields['id'])).fetchone()
    require(row and room.state(row) == 'active' and row['version'] == int(fields['version']),
            '计划已停用或设置有变，请刷新')
    mode = fields['mode']
    require(mode in MODES, '分享方式无效')
    rules = dict(mode=mode, allowed=[], limit=1, live=False, fallback=False, basis='')
    if mode != 'never':
        require(fields.get('confirm') == 'yes', '请核对授权范围并确认分享依据')
        total = c.execute('SELECT count(*) FROM agent_jobs WHERE owner=? AND plan=?',
                          (uid, row['plan'])).fetchone()[0]
        rules.update(allowed=parse_allowed(fields['allowed'], total), limit=int(fields['limit']),
                     basis=room.label(fields['basis'], 120), live=mode != 'review' and fields.get('live') == 'yes',
                     fallback=mode in ('conditional','autonomous') and fields.get('fallback') == 'yes')
        require(1 <= rules['limit'] <= 1000, '每日上限需为 1 至 1000')
    c.execute('INSERT OR REPLACE INTO agent_rules VALUES(?,?)', (row['id'], json.dumps(rules)))
    c.execute('UPDATE room_agents SET version=version+1 WHERE id=?', (row['id'],))
    return '分享规则已更新，历史作品不自动重新分享'


def latest(c, agent, n):
    return c.execute('''SELECT * FROM agent_operations WHERE agent=? AND number=? AND state IS NOT NULL
                        ORDER BY seq DESC LIMIT 1''', (agent, n)).fetchone()


def result(c, store, row, op, current):
    if not op:
        return dict(state='none', reason='')
    state = op['state']
    reason = op['reason']
    if state == 'shared' and not c.execute('SELECT 1 FROM shares WHERE id=? AND visible=1',
                                          (op['share_id'],)).fetchone():
        state, reason = 'withdrawn', '分享已撤下'
    if state == 'review':
        if op['expires'] <= time.time():
            state, reason = 'expired', '审核已过期'
        elif (row['version'] != op['version'] or room.state(row) != 'active'
              or current != op['page_sha']):
            state, reason = 'stale', '授权或私人版已变化，原审核已失效'
    obj = dict(state=state, reason=reason, key=op['key'], version=op['version'],
               sha256=op['page_sha'], expires=op['expires'])
    if state == 'shared':
        obj.update(share_id=op['share_id'], url=store.config['base_url']+'shared/'+op['share_id']+'/')
    return obj


def invalidate(c, uid, name, reason='私人版本曾变更或移除'):
    # A later byte-for-byte restore must not revive a superseded approval or claim.
    match = re.fullmatch(r'ga-([0-9a-f]{32})-([1-9][0-9]{0,3})', name)
    if match:
        c.execute('''UPDATE agent_operations SET deadline=0, state='stale', reason=?
                     WHERE number=? AND (state IS NULL OR state='review') AND agent IN
                     (SELECT id FROM room_agents WHERE owner=? AND plan=?)''', (reason,int(match[2]),uid,match[1]))


def current_sha(c, row, n):
    entry = c.execute('SELECT sha FROM books WHERE user=? AND slug=?',
                      (row['owner'], room.identity(row['plan'], n))).fetchone()
    return entry and entry[0]


def decision(c, store, row, item):
    n = item['number']
    current = current_sha(c, row, n)
    obj = result(c, store, row, latest(c, row['id'], n), current)
    if current and current == item['page_sha']:
        data, _, _ = store.draft(c, row['owner'], room.identity(row['plan'], n))
        try:
            share_guard.check(c, row['owner'], data['book'], automatic=True)
            obj['duplicate'] = False
        except ValueError:
            obj['duplicate'] = True
    return obj


def review(c, store, uid, key, action='preview'):
    op = c.execute('SELECT * FROM agent_operations WHERE key=?', (key,)).fetchone()
    row = op and c.execute('SELECT * FROM room_agents WHERE id=? AND owner=?', (op['agent'], uid)).fetchone()
    require(row and op['state']=='review' and latest(c, row['id'], op['number'])['key']==key,
            '未找到待审核作品')
    n = op['number']
    require(result(c, store, row, op, current_sha(c, row, n))['state']=='review', '审核已失效，请重新核对')
    name = room.identity(row['plan'], n)
    data, _, _ = store.draft(c, uid, name, False, op['page_sha'])
    if action == 'preview':
        return render(data, None, shared=True)
    if action == 'reject':
        share_guard.reject(c, uid, data['book'])
        c.execute("UPDATE agent_operations SET state='rejected',reason='会员已拒绝' WHERE key=?", (key,))
        return '已拒绝，保留私人版'
    require(action == 'accept', '审核操作无效')
    share_guard.check(c, uid, data['book'], automatic=True)
    ident = store.snapshot(c, uid, name, False, op['page_sha'], credit=True)
    c.execute("UPDATE agent_operations SET state='shared',share_id=?,reason='会员已确认' WHERE key=?", (ident,key))
    return '已由会员确认分享'


def ticket(token, target, seq):
    return hmac.new(token.encode(), f'{target}/{seq}'.encode(), hashlib.sha256).hexdigest()


def renew(c, row, item, token, data):
    """Each renewal has a distinct request ID. A replay never extends its deadline."""
    n = item['number']
    request = data['request']
    require(re.fullmatch('[a-f0-9]{32}', request) and type(data['seq']) is int, '续租参数无效')
    require(data['version'] == item['claim_version'] and item['agent']==row['id'] and not item['page_sha'],
            '授权已变化或投递已完成')
    target = room.hashed(data['lease'])
    prior = c.execute('SELECT * FROM agent_renewals WHERE agent=? AND request=?', (row['id'], request)).fetchone()
    if prior:
        require(prior['number']==n and prior['target']==target and prior['seq']==data['seq']+1,
                '续租请求与原操作不符')
        seq, deadline = prior['seq'], prior['deadline']
        require(item['seq']==seq and item['deadline']==deadline and deadline>time.time(), '续租已失效')
    else:
        require(item['lease']==target and item['seq']==data['seq'] and item['deadline']>time.time(),
                '领取已过期或被替代')
        seq, deadline = item['seq']+1, time.time()+300
        c.execute('INSERT INTO agent_renewals VALUES(?,?,?,?,?,?)',
                  (row['id'],n,request,target,seq,deadline))
        c.execute('UPDATE agent_jobs SET lease=?,seq=?,deadline=? WHERE owner=? AND plan=? AND number=?',
                  (room.hashed(ticket(token, request, seq)),seq,deadline,row['owner'],row['plan'],n))
    return dict(lease=ticket(token,request,seq), version=item['claim_version'], seq=seq, expires=deadline)


def process(c, store, row, item, token, action, data):
    n, agent, uid = item['number'], row['id'], row['owner']
    key, sha = data['key'], data['sha256']
    require(re.fullmatch('[a-f0-9]{32}', key) and type(data['version']) is int, '操作编号无效')
    op = c.execute('SELECT * FROM agent_operations WHERE key=?', (key,)).fetchone()
    current = current_sha(c, row, n)
    if op:
        require((op['agent'],op['number'],op['version'],op['page_sha'])==(agent,n,data['version'],sha),
                '操作键与原请求不符')
    if action == 'decision':
        digest = room.hashed(json.dumps(data, sort_keys=True, separators=(',',':')))
        require(op, '请先领取分享任务')
        if op['state']:
            require(op['request']==digest, '同一操作不能更换内容')
            return result(c, store, row, op, current)
    require(not item['superseded'], '监听来源已有修订，不再受理旧版分享')
    rules = policy(c, row)
    require(data['version']==row['version'] and rules['mode']!='never', '未授权或规则已变化')
    require(sha and sha==item['page_sha']==current, '私人版本已变化，不能分享')
    now = time.time()
    last = latest(c, agent, n)
    if last:
        previous = result(c, store, row, last, current)
        require(previous['state'] not in ('review','shared','rejected','withdrawn'), '此作品已有审核或处理结果')
    seq = c.execute('SELECT coalesce(max(seq),0) FROM agent_operations WHERE agent=? AND number=?',
                    (agent,n)).fetchone()[0]
    if action == 'share-claim':
        require(set(data)=={'key','version','sha256'}, '领取参数无效')
        if not op:
            seq += 1
            deadline = now+300
            c.execute('''INSERT INTO agent_operations(key,agent,number,version,page_sha,seq,deadline,created)
                         VALUES(?,?,?,?,?,?,?,?)''', (key,agent,n,row['version'],sha,seq,deadline,now))
        else:
            deadline = op['deadline']
            require(not op['state'] and op['seq']==seq and now<deadline, '原领取已失效')
        return dict(lease=ticket(token,key,seq), seq=seq, expires=deadline)
    require(set(data)=={'version','key','sha256','lease','seq','verdict','reason'}, '决定参数无效')
    require(type(data['seq']) is int and op['seq']==seq==data['seq'] and now<op['deadline']
            and data['lease']==ticket(token,key,seq), '分享任务已失效')
    verdict = data['verdict']
    require(verdict in ('share','review','private','uncertain'), '决定无效')
    reason = room.label(data['reason'],160)
    state, ident, expiry = 'private', None, None
    name = room.identity(row['plan'], n)
    if n not in rules['allowed']:
        reason = '不在批准书单中'
    elif rules['mode'] == 'conditional' and row['original']:
        reason = '私人版附有全文，不满足此计划的分享条件'
    elif verdict == 'private':
        pass
    elif verdict == 'uncertain' and not rules['fallback'] and rules['mode']!='review':
        reason = '证据不足，保留私人版'
    else:
        draft, _, _ = store.draft(c, uid, name, False, sha)
        try:
            share_guard.check(c, uid, draft['book'], automatic=True)
        except ValueError:
            reason = '作品已在架或有禁发记录，保留私人版'
        else:
            if verdict == 'share' and rules['mode'] != 'review':
                checked, explanation = share_evidence(draft['book'], rules['mode']=='autonomous')
                if checked != 'share':
                    verdict, reason = checked, explanation
            if rules['mode']=='review' or verdict=='review' or (verdict=='uncertain' and rules['fallback']):
                state, expiry = 'review', min(now+7*86400, row['expires'])
            elif verdict != 'share':
                state = 'private'
            elif not rules['live'] or not rules['enabled']:
                state = 'observed'
            else:
                count = c.execute('''SELECT count(*) FROM agent_operations op JOIN room_agents a ON a.id=op.agent
                         WHERE a.owner=? AND a.plan=? AND op.share_id IS NOT NULL AND op.expires IS NULL
                         AND op.created>=?''', (uid, row['plan'], now-now%86400)).fetchone()[0]
                if count >= rules['limit']:
                    reason = '已达本计划今日自动分享上限'
                else:
                    ident = store.snapshot(c, uid, name, False, sha, agent=row, credit=item['agent']==row['id'])
                    state = 'shared'
    require(time.time()<op['deadline'] and room.state(row)=='active', '提交前授权已过期')
    c.execute('''UPDATE agent_operations SET state=?,reason=?,share_id=?,expires=?,request=?,created=?
                 WHERE key=?''', (state,reason,ident,expiry,digest,now,key))
    return result(c,store,row,latest(c,agent,n),current)

