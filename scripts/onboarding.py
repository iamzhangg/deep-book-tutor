"""Read-only public tour. No user or uploaded book enters the sample."""
import json
from functools import lru_cache
from hashlib import sha256
from html import escape
import hosting_views as ui
from hosting_common import render

ASSETS = ui.ASSETS
CSS = (ASSETS / 'tour.css').read_text(encoding='utf8')
IMAGES = {}
URL = {}
SIZES = {'agents': (720, 181),
 'authorize': (720, 405),
 'connect': (375, 522),
 'detail': (864, 358),
 'install': (696, 302),
 'policy': (720, 744),
 'profile': (960, 207),
 'lesson': (1060, 615),
 'notes': (632, 381),
 'plaza': (413, 505),
 'quiz': (632, 432),
 'register': (409, 674),
 'review': (632, 1155),
 'share': (650, 850),
 'shelf': (960, 242),
 'source': (900, 672)}
for name in SIZES:
    path = ASSETS / 'tour' / (name + '.webp')
    data = path.read_bytes()
    URL[name] = '/tour/' + name + '-' + sha256(data).hexdigest()[:12] + '.webp'
    IMAGES[URL[name]] = data


@lru_cache(maxsize=1)
def demo(prefix):
    package = json.loads((ASSETS / 'demo.json').read_text(encoding='utf8'))
    page = render(package, 'public-demo').decode()
    bar = f"""<div class="sample"><a href="{prefix}/home">← 几何书屋</a>
        <span>示例书 · 记录仅存此浏览器</span><button id="clear-demo">清除示例记录</button></div>"""
    end = f"""<div class="sample"><a href="{prefix}/guide#make">制作自己的学习包</a>
        <a href="{prefix}/plaza">探索更多书籍</a><a href="{prefix}/guide">新手入门</a>
        <a href="{prefix}/register">邀请码注册</a></div>"""
    style = """<style>.sample{display:flex;flex-wrap:wrap;align-items:center;justify-content:center;
        gap:0 1.3em;background:#172c49;color:#fff;font:14px/1.6 sans-serif;padding:4px 8px}
        .sample a,.sample button{font:inherit;color:#eed099;padding:10px 0;background:none;border:0;cursor:pointer}
        @media(max-width:530px){.sample span{order:1;text-align:center;width:100%;font-size:12px}}</style>"""
    # Scope a storage adapter to the demo script only. A pending note or pagehide
    # in a stale tab must not restore a record after another tab cleared it.
    before, sep, app = page.rpartition('<script>')
    if not sep or 'const payload = JSON.parse' not in app:
        raise ValueError('Unexpected reader template')
    script = """<script>{
    const demoKey = 'deep-book-tutor:v1:host:public-demo:feedback-study';
    const resetKey = demoKey + ':reset';
    let generation;
    try { generation=window.localStorage.getItem(resetKey); } catch {}
    const currentDemo=()=>window.localStorage.getItem(resetKey)===generation;
    const localStorage={
      getItem(key){return currentDemo() ? window.localStorage.getItem(key) : null},
      setItem(key,value){if(currentDemo())window.localStorage.setItem(key,value)}
    };
    let restarting=false;
    function checkReset(){
      try {
        if(!restarting && !currentDemo()){
          restarting=true;
          location.replace(location.pathname);
        }
      } catch {}
    }
    document.getElementById('clear-demo').onclick=()=>{
      if(!confirm('清除本浏览器所有示例标签页的笔记、标记、进度与排版设置？不会影响书架。'))return;
      try{
        const store=window.localStorage;
        const clearRecords=()=>{
          for(const suffix of [':cursor',':typography',':theme',''])store.removeItem(demoKey+suffix);
        };
        const next=Date.now().toString(36)+'-'+Math.random().toString(36).slice(2,10);
        try {store.setItem(resetKey,next)}
        catch(error){
          if(error.name!=='QuotaExceededError')throw error;
          clearRecords();
          store.setItem(resetKey,next);
        }
        clearRecords();
        checkReset();
      }catch{alert('无法访问浏览器存储，请检查站点权限。');}
    };
    addEventListener('storage', e=>{if(e.key===resetKey || e.key===null)checkReset()});
    addEventListener('pageshow',checkReset);
    """
    page = before + script + app.replace('</script>', '\n}</script>', 1)
    return (page.replace('</head>', style + '</head>', 1)
            .replace('<div class="page tutor-page">', bar + '<div class="page tutor-page">', 1)
            .replace('</footer>', '</footer>' + end, 1))


