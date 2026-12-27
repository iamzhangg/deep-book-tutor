"""Account settings and administrator-assisted recovery for Giometry."""
import argparse
import hashlib
import re
import secrets
import time
from html import escape

from hosting_common import private_write, require
import hosting_views as views
import resources

AVATARS = '山海月星云松竹书'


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


def schema(c):
    for table, defaults in [('users', {'nickname': '', 'avatar': '山', 'bio': ''}), ('sessions', {'device': ''})]:
        columns = {r['name'] for r in c.execute(f'PRAGMA table_info({table})')}
        for field, value in defaults.items():
            if field not in columns:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {field} TEXT NOT NULL DEFAULT '{value}'")
    c.execute('CREATE TABLE IF NOT EXISTS password_resets(user TEXT PRIMARY KEY, code TEXT UNIQUE, expires REAL)')


def public_name(row):
    return row['nickname'] or '读者·' + digest(row['id'])[:6]


def device_label(agent):
    system = next((name for key, name in [('Android', 'Android'), ('iPhone', 'iPhone'), ('iPad', 'iPad'),
                                         ('Windows', 'Windows'), ('Macintosh', 'Mac'), ('Linux', 'Linux')]
                   if key in agent), '未知设备')
    browser = next((name for key, name in [('Edg/', 'Edge'), ('Firefox/', 'Firefox'), ('FxiOS/', 'Firefox'),
                                          ('Chrome/', 'Chrome'), ('CriOS/', 'Chrome'), ('Safari/', 'Safari')]
                    if key in agent), '浏览器')
    return system + ' · ' + browser


def issue_reset(store, account, out):
    with store.db() as c:
        key = account.strip().lower()
        row = c.execute('SELECT id FROM users WHERE (id=? OR email=?) AND active=1', (key, key)).fetchone()
        require(row, '没有找到有效账号')
        code = secrets.token_urlsafe(32)
        expires = int(time.time()) + 1800
        c.execute('INSERT OR REPLACE INTO password_resets VALUES(?,?,?)', (row['id'], digest(code), expires))
        private_write(out, {'url': store.config['base_url'].rstrip('/') + '/forgot', 'code': code, 'expires': expires})


def invalidate(c, uid):
    c.execute('DELETE FROM sessions WHERE user=?', (uid,))
    c.execute('DELETE FROM password_resets WHERE user=?', (uid,))
    c.execute('UPDATE users SET token=? WHERE id=?', (digest(secrets.token_urlsafe(32)), uid))


def change_password(c, uid, get):
    require(get('new_password') == get('confirmation'), '两次输入的新密码不一致')
    c.execute('UPDATE users SET reader=? WHERE id=?', (password_hash(get('new_password')), uid))
    invalidate(c, uid)


def remove_account(c, uid):
    c.execute('DELETE FROM shares WHERE visible=0 AND id IN (SELECT share FROM favorites WHERE user=?) '
              'AND NOT EXISTS (SELECT 1 FROM favorites WHERE share=shares.id AND user<>?)', (uid, uid))
    c.execute('DELETE FROM favorites WHERE user=? OR share IN (SELECT id FROM shares WHERE owner=?)', (uid, uid))
    c.execute('DELETE FROM shares WHERE owner=?', (uid,))
    c.execute('DELETE FROM learning_records WHERE user IN (?,?)', (uid, 'shared:' + uid))
    for table in ('sessions', 'password_resets', 'books', 'traffic'):
        c.execute(f'DELETE FROM {table} WHERE user=?', (uid,))
    # Keep consumed codes unusable, including after future code generation.
    c.execute('UPDATE invites SET user=NULL,revoked=1 WHERE user=?', (uid,))
    c.execute('DELETE FROM users WHERE id=?', (uid,))


