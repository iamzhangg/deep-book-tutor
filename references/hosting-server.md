# Giometry · 几何书屋（hosting/1）

*A Reading Room by Gio*

用于自带服务器或小规模邀请托管。依赖 Python 3.10+ 标准库、SQLite、现有 HTTPS 反向代理。复制完整 Skill 目录供服务读取 scripts/assets，不在技能目录中保存服务数据库。保存学习网页与个人学习记录，支持跨设备同步，不托管模型或执行用户上传程序。

## 初始化、签发与撤销

空间所有者是邀请码管理员。管理权限来自服务器管理账号；`owner.json` 只是所有者自己的发布／阅读配置，不能签发邀请，也不要分给其他人。当前管理通过服务器命令行或有相应授权的 Agent 完成，没有网页发码后台。

### 给用户发放邀请

先部署服务并验证外网 HTTPS、账号隔离及可用额度，然后才签发真实邀请。每人一份，使用独立文件名，默认一次兑换、72 小时内有效、50MiB 存储和最多 25 本书；有效期是兑换期限，不是兑换后账号的使用期限。默认服务最多 20 个账号（含所有者），实际发放数量需结合整体容量与免费资源余量。

管理员可对 Agent 说：“给 3 位朋友各生成一份几何书屋邀请，72 小时内兑换，每人 50MiB、最多 25 本书，保存到我的私人目录。”Agent 先核对服务已上线和名额，对每份执行下方 invite 命令，使用不同输出文件名；未获得具体发送授权时只交付文件，不代发消息。管理员将对应邀请 JSON 私下发给各自用户即可，文件包含服务地址和邀请码，不含管理员密码。

用户可直接打开服务的 `/register`，输入邀请码、邮箱及至少 6 位密码注册独立账号；也保留邀请文件交给 Agent 自动兑换的兼容路径。管理员可以私下发送网址和邀请码，无需把用户密码交给 Agent。邀请属于持有者凭证，不绑定姓名或邮箱；不要把同一码发给多人。管理员在本机私人记录中维护“接收者—邀请文件—已兑换账号 ID”的对应，账号 ID 从兑换结果或服务器管理记录核对，不推测。

发错或未兑换时撤销对应邀请；已经兑换后若要停止访问，须撤销账号。撤销邀请码本身不会停用已兑换的账号。一次性邀请用完不需为同一人每本书重新签发。

以下路径和域名是示例，按已授权的服务器实际情况替换；不自动申请云资源。将 `/var/lib/deep-book-tutor` 的访问限制给专用服务账号，目录 0700，凭据文件 0600。预留数据库事务临时空间和备份空间，不能把逻辑书籍配额当磁盘硬配额。

```text
python3 <skill>/scripts/hosting_server.py --data /var/lib/deep-book-tutor init --base-url https://books.example.com/library/ --max-users 20 --total-mb 500 --daily-mb 256 --user-daily-mb 64
python3 <skill>/scripts/hosting_server.py --data /var/lib/deep-book-tutor owner --out <私人目录>/owner.json --quota-mb 50 --books 25
python3 <skill>/scripts/hosting_server.py --data /var/lib/deep-book-tutor invite --out <私人目录>/invite.json --hours 72 --quota-mb 50 --books 25
python3 <skill>/scripts/hosting_server.py --data /var/lib/deep-book-tutor serve --port 8791
python3 <skill>/scripts/hosting_server.py --data /var/lib/deep-book-tutor revoke --user <user_id>
python3 <skill>/scripts/hosting_server.py --data /var/lib/deep-book-tutor revoke-invite --file <私人目录>/invite.json
```

owner 文件可直接用于 publish.py --profile。邀请文件单独私下交付给获邀用户，不发送 owner 凭据。撤销账户立即阻止发布和登录、使已有会话失效，保留书籍数据；撤销邀请码只影响兑换，不撤销已创建账户。停用账户仍占用户名额和容量，避免通过反复停用绕过整体上限。本版不提供在线管理员面板或删除账户；个人容量不足可自动淘汰旧书，规则见下方。账户数据删除由管理员先导出、备份后另行处理。