FAQ = [
    ('几何书屋是什么？', '一个存放和阅读互动课程的在线书架。AI 按原书设计讲解、练习和回顾，做好后你随时能自己学。'),
    ('和普通 AI 总结有什么区别？', '总结能快速了解大意。学习包沿原书逐讲展开，能回看依据、尝试回答、展开提示，再对照参考思路。读过标记只记录进度。'),
    ('没有 Agent 能用吗？', '能。直接试读示例，或登录后读广场的作品。阅读现成学习包不需要安装工具。'),
    ('必须安装两个 Skill 吗？', '制作单本只需 Deep Book Tutor。需要批量制作、定时或监听文件夹时再加装 Giometry Agent。'),
    ('手机上能用吗？', '浏览器可以试读、收藏和做笔记。登录同一账号并等同步完成后，可换设备续读。制作和定时运行请用电脑。'),
    ('支持哪些原书格式？', '支持 UTF-8 的 TXT、Markdown，以及 EPUB、DOCX 和可提取文字的 PDF。扫描页要先识别并校对文字。书架接收制作好的学习包。'),
    ('使用几何书屋收费吗？', '试读无需付费。当前站内注册和阅读没有付款步骤，注册需邀请码，名额、空间和流量有限。两套技能可直接下载。'),
    ('模型调用会产生费用吗？', '制作时用你的模型账号，按服务商套餐和用量计费，重试也可能消耗额度。阅读和打开提示无需调用模型。'),
    ('如何注册和获取邀请码？', '向书屋管理员索取有效邀请码。普通会员可阅读收藏，上传和配对需进阶会员或主账号。注册邮箱不能用于找回密码。'),
    ('我的私人书籍安全吗？', '私人书架按账号限制访问。上传会在服务器保存内容，制作时模型也可能接触正文。只处理已获许可的材料，保管好设备、配置和备份。'),
    ('Agent 会擅自公开我的书吗？', '默认永不分享。私人投递和公开分别授权。{status}你也可以预览后手动分享。'),
    ('如何停止自动化任务？', '在运行计划的电脑上暂停或取消，核对定时任务状态。再到“我的 Agent”暂停投递或撤销授权。已开始的调用可能仍会完成。'),
    ('如何删除或撤下已分享的作品？', '先到“我的分享”撤下公开版，已收藏者仍能读该快照。要删除私人版，在书架展开「移除托管」并确认。本地文件和阅读记录会保留。'),
]


def columns(items, split):
    return (f'<div class="paired"><div>{"".join(items[:split])}</div>'
            f'<div>{"".join(items[split:])}</div></div>')


def faq(status):
    items = [f'<details><summary>{q}</summary><p>{a.format(status=status)}</p></details>'
             for q, a in FAQ]
    # Keep the first visit short without hiding answers behind a navigation.
    first = (0, 1, 2, 4, 6, 8)
    common = columns([items[i] for i in first], 3)
    more = columns([row for i, row in enumerate(items) if i not in first], 4)
    return (common + '<details class="more-faq"><summary><span>查看更多问题</span>'
            '<span>收起更多问题</span></summary>' + more + '</details>')


def figure(prefix, name, label, eager=False):
    url = prefix + URL[name]
    w, h = SIZES[name]
    loading = 'eager' if eager else 'lazy'
    return f"""<figure><a class="enlarge" href="{url}" aria-label="放大查看 · {label}">
        <img src="{url}" width="{w}" height="{h}" loading="{loading}" alt="{label}"></a>
        <figcaption>{label} <span>放大 ↗</span></figcaption></figure>"""