def update(c, row, key, get):
    uid = row['id']
    require(get('account') == uid, '当前登录账号已变化，请重新确认')
    action = get('action')
    if action == 'profile':
        name, bio, avatar = get('nickname').strip(), get('bio').strip(), get('avatar')
        require(0 < len(name) <= 24 and name.isprintable() and '@' not in name, '请填写 1–24 个可见字符，避免公开邮箱')
        require(len(bio) <= 160, '个人简介最多 160 字')
        require(len(avatar) == 1 and avatar in AVATARS, '请选择预设头像')
        c.execute('UPDATE users SET nickname=?,avatar=?,bio=? WHERE id=?', (name, avatar, bio, uid))
        return '个人资料已保存。'
    if action == 'devices':
        c.execute('DELETE FROM sessions WHERE user=? AND key<>?', (uid, key))
        return '其他设备已退出登录。'
    require(password_matches(get('password'), row['reader']), '当前密码不正确')
    if action == 'password':
        change_password(c, uid, get)
    elif action == 'email':
        address = email_address(get('email'))
        require(address != row['email'], '请填写新邮箱')
        require(not c.execute('SELECT 1 FROM users WHERE email=?', (address,)).fetchone(), '该邮箱已注册')
        c.execute('UPDATE users SET email=? WHERE id=?', (address, uid))
        invalidate(c, uid)
    elif action == 'delete':
        require(get('confirm') == '注销账号', '请输入“注销账号”确认')
        remove_account(c, uid)
    else:
        raise ValueError('不支持的操作')
    return None


NEW_PASSWORD = """<label>新密码<input required name="new_password" autocomplete="new-password"
 type="password" minlength="6" maxlength="128"></label>
 <label>确认新密码<input required name="confirmation" type="password" autocomplete="new-password" maxlength="128"></label>"""
CURRENT = """<label>当前密码<input required name="password" type="password" autocomplete="current-password" maxlength="128"></label>"""


def page(prefix, title, content, member=False, error=''):
    notice = f'<p role="alert">{escape(error)}</p>' if error else ''
    return views.document(prefix, title, 'shelf', views.header(prefix, member, True) +
                          f'<main class="wrap account-page"><h1>{title}</h1>{notice}{content}</main>' + views.footer())


def account_page(c, prefix, row, key, message='', error=''):
    uid = row['id']
    def form(action, fields, label):
        style = 'danger' if action == 'delete' else 'primary'
        return f"""<form method="post" action="{prefix}/account"><input type="hidden" name="account" value="{escape(uid)}">
            <input type="hidden" name="action" value="{action}">{fields}<button class="{style}">{label}</button></form>"""

    avatars = ''.join(f'<option{" selected" if a == row["avatar"] else ""}>{a}</option>' for a in AVATARS)
    profile = f"""<label>昵称<input required name="nickname" value="{escape(public_name(row))}" maxlength="24"></label>
        <label>头像<select name="avatar">{avatars}</select></label>
        <label>个人简介<textarea name="bio" maxlength="160">{escape(row['bio'])}</textarea></label>"""
    address = '<label>新邮箱<input required name="email" type="email" autocomplete="email" maxlength="254"></label>'
    confirm = '<label>输入“注销账号”确认<input required name="confirm" autocomplete="off"></label>'
    sessions = c.execute('SELECT key,device FROM sessions WHERE user=? AND expires>? AND verify_only=0 ORDER BY expires DESC',
                         (uid, time.time())).fetchall()
    devices = ''.join(f'<li>{escape(s["device"] or "未知设备")}{"（当前）" if s["key"] == key else ""}</li>' for s in sessions)
    usage = resources.usage(c, uid)
    if row['role'] == 'reader':
        space = f'<p>普通会员 · 广场收藏 {usage["favorites"]} 本</p><a href="{prefix}/upgrade">升级会员</a>'
    else:
        space = views.space_summary(prefix, row, usage)
    status = f'<p role="status">{escape(message)}</p>' if message else ''
    return page(prefix, '个人中心', f"""{status}
        <section class="account-section"><h2>个人资料</h2><p>公开书架会展示昵称、头像和个人简介。请勿填写敏感信息。</p>
        {form('profile', profile, '保存资料')}</section>
        <section class="account-section"><h2>会员与空间</h2>{space}</section>
        <section class="account-section"><h2>登录设备</h2><ul>{devices}</ul>
        {form('devices', '', '退出其他设备')}</section>
        <section class="account-section"><h2>登录邮箱</h2><p>{escape(row['email'] or uid)}</p>
        <p>更换邮箱后需重新登录和连接 Skill。</p>{form('email', address + CURRENT, '更换邮箱')}</section>
        <section class="account-section"><h2>修改密码</h2><p>更改后需重新登录和连接 Skill。</p>
        {form('password', CURRENT + NEW_PASSWORD, '修改密码')}</section>
        <section class="account-section"><h2>注销账号</h2>
        <p>永久删除本站账号、私人书籍、学习记录、收藏及全部分享。其他读者也将失去这些分享的访问权限。
        已下载的副本和设备本地记录不会被清除。请先导出重要记录。</p>
        {form('delete', CURRENT + confirm, '永久注销账号')}</section>""", True, error)


