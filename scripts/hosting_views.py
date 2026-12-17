"""Server-rendered pages for Giometry. The hosted reader has its own template."""
from datetime import datetime, timezone
from hashlib import sha256
from html import escape
import json
from pathlib import Path
from urllib.parse import quote

BRAND = 'Giometry · 几何书屋'
TAGLINE = 'A Reading Room by Gio'
GITHUB = 'https://github.com/iamzhangg/deep-book-tutor'
ASSETS = Path(__file__).resolve().parents[1] / 'assets'
ART = (ASSETS / 'room.webp').read_bytes()
ART_PATH = '/room-' + sha256(ART).hexdigest()[:12] + '.webp'
STYLE = (ASSETS / 'room.css').read_text(encoding='utf-8')
SCRIPT = (ASSETS / 'room.js').read_text(encoding='utf-8')

MARK = '''<svg viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
<path d="M5 39V22a19 19 0 0 1 38 0v17L24 45 5 39Zm0-12 19 6 19-6M5 33l19 6 19-6M24 33v12"/>
<circle fill="currentColor" stroke="none" cx="24" cy="17" r="5"/>
<path d="m5 24 10-4 12 6 9-5 7 3"/></svg>'''
# Match the selected blue-and-gold print across hero crops without filtering page text.
PRINT_FILTER = '''<svg width="0" height="0" aria-hidden="true" style="position:absolute">
  <defs><filter id="midnight-print" color-interpolation-filters="sRGB">
    <feColorMatrix type="saturate" values="0"/>
    <feComponentTransfer>
      <feFuncR type="table" tableValues="0.0353 0.0902 0.2039 0.3294 0.5098 0.6627 0.8118 0.9647 1.0000"/>
      <feFuncG type="table" tableValues="0.0588 0.1725 0.3098 0.4392 0.5961 0.7098 0.7843 0.8510 0.9647"/>
      <feFuncB type="table" tableValues="0.1176 0.2863 0.4471 0.5765 0.6745 0.7333 0.7059 0.6706 0.8667"/>
    </feComponentTransfer>
  </filter></defs>
</svg>'''
PATHS = {
    'book': 'M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14',
    'arrow': 'M3 12h17m-7-7 7 7-7 7',
    'external': 'M5 19 19 5M6 5h13v13',
    'mail': 'M2 5h20v14H2zM2 6l10 7 10-7',
    'lock': 'M5 10h14v11H5zM8 10V7a4 4 0 0 1 8 0v3M12 15v2',
    'eye': 'M2 12q10-15 20 0-10 15-20 0ZM15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
    'ticket': 'M2 5h20v5a2 2 0 0 0 0 4v5H2v-5a2 2 0 0 0 0-4ZM15 5v3m0 3v2m0 3v3',
    'devices': 'M13 17H2V4h17v3M5 20h7m-3-3v3m6-10h7v11h-7z',
    'download': 'M12 3v12m-5-5 5 5 5-5M3 15v5h18v-5',
    'link': 'M10 7l3-3a5 5 0 0 1 7 7l-3 3M7 10l-3 3a5 5 0 0 0 7 7l3-3M8 16l8-8',
    'search': 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6',
    'grid': 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
    'list': 'M4 6h1m4 0h11M4 12h1m4 0h11M4 18h1m4 0h11',
    'back': 'M21 12H4m7-7-7 7 7 7',
    'check': 'M4 12l5 5L20 6',
    'exit': 'M10 4H4v16h6m-1-8h13m-5-5 5 5-5 5',
    'mark': 'M6 3h12v18l-6-4-6 4z',
    'copy': 'M9 9h11v12H9zM5 15H3V3h11v2',
}


def icon(name):
    return f'<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="{PATHS[name]}"/></svg>'


