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
STYLE = '\n'.join((ASSETS / name).read_text(encoding='utf-8') for name in ('typography.css', 'room.css'))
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
    'share': 'M4 12v9h16v-9M12 15V3m-5 5 5-5 5 5',
    'star': 'm12 3 3 6 6.5 1-4.7 4.6 1.1 6.4-5.9-3-5.9 3 1.1-6.4L2.5 10 9 9Z',
    'plaza': 'M3 20V9a4.5 4.5 0 0 1 9 0v11m0-11a4.5 4.5 0 0 1 9 0v11M2 20h20',
}

# Reuse six engraved plates across a catalogue, regardless of its length.
# These are decorative. The caption always carries the full, accessible title.
PLATES = '''<svg aria-hidden="true" width="0" height="0" style="position:absolute"><defs>
  <g id="plate-0">
    <circle cx="110" cy="32" r="15" fill="currentColor"/>
    <path d="M-5 63Q66 32 169 64V110H-5" fill="var(--accent)"/>
    <path d="M-5 38Q34 35 82 64T170 83V110H-5Z" fill="var(--base)"/>
    <path d="M-5 43Q34 40 82 69T170 88M-5 48Q34 45 82 74T170 93M-5 53Q34 50 82 79T170 98M-5 58Q34 55 82 84T170 103M-5 63Q34 60 82 89T170 108M-5 68Q34 65 82 94T170 113"/>
    <path d="M-5 98Q43 96 77 76T170 42V110H-5Z" fill="var(--accent)"/>
    <path d="M-5 103Q43 101 77 81T170 47M-5 108Q43 106 77 86T170 52M-5 113Q43 111 77 91T170 57M-5 118Q43 116 77 96T170 62"/>
  </g>
  <g id="plate-1">
    <circle cx="84" cy="62" r="48"/><circle cx="84" cy="62" r="43"/>
    <path d="M0 62Q84 -19 168 62Q84 143 0 62Z" fill="var(--accent)"/>
    <circle cx="84" cy="62" r="31" fill="var(--base)"/><circle cx="84" cy="62" r="26"/>
    <circle cx="84" cy="62" r="17" fill="currentColor"/>
    <path d="M84 0V124M0 62H168M66 23 51 0M102 23 117 0M66 101 51 124M102 101 117 124"/>
  </g>
  <g id="plate-2">
    <circle cx="49" cy="28" r="13" fill="currentColor"/>
    <path d="M102 8V63H79ZM107 22V63H121Z" fill="var(--accent)"/>
    <path d="M71 68H127L119 77H82Z" fill="currentColor"/>
    <path d="M-3 60Q22 56 64 69T163 56V110H-3Z" fill="var(--base)"/>
    <path d="M-3 65Q22 61 64 74T163 61M-3 70Q22 66 64 79T163 66M-3 75Q22 71 64 84T163 71M-3 80Q22 76 64 89T163 76M-3 85Q22 81 64 94T163 81M-3 90Q22 86 64 99T163 86M-3 95Q22 91 64 104T163 91"/>
  </g>
  <g id="plate-3">
    <path d="M16 105V52a26 26 0 1 1 52 0V105M25 105V52a17 17 0 1 1 34 0V105M108 105V46a27 27 0 0 1 54 0V105"/>
    <path d="M48 105V39a36 36 0 1 1 72 0V105Z" fill="var(--accent)"/>
    <path d="M56 105V39a28 28 0 1 1 56 0V105Z" fill="var(--base)"/>
    <circle cx="84" cy="39" r="12" fill="currentColor"/>
    <path d="M0 67H160M0 79H160M68 67 30 105M100 67 138 105M84 67V105M0 95H160"/>
  </g>
  <g id="plate-4">
    <circle cx="84" cy="61" r="46"/><circle cx="84" cy="61" r="38"/>
    <ellipse cx="84" cy="61" rx="84" ry="20" transform="rotate(-25 84 61)"/>
    <path d="M84 3V113M26 61H142M129 15 39 107M129 107 39 15" stroke-dasharray="2 3"/>
    <circle cx="84" cy="61" r="19" fill="currentColor"/><circle cx="45" cy="37" r="6" fill="var(--accent)"/>
    <circle cx="139" cy="20" r="3" fill="currentColor"/>
  </g>
  <g id="plate-5">
    <circle cx="67" cy="27" r="15" fill="currentColor"/>
    <path d="M-3 80 44 33 88 77 130 35 167 72V105H-3Z" fill="var(--accent)"/>
    <path d="M-3 91 36 52 58 74 111 21 165 75V105H-3Z" fill="var(--base)"/>
    <path d="M35 103 111 27 166 82M41 103 111 33 166 88M47 103 111 39 166 94M53 103 111 45 166 100M59 103 111 51 166 106M65 103 111 57 166 112"/>
    <path d="M-3 68 33 48 85 100H-3Z" fill="var(--accent)"/>
  </g>
</defs></svg>'''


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
    return f'''<a class="brand" href="{prefix}/home" aria-label="{BRAND} 首页">{MARK}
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
        autocomplete="{autocomplete}" autocapitalize="{'characters' if name == 'invite' else 'none'}" spellcheck="false"
        maxlength="{limit}" minlength="{minimum}">{reveal}</div></div>'''


def entry(prefix, route, error='', return_book='', *, account=None):
    guide = f'<a class="guide-link" href="{prefix}/skill">{icon("book")}安装与使用指南{icon("external")}</a>'
    if route in ('register', 'login'):
        guide = f'<a class="guide-link" href="{prefix}/demo">免登录试读</a><a class="guide-link" href="{prefix}/guide">新手入门</a>' + (f'<a class="guide-link" href="{prefix}/plaza">书屋广场</a>' if route == 'login' else '')
    elif route == 'connect':
        guide = f'<a class="guide-link" href="{prefix}/guide#upload">第一次上传？查看图解与指令</a>'
    alert = f'<p role="alert">{escape(error)}</p>' if error else ''
    if route == 'missing':
        title = '找不到这本书'
        content = f'''<h1>{title}</h1>
            <p class="lead">这本书不在当前书架上。请确认登录的账号，或从书架重新选择一本书。</p>
            <a class="primary" href="{prefix}/">{icon("back")}返回书架</a>'''
    elif route == 'success':
        title = '注册成功'
        content = f'''<span class="stamp">{icon('check')}</span><h1>{title}</h1>
            <p class="lead">用刚才的邮箱和密码登录，去书屋广场挑一本喜欢的书吧。</p>
            <a class="primary" href="{prefix}/login">前往登录 {icon('arrow')}</a>'''
    else:
        if route == 'register':
            title, intro, submit = '邀请码注册', '请向管理员索取邀请码。邮箱仅作登录名，无需验证，也不能用来找回密码。', '注册'
            fields = (field('邮箱', 'email', '输入邮箱地址', 'mail', 'email', 'username', 254)
                      + field('密码', 'password', '至少 6 位', autocomplete='new-password', minimum=6)
                      + field('确认密码', 'confirmation', '再次输入密码', autocomplete='new-password', minimum=6)
                      + field('邀请码', 'invite', '6 位大写字母和数字', 'ticket', 'text', 'off', 200))
            switch = f'<a href="{prefix}/login">已有账号？<strong>去登录</strong></a>'
        elif route == 'upgrade':
            title, submit = '升级为进阶会员', '确认升级'
            intro = '兑换进阶会员邀请码后，你就能上传自己的学习包。原有收藏、笔记和阅读进度都会保留。'
            fields = (f'<p class="notice">升级账号 <bdi>{escape(account["email"] or account["id"])}</bdi></p>'
                      f'<input type="hidden" name="account" value="{escape(account["id"])}">')
            fields += field('进阶会员邀请码', 'invite', '6 位大写字母和数字', 'ticket', 'text', 'off', 200)
            switch = f'<a href="{prefix}/">{icon("back")}返回书架</a>'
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
            switch = f'<a href="{prefix}/register" aria-label="有邀请码？注册账号">有邀请码？<strong>注册账号</strong></a><a href="{prefix}/forgot">忘记密码？</a>'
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