def handle(store, prefix, user, path, values, cookie):
    def get(name):
        items = (values or {}).get(name, [''])
        require(len(items) == 1, '表单内容重复')
        return items[0]

    login = (303, '', {'Location': prefix + '/login'})
    if path == '/forgot':
        error = ''
        if values is not None:
            try:
                with store.db() as c:
                    row = c.execute('SELECT user FROM password_resets JOIN users ON users.id=user '
                                    'WHERE code=? AND expires>? AND active=1',
                                    (digest(get('code').strip()), time.time())).fetchone()
                    require(row, '重置码无效或已过期')
                    change_password(c, row['user'], get)
                return login
            except ValueError as exc:
                error = str(exc)
        content = f"""<section class="account-section"><h2>使用一次性重置码</h2>
            <p>请联系书屋管理员核实身份，获取有效期 30 分钟的重置码。不要向任何人提供密码。
            重置后需重新登录和连接 Skill。</p><form method="post" action="{prefix}/forgot">
            <label>重置码<input required name="code" autocomplete="one-time-code" maxlength="128"></label>
            {NEW_PASSWORD}<button class="primary">重置密码</button></form><a href="{prefix}/login">返回登录</a></section>"""
        return 400 if error else 200, page(prefix, '找回密码', content, error=error), {}

    if not user or not cookie:
        return login
    key = digest(cookie)
    with store.db(readonly=values is None) as c:
        row = c.execute('SELECT users.* FROM users JOIN sessions ON users.id=sessions.user '
                        'WHERE users.id=? AND active=1 AND key=? AND expires>? AND verify_only=0',
                        (user['id'], key, time.time())).fetchone()
        if not row:
            return login
        message = error = ''
        if values is not None:
            try:
                message = update(c, row, key, get)
            except ValueError as exc:
                error = str(exc)
            if message is None:
                return 303, '', {'Location': prefix + '/login', 'Set-Cookie':
                                 f'dbt_session=; Path={prefix or "/"}; Max-Age=0; HttpOnly; SameSite=Strict'}
            row = c.execute('SELECT * FROM users WHERE id=?', (user['id'],)).fetchone()
        return 400 if error else 200, account_page(c, prefix, row, key, message, error), {}


if __name__ == '__main__':
    from hosting_server import Store
    parser = argparse.ArgumentParser(description='核实身份后签发 30 分钟有效的一次性重置码')
    parser.add_argument('--data', required=True)
    parser.add_argument('--user', required=True, help='账号 ID 或邮箱')
    parser.add_argument('--out', required=True, help='尚不存在的私人文件')
    args = parser.parse_args()
    try:
        issue_reset(Store(args.data), args.user, args.out)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