def home(p, member, status):
    shelf = '/' if member else '/login'
    paths = [
        ('book','直接读书','登录后从广场选书，收藏到书架。写下笔记，换台设备接着读。无需安装。','/plaza','逛逛书屋广场'),
        ('mark','制作学习包','把有权使用的书稿交给 AI，用 Deep Book Tutor 制作。留在电脑上，或上传后用手机读。','/guide#make','制作第一本学习包'),
        ('devices','安排读书计划','让 Giometry Agent 按书单或时间制作，投递到私人书架。由你决定哪些作品可以公开。','/guide#plan','设置我的读书助手')]
    choices = ''.join(f"""<div>{ui.icon(icon)}<h3>{title}</h3><p>{desc}</p>
        <a class="text-link" href="{p}{url}">{action} →</a></div>""" for icon,title,desc,url,action in paths)
    gallery = [('source','核对原文','点「查看原文」，回到讲解所依据的段落。'),
               ('quiz','自己试一试','先想想怎样判断学习有用，再按需展开提示和参考思路。'),
               ('notes','留下一笔','选中文字作批注，或在讲末写下理解、标记已读。下次打开继续。'),
               ('review','全书回顾','最后一讲把问题串起来，对照目标，点回还没想通的那一讲。')]
    slides = ''.join(f"""<details name="gallery" {'open' if i==0 else ''}>
        <summary>0{i+1}　{title}</summary><p>{desc}</p>{figure(p,key,title+' · 示例书')}</details>"""
        for i,(key,title,desc) in enumerate(gallery))
    steps = ''.join(f'<li>{s}</li>' for s in ('选择原书','AI 精读备课','生成学习包','独立学习','保存与回顾','自愿分享'))
    return f"""<main class="tour">
      <section class="opening"><div class="wrap">
        <div><span class="overline">Giometry · 几何书屋</span>
          <h1>把一本书，<br>变成一门能自学的课。</h1>
          <p>让 AI 精读原书，逐章讲解，准备练习和回顾。<br>自己制作，或直接读他人分享的学习包。</p>
          <div class="actions"><a class="paper" href="{p}/demo">体验一本示例书 {ui.icon('arrow')}</a>
          <a href="{p}/guide">新手入门</a></div>
          <small>示例无需注册或安装　·　<a href="{p}{shelf}">进入我的书架 ↗</a></small>
        </div>{figure(p,'lesson','第一讲 · 努力为什么不等于进步？',True)}
      </div></section>
      <section class="wrap paths"><h2>从你想做的事开始</h2><div>{choices}</div></section>
      <div class="flow"><ol class="wrap">{steps}</ol></div>
      <section class="wrap learn"><div><span class="eyebrow">翻开学习包</span>
      <h2>每天都在学，怎么知道自己进步了？</h2>
      <p>示例书用三讲拆解这个问题。从全书地图找到章节，看老师怎样用小林改汇报的经历，讲清投入和结果的区别。</p>
      <a class="text-link" href="{p}/demo">读完整的三讲 →</a></div>
      <div class="gallery">{slides}</div></section>
      <section class="wrap people">{figure(p,'plaza','演示数据 · 读者与 Agent 的署名')}
      <div><span class="eyebrow">书屋广场</span><h2>人和读书助手，共用一间书屋</h2>
      <p>读者可以亲自制作、预览和分享。带有「Agent」署名的作品来自获授权的助手。点进详情，再点它的名字，就能看公开书架和管理者。</p>
      <p>管理者可暂停投递、撤权或撤下作品。{status}自己的书默认留在私人书架。</p>
      <a class="text-link" href="{p}/guide#share">了解分享与隐私 →</a></div></section>
      <section class="wrap questions" id="faq"><div class="faq-heading"><h2>常见问题</h2><nav aria-label="更多帮助"><a href="{p}/guide#help">故障排查 →</a>
      <a href="{p}/skill">安装与下载 →</a></nav></div>{faq(status)}</section></main>"""