ROLES = {'reader': '普通会员', 'advanced': '进阶会员', 'owner': '主账号'}


def header(prefix, member, guide=False, role=None):
    if guide:
        links = (f'<a href="{prefix}/">{icon("back")}我的书架</a>' if member else
                 f'<a href="{prefix}/login">登录书屋</a><a class="outline" href="{prefix}/register">邀请码注册</a>')
    else:
        connect = (f'<a href="{prefix}/upgrade">{icon("ticket")}升级会员</a>' if role == 'reader' else
                   f'<a href="{prefix}/connect">{icon("link")}连接读书 Skill</a>')
        links = f'''{connect}
            <form method="post" action="{prefix}/logout"><button title="退出登录" aria-label="退出登录">{icon('exit')}</button></form>'''
    if member:
        links = f'<a href="{prefix}/home">首页</a>' + links
        links += f'<a href="{prefix}/account">个人中心</a>'
    links = f'<a href="{prefix}/guide">新手入门</a><a href="{prefix}/plaza">{icon("plaza")}书屋广场</a>' + links
    return f'<header class="bar"><div class="wrap">{brand(prefix)}<nav>{links}</nav></div></header>'


def footer():
    return f'<footer class="wrap"><span lang="en">{TAGLINE}</span>{MARK}</footer>'


def snippet(prompt):
    return f'''<div class="snippet"><p>{prompt}</p>
        <button type="button" hidden>{icon("copy")}<span aria-live="polite">复制</span></button></div>'''


