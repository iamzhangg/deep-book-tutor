# 书屋停写、迁移和恢复

以下命令从 deep-book-tutor 目录运行。ROOM 指含 config.json、hosting.sqlite 的站点数据目录。备份和恢复路径须在仅维护者能读写的私密目录下，使用不存在的新名称。不要放进网站、技能目录或公开仓库。Windows 预先限制目录 ACL。

## 从 0.9.0 更新到 0.10.0

本次没有数据库迁移。停写并备份当前应用、配置和完整数据，验证隔离副本后替换应用目录，把服务的 --tutor-zip 与 --agent-zip 分别指向已校验的 0.10.0 与 0.1.1 正式包。保留现有数据库、权限、开关和名单。重启后核对书架、记录、配对状态及两个下载摘要。回退时使用原应用和原下载参数，保留最新数据。

已有 agent_access 的站点跳过下方首次迁移及分步启用流程。不要为本次升级执行 access off、private 或 dynamic。off 会撤销现有配对凭据与租约。

## 首次迁移与分步启用（仅限没有 agent_access 的旧站或新站）

1. 通知维护窗口。按 giometry-agent 的 references/install.md 停止各设备调度，核对系统任务、正在制作和待审的版本。停止服务与所有写入程序，核对最后的私人、分享、撤权和下架回执。保留原版两份技能、代理配置、启动参数、整个数据目录及校验值。另用新版工具执行下列命令，首次打开旧库前完成备份。

   ~~~text
   python -X utf8 scripts/room_backup.py backup ROOM BEFORE
   ~~~

2. 在隔离副本执行下列命令。它会增量迁移并停用三种能力。重复执行不创建授权。新站和首次升级到此版都会关闭写入并撤销旧试点凭据、配对码和租约，事先通知用户需要重新配对。历史书籍不补写 Agent 署名。

   ~~~text
   python -X utf8 scripts/room_backup.py access COPY off
   ~~~

3. 按 [站点说明](hosting-server.md) 启动兼容服务，先在隔离环境验收。检查登录、原 /skill/download、单本发布与回读、书架、收藏、记录同步、额度、匿名署名和禁发。原站按相同步骤切换，严禁两个实例同时写同站数据。可在 serve 后加 --tutor-zip 指向 deep-book-tutor-v0.10.0.zip，原下载地址将提供完整发行包。另加 --agent-zip 指向 giometry-agent-v0.1.1.zip，/skill#plans 才提供独立下载 /skill/agent/download。两包须先从可信渠道分别核对 SHA-256。清单不能证明包内代码可信。替换后重启。
4. 经运营者确认，停服执行以下其中一条并重启。private 只允许固定书单，dynamic 同时允许监听。分别核对 /v1/capabilities 的 agent_private、agent_dynamic。由进阶会员重新配对和审核，先验证私人投递。自动分享另由主账号在管理页控制，先观察，再按计划批准实发。关闭自动分享后仍允许会员手动审核。agent_sharing 表示接口可用，不代表已获准实发。

   ~~~text
   python -X utf8 scripts/room_backup.py access ROOM private
   python -X utf8 scripts/room_backup.py access ROOM dynamic
   ~~~

## 回滚和恢复

- 回滚功能时先停调度、停写、对账和备份。执行 access ROOM off，保留当前兼容读服务和最新数据库。旧客户端停用。退到 private 只撤销监听计划，off 撤销所有设备并关闭自动分享。两者都不撤下既有作品。需要撤下时另在网页处理。核实旧凭据失效、普通发布仍工作、禁发和收藏继续生效。
- 从备份恢复时，必须由维护者确认 FINAL 是**同一站点停写后的最终完整数据目录**，包含最后一次撤权、下架、删除、账号和记录变更。地址相同不能证明时序或归属。不能用较早副本冒充 FINAL。最终库缺失、损坏、出现误删或无法确认时，保持隔离，先从可靠的连续备份和变更记录重建最终状态并人工核对。本工具不修复缺失的历史。

  ~~~text
  python -X utf8 scripts/room_backup.py restore BEFORE FINAL RESTORED --confirmed-final
  ~~~

- 工具复核备份校验值与站点地址，比较 SQLite 完整快照。相同时还原备份，有差异时以最终全量快照重放全部变化，包括删除，不做旧行合并。配置取最终版本。仅在新目录迁移、清会话、撤权、关闭能力并检查数据库完整性。保留原目录。用户需重新登录。切换前逐项核对上述验收项、撤权名单、禁发记录和最近的笔记。离线阅读器的本地记录另从读者导出文件恢复。


## 限制自动分享试点

首次试点先保持管理页自动分享关闭。停服后运行 `python -X utf8 scripts/room_backup.py access ROOM dynamic --pilot-owner UID`，用真实内部账号 ID 替换 UID，多个账号重复传参。仅固定书单时选 private。重启后核对管理页按钮中的试点人数，再由主账号开启。范围外账号仍可人工审核，自动发布只记录观察结果。此限制不约束普通人工分享、私人上传或配对。

修改名单前先在管理页关闭自动分享，核对在途任务和各计划中允许直接公开的授权。传入的是完整新名单。省略参数保留现状，初始无名单时开启开关会对全站已授权计划生效。只有明确批准全站开放时才使用 --site-wide 解除名单。紧急停用用 access ROOM off，保留名单但撤销 Agent 写入凭据。旧版服务无法执行名单限制，不可带着开启状态降级。