新初始化不覆盖已有数据库或配置；输出凭据文件已存在时停止。已有实例启动可恢复数据。配置配额保存在数据目录 config.json；管理员修改后重启生效。不得根据客户端请求增加额度。仅本地开发可加 init --dev-local，且只能使用 localhost/127.0.0.1 HTTP 地址，严禁在生产使用开发配置。

## HTTPS 代理与运行账号

进程固定监听 127.0.0.1，不把 8791 直接暴露公网。生产 URL 必须 HTTPS。推荐由现有 Nginx 保留完整路径转发，`/library/` 要与 base-url 路径一致。以下限制只用于本服务，先检查已有配置命名、端口与路径，验证 nginx -t 后再 reload。

```nginx
# http 上下文：所有访问者合计，而不是每个 IP 各有一份。
limit_req_zone $server_name zone=dbt_requests:1m rate=5r/s;
limit_conn_zone $server_name zone=dbt_connections:1m;

# 已有 HTTPS server 内：proxy_pass 不加末尾 /，保留 /library/ 前缀。
location = /library { return 302 /library/; }
location ^~ /library/ {
    client_max_body_size 12m;
    client_body_timeout 20s;
    limit_req zone=dbt_requests burst=10 nodelay;
    limit_conn dbt_connections 8;
    limit_rate 64k;
    proxy_pass http://127.0.0.1:8791;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_connect_timeout 5s;
    proxy_read_timeout 45s;
    proxy_send_timeout 45s;
    proxy_buffering off;
    access_log off;
}
```

用专用非 root 系统用户运行，服务只需读取技能文件、写入数据目录。可用 systemd 启动，设置 `User`、`WorkingDirectory`、`ExecStart`、`Restart=on-failure`、`UMask=0077`、`NoNewPrivileges=true`、`PrivateTmp=true`、`ProtectSystem=strict`、`ProtectHome=true`，仅给数据目录 `ReadWritePaths`。确认实际目录权限后配置，不为省事给所有目录写权限。升级先停止服务并备份数据库和 config，再更换程序、启动、验证；SQLite 文件备份需停机或使用 SQLite backup API，不能复制正在写入的单个文件冒充一致备份。

## 权限与数据协议

- `GET /v1/capabilities`：公布协议版本、最大请求体、存储策略与 `web_registration` 能力，供客户端检查。
- `record_sync:true` 表示支持学习记录同步；`GET/POST /v1/books/<slug>/records` 使用阅读 Cookie 和 X-Reading-Account 双重匹配，POST 还需同源 Origin。请求中的 session 按事件 ID 合并，cursor 和 cursor_version 独立作乐观版本检查；旧位置冲突仍保存新增笔记。同一 cursor 的请求重试幂等。GET 返回 ETag，匹配时为 304。
- `/skill`、`/skill/download`：公开介绍、安装引导与当前配套 ZIP；下载仅允许 PUBLIC_FILES 的文件，不包含数据库、账号配置、书籍或其他服务器目录。
- `/register`：邮箱格式账号、6–128 位密码、确认密码和邀请码。服务端检查邮箱唯一（忽略大小写）、邀请有效性与人数上限；事务内创建账号并消费邀请。邮箱未验证归属，不提供邮件验证或邮件找回。
- `/connect`：登录用户再次确认密码，生成并下载个人发布配置；只包含发布令牌，不含密码。每次生成替换旧令牌；文件下载失败可再次生成。该操作不影响阅读会话或书库。
- `POST /v1/reading-session`：有效 Bearer 发布令牌换取 5 分钟、仅本人书库的阅读会话，供无密码配置完成发布验收；校验后退出。撤销账户后会话失效。
- `POST /v1/redeem`：邀请码 + 客户端生成的随机发布令牌和随机阅读密码，返回账号 ID。事务保证一次兑换；同邀请码、同两份凭据可安全重试，其他凭据拒绝。失效邀请码不建立账户。
- `GET /v1/status`：Bearer 发布令牌，返回本账号 ID、已用容量、书数及上限。
- capabilities 和 status 均返回 `storage_policy`：`oldest` 为容量不足淘汰最早上传，`reject` 为容量不足拒绝。成功发布的 `evicted` 列表列出本次移除的书目路径、标题和字节数。
- `POST /v1/books/<slug>`：Bearer 发布令牌，正文仅允许 book 与 source_reader。账户 ID 取自认证，客户端不能指定别人的书库。替换同 slug 时要求 book.id 一致。
- `/login`、`/logout`、`/`、`/books/<slug>/`：浏览器阅读入口；阅读凭据换取 7 天会话，生产 cookie 为 Secure、HttpOnly、SameSite=Strict。逐次检查账户有效性。读取按当前登录账号查找同名书目，不暴露其他人的列表。