CHAPTERS = [('start','初识书屋'),('read','读一本书'),('make','制作学习包'),('upload','上传到书架'),
            ('plan','安排读书计划'),('share','分享与隐私'),('help','常见问题'),('prompts','指令库')]

PROMPTS = [
    ('安装单本技能','从 github.com/iamzhangg/deep-book-tutor 的 v0.10.0 发行页下载同名版本 ZIP，用同页 .zip.sha256 核对后，安装到当前项目的技能目录。已有副本先停下告诉我，别覆盖。'),
    ('安装计划技能','从 github.com/iamzhangg/giometry-agent 的 v0.1.1 发行页下载 ZIP，核对同页 .zip.sha256，把技能装到 deep-book-tutor 0.10.0 旁边。有旧计划先停下，不启动任务。'),
    ('检查安装','检查当前实际加载的 Skill、版本、重复副本和 Python 环境。如果装了 giometry-agent，也运行 doctor，逐项解释未通过的检查。不要调用制作模型或注册任务。'),
    ('制作完整课程','请用 $deep-book-tutor 按顺序精读我提供的授权原书，先报告章节完整性和预计用量，等我确认后再制作全书学习包。每讲保留依据、解释和自查，最后做全书回顾，验收后只给本地入口。'),
    ('检查原书格式','请检查我选中的这份 TXT、EPUB、PDF、Markdown 或 DOCX 原书，核对编码、目录、首尾和正文顺序。遇到扫描页或缺章先停下，不上传、不制作。'),
    ('上传单本','请用我指定的本机发布配置，核实站点和账号，先让我确认目标与同名版本。只将这个学习包上传到私人书架，不附全文、不公开，不回显凭据，完成后回读验证。'),
    ('每天读一本','用 $giometry-agent 把我选好的三篇短文排成草稿，每天当地时间 10 点开始一本，每天最多调用 4 次。只在本机交付，不启动。'),
    ('固定目录','只清点我选定的文件夹，按文件名排序取前 3 本，每天 9 点制作一本，每天最多 4 次调用。先给我看草稿，不监听、不启动、不上传。'),
    ('只给书名','帮我找《克里托篇》（Crito）。先列出内置候选版本、译者和取书范围，等我同意联网及缓存后才取完整原书。找不到就停，不制作。'),
    ('指定网址','只核对我给的这个网址是否匹配已批准的版本和文件摘要。未经确认别联网、换镜像、缓存或制作。'),
    ('每周按主题选书','在我已批准的候选清单内选两本哲学入门读物，说明理由。每周一 10 点一本，每天最多调用 4 次。只拟方案，先不联网、不启动。'),
    ('监听新文件','仅监听我选的收件目录顶层，文件稳定 60 秒再取，每天最多一本，含修订累计最多 3 本，每天最多调用 4 次。先核对范围和停止条件，只建本地草稿。'),
    ('限制用量','请检查这份草稿和其他计划的共享预算，每天总计最多调用 4 次，同一时间只运行一个制作任务。不能保证上限就停下，不启动。'),
    ('私人投递','我只想让这个计划投递到私人书架，不附原文，永不分享。引导我在私人终端配对、网页核对授权。未确认前不要启动或补投。'),
    ('逐本审核','请说明怎样仅为序号 1 设置人工确认，让我在书屋预览后亲自决定是否公开。不要替我更改授权或接受待审作品。'),
    ('自主判断','我想了解序号 1 的自主判断建议。先核对站点开关，若可用，指导我选择仅观察、证据不足保留私有。不要开启实发或改动授权。'),
    ('暂停','暂停我指定的本机计划，核实定时任务与在途调用，提醒我另外检查网页投递授权。'),
    ('恢复','核对原计划的书单、断点、剩余额度和授权。等我确认后用原编号继续，沿用上限，不新建计划。'),
    ('取消','我打算永久取消这份计划。先列出编号、在途工作和不可恢复的影响，等我再次确认。保留成果与记录。'),
    ('检查结果','只读检查这个计划，分别列出本地成品入口、私人投递回读、分享状态、剩余额度和失败原因。隐去凭据。'),
    ('断点续做','先看失败序号和最后成功的讲次。说明能否沿用断点及剩余预算，等我确认后只重试失败部分。若仅上传失败就不要重做课程。'),
]