def document(prefix, title, layout, body):
    favicon = quote(MARK.replace('currentColor', '#213b60').replace('<svg ', '<svg xmlns="http://www.w3.org/2000/svg" '))
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#172c49">
<title>{title} · {BRAND}</title>
<link rel="icon" href="data:image/svg+xml,{favicon}">
<style>:root{{--art:url("{prefix}{ART_PATH}")}}{STYLE}</style></head>
<body class="{layout}">{PRINT_FILTER}{body}<script>{SCRIPT}</script></body></html>'''


def brand(prefix):
    return f'''<a class="brand" href="{prefix}/" aria-label="{BRAND}">{MARK}
        <span>Giometry</span><b>几何书屋</b></a>'''


def field(label, name, placeholder, symbol='lock', kind='password', autocomplete='current-password',
          limit=128, minimum=0):
    reveal = ''
    if kind == 'password':
        reveal = f'''<button type="button" class="reveal" aria-label="显示{label}" hidden>
            {icon('eye')}</button>'''
    return f'''<div class="field"><label for="{name}">{label}</label>
        <div class="control">{icon(symbol)}
        <input id="{name}" type="{kind}" name="{name}" placeholder="{placeholder}" required
        autocomplete="{autocomplete}" autocapitalize="none" spellcheck="false"
        maxlength="{limit}" minlength="{minimum}">{reveal}</div></div>'''


def entry(prefix, route, error='', return_book=''):
    guide = f'<a class="guide-link" href="{prefix}/skill">{icon("book")}安装与使用指南{icon("external")}</a>'
    if route == 'login':
        guide = f'<a class="guide-link" href="{prefix}/plaza">书屋广场</a>' + guide
    alert = f'<p role="alert">{escape(error)}</p>' if error else ''
    if route == 'missing':
        title = '找不到这本书'
        content = f'''<h1>{title}</h1>
            <p class="lead">这本书不在当前书架上。请确认登录的账号，或从书架重新选择一本书。</p>
            <a class="primary" href="{prefix}/">{icon("back")}返回书架</a>'''
    elif route == 'success':
        title = '注册成功'
        content = f'''<span class="stamp">{icon('check')}</span><h1>{title}</h1>
            <p class="lead">用刚才的邮箱和密码登录，就可以连接读书 Skill，添加第一本书。</p>
            <a class="primary" href="{prefix}/login">前往登录 {icon('arrow')}</a>'''
    else:
        if route == 'register':
            title, intro, submit = '邀请码注册', '邮箱仅作登录名，无需验证，也不能用来找回密码。', '注册'
            fields = (field('邮箱', 'email', '输入邮箱地址', 'mail', 'email', 'username', 254)
                      + field('密码', 'password', '至少 6 位', autocomplete='new-password', minimum=6)
                      + field('确认密码', 'confirmation', '再次输入密码', autocomplete='new-password', minimum=6)
                      + field('邀请码', 'invite', '输入书屋管理员提供的邀请码', 'ticket', 'text', 'off', 200))
            switch = f'<a href="{prefix}/login">已有账号？<strong>去登录</strong></a>'
        elif route == 'connect':
            title, submit = '连接读书 Skill', '生成并下载发布配置'
            intro = '把配置文件私下交给电脑上的 Agent，它就能把学习包上传到你的书架。'
            fields = ('''<p class="notice">文件含上传权限，请勿公开分享。每次生成都会让旧配置失效，已有书籍和阅读记录不受影响。</p>'''
                      + field('确认登录密码', 'password', '输入当前账号的密码'))
            switch = f'<a href="{prefix}/">{icon("back")}返回书架</a>'
        else:
            title, intro, submit = '欢迎回来', '登录几何书屋，接着上次的进度读下去。', '登录'
            fields = (field('邮箱或原有账号', 'user', '输入邮箱或账号', 'mail', 'text', 'username', 254)
                      + field('密码', 'password', '输入登录密码'))
            switch = f'<a href="{prefix}/register" aria-label="有邀请码？注册账号">有邀请码？<strong>注册账号</strong></a>'
        if route == 'login' and return_book:
            fields += f'<input type="hidden" name="return_book" value="{escape(return_book)}">'
        action = icon('download' if route == 'connect' else 'arrow')
        content = f'''<h1>{title}</h1><p class="lead">{intro}</p>{alert}
            <form method="post" action="{prefix}/{route}">{fields}
            <button class="primary" type="submit">{submit}{action}</button></form>
            <div class="switch">{switch}</div>'''
    return document(prefix, title, 'entry ' + route, f'''
        <header class="scene"><div>{brand(prefix)}<p lang="en">{TAGLINE}</p></div></header>
        <main class="panel"><nav>{guide}</nav><section>{content}</section>
        <footer>{icon('devices')}阅读位置、标记和笔记可跨设备同步</footer></main>''')


def header(prefix, member, guide=False):
    if guide:
        links = (f'<a href="{prefix}/">{icon("back")}我的书架</a>' if member else
                 f'<a href="{prefix}/login">登录书屋</a><a class="outline" href="{prefix}/register">邀请码注册</a>')
    else:
        links = f'''<a href="{prefix}/skill">{icon('book')}使用指南</a>
            <a href="{prefix}/connect">{icon('link')}连接读书 Skill</a>
            <form method="post" action="{prefix}/logout"><button title="退出登录" aria-label="退出登录">{icon('exit')}</button></form>'''
    links = f'<a href="{prefix}/plaza">书屋广场</a>' + links
    return f'<header class="bar"><div class="wrap">{brand(prefix)}<nav>{links}</nav></div></header>'


def footer():
    return f'<footer class="wrap"><span lang="en">{TAGLINE}</span>{MARK}</footer>'


def snippet(prompt):
    return f'''<div class="snippet"><p>{prompt}</p>
        <button type="button" hidden>{icon("copy")}<span aria-live="polite">复制</span></button></div>'''


def guide(prefix, member):
    connect = (f'<a class="text-link" href="{prefix}/connect">连接读书 Skill {icon("arrow")}</a>' if member else
               f'<a class="text-link" href="{prefix}/register">有邀请码，注册账号 {icon("arrow")}</a>')
    return document(prefix, '安装与使用指南', 'guide', header(prefix, member, True) + f'''
        <main class="wrap"><section class="banner"><div>
          <span class="overline">Deep Book Tutor</span>
          <h1>把一本书变成一门课</h1>
          <p>让 Agent 沿原书脉络写好讲解、提示和回顾。打开学习包就能读，手机和平板无需安装 Skill。</p>
          <div class="actions"><a class="paper" href="{prefix}/skill/download">{icon("download")}下载 Skill（ZIP）</a>
          <a href="{GITHUB}" rel="noopener noreferrer">GitHub 项目 {icon("external")}</a></div>
        </div></section>
        <div class="manual"><nav aria-label="使用步骤">
          <h2>安装与使用指南</h2><a href="#install">01　安装 Skill</a><a href="#make">02　制作学习包</a>
          <a href="#connect">03　连接书架</a><a href="#read">04　开始阅读</a><a href="#plaza">05　书屋广场</a></nav>
        <article>
          <section id="install"><h2>在电脑上安装 Skill</h2>
          <p>解压本站配套的 ZIP，把完整的 <code>deep-book-tutor</code> 文件夹交给支持 Skill 和本地文件的 Agent，然后发送下面这句话。</p>
          {snippet('请安装这个 deep-book-tutor Skill，并检查 Python 运行环境。')}
          <details><summary>手动安装到项目</summary><p>如果 Agent 支持项目技能，将整个文件夹放在 <code>.agents/skills/deep-book-tutor/</code>，保留内部目录结构。其他 Agent 按各自的安装方式操作。安装后在新对话中检查技能是否可用。</p></details></section>
          <section id="make"><h2>把原书交给 Agent</h2><p>附上原书文件，说清楚你想怎么读。需要在书屋跨设备阅读时，可以这样说。</p>
          {snippet('使用 deep-book-tutor 沿原书主线制作完整学习包，把讲解、提示、自查和回顾写在包内。我想在几何书屋跨设备阅读，请交付本书的阅读链接。')}
          <details><summary>选择设备与保存偏好</summary><p>首次交书时，如果没有指定设备，Agent 会先询问是否需要移动阅读。选择需要后，再选择邀请书屋或自己的空间。选择电脑或以后再说，可先制作本地包。</p>
          <p>选择“保存为以后默认”后，下本书会沿用设置。“仅用于这本书”会保留之前的默认。你随时可以说“查看阅读偏好”“这本书改用电脑阅读”或“清除阅读偏好，以后重新问我”。偏好保存在当前电脑，不会自动跨设备同步，也不代表你授权自动上传每本书。</p></details></section>
          <section id="connect"><h2>连接自己的书架</h2><p>如果只在电脑上阅读，可以跳过这一步。使用书屋时，先用邀请码注册并登录，在书架选择“连接读书 Skill”，下载个人发布配置。已有有效配置就可以直接使用。</p>
          <p>配置含上传权限，只私下交给电脑上的 Agent，让它上传学习包。无需提供登录密码。</p>{connect}</section>
          <section id="read"><h2>开始阅读，换设备接着读</h2>
          <p>打开本书链接，或在电脑上打开“书名-学习包.html”。选择“开始 / 继续学习”，逐讲阅读、回看原文和记录想法。遇到难点可展开提示与参考思路，最后一讲提供回顾和目标自查。</p>
          <p>首次打开书屋页面需要联网。等页面显示“已同步到书屋”，再在另一台设备登录同一账号，打开这本书。断网时已打开的页面仍可记录，恢复联网后会重试。</p>
          <p>遇到内置浏览器限制时，请换用系统浏览器。日常学习无需重复打开 Agent，需要答疑或修改学习包时再联系它。</p></section>
          <section id="plaza"><h2>浏览与分享学习包</h2>
          <p>从“书屋广场”找到感兴趣的版本即可阅读。登录后可以收藏到书架、做笔记并同步进度。每个版本的学习记录相互独立。</p>
          <p>上传的书默认仅自己可见。想匿名分享时，在书架点“分享到广场”，预览后决定是否附上原文，确认有权公开再提交。讲解中已有的摘录也会分享。</p>
          <p>撤下会关闭公开入口，已收藏的用户仍可阅读原版本。私人包更新不会自动发布，需先撤下旧版再分享新版。</p></section>
        </article></div></main>''' + footer())


def book_time(row):
    if row['cursor']:
        return datetime.fromisoformat(json.loads(row['cursor'])['at'].replace('Z', '+00:00'))
    if row['first_uploaded']:
        return datetime.fromtimestamp(row['first_uploaded'] / 1e9, timezone.utc)
    return None


def action_form(prefix, action, ident, label, warning=''):
    form = f'''<form method="post" action="{prefix}/{action}/{ident}">
        <button class="text-link">{label}</button></form>'''
    if warning:
        return f'<details><summary>{label}</summary><p>{warning}</p>{form}</details>'
    return form


def withdraw(prefix, ident):
    return action_form(prefix, 'withdraw', ident, '撤下分享', '已收藏的读者仍可阅读此版本。')


def book_card(prefix, row, public=False, member=False):
    title = escape(row['title'])
    color = sha256(row['slug'].encode()).digest()[0] % 6
    date = book_time(row)
    when = f'<time datetime="{date.isoformat()}">{date:%Y.%m.%d}</time>' if date else ''
    label = '上次阅读' if row['cursor'] else '上架'
    ident = escape(row['slug'])
    route = 'shared' if public or row['saved'] else 'books'
    info = ''
    stars = 0
    if public:
        label = '分享于'
        stars = row['stars']
        model = f'<span>生成模型 · {escape(row["model"])}</span>' if row['model'] else ''
        info = f'<span>{escape(row["author"])}</span>{model}<span>{stars} 人收藏 · {"含原文" if row["original"] else "仅讲解"}</span>'
        if row['mine']:
            action = withdraw(prefix, ident)
        elif row['saved']:
            action = f'<a href="{prefix}/">已收藏 · 我的书架</a>'
        elif member:
            action = action_form(prefix, 'collect', ident, '收藏到书架')
        else:
            action = f'<a href="{prefix}/login/{ident}">登录后收藏</a>'
    elif row['saved']:
        info = '<span>广场收藏' + ('' if row['visible'] else ' · 已撤下') + '</span>'
        action = action_form(prefix, 'remove', ident, '取消收藏',
                             '若分享已撤下，取消后将无法再打开此版本。')
    elif row['live']:
        action = withdraw(prefix, row['live'])
    else:
        action = f'<a href="{prefix}/share/{ident}">分享到广场</a>'
    return f'''<li data-stars="{stars}" data-read="{date.timestamp() if row['cursor'] else 0}"><a class="book" href="{prefix}/{route}/{ident}/">
        <div class="binding tone-{color}" aria-hidden="true">
            <span>GIOMETRY</span><b>{title}</b><i></i>
        </div><div class="caption"><h3>{title}</h3>{info}
        <span>{label if when else "学习包"} {when}</span></div>
        </a><div class="book-action">{action}</div></li>'''


def shelf(prefix, user, rows, oldest, detached=()):
    policy = ('空间不足时，上传新书会自动移除最早上传的旧书。更新不改变顺序，请保留电脑上的学习包和导出的笔记。'
              if oldest else '空间满后停止上传，保留现有书籍。')
    used = sum(row['size'] for row in rows)
    total = len(rows)
    collection = ''
    if rows:
        # The query already orders unread books by upload time. Never read book HTML or notes here.
        recent = sorted((r for r in rows if r['cursor']), key=book_time, reverse=True)
        featured = recent[0] if recent else rows[0]
        kicker = '最近阅读' if recent else ('新近上架' if featured['first_uploaded'] else '书架选读')
        action = '继续阅读' if recent else '打开书籍'
        hero = f'''<span class="overline">{icon("mark")}{kicker}</span>
            <h1>{escape(featured["title"])}</h1>
            <a class="paper" href="{"shared" if featured["saved"] else "books"}/{escape(featured["slug"])}/">{action} {icon("arrow")}</a>'''
        cards = ''.join(book_card(prefix, row) for row in rows)
        collection = catalogue(cards, total)
    else:
        hero = f'''<span class="overline">{TAGLINE}</span><h1>欢迎来到几何书屋</h1>
            <p>书架上还没有书。连接读书 Skill，就能在这里打开电脑上做好的学习包。</p>
            <a class="paper" href="{prefix}/skill">查看使用指南 {icon("arrow")}</a>'''
        collection = '''<section class="onboard"><h2>把第一本书放上书架</h2>
            <ol><li><b>在电脑上制作学习包</b>安装 Deep Book Tutor，把原书交给 Agent。</li>
            <li><b>下载个人配置</b>点“连接读书 Skill”，将配置私下交给 Agent。</li>
            <li><b>上传后打开书架</b>让 Agent 发布学习包，刷新书架即可阅读。</li></ol></section>'''
    for item in detached:
        collection += f'<div class="orphan">仍在广场 · {escape(item["title"])}{withdraw(prefix, item["id"])}</div>'
    uploads = sum(not row['saved'] for row in rows)
    return document(prefix, '我的书架', 'shelf', header(prefix, True) + f'''
        <main class="wrap"><section class="banner"><div>{hero}</div></section>{collection}
        <aside class="storage">
          <div><b>书架空间</b><progress max="{user['quota']}" value="{used}"></progress>
          <span>{used/1048576:.2f} / {user['quota']/1048576:g} MiB　·　{uploads} / {user['books']} 本</span></div>
          <p>{policy}</p><p>首次打开需要联网。登录同一账号可同步笔记、阅读标记和上次阅读位置，记录也可导出备份。</p>
        </aside></main>''' + footer())


def catalogue(cards, total, public=False):
    title = '全部分享' if public else '我的书架'
    search = '搜索书名或作者' if public else '搜索书名'
    options = ('<option value="new">最新分享</option><option value="stars">最多收藏</option>'
               if public else '<option value="new">最新上架</option><option value="recent">最近阅读</option><option value="name">书名顺序</option>')
    return f'''<section class="collection"><div class="tools">
            <h2>{title} <span role="status">{total} 本</span></h2>
            <div class="filters" hidden>
              <label>{icon('search')}<input type="search" aria-label="{search}" placeholder="{search}"></label>
              <select aria-label="{title}排序">{options}</select>
              <div class="views"><button type="button" aria-label="封面视图" aria-pressed="true">{icon('grid')}</button>
              <button type="button" aria-label="列表视图" aria-pressed="false">{icon('list')}</button></div>
            </div></div><ul class="books">{cards}</ul>
            <div class="nothing" hidden>没有找到匹配的书籍<button class="text-link">清空搜索</button></div></section>'''


def plaza(prefix, rows, uid):
    cards = ''.join(book_card(prefix, row, True, bool(uid)) for row in rows)
    intro = '收藏到书架，随时接着读。' if uid else '无需登录即可阅读。登录后可收藏、记笔记和同步进度。'
    content = catalogue(cards, len(rows), True) if rows else '<section class="onboard"><h2>还没有公开分享</h2><p>登录后，从我的书架选择一本学习包分享。</p></section>'
    return document(prefix, '书屋广场', 'shelf plaza', header(prefix, bool(uid), True) + f'''
        <main class="wrap"><section class="banner"><div><span class="overline">{icon("book")}读者分享</span>
        <h1>书屋广场</h1><p>{intro}</p></div></section>{content}</main>''' + footer())


def confirm_share(prefix, name, meta, sha, attached):
    path = f'{prefix}/share/{name}'
    original = f'''<label><input type="checkbox" name="original" value="yes"> 包含学习包所附原书全文</label>
        <a href="{path}/original" target="_blank" rel="noopener">预览含原文版本 ↗</a>''' if attached else '<p>当前上传版本未附原文，只能分享讲解与练习。</p>'
    model = ' · ' + escape(meta['generated_by']) if meta.get('generated_by') else ''
    return document(prefix, '分享到广场', 'shelf', header(prefix, True, True) + f'''
        <main class="wrap share-panel"><span class="overline">匿名分享</span>
        <h1>{escape(meta['title'])}</h1><p>{escape(meta['author'])}{model}</p>
        <form method="post" action="{path}"><input type="hidden" name="sha" value="{sha}">
        <p>所有人都能阅读，包括未登录的游客。讲解中的摘录仍会公开。你的笔记、作答和阅读进度不会分享。私人包更新不会改变此版本。</p>
        <a href="{path}/preview" target="_blank" rel="noopener">预览讲解与练习 ↗</a>{original}
        <p>撤下后，已收藏的读者仍可阅读分享时的全部内容，包括勾选的原文。</p>
        <label><input type="checkbox" name="confirm" required value="yes"> 我已检查引用和个人信息，确认有权公开所选内容。</label>
        <button class="primary">确认分享到广场</button></form>
        <a href="{prefix}/">取消，返回书架</a></main>''' + footer())


def notice(prefix, message):
    return document(prefix, '分享提示', 'shelf', f'''<main class="wrap share-panel">
        <h2>{escape(message)}</h2><a href="{prefix}/plaza">浏览书屋广场</a><a href="{prefix}/">我的书架</a></main>''')