发布令牌和兼容模式阅读密码为高熵随机值，数据库只存 SHA-256 哈希。网页自设密码使用随机盐与 PBKDF2-HMAC-SHA256（600000 次），不保存明文；注册页面和服务端同时限制密码长度。旧数据库启动时新增可空邮箱字段与唯一索引，原账号 ID、密码、会话和书籍不变。注册与配置下载要求同源 Origin，并共用登录尝试限流。没有网络管理员 API，邀请签发与撤销只在服务器命令行执行。程序不输出访问日志或密码；反向代理也不要记录请求体。

不接受原始 HTML、JavaScript、ZIP 或任意路径文件。服务端校验 book 结构、原文段落和引用范围后，使用安装目录中的可信模板重建页面，脚本数据转义，用户字符串以文本渲染。不能自行改成“直接保存 index.html 上传”：同域托管任意脚本会破坏用户隔离。生产需将本服务置于可信、无任意脚本上传的站点来源；不与不可信的其他网页应用共享域名。

## 限额和故障边界

默认最多 20 个账号（包括 owner）、每本请求 12MiB、生成页面 16MiB、总书籍 500MiB。邀请决定个人书数与容量。全局每天 256MiB、个人每天 64MiB 响应正文额度，按 UTC 日重置，数据库记录预算，重启或新会话不会重置。配额是示例默认值，需根据实际免费资源余量调整。

learning_records 表独立保存账号／book.id 对应的事件和最后阅读位置，内容更新与书籍淘汰不删除学习记录。单书记录上限 2MiB／10000 事件，每账号记录上限 5MiB，与书籍容量独立；同步响应也计入既有每日流量额度，不新建收费存储。同步失败或容量满时不丢弃旧记录。管理员删除账号时还需处理其学习记录，先备份再按授权执行。

升级前先停止服务，备份数据库、配置和全部程序。启动新版时自动为 learning_records 增加可空的 sync_token 字段，用于判断轮询时记录是否变化。旧记录在下次写入时获得标记。旧版使用固定列数写入，回滚时请在保留升级后新增记录的备份后，将数据库与程序一起恢复到兼容版本。

升级旧站还需检查阅读器版本，并用新可信模板重建已存网页，显式开启 cloud_sync；保持原书 book/source_reader、账号命名空间和首次上传顺序。只替换脚本文件不会改变数据库里已保存的 HTML。重建后核对个人／全局容量，不为升级自动淘汰用户书籍；新页面哈希变化是正常结果。已打开的旧页面需刷新，浏览器原笔记会在第一次同步时合并。