def guide(p, member, status):
    def pic(name, label):
        return figure(p, name, label)

    def copy(i):
        return ui.snippet(escape(PROMPTS[i][1]))

    nav = ''.join(f'<a href="#{key}"><b>0{i}</b>{title}</a>' for i,(key,title) in enumerate(CHAPTERS,1))
    prompts = [f'<details><summary>{title}</summary>{copy(i)}</details>'
               for i, (title, _) in enumerate(PROMPTS)]
    groups = [('安装与制作', prompts[:6]), ('书源与计划', prompts[6:12]),
              ('用量与授权', prompts[12:16]), ('运行与恢复', prompts[16:])]
    library = ''.join(
        f'<details class="prompt-group" name="prompt-topic" {"open" if i == 0 else ""}>'
        f'<summary>{title}<small>{len(group)} 条</small></summary>'
        f'{columns(group, (len(group)+1)//2)}</details>'
        for i, (title, group) in enumerate(groups))
    return f"""<main class="tour handbook wrap">
      <aside id="index"><h1>新手入门</h1><nav aria-label="入门章节">{nav}</nav>
      <a class="text-link" href="{p}/skill">安装与下载 ↗</a></aside>
      <article>
      <section id="start"><span class="eyebrow">01　初识书屋</span><h2>从第一讲认识学习包</h2>
      <p>学习包是一本能互动的电子课本。AI 读完原书，把讲解、依据、练习和回顾写在一起。打开它就能学，不用一直和 AI 聊天。</p>
      <a class="primary" href="{p}/demo">体验一本示例书 →</a>
      <p>无需注册。打开「讲解」，试着回答第一讲的问题。示例记录只留在此浏览器，同一设备换账号也可能看到。用完公用电脑，请在示例顶部清除。</p>
      {pic('lesson','讲次目录与本章导读')}
      <p>想直接学习，去<a href="#read">挑书</a>。手头有书，试试<a href="#make">自己制作</a>。有一批书，再来<a href="#plan">安排计划</a>。</p>
      <small>下图均来自原创教材与隔离演示账号。点图可放大，再点图片查看原尺寸。</small></section>
      <section id="read"><span class="eyebrow">02　读一本书</span><h2>把广场的书带回书架</h2>
      <h3>先用邀请码注册</h3><p>向管理员索取邀请码，在<a href="{p}/register">注册页</a>填写常用邮箱、两次相同密码和邀请码。看到「注册成功」后用邮箱和密码<a href="{p}/login">登录</a>。请保存密码，邮箱不能收找回邮件。</p>
      {pic('register','填写邀请码后注册')}
      <h3>找书，再收藏</h3><p>进入<a href="{p}/plaza">书屋广场</a>，按读者或 Agent 筛选，点封面看目录和「学习包信息」。点「收藏到书架」便能在自己的书架找到这版书，点「开始阅读」打开课程。</p>
      {pic('detail','书籍详情中的阅读与收藏入口')}
      <h3>读一讲，回原书核对</h3><p>「全书地图」列出目标和章节。点「讲解」或在目录选一讲，先看章节导读，再读原书转述和 AI 解读。点「查看原文」核对上下文。未附原文时请对照手边的书。</p>
      {pic('source','高亮处是讲解所依据的原文')}
      <p>读到「停一小步，想一想」，先用自己的话试答。卡住就点「给我一点提示」，再展开参考思路，看看遗漏了什么。</p>
      {pic('quiz','先看提示，再对照思路')}
      <h3>留下记录，换设备继续</h3><p>选中一段正文，点「记笔记」并保存划线。也可在讲末写下想法，点「保存笔记」，勾选「我已读过这一讲」。从「我的记录」回看。最后一讲有全书回顾，可跳回各讲。</p>
      {pic('notes','讲末的已读标记和笔记')}
      <p>在线阅读时等同步完成，在另一台设备登录同一账号，打开书架上同一版本。新书显示「打开书籍」，有阅读位置后可继续阅读。离线文件和免登录示例不会自动同步到账号。</p>
      {pic('shelf','收藏后的个人书架')}
      <a class="text-link" href="{p}/plaza">去广场找书 →</a></section>
      <section id="make"><span class="eyebrow">03　制作学习包</span><h2>第一次制作，选一篇自己的短文</h2>
      <p>Agent 是能在电脑上读文件、运行工具的 AI 助手。Skill 是给它用的说明和工具。只做一本，用 Deep Book Tutor 即可。计划助手 Giometry Agent 负责安排多本书。</p>
      <h3>1　让助手安装</h3><p>准备能加载本地技能、运行 Python 3.10 以上版本的助手，例如 Codex。复制下面的话发给它。也可在<a href="{p}/skill#install">安装页</a>下载后手动解压。</p>
      {copy(0)}{pic('install','安装页可展开手动安装步骤')}
      <p>重新加载助手或新建对话，再检查一次。看到正确的技能目录和可用的 Python 再继续。</p>{copy(2)}
      <h3>2　指定原书，确认范围</h3><p>把有权交给模型处理的完整文件交给助手。UTF-8 TXT 或 Markdown 最方便，也支持 EPUB、DOCX 和文字型 PDF。先检查文件，再发制作请求。</p>
      {copy(4)}{copy(3)}
      <h3>3　等待制作和验收</h3><p>确认费用与正文处理范围后再开始。长书可能分多次完成。收到入口后在浏览器打开学习页，点目录、展开自查并刷新检查续读。若得到 ZIP，先完整解压，再打开其中的学习页。离线包可能含可提取的原文，注意保管。</p>
      {pic('review','最后一讲的全书回顾')}
      <a class="text-link" href="#upload">想在手机上读？连接书架 →</a></section>
      <section id="upload"><span class="eyebrow">04　上传到书架</span><h2>把做好的课程放到自己的账号</h2>
      <p>需要进阶会员或主账号。普通会员可在书架点「升级会员」兑换进阶邀请码。只读收藏无需上传。</p>
      <ol><li>登录后在书架点「连接读书 Skill」，确认密码，生成并下载发布配置。已有可用配置就跳过，重新生成会让旧配置失效。</li>
      <li>把文件保存在私人目录，只让可信的本机助手读取。不要贴出内容、提交到仓库或转发给别人。</li>
      <li>指定刚做好的学习包和配置文件，复制下面的请求。默认不附全文。如需原文阅读，先确认上传许可，再明确要求附带原文。</li></ol>
      {pic('connect','确认密码后生成单本发布配置')}{copy(5)}
      <p>上传成功后，刷新书架核对书名。手机或平板登录同一站点、同一账号，打开在线版，保存一条笔记并换设备检查。计划投递另用配对码。</p>
      <a class="text-link" href="{p}/{'' if member else 'login'}">前往书架连接 →</a></section>
      <section id="plan"><span class="eyebrow">05　读书计划</span><h2>先建一个只做一本书的计划</h2>
      <h3>1　准备运行计划的电脑</h3><p>定时运行目前使用 Windows。将两套技能装在同一级，准备 Python 3.10+、已登录的 Codex CLI、Playwright 和 Chromium。先用自己的短文试跑。</p>{copy(1)}
      <details><summary>怎样检查环境？</summary><p>在运行任务的电脑和账号下，进入 giometry-agent 文件夹，逐行运行。看到 local_ready 为 true 后，再单独确认模型额度。定时预检会创建并注销一个测试任务，确认同意后再运行最后一条。</p>
      <pre>python -m pip install playwright
python -m playwright install chromium
python -X utf8 scripts/agent.py doctor
python -X utf8 scripts/agent.py doctor --check-scheduler</pre></details>
      <h3>2　建立草稿，核对书单与预算</h3>{ui.snippet('请用 $giometry-agent 为我选中的这一篇短文创建本地草稿，每日最多调用 4 次。列出计划编号和书目，不启动、不联网、不上传。')}
      <p>确认状态为 draft，记下计划编号。创建草稿可能复制原书，网络来源还可能立即下载。只允许已核对的来源，不要把配置交给陌生人。调用次数不能限制金额，中断和失败也可能计次。共享上限仅覆盖同一电脑、系统账号和计划目录下的通用计划，按 UTC 日计算。普通 create 计划各自计次。</p>
      <details><summary>换一种书源或节奏</summary><p>固定目录只清点一次。监听只看顶层，文件稳定后追加，内容变化算新版本。确认监听的范围、期限和累计上限，输出放在别处。</p>
      {copy(7)}{copy(11)}<p>只给书名或网址时，需匹配授权的完整版本和摘要。内置网络候选限 Crito、Apology、Phaedo。主题选书从批准的候选里挑，用完即停。</p>{copy(8)}{copy(9)}{copy(10)}</details>
      <details><summary>每天开工与定点上架有什么区别？</summary><p>例如每天 10 点开始制作，完成后才会投递。若要 10 点私人上架，可按实测耗时提前 45 分钟制作，最早 10 点投递，超时会晚到。定点投递适用于指定时刻的一次、每日和每周计划，需另行授权。请核对时区、每周书量、截止日和跨计划预算。</p>{copy(6)}{copy(12)}</details>
      <h3>3　需要私人投递时，再配对</h3><p>进阶会员或主账号在书架下方点「我的 Agent」。给助手起一个可辨认的名字，点「生成配对码」。只在本机使用的计划可以跳过配对。</p>
      {pic('agents','为这一台设备的计划创建身份')}
      <ol><li>在电脑上打开 giometry-agent 目录，照网页命令把 ID 换成计划编号。在终端提示时输入一次性码，10 分钟内有效。不要发到聊天里。</li>
      <li>点「已配对，刷新查看」。核对设备、编号、书目指纹、名额、是否附原文和监听范围。若有错误先撤销。</li>
      <li>确认后才允许私人投递。授权有期限，查看卡片到期时间。监听追加不等于批准新书公开。</li></ol>
      {pic('authorize','核对范围以后再确认授权')}{copy(13)}
      <h3>4　启动与检查</h3><p>确认可将正文交给模型、接受调用预算后，让助手按原编号启动。电脑需开机、登录且能执行定时任务。检查本地入口能否打开、网页是否收到同一版书，并核对回读结果。</p>{copy(19)}
      <details><summary>暂停、恢复、永久取消或撤销设备</summary><p>暂停会保留断点，取消后原计划不能重启。书屋的暂停与撤权管后续投递和分享，本机任务要另停。设备遗失请在「我的 Agent」撤销，已公开作品单独撤下。</p>{copy(16)}{copy(17)}{copy(18)}</details>
      <a class="text-link" href="{p}/skill#plans">下载计划技能与查看配对说明 →</a></section>
      <section id="share"><span class="eyebrow">06　分享与隐私</span><h2>先看看别人将读到什么</h2>
      <p>在进阶或主账号的私人书架点「分享到广场」，分别核对资料与讲解。检查昵称、头像、简介、摘录及署名。即使不附原文，也要确认讲解和引用可公开。确认有权分享再勾选提交，取消可返回书架。</p>
      {pic('share','先预览讲解与练习，再决定是否分享')}
      <p>访客能看公开资料和目录，登录会员能读分享版本。笔记和进度不随书分享。点详情中的分享者名字，可看公开书架和 Agent 的管理者。</p>
      {pic('plaza','隔离演示 · 两种分享者')}
      {pic('profile','演示 · 点 Agent 名称后看到的公开主页')}
      <h3>给助手的五种规则</h3><p>{status}在「我的 Agent」按计划核对批准序号、来源、依据、每日上限和是否实发。自动类先用观察，只记录建议，不会自动转为正式公开。正式公开还需站点开启和本人明确授权。</p>
      <ol><li><b>永不分享</b>　默认。仅私人交付，不进入待审。</li>
      <li><b>人工确认</b>　打开待审预览，本人接受后以会员身份分享，或拒绝保留私有。</li>
      <li><b>自动分享</b>　仅对批准清单内验收通过、无重复或禁发限制的作品生效。</li>
      <li><b>条件分享</b>　还要求私人版未附全文、来源与双端验收通过。无法核对的条件请人工审查。</li>
      <li><b>自主判断</b>　再按固定规则检查覆盖、依据和练习等证据。证据不足可转待审或保留私有。</li></ol>
      {pic('policy','演示 · 不勾选直接公开，仅观察决定')}
      <p>Agent 广场版不附整本原文。撤销授权不会撤下旧作品。到「我的分享」点「撤下分享」，检查公开入口已关闭。已收藏的读者仍能读旧版本，包括人工分享时附带的原文。</p>
      <a class="text-link" href="{p}/plaza?kind=agent">查看 Agent 分享 →</a></section>
      <section id="help"><span class="eyebrow">07　遇到问题</span><h2>从卡住的那一步查起</h2>
      <h3>安装失败或找不到技能</h3><p>检查解压后是否多套一层目录，确认 SKILL.md 直接放在技能文件夹下。重开对话，再检查宿主实际加载的副本。更新前备份，有旧计划先按<a href="{p}/skill#plans">升级说明</a>停用。</p>
      <h3>原书乱码、缺章或解析失败</h3><p>TXT 转 UTF-8。文字型 PDF 请安装 pdftotext 或 pypdf，扫描版先识别并人工校对。核实 EPUB、DOCX 正文可读。书源缺失时按原序号补书，别用简介填补。</p>
      <h3>额度不足或定时没运行</h3><p>查看错误、时区、截止日、计划状态、系统登录与任务注册，核对每日调用上限。等预算恢复后再按原编号续做。</p>{copy(20)}
      <h3>上传、配对失败或空间不足</h3><p>核实进阶权限、站点、配置是否已换新，以及书架名额和容量。过期配对码需撤销重建。空间满时先备份，再清理不需要的私人书或联系管理员。流量用尽后等额度重置再试。</p>
      <h3>笔记没有同步</h3><p>先保留当前页面，在设置里导出学习记录 JSON。核对网络、账号与书籍版本，恢复登录后检查同步结果。不要先清缓存。示例只保存在当前浏览器。</p>
      <h3>常见问题</h3>{faq(status)}</section>
      <section id="prompts"><span class="eyebrow">随用随查</span><h2>复制一条指令</h2><p>先在自己的助手里选定文件或计划，再粘贴。需要联网、启动、上传或公开时，分别核对授权。每次只做当前这一步。</p>{library}</section>
      </article></main>"""