def guide(prefix, member, role=None, *, agent_sha=None, tutor_sha=None):
    def checksum(sha):
        if not sha:
            return ''
        return (f'<details><summary>核对下载文件的 SHA-256</summary>'
                f'<p>解压前，用校验工具计算 ZIP 的 SHA-256。与下面的值不一致时，请停止安装。</p>'
                f'<p><code>{sha}</code></p></details>')

    plan_zip = (f'<a class="text-link" href="{prefix}/skill/agent/download">{icon("download")}下载 giometry-agent（ZIP）</a>'
                if agent_sha else '<p>本站暂未提供计划技能下载。单本制作仍可使用上方的 Skill。</p>')
    manage = (f'<a class="text-link" href="{prefix}/agents">管理我的 Agent {icon("arrow")}</a>'
              if member and role in ('advanced', 'owner') else '')
    connect = (f'<a class="text-link" href="{prefix}/connect">连接读书 Skill {icon("arrow")}</a>' if member else
               f'<a class="text-link" href="{prefix}/register">有邀请码，注册账号 {icon("arrow")}</a>')
    if role == 'reader':
        connect = f'<a class="text-link" href="{prefix}/plaza">去书屋广场选书 {icon("arrow")}</a>'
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
          <a href="#connect">03　连接书架</a><a href="#read">04　开始阅读</a><a href="#plaza">05　书屋广场</a>
          <a href="#plans">06　批量与定时制作</a></nav>
        <article>
          <section id="install"><h2>在电脑上安装 Skill</h2>{checksum(tutor_sha)}
          <p>解压本站配套的 ZIP，把完整的 <code>deep-book-tutor</code> 文件夹交给支持 Skill 和本地文件的 Agent，然后发送下面这句话。</p>
          {snippet('请安装这个 deep-book-tutor Skill，并检查 Python 运行环境。')}
          <details><summary>手动安装到项目</summary><p>如果 Agent 支持项目技能，将整个文件夹放在 <code>.agents/skills/deep-book-tutor/</code>，保留内部目录结构。其他 Agent 按各自的安装方式操作。安装后在新对话中检查技能是否可用。</p></details></section>
          <section id="make"><h2>把原书交给 Agent</h2><p>附上原书文件，说清楚你想怎么读。在电脑上制作和阅读学习包，无需注册书屋。</p>
          {snippet('使用 deep-book-tutor 沿原书主线制作完整学习包，把讲解、提示、自查和回顾写在包内。请先交付可以在电脑上打开的学习包。')}
          <details><summary>选择设备与保存偏好</summary><p>拿到学习包后，如果需要移动阅读，可以告诉 Agent 你想使用几何书屋或自己的空间。</p>
          <p>选择“保存为以后默认”后，下本书会沿用设置。“仅用于这本书”会保留之前的默认。你随时可以说“查看阅读偏好”“这本书改用电脑阅读”或“清除阅读偏好，以后重新问我”。偏好保存在当前电脑，不会自动跨设备同步，也不代表你授权自动上传每本书。</p></details></section>
          <section id="connect"><h2>连接自己的书架</h2><p>普通会员可以直接在广场读书、收藏并同步笔记，无需连接 Skill。进阶会员和主账号还可以上传自己的学习包。登录后，在书架选择“连接读书 Skill”，下载个人发布配置。已有有效配置就可以直接使用。</p>
          <p>配置含上传权限，只私下交给电脑上的 Agent，让它上传学习包。无需提供登录密码。</p>
          <p>普通会员拿到进阶会员邀请码后，在书架点“升级会员”即可兑换。原有收藏、阅读进度和笔记都会保留。</p>{connect}</section>
          <section id="read"><h2>开始阅读，换设备接着读</h2>
          <p>打开本书链接，或在电脑上打开“书名-学习包.html”。选择“开始 / 继续学习”，逐讲阅读、回看原文和记录想法。遇到难点可展开提示与参考思路，最后一讲提供回顾和目标自查。</p>
          <p>首次打开书屋页面需要联网。等页面显示“已同步到书屋”，再在另一台设备登录同一账号，打开这本书。断网时已打开的页面仍可记录，恢复联网后会重试。</p>
          <p>遇到内置浏览器限制时，请换用系统浏览器。日常学习无需重复打开 Agent，需要答疑或修改学习包时再联系它。</p></section>
          <section id="plaza"><h2>浏览与分享学习包</h2>
          <p>点书名查看简介、作者和目录。登录后点“开始阅读”进入第一讲，也可先收藏。再次阅读时会恢复上次的位置。每个版本的学习记录相互独立。</p>
          <p>上传的书默认仅自己可见。在书架点“分享到广场”，预览后决定是否附上原文，确认有权公开再提交。新分享会显示昵称和头像，并链接到你的公开书架。讲解中已有的摘录也会分享。</p>
          <p>开放分享减免时，公开期间对应版本不占私人名额，无需附带原文。收藏他人的分享也不占私人名额。</p>
          <p>撤下会关闭公开入口，已收藏的用户仍可阅读原版本。私人包更新不会自动发布，需先撤下旧版再分享新版。撤下或更新后，私人版重新计入额度。</p></section>
          <section id="plans"><h2>批量与定时制作</h2>
          <p>只做一本书，安装上方的阅读技能即可。需要按书单或时间安排制作时，再把 <code>giometry-agent</code> 解压到与 <code>deep-book-tutor</code> 同级的目录。</p>
          {plan_zip}{checksum(agent_sha)}
          <details><summary>首次安装和升级检查</summary>
          <p>先看计划技能里的 references/install.md。准备 Python 3.10 或更新版本、已登录的 Codex CLI、Playwright 和 Chromium。在 giometry-agent 目录运行 <code>python -X utf8 scripts/agent.py doctor</code>。检查通过后，先用自己写的短文试做。启动制作会消耗模型额度。</p>
          <p>升级时先将新版解压到独立目录，按安装说明用新版停用旧计划。确认没有在途任务并备份后再替换，重新加载技能，按原计划编号恢复。</p></details>
          {snippet('检查两套技能和电脑的定时运行条件。用我选定的目录建一份草稿，每天上午十点开始制作一本，每天最多调用模型十二次，只保存到本机。先给我看书单，等我确认后再启动。')}
          <p>定时运行需要 Windows 电脑开机并登录。开工时间不保证交付时间。升级或卸载前先在电脑上暂停旧计划，核对系统任务已注销。重装后查找原计划，避免重复创建。</p>
          <details><summary>投递到私人书架</summary>
          <p>书屋开放私人投递后，进阶会员和主账号可在“我的 Agent”生成一次性配对码。按照网页提示在电脑终端输入，别把码发到聊天里。刷新页面，核对设备、书单、是否附原文和剩余名额，确认后再启动。目录监听还要核对新增书的范围和上限。</p>
          <p>计划配对不使用单本发布配置。暂停电脑上的计划可停止后续制作。设备丢失时在网页撤销授权，已交付的作品保留。</p></details>
          <details><summary>谁能分享，怎样撤下</summary>
          <p>默认永不分享。也可逐本审核。书屋开放自动分享并经你授权后，才可按自动、条件或自主策略直接公开。先观察决定，确认有权公开讲解和摘录后再允许直接公开。要恢复逐本审核，请改回人工确认。</p>
          <p>在书籍详情的“学习包信息”中点 Agent 名称，可找它分享的其他书，管理者会另行标明。撤销授权不会撤下旧作品，请在“我的分享”中单独撤下，已收藏者仍能阅读。</p></details>
          {manage}</section>
        </article></div></main>''' + footer())


def book_time(row):
    if row['cursor']:
        return datetime.fromisoformat(json.loads(row['cursor'])['at'].replace('Z', '+00:00'))
    if row['first_uploaded']:
        return datetime.fromtimestamp(row['first_uploaded'] / 1e9, timezone.utc)
    return None


def action_form(prefix, action, ident, label, warning=''):
    form = f'''<form method="post" action="{prefix}/{action}/{ident}">
        <button class="text-link">{icon("star") if action == "collect" else ""}{label}</button></form>'''
    if warning:
        return f'<details><summary>{label}</summary><p>{warning}</p>{form}</details>'
    return form


def withdraw(prefix, ident):
    return action_form(prefix, 'withdraw', ident, '撤下分享', '已收藏的读者仍可阅读此版本。对应私人版将不再享受减免。')


def book_card(prefix, row, public=False, member=False, role=None):
    title = escape(row['title'])
    color = sha256(row['slug'].encode()).digest()[0] % 6
    date = book_time(row)
    when = f'<time datetime="{date.isoformat()}">{date:%Y.%m.%d}</time>' if date else ''
    label = '上次阅读' if row['cursor'] else '上架'
    ident = escape(row['slug'])
    route = 'shared' if public or row['saved'] else 'books'
    meta = row['info']
    tags = meta.get('tags') or [meta.get('genre', '')]
    author = meta.get('author') or (row['author'] if public else '')
    agent = row.get('agent_name') if row.get('attributed') else ''
    search = escape(' '.join([author, row['nickname'], agent or '', meta.get('genre', ''), *tags]))
    info = f'<span>{escape(author)}</span><span>{escape(" · ".join(tags[:3]))}</span>'
    if agent:
        info += f'<span class="credit">Agent · {escape(agent)} 分享</span>'
    elif public or row['saved']:
        info += f'<span class="credit">{escape(row["avatar"])}　{escape(row["nickname"])} 分享</span>'
    stars = 0
    if public:
        label = '分享于'
        stars = row['stars']
        model = f'<span>生成模型 · {escape(row["model"])}</span>' if row['model'] else ''
        info += f'{model}<span>{stars} 人收藏 · {"含原文" if row["original"] else "仅讲解"}</span>'
        if row['mine']:
            action = withdraw(prefix, ident)
        elif row['saved']:
            action = f'<a href="{prefix}/">已收藏 · 我的书架</a>'
        elif member:
            action = action_form(prefix, 'collect', ident, '收藏到书架')
        else:
            action = f'<a href="{prefix}/detail/shared/{ident}/">{icon("book")}查看详情</a>'
        if role == 'owner' and not row['mine']:
            action += withdraw(prefix, ident)
    elif row['saved']:
        info += '<span>广场收藏' + ('' if row['visible'] else ' · 已撤下') + '</span>'
        action = action_form(prefix, 'remove', ident, '取消收藏',
                             '若分享已撤下，取消后将无法再打开此版本。')
    elif row['live']:
        info += '<span>已分享 · 免占名额</span>' if row.get('exempted') else '<span>有公开版本 · 本书计入私人额度</span>'
        action = withdraw(prefix, row['live'])
    else:
        action = f'<a href="{prefix}/share/{ident}">{icon("share")}分享到广场</a>'
        if row.get('sha'):
            action += f'''<details class="remove-hosted"><summary>移除托管</summary>
                <p>仅移除书屋中的《{title}》，原链接将失效。阅读记录和本地文件保留。</p>
                <form method="post" action="{prefix}/unpublish/{ident}">
                <input type="hidden" name="sha" value="{escape(row['sha'])}">
                <button name="confirm" value="remove">确认移除托管</button></form></details>'''
    href = f'{prefix}/detail/{route}/{ident}/'
    return f'''<li data-search="{search}" data-stars="{stars}" data-read="{date.timestamp() if row['cursor'] else 0}"><a class="book" href="{href}">
        <div class="binding tone-{color}" aria-hidden="true">
            <span>GIOMETRY</span><b>{title}</b>
            <svg viewBox="0 0 160 100"><use href="#plate-{color}"/></svg>
        </div><div class="caption"><h3>{title}</h3>{info}
        <span>{label if when else "学习包"} {when}</span></div>
        </a><div class="book-action">{action}</div></li>'''


def space_summary(prefix, user, usage):
    count, used = usage['count'], usage['used']
    limit, quota = user['books'], user['quota']
    size = f'{used/2**20:.2f}' + (f' / {quota/2**20:g}' if quota else '') + ' MiB'
    status = ''
    if count >= limit or (quota and used >= quota):
        choices = '分享或移除托管书籍' if usage['exempt'] else '移除托管书籍'
        status = f'<p class="quota-warning">私人额度已满，已有书籍仍可阅读。可在书架{choices}，腾出名额或空间再上传新书。</p>'
    saving = (f'分享已节省 {usage["saved"]} 个私人名额。' if usage['exempt'] else '当前未开启分享减免。')
    admin_link = f'<a href="{prefix}/admin">资源管理</a>' if user['role'] == 'owner' else ''
    return f'''<div class="space-summary"><b>{ROLES[user["role"]]} · 私人书籍 {count} / {limit} 本</b>
        <progress aria-label="私人书籍名额" max="{limit}" value="{min(count, limit)}"></progress>
        <span>私人用量 {size}</span></div>{status}
        <p>已分享 {usage["shared"]} 本 · 广场收藏 {usage["favorites"]} 本。{saving}</p>
        <div class="space-links"><a href="{prefix}/agents">我的 Agent</a><a href="{prefix}/mine">我的分享</a>{admin_link}</div>'''


def shelf(prefix, user, rows, detached, usage):
    role = user['role']
    badge = ROLES[role]
    total = len(rows)
    collection = ''
    if rows:
        # The query already orders unread books by upload time. Never read book HTML or notes here.
        recent = sorted((r for r in rows if r['cursor']), key=book_time, reverse=True)
        featured = recent[0] if recent else rows[0]
        kicker = '最近阅读' if recent else ('新近上架' if featured['first_uploaded'] else '书架选读')
        action = '继续阅读' if recent else '打开书籍'
        destination = ('shared' if featured['saved'] else 'books') + '/' + escape(featured['slug']) + '/'
        if not recent:
            destination = 'detail/' + destination
        title_class = ' class="long-title"' if len(featured["title"]) > 18 else ''
        hero = f'''<span class="overline">{icon("mark")}{badge} · {kicker}</span>
            <h1{title_class}>{escape(featured["title"])}</h1>
            <a class="paper" href="{destination}">{action} {icon("arrow")}</a>'''
        cards = ''.join(book_card(prefix, row) for row in rows)
        collection = catalogue(cards, total)
    elif role == 'reader':
        hero = f'''<span class="overline">{badge}</span><h1>欢迎来到几何书屋</h1>
            <p>去广场挑一本喜欢的书，点击“收藏到书架”，下次就能从这里接着读。</p>
            <a class="paper" href="{prefix}/plaza">逛逛书屋广场 {icon("arrow")}</a>'''
    else:
        hero = f'''<span class="overline">{badge}</span><h1>欢迎来到几何书屋</h1>
            <p>书架上还没有书。连接读书 Skill，就能在这里打开电脑上做好的学习包。</p>
            <a class="paper" href="{prefix}/guide#make">查看使用指南 {icon("arrow")}</a>'''
        collection = '''<section class="onboard"><h2>把第一本书放上书架</h2>
            <ol><li><b>在电脑上制作学习包</b>安装 Deep Book Tutor，把原书交给 Agent。</li>
            <li><b>下载个人配置</b>点“连接读书 Skill”，将配置私下交给 Agent。</li>
            <li><b>上传后打开书架</b>让 Agent 发布学习包，刷新书架即可阅读。</li></ol></section>'''
    if not rows:
        collection += f'<div class="empty-links"><a class="text-link" href="{prefix}/demo">试读完整示例 →</a><a class="text-link" href="{prefix}/guide#read">收藏与续读</a></div>'
    for item in detached:
        collection += f'<div class="orphan">仍在广场 · {escape(item["title"])}{withdraw(prefix, item["id"])}</div>'
    storage = '' if role == 'reader' else space_summary(prefix, user, usage) + '<p>空间满后停止上传，保留现有书籍。</p>'
    return document(prefix, '我的书架', 'shelf', header(prefix, True, role=role) + f'''
        <main class="wrap"><section class="banner"><div>{hero}</div></section>{collection}
        <aside class="storage">{storage}<p>首次打开需要联网。登录同一账号可同步笔记、阅读标记和上次阅读位置，记录也可导出备份。</p>
        </aside></main>''' + footer())


def catalogue(cards, total, public=False):
    title = '全部分享' if public else '我的书架'
    search = '书名、作者、标签或昵称'
    options = ('<option value="new">最新分享</option><option value="stars">最多收藏</option>'
               if public else '<option value="new">最新上架</option><option value="recent">最近阅读</option><option value="name">书名顺序</option>')
    return f'''<section class="collection">{PLATES}<div class="tools">
            <h2>{title} <span role="status">{total} 本</span></h2>
            <div class="filters" hidden>
              <label>{icon('search')}<input type="search" aria-label="{search}" placeholder="搜索书籍或读者"></label>
              <select aria-label="{title}排序">{options}</select>
              <div class="views"><button type="button" aria-label="封面视图" aria-pressed="true">{icon('grid')}</button>
              <button type="button" aria-label="列表视图" aria-pressed="false">{icon('list')}</button></div>
            </div></div><ul class="books">{cards}</ul>
            <div class="nothing" hidden>没有找到匹配的书籍<button class="text-link">清空搜索</button></div></section>'''


def plaza(prefix, rows, uid, role=None, heading='书屋广场', kind=''):
    tabs = ''
    if heading == '书屋广场':
        links = []
        for option, label in [('', '全部'), ('human', '读者分享'), ('agent', 'Agent 分享')]:
            url = prefix + '/plaza' + ('?kind=' + option if option else '')
            current = ' aria-current="page"' if kind == option else ''
            links.append(f'<a href="{url}"{current}>{label}</a>')
        tabs = '<nav class="share-tabs" aria-label="按分享者筛选">' + ''.join(links) + '</nav>'
    cards = ''.join(book_card(prefix, row, True, bool(uid), role) for row in rows)
    intro = '收藏到书架，随时接着读。' if uid else '欢迎浏览书目。使用邀请码注册，登录后即可阅读、收藏和同步进度。'
    if role == 'owner':
        intro = '主账号可以撤下广场上的分享。撤下后，已收藏的读者仍可阅读。'
    if heading == 'Agent 书架' and rows:
        intro = f'由 {escape(rows[0]["nickname"])} 管理。这里只列出该 Agent 当前公开的学习包。'
        heading = 'Agent · ' + escape(rows[0]['agent_name'])
    elif heading == '公开书架' and rows:
        intro = escape(rows[0]['bio'] or '这里展示这位读者公开分享的学习包。')
        heading = escape(rows[0]['avatar'] + '　' + rows[0]['nickname'] + '的书架')
    elif heading == '我的分享':
        intro = '这里展示你当前公开分享的学习包。'
    content = catalogue(cards, len(rows), True) if rows else f'<section class="onboard"><h2>还没有公开分享</h2><p>新书分享后会出现在这里。</p><a class="text-link" href="{prefix}/demo">先读一本完整示例 →</a></section>'
    return document(prefix, '书屋广场', 'shelf plaza', header(prefix, bool(uid), True) + f'''
        <main class="wrap"><section class="banner"><div><span class="overline">{icon("book")}公开学习包</span>
        <h1>{heading}</h1><p>{intro}</p>{tabs}</div></section>{content}</main>''' + footer())


def confirm_share(prefix, name, meta, sha, attached, nickname, exempt=True, maker=''):
    credit = (f'<p>制作方将显示为 Agent · {escape(maker)}，由你署名分享。</p>'
              '<input type="hidden" name="credit" value="yes">' if maker else '')
    path = f'{prefix}/share/{name}'
    original = f'''<label><input type="checkbox" name="original" value="yes"> 包含学习包所附原书全文</label>
        <a href="{path}/original" target="_blank" rel="noopener">预览含原文版本 ↗</a>''' if attached else '<p>当前上传版本未附原文，只能分享讲解与练习。</p>'
    model = ' · ' + escape(meta['generated_by']) if meta.get('generated_by') else ''
    benefit = ('分享成功可释放 1 个私人名额，无需附带原文。撤下或更新私人版后重新计入额度。'
               if exempt else '当前未开启分享减免，分享后仍占用私人名额。')
    return document(prefix, '分享到广场', 'shelf', header(prefix, True, True) + f'''
        <main class="wrap share-panel"><span class="overline">公开分享</span>
        <h1>{escape(meta['title'])}</h1><p>{escape(meta['author'])}{model}</p>
        <form method="post" action="{path}"><input type="hidden" name="sha" value="{sha}">{credit}
        <p>游客能看到书籍资料、简介、目录和你的昵称「{escape(nickname)}」、头像，并可访问你的公开书架，查看个人简介和其他署名分享。昵称修改后会同步更新。登录后的会员可以阅读分享内容，包括讲解中的摘录。你的笔记、作答和阅读进度不会分享。私人包更新不会改变此版本。</p>
        <a href="{prefix}/detail/books/{name}/" target="_blank" rel="noopener">核对书籍资料、作者介绍与目录 ↗</a>
        <a href="{path}/preview" target="_blank" rel="noopener">预览讲解与练习 ↗</a>{original}
        <a href="{prefix}/guide#share">首次分享前，先检查哪些内容会公开 →</a><p>{benefit}</p><p>撤下后，已收藏的读者仍可阅读分享时的全部内容，包括勾选的原文。</p>
        <label><input type="checkbox" name="confirm" required value="attributed"> 我已检查书籍资料、引用和个人信息，确认有权署名公开所选内容。</label>
        <button class="primary">确认分享到广场</button></form>
        <a href="{prefix}/">取消，返回书架</a></main>''' + footer())


def notice(prefix, message):
    return document(prefix, '分享提示', 'shelf', f'''<main class="wrap share-panel">
        <h2>{escape(message)}</h2><a href="{prefix}/plaza">浏览书屋广场</a><a href="{prefix}/">我的书架</a></main>''')

def detail(prefix, route, ident, user, *, attributed, book, original, progress, nickname, avatar, created, updated,
           mine, stars, readers, saved, visible, agent_id='', agent_name='', maker_name=''):
    meta = book['book']
    shared = route == 'shared'
    title = escape(meta['title'])
    color = sha256(ident.encode()).digest()[0] % 6
    back = '/plaza' if shared and not saved else '/'
    label = '返回广场' if back == '/plaza' else '返回书架'
    target = f'{prefix}/{route}/{ident}/' + ('#restart' if progress == '重新阅读' else '#read')
    action = ''
    if not user:
        progress = '登录后阅读'
        target = f'{prefix}/login/{ident}/read'
    elif shared:
        if saved:
            action = f'<a href="{prefix}/">已收藏 · 我的书架</a>'
        elif not mine:
            action = action_form(prefix, 'collect', ident, '收藏到书架')
        if mine or user['role'] == 'owner':
            action += withdraw(prefix, ident) if visible else ''
    else:
        action = f'<a href="{prefix}/">管理书籍</a>'

    def field(key):
        value = meta.get(key)
        return escape(value) if isinstance(value, str) else ''

    def section(name, text):
        return f'<section><h2>{name}</h2>{text}</section>' if text else ''

    subtitle = ' · '.join(filter(None, [field('subtitle'), field('original_title')]))
    credits = field('author') + ('　' + field('translator') + ' 译' if field('translator') else '')
    tags = meta.get('tags')
    subjects = ' · '.join(escape(t) for t in tags if isinstance(t, str)) if isinstance(tags, list) else ''
    intro = ''.join(f'<p>{escape(part["text"])}</p>' for part in meta.get('introduction', []))
    main = section('内容简介', intro)
    main += section('作者介绍', field('author_bio'))
    main += section('带着问题阅读', field('core_question'))
    main += section('适合读者', field('audience'))
    chapters = ''.join(f'<li>{escape(ch["title"])}</li>' for ch in book['chapters'])
    main += f'<details><summary>目录 · {len(book["chapters"])} 章</summary><ol>{chapters}</ol></details>'
    publication = [('出版社','publisher'), ('出版年份','publication_year'), ('原著首版','original_year'),
                   ('版本','edition'), ('ISBN','isbn'), ('类别','genre')]
    facts = ''.join(f'<dt>{label}</dt><dd>{field(key)}</dd>' for label,key in publication if field(key))
    detail_side = section('出版信息', f'<dl>{facts}</dl>')
    byline = escape(avatar + '　' + nickname) + (' 分享' if shared else ' 上传')
    if shared and attributed and agent_id:
        byline = f'Agent · {escape(agent_name)} 分享'
        if visible:
            byline = f'<a href="{prefix}/agent/{escape(agent_id)}">{byline} {icon("arrow")}</a>'
        byline += f'<p>管理者 · {escape(nickname)}</p>'
    elif shared and visible and attributed:
        byline = f'<a href="{prefix}/by/{ident}">{byline} {icon("arrow")}</a>'
    if attributed and maker_name:
        byline += f'<p>制作 · Agent {escape(maker_name)}</p>'
    date = datetime.fromtimestamp(created/1e9, timezone.utc).strftime('%Y.%m.%d') if created else ''
    if date:
        date = ('分享于 ' if shared else '上传于 ') + date
    if updated:
        date += '<br>更新于 ' + datetime.fromtimestamp(updated/1e9, timezone.utc).strftime('%Y.%m.%d')
    stats = f'<p>{stars} 人收藏 · {readers} 人阅读</p>' if shared else ''
    model = f'<p>生成模型 · {field("generated_by")}</p>' if field('generated_by') else ''
    scope = {'excerpt':'节选', 'full':'全书', 'overview':'导读'}.get(meta.get('scope'), '学习包')
    detail_side += section('学习包信息', f'''{byline}<p>{date}</p>{stats}
        <p>{scope} · {len(book["lessons"])} 讲 · {"含原文" if original else "仅讲解"}</p>{model}''')
    return document(prefix, title, 'shelf', header(prefix, bool(user), True) + f'''
      <main class="wrap detail-page">{PLATES}
        <a class="back" href="{prefix}{back}">{icon("back")}{label}</a>
        <div class="book-lead"><div><div class="binding tone-{color}" aria-hidden="true">
          <span>GIOMETRY</span><b>{title}</b><svg viewBox="0 0 160 100"><use href="#plate-{color}"/></svg>
        </div></div><div><p class="subjects">{subjects or field("genre")}</p>
          <h1>{title}</h1><p>{subtitle}</p><p class="credits">{credits}</p>
          <div class="actions"><a class="primary" href="{target}">{progress}{icon("arrow")}</a>{action}</div>
        </div></div><div class="book-body"><article>{main}</article><aside>{detail_side}</aside></div>
      </main>''' + footer())


def admin(prefix, data, message=''):
    settings, stats = data['settings'], data['stats']
    revision = f'<input type="hidden" name="revision" value="{settings["revision"]}">'
    endpoint = prefix + '/admin'

    def size(value):
        if value >= 2**30:
            return f'{value/2**30:.2f} GiB'
        if 0 < value < 2**20:
            return f'{value/1024:.1f} KiB'
        return f'{value/2**20:.2f} MiB'

    def number(key, label, value, low=1, high=1048576):
        return f'''<label>{label}<input type="number" required name="{key}" min="{low}" max="{high}"
                    value="{value}" inputmode="numeric"></label>'''

    def member_item(row):
        uid = escape(row['id'])
        role = ROLES[row['role']] + ('' if row['active'] else ' · 已停用')
        identity = f'{escape(row["avatar"] or "")}　{escape(row["nickname"] or uid)} · {role}'
        email = escape(row['email'] or '')
        label = f'<strong>{identity}</strong><small>{email}　{uid}</small>'
        if row['role'] == 'reader':
            return f'<li>{label}</li>'
        quota = f' / {size(row["quota"])}' if row['quota'] else ''
        mode = '独立额度' if row['custom'] else '角色默认'
        target = f'<input type="hidden" name="uid" value="{uid}">{revision}'
        reset = (f'''<form method="post" action="{endpoint}">{target}
            <button class="text-link" name="action" value="reset">恢复角色默认额度</button></form>'''
                 if row['custom'] else '')
        return f'''<li><details><summary>{label}<small>私人 {row['count']} / {row['books']} 本 ·
            {size(row['used'])}{quota}　署名分享 {row['shared']} 本 · 节省 {row['saved']} 个名额　{mode}</small></summary>
            <form method="post" action="{endpoint}">{target}<div class="limit-fields">
            {number('books', '私人书籍上限（本）', row['books'], 1, 1000)}
            <label>私人容量（MiB，0 表示不限）<input type="number" name="quota_mb" min="0"
             max="{settings['total_mb']}" inputmode="numeric" placeholder="留空保留当前额度"></label></div>
            <button class="primary" name="action" value="member">保存独立额度</button></form>{reset}</details></li>'''

    def share_item(row):
        ident = escape(row['id'])
        return f'''<li><a href="{prefix}/detail/shared/{ident}/">{escape(row['title'])}</a>
            <small>{escape(row['nickname'] or row['owner'])} · {escape(row['owner'])} · {row['favorites']} 人收藏</small>
            <small>公开副本 {size(row['size'])} · 减免的私人版 {size(row['original_size'])}</small>
            <details><summary>下架分享</summary>
            <p>下架后，已收藏者仍可阅读。分享者保留私人版，对应减免将取消。同一作品将禁止重新分享，直到管理员解除。</p>
            <form method="post" action="{endpoint}"><input type="hidden" name="ident" value="{ident}">
            <button class="danger" name="action" value="withdraw">确认下架</button></form></details></li>'''

    def log_item(row):
        stamp = datetime.fromtimestamp(row['at'], timezone.utc)
        return f'''<li><small>{stamp:%Y-%m-%d %H:%M:%S} UTC · {escape(row["actor"])}</small>
            {escape(row["detail"])}</li>'''

    def listing(key, title, render):
        rows = data[key]
        items = ''.join(render(row) for row in rows)
        return f'''<details class="account-section resource-list" id="{key}">
            <summary>{title} <span>{len(rows)}</span></summary>
            <input hidden type="search" aria-label="搜索{title}" placeholder="搜索{title}">
            <ul>{items}</ul><p class="no-rows"{' hidden' if rows else ''}>暂无记录</p></details>'''

    fields = [
        ('total_mb', '全站书籍容量（MiB）', 1, 1048576),
        ('reserve_mb', '私人最低预留（MiB）', 0, 1048576),
        ('max_users', '账号上限（人）', 1, 1000),
        ('upload_mb', '单次上传上限（MiB）', 1, 12),
        ('advanced_books', '进阶会员私人书籍（本）', 1, 1000),
        ('owner_books', '主账号私人书籍（本）', 1, 1000),
        ('owner_mb', '主账号私人容量（MiB）', 1, 1048576),
        ('daily_mb', '全站每日流量（MiB）', 1, 1048576),
        ('user_daily_mb', '个人每日流量（MiB）', 1, 1048576),
    ]
    inputs = ''.join(number(key, label, settings[key], low, high) for key, label, low, high in fields)
    exempt = settings['exempt']
    total = settings['total_mb'] * 2**20
    used = stats['private'] + stats['public']
    metrics = [
        ('私人书籍', size(stats['private'])), ('广场占用', size(stats['public'])),
        ('其中已撤下', size(stats['retained'])), ('广场可用', size(stats['available'])),
        ('磁盘剩余', size(stats['free'])), ('账号', f'{stats["users"]} / {settings["max_users"]}'),
        ('今日流量', size(stats['traffic'])), ('每日上限', size(settings['daily_mb'] * 2**20)),
    ]
    overview = ''.join(f'<div><dt>{k}</dt><dd>{v}</dd></div>' for k, v in metrics)
    status = f'<p role="status">{escape(message)}</p>' if message else ''
    if used >= total:
        status += '<p role="alert">书籍存储已满。请检查磁盘余量，再清理或扩容。</p>'
    elif used >= total * .9:
        status += '<p role="alert">书籍存储已达 90%，请尽快检查剩余空间。</p>'
    elif used >= total * .7:
        status += '<p role="status">书籍存储已达 70%，建议复核容量分配。</p>'
    if not stats['available'] and used < total:
        status += '<p role="alert">广场可用空间已用完。请检查私人预留和全站容量。</p>'
    enabled = data.get('agent_enabled', False)
    scope = f"试点（{data['pilot_count']} 个账号）" if data.get('pilot_count') else '全站'
    blocks = ''.join(f'''<li>{escape(row['title'])}
        <details><summary>解除禁发</summary>
        <p>解除后允许再次提交，不会自动恢复旧分享。</p>
        <form action="{endpoint}" method="post">
        <input type="hidden" name="ident" value="{escape(row['id'])}">
        <button class="outline danger" name="action" value="agent_unblock">确认解除禁发</button>
        </form></details></li>''' for row in data.get('agent_blocks', []))
    return document(prefix, '资源管理', 'shelf', header(prefix, True, True) + f'''
        <main class="wrap account-page resources"><h1>资源管理</h1>{status}
        <section class="resource-meter"><h2>书籍存储</h2><b>{size(used)} / {size(total)}</b>
        <progress aria-label="书籍存储" max="{total}" value="{min(used, total)}"></progress></section>
        <dl>{overview}</dl>
        <p>广场占用含公开副本、享受减免的私人版及仍被收藏的已撤下副本。每日流量按 UTC 零点重置。</p>
        <details class="account-section" id="settings"><summary>全站额度配置</summary>
        <p>保存后立即生效。私人预留包含已用私人空间。独立额度不跟随角色默认值调整。调低额度不会删除已有书籍。</p>
        <form method="post" action="{endpoint}">{revision}<div class="limit-fields">{inputs}
        <label>分享减免<select name="exempt"><option value="1"{' selected' if exempt else ''}>开启</option>
        <option value="0"{'' if exempt else ' selected'}>关闭</option></select></label></div>
        <p>关闭减免会将已分享的私人版重新计入个人额度。超额会员需先腾出空间或名额才能新增书籍。</p>
        <button class="primary" name="action" value="settings">保存全站配置</button></form></details>
        <details class="account-section" id="agent-controls">
        <summary>Agent 自动分享 · {'已开启' if enabled else '已关闭'}</summary>
        <p>仅已逐项授权的计划可自动分享。关闭不会撤下已公开的书，也不影响私人投递和阅读。</p>
        <form method="post" action="{endpoint}">
        <input type="hidden" name="enabled" value="{'no' if enabled else 'yes'}">
        <button class="outline" name="action" value="agent_switch">{'关闭' if enabled else '开启'}{scope}自动分享</button></form>
        <h3>管理员禁发记录</h3><ul>{blocks or '<li>暂无记录</li>'}</ul></details>
        {listing('members', '会员管理', member_item)}
        {listing('shares', '广场管理', share_item)}
        {listing('logs', '操作记录', log_item)}</main>''' + footer())

def agents(prefix, role, rows, usage, code='', message='', base_url='', enabled=False, private_enabled=True):
    """Manage delegated private uploads. The local queue and reading records stay separate."""
    states = {'pairing': '等待配对', 'pending': '等待确认', 'active': '已授权',
              'paused': '已暂停', 'revoked': '已撤销', 'expired': '已过期'}
    actions = {'pending': ('approve', '确认授权'), 'active': ('pause', '暂停投递与分享'),
               'paused': ('resume', '恢复投递与分享')}

    def controls(row):
        state = row['state']
        if state == 'revoked':
            return ''
        def form(action, label, style):
            return f'''<form action="{prefix}/agents" method="post">
                <input type="hidden" name="id" value="{escape(row['id'])}">
                <button class="{style}" name="action" value="{action}">{label}</button></form>'''
        primary = form(*actions[state], 'primary') if state in actions else ''
        return f'''<div class="agent-actions">{primary}<details><summary>撤销连接</summary>
            <p>撤销后无法恢复此连接。书架上的书会保留。</p>
            {form('revoke', '确认撤销', 'outline danger')}</details></div>'''

    def policy(row):
        if row['state'] != 'active' or not row.get('policy'):
            return ''
        rule = row['policy']
        mode = rule['mode']
        modes = {'never': '永不分享', 'review': '人工确认', 'auto': '自动分享',
                 'conditional': '条件分享', 'autonomous': '自主判断'}
        options = ''.join(f'<option value="{k}"{" selected" if mode == k else ""}>{v}</option>'
                          for k, v in modes.items())
        label = modes[mode]
        if mode not in ('never', 'review'):
            label += ' · ' + ('已授权实发' if rule['live'] else '仅观察')
        hidden = f'''<input type="hidden" name="id" value="{escape(row['id'])}">
          <input type="hidden" name="version" value="{rule['version']}">'''
        stop = f'''<form method="post" action="{prefix}/agents">{hidden}
          <input type="hidden" name="mode" value="never">
          <button class="text-link danger" name="action" value="policy">停止此计划分享</button>
          </form>''' if mode != 'never' else ''
        return f'''<details class="agent-policy"><summary>当前分享规则 · {label}</summary>
          <form method="post" action="{prefix}/agents" class="policy-form">{hidden}
          <label>分享方式<select name="mode">{options}</select></label>
          <p data-mode="never">只交付到私人书架，不创建审核请求。</p>
          <p data-mode="review">逐本预览后由你署名分享。未确认时保持私有。</p>
          <p data-mode="auto">清单内的合格作品均可由 Agent 分享。</p>
          <p data-mode="conditional">仅分享批准清单内且私人版未附原书全文的作品。其他作品保持私有。</p>
          <p data-mode="autonomous">Agent 可根据教学价值、重复程度等证据决定是否分享，并说明理由。</p>
          <div class="policy-fields" data-mode="review auto conditional autonomous">
            <label>批准的书目序号<input name="allowed" value="{','.join(map(str, rule['allowed']))}" placeholder="如 1,3,5-8"></label>
            <label class="automatic-limit">每日自动分享上限（UTC）<input type="number" min="1" max="1000" name="limit" value="{rule['limit']}"></label>
            <label>分享依据<input name="basis" maxlength="120" value="{escape(rule['basis'])}" placeholder="如原创教材，已获公开授权"></label>
            <div class="policy-fields" data-mode="auto conditional autonomous">
              <label data-mode="conditional autonomous"><input type="checkbox" name="fallback" value="yes"{' checked' if rule['fallback'] else ''}> 证据不足时转人工审核</label>
              <label><input type="checkbox" name="live" value="yes"{' checked' if rule['live'] else ''}> 允许 Agent 直接公开，跳过逐本确认</label>
              <p>不勾选直接公开时仅观察决定。{'本账号可使用自动分享。' if enabled else '本账号当前未开放自动分享，开放后已授权的计划可直接公开。'}</p>
            </div>
            <p class="agent-note">游客可见书籍资料、Agent 名称及你的公开昵称。会员可阅读讲解和练习，可能含摘录，不附全文或学习记录。撤下后已收藏者仍可阅读。</p>
            <label><input type="checkbox" name="confirm" value="yes"> 我已核对书目、引用、个人信息和公开权限，确认以上规则。</label>
          </div>
          <button class="primary" name="action" value="policy">保存规则</button></form>
          {stop}</details>'''

    def review(item):
        decision = item.get('decision', {})
        if decision.get('state') != 'review':
            return ''
        key = escape(decision['key'])
        deadline = datetime.fromtimestamp(decision['expires'], timezone.utc)
        return f'''<section class="agent-review">
          <b>待确认 · {escape(item['title'])}</b><small>有效至 {deadline:%Y-%m-%d %H:%M} UTC</small>
          <p>{escape(decision['reason'])}</p>
          <a href="{prefix}/agents/review/{key}" target="_blank" rel="noopener">预览实际分享版本 ↗</a>
          <p>制作方 · Agent {escape(item['maker'])}</p>
          <p>以你的昵称和头像公开，游客可见书籍资料、公开书架和制作方。会员可阅读讲解与练习，可能含摘录，不附原书全文和个人记录。撤下后已收藏者仍可阅读。</p>
          <form method="post" action="{prefix}/agents">
            <input type="hidden" name="key" value="{key}">
            <label><input type="checkbox" required name="confirm" value="yes"> 我已预览并确认有权署名公开此版本。</label>
            <div class="actions"><button class="primary" name="action" value="accept">确认分享到广场</button>
            <button class="outline" formnovalidate name="action" value="reject">拒绝分享</button></div>
          </form></section>'''

    def book(item):
        status = item['status']
        title = escape(item['title'] or ('已移除' if status == 'removed' else '待上传'))
        info = ''
        decision = item.get('decision', {})
        outcome = decision.get('state')
        summary = {'shared': '已分享', 'withdrawn': '已撤下', 'rejected': '已拒绝', 'expired': '审核已过期',
                   'private': '保持私有', 'observed': '观察结果', 'stale': '决定已失效'}.get(outcome, '')
        if summary:
            summary = f'<small>{summary} · {escape(decision["reason"])}</small>'
        if status == 'uploaded':
            slug = escape(item['slug'])
            info = f'<a href="{prefix}/books/{slug}/">阅读</a>'
            if outcome not in ('shared', 'review') and not item.get('superseded'):
                info += f'<a href="{prefix}/share/{slug}">预览分享</a>'
        elif status == 'changed':
            info = '私人版已更新'
        if outcome == 'shared':
            ident = escape(decision['share_id'])
            info += f'<a href="{prefix}/detail/shared/{ident}/">查看分享</a>' + withdraw(prefix, ident)
        maker = f'<small>制作 · Agent {escape(item["maker"])}</small>' if item.get('maker') and status=='uploaded' else ''
        if item.get('superseded'):
            maker += '<small>监听来源已有修订，Agent 不再分享此版本。已公开的快照保持不变。</small>'
        return f'''<li><div><b>{item["number"]}. {title}</b>
            <code>{escape(item['sha'])}</code>{maker}{summary}</div>{info}</li>'''

    def card(row):
        state = row['state']
        expires = datetime.fromtimestamp(row['expires'], timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
        if row['plan']:
            scope = '包含原书全文' if row['original'] else '不含原书全文，讲解中仍可能有摘录'
            dynamic = row.get('dynamic')
            listening = ''
            if dynamic:
                listening = f'''<p class="agent-note">持续监听 · {escape(dynamic['scope'])}，累计最多 {dynamic['limit']} 本（含修订）。
                    确认后，设备可自行追加书目并投递到私人书架。书屋仅核对指纹和数量，无法验证本地来源。
                    请确认你信任该设备判断文件是否符合范围和上传权限。新增书目默认私有，分享需另行批准具体序号。</p>'''
            hint = ('<p class="agent-note">请与设备上的计划编号、书目数量和原文设置核对。确认后允许向私人书架上传，为期 30 天。</p>'
                    if state == 'pending' else '')
            note = f'''<p>设备 · {escape(row['device'])}　计划累计投递 {row['uploaded']} / {row['count']} 本</p>
                <p>计划编号　<code>{escape(row['plan'])}</code></p><p>{scope}</p>{listening}
                <details class="agent-books"><summary>核对书目与来源指纹</summary>
                <ul>{''.join(book(item) for item in row['items'])}</ul></details>{hint}'''
        elif state == 'pairing':
            note = '<p>在电脑上输入配对码后，刷新本页确认授权。若已丢失配对码，请撤销并重新创建。</p>'
        else:
            note = ''
        caption = {'pairing': '配对码有效至', 'pending': '请在此时间前确认'}.get(state, '授权有效至')
        deadline = '' if state in ('revoked', 'expired') else f'<small>{caption} {expires}</small>'
        return f'''<section class="account-section agent-card">
            <h2>{escape(row['name'])}<span class="agent-{state}">{states[state]}</span></h2>
            {note}{deadline}{policy(row)}{controls(row)}
            {''.join(review(item) for item in row['items']) if state == 'active' else ''}</section>'''

    stop_all = (f'''<form action="{prefix}/agents" method="post">
        <button class="text-link" name="action" value="pause_all">暂停全部 Agent</button></form>'''
        if any(row['state']=='active' for row in rows) else '')
    used, quota = usage['bytes'], usage['quota']
    full = usage['count'] >= usage['books'] or bool(quota and used >= quota)
    warning = ('<p role="alert">私人额度已满。请在书架腾出空间后重试，已有书籍仍可阅读。</p>' if full else '')
    if not full and not usage.get('available', True):
        warning = '<p role="alert">书屋空间已满，暂时无法上传。请联系管理员，已有书籍仍可阅读。</p>'
    notice_html = f'<p role="status">{escape(message)}</p>' if message else ''
    pairing = ''
    if code:
        command = 'python scripts/agent.py pair ID --url ' + (base_url or '书屋地址')
        if base_url.startswith(('http://127.0.0.1:', 'http://localhost:')):
            command += ' --dev-local'
        pairing = f'''<section class="account-section agent-code"><h2>一次性配对码</h2>
            <p>仅显示这一次，10 分钟内有效。请在自己的电脑上使用，不要把配对码发到聊天里。</p>
            {snippet(f'<code id="pair-code">{escape(code)}</code>')}
            <p>在 giometry-agent 目录运行下方命令，把 ID 换成本地计划编号，按提示输入配对码。</p>
            {snippet(f'<code>{escape(command)}</code>')}
            <p>默认仅上传讲解与练习。如需附原书全文，请先核对权限，在命令末尾加 <code>--include-source</code>。</p>
            <a href="{prefix}/agents">已配对，刷新查看</a></section>'''
    create = (f'''<section class="account-section"><h2>连接新 Agent</h2>
        <form class="agent-create" method="post" action="{prefix}/agents">
        <label>Agent 名称<input required autocomplete="off" name="name" maxlength="32" placeholder="例如，松塔"></label>
        <button class="primary" name="action" value="create">生成配对码</button></form></section>'''
        if private_enabled else '<p role="status">本站已停用 Agent 私人投递。仍可使用单本发布配置。</p>')
    return document(prefix, '我的 Agent', 'agents', header(prefix, True, guide=True, role=role) + f'''
        <main class="wrap account-page agent-page"><h1>我的 Agent</h1>
        <a class="text-link" href="{prefix}/skill#plans">安装与配对指南 {icon("arrow")}</a><a class="text-link" href="{prefix}/guide#plan">从计划草稿到首次授权 · 图解与指令</a>
        <p>默认只投递到私人书架。暂停或撤销将停止后续投递和分享，已公开的作品需另行撤下。本地制作计划请在电脑上管理。</p>
        <div class="space-summary"><b>私人书籍 {usage['count']} / {usage['books']} 本</b>
        <progress aria-label="私人书籍名额" max="{max(1,usage['books'])}" value="{min(usage['books'],usage['count'])}"></progress>
        <span>已用 {used/2**20:.2f} MiB</span></div>{warning}{notice_html}{stop_all}{pairing}
        {''.join(card(row) for row in rows if row['state']=='pending')}
        {''.join(card(row) for row in rows if row['state'] in ('active','paused'))}
        {create}
        {''.join(card(row) for row in rows if row['state'] not in ('pending','active','paused'))}</main>''' + footer())