新建服务默认 `--storage-policy oldest`：仅当本次上传会超出个人容量时，按首次成功上传顺序删除本人最早的托管书籍，直至本次上传可容纳；刚好达到容量不删除。更新已有书不改变顺序，更新时也不把当前目标作为淘汰对象；书删后重新上传按新上传排序。删除只影响托管网页，旧链接失效，不删除电脑文件和浏览器笔记。书架显示此规则，Agent 首次使用前说明，并在上传后报告 `evicted`。管理员可选择 `--storage-policy reject` 禁用淘汰。

单本超过个人总容量、路径／内容无效、全局容量仍不足或数据库提交失败时，不删除旧书。删除与新页面写入在同一事务中，先计划、核对限制再提交。其他账号的书不会成为候选；仅因全局容量不足不会触发淘汰。书目数上限仍独立生效，未触发容量淘汰时满书数直接拒绝。服务端提交已成功但后续网络或阅读校验失败，不代表事务撤销；Agent 应检查当前书架，不能声称旧书一定未动。

旧服务配置没有 storage_policy 时继续按 reject 处理，升级不会默默开启删除。书目表升级新增可空的首次上传字段；历史时间未知的书不猜排序。若管理员切换到 oldest 而淘汰候选含未知时间，拒绝该次上传并保留旧库，先备份并另行处理历史数据。

达到响应正文额度时返回 429，次日恢复。它不是整个云账户的硬性停费：HTTP/TLS 开销、拒绝请求、其他站点流量和云厂商政策不在该计数内。仍需保留全局代理限流、监控实际账单，禁止自动扩容。不能承诺开放任意人数后永久免费。

登录、兑换、注册、配置生成及发布校验会话共享每分钟 30 次尝试限制（单进程），服务线程上限 16，并限制请求大小、读取超时；这是小规模受邀使用方案，非经过大规模压测的公共平台。页面使用 same-origin Referrer-Policy，让本站表单保留来源、不向外站发送引用信息；不通过接受 Origin:null 绕过同源校验。管理员关闭服务后本地学习包依然可用。故障或更新失败需报告明确状态，不能把“上传成功但阅读校验失败”描述为已完成。

最小验收：两账户发布同名书互不覆盖；未登录不能读私人包；账户撤销后旧会话不能读私人包；邀请码不能被不同凭据重复兑换；容量淘汰严格保留首次上传顺序且仅影响本人；单本超额/路径穿越/原始 HTML 请求拒绝；事务失败旧书不变；手机宽度下可登录、打开书、定位原文、保存笔记、导入导出。实体 iPhone/iPad Safari 单独验收。


## 书屋广场

升级前备份服务目录，更新整套脚本和资源并重启。启动时自动创建 shares、favorites 和索引，不会把旧书设为公开。反向代理须将书屋前缀下的广场、分享和记录请求转入同一服务，沿用禁止缓存策略。检查 capabilities 的 plaza 字段。

- 游客可浏览 /plaza 和可见的 /shared/<id>/，不持久化学习记录。登录后可收藏、读写自己的 /v1/shared/<id>/records。每个版本使用独立书籍标识，学习记录与私人包合计受账号记录上限约束。
- 上传仍创建私人包。书架内主动分享，默认排除原文，服务端从已确认的版本生成独立快照。新快照和预览会替换内部 scope_note 和已覆盖、已核对章节的 coverage_note，保留影响阅读的缺口说明。升级不会重写既有快照。若旧分享带有内部信息，请撤下并核对后重新分享，已收藏者仍可访问旧版。讲解中的引用、书籍元数据与讲解内容会公开。分享操作和收藏变更要求登录和同源提交。
- 同一私人路径同时有一个公开版本，不同路径或用户可以分享同名书。快照字节计入全站内容上限，收藏不会复制整本书，也不占私人上传名额。游客使用全站流量额度。
- 撤下或停用分享者账号后关闭公开入口，旧收藏保留访问，最后一人取消收藏后释放已撤下快照。撤下不会清除已下载的副本。更换私人包或触发旧书淘汰不会替用户撤下分享。