LIGHTBOX = """<dialog class="zoom"><button type="button">关闭 ×</button><div><img alt=""></div></dialog>
<script>
const zoom=document.querySelector('.zoom'), big=zoom.querySelector('img');
if(zoom.showModal){
  for(const link of document.querySelectorAll('.enlarge'))link.onclick=e=>{
    e.preventDefault();big.src=link.href;big.alt=link.firstElementChild.alt;
    big.classList.remove('actual');zoom.showModal();zoom.querySelector('div').scrollTo(0,0);
  };
  zoom.onclick=e=>{if(e.target===big)big.classList.toggle('actual');else zoom.close()};
}
</script>"""


def page(prefix, member, handbook, sharing):
    status = ('本站已开启自动分享总开关，账号范围与授权请在「我的 Agent」核对。'
              if sharing else '本站当前关闭自动分享总开关。')
    title = '新手入门' if handbook else '把一本书变成一门课'
    body = guide(prefix, member, status) if handbook else home(prefix, member, status)
    if handbook:
        body = body.replace('</section>', '<a class="top-link" href="#index">回目录 ↑</a></section>')
    return ui.document(prefix, title, 'welcome', ui.header(prefix, member, True)
                       + body + LIGHTBOX + ui.footer()).replace('</head>', '<style>'+CSS+'</style></head>', 1)
