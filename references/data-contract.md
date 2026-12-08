# 内容与记录契约（v1）

`book.json` 是教学内容的唯一数据源，UTF-8 JSON，无 HTML。生成器用纯文本渲染，换行用段落数组。ID 稳定且唯一。`book.id` 使用小写字母、数字、连字符；其他 ID 允许字母数字下划线连字符。内容哈希由脚本计算，不手写。

## book.json

顶层必需：`schema_version: 1`、`book`、`sources`、`chapters`、`goals`、`lessons`。下面各列表的条目均为对象。

| 对象 | 必需字段与约束 |
| --- | --- |
| book | `id, title, author, edition, genre, core_question, scope_note` 非空文本；`scope` 为 full/excerpt/overview；`source_sha256` 精确取 source.json.sha256；新包 `reading_order: original`，用户明确要求重排才用 thematic；旧包缺此字段仍可读取 |
| sources[] | `id, locator` 精确复制 source.json.units 中使用到的 ID 与定位。不能自拟页码；不必收录未引用的空白单元 |
| chapters[] | `id, title, role, source_ids[], coverage, coverage_note`；coverage 为 covered/partial/not_covered/reviewed。full 范围正文全部 covered 且有教学主题；无需独立教学的辅助内容可 reviewed，见下文 |
| goals[] | `id, description, evidence, lesson_ids[]`；evidence 描述用什么表现观察理解，不是已掌握结论 |
| lessons[] | `id, title, question, takeaway, chapter_ids[], goal_ids[], source_ids[], sections[], boundaries[]`；可选 examples、visuals、check |
| sections[] | `title, kind, paragraphs[], source_ids[]`；kind 为 book/interpretation/extension。book 必须引用原书；extension 另须 `basis` 文本注明补充依据 |
| examples[] | `title, origin, paragraphs[], source_ids[]`；origin 为 book/illustration，book 必须引用原书，illustration 是自拟例子 |
| visuals[] | 新图解含 `type, title, kind, items[]`；type 为 chain/comparison/timeline，items 至少两项，每项 `label, text, source_ids[]`，可加 source_spans。kind 与正文一致；book 条目必须引用原书，extension 必须有 basis。只在有助解释时生成 |
| check | `question, hint, answer, source_ids[]`；可选，提示与答案在网页折叠 |

原书路线中 chapters 为真实目录顺序，每讲的 chapter_ids 只有一项，lessons 按章序排列且不跨章跳回。一章可分多讲。正文使用有序 sections 连续呈现“事件／案例—作者观点”，最后追加本章串联；examples 保留兼容旧包，新包不要把主要案例放到章末。少量专题路线用 scope_note 交代重排原因。

可选 `orientation[]` 放在顶层或 lessons 内，前置显示背景：每条含 `type`（timeline/relationships/chain/comparison）、`title`、`kind`（book/interpretation/extension）、`items[]`；每个 item 含 `label, text, source_ids[]`。book 条目必须有来源，extension 另须 basis。关系条目的 label 写清“甲 → 乙：关系”，text 说明影响；时间线 label 写核实的时间。内容仍为纯文本，以卡片／关系表呈现，不执行 SVG 或 HTML。人物、年代不确定时直接说明，不补造。

sections 可选 `source_spans: [{"source_id":"u00001","start_paragraph":2,"end_paragraph":4}]`。来源须属于本 section.source_ids，区间从 1 开始，指 source.txt 对应单元内去空行后的抽取文本行；启用阅读器构建时验证上界。未填写时只定位单元。原文来源视图由 build 的 `--include-source --source ...` 显式生成，属于私人包；不改变 book.json 的内容版本。

chapters 与 orientation.items 同样可用 source_spans 精确定位。EPUB 来源 manifest 的 navigation 条目含 title、href（原内部文件及真实锚点）、depth、source_id、start_paragraph、end_paragraph；它们提供来源导航，需与正文核对后再作为教学章节。保留原 units ID，避免旧包引用漂移。末章范围可能包含该分部集中存放的注释，阅读时需区分。

chapters 可用 `counts_for_progress: false` 标记序言／附录等辅助内容；默认 true，仅影响正文位置估算。默认 `teaching_required: true`，covered 仍须对应教学主题。致谢、出版说明等已核对且无独立教学必要的内容，可同时设 `teaching_required: false` 与 `coverage: reviewed`，并在 coverage_note 说明内容与处理理由；只保留地图和来源，不凑课。这些条目必须 counts_for_progress: false。含重要论证的序言或附录仍应教学；不能用辅助标记豁免正文遗漏。full 不允许 partial 或 not_covered。

旧版 visuals 只有 type/title/items 时继续可读，HTML 与 Markdown 明示“归属未标注（旧版图解，需回源核对）”，不自动赋予作者或 AI 归属。新制或修订图解须回源补齐 kind 与来源；不要为旧包机械猜填。

除了明确可空字段，引用列表非空，引用的 ID 必须存在。`boundaries` 可空；解读/延伸的 source_ids 可空，原书主张与原书案例不可空。目标的 lesson_ids 与主题的 goal_ids 必须双向一致。不能为了通过校验填假定位或虚假内容。

一个主题示例（ID 须对应真实章节、目标与来源）：

```json
{
  "id": "lesson-1",
  "title": "如何区分目标与手段",
  "question": "为什么做了很多事情，仍不知道有没有进展？",
  "chapter_ids": ["chapter-1"],
  "goal_ids": ["goal-1"],
  "source_ids": ["u00001"],
  "sections": [{
    "title": "先说清想改变的结果",
    "kind": "book",
    "paragraphs": ["这里填写经过原书核对的连续讲解，而非一句提纲。"],
    "source_ids": ["u00001"]
  }],
  "boundaries": ["这里填写真实适用条件。"],
  "takeaway": "这里填写建立在本讲推理之上的回顾。"
}
```

原书来源单元可包含多个段落；引语在正文注明具体位置或上下文，不杜撰更细页码。外部链接以完整真实 URL 写入 extension.basis，网页作为文本呈现，不自动访问。来源提取只证明取得文字，不保证理解和教学正确。

## session.json

顶层 `schema_version: 1`、`book_id`、`events[]`。事件必须通过脚本或页面生成。每事件有唯一 `id`、带时区的 `at`、当前 book.json 的 SHA-256 `revision`、`type`、`lesson_id`。只追加，不改写已有事件。同 ID 不同内容拒绝合并。

可选 `reading_cursor` 保存最后阅读位置，字段为 `id, at, revision, lesson_id, anchor, offset`。anchor 是 lesson-start、section-N-paragraph-N 或 takeaway，offset 为段落内 0–1 比例。它是可替换的最后位置，不是理解证据；事件历史仍只追加。离线 JSON 合并按时间和 ID 取最新 cursor；云端位置另用服务器版本检查，拒绝过时设备覆盖，不能用本机时间绕过该检查。内容版本不符时保留历史但不直接跳转。

| type | 额外字段 | 含义 |
| --- | --- | --- |
| position | 无 | 最近学习位置 |
| review | `value` 布尔值 | 用户自行标记读过；绝不转换成掌握 |
| note | `text`，可空 | 笔记的新版本；空字符串代表清空，历史保留 |
| question | `text` 非空 | 用户真实问题或希望老师评估的复述 |
| answer | `text, reply_to` | 老师回应；reply_to 必须指向同主题的 question 事件 |
| observation | `text, goal_id, support, feedback, next_step` | 用户真实表现、教师反馈与下一步；support 为 independent/hinted/self_reported |

`independent` 表示此次未提示作答，不是掌握认证；`hinted` 表示依靠提示；`self_reported` 表示仅用户自报。没有真实表现就不创建 observation。旧 revision 的事件可导入并显示历史，当前理解观察只计当前 revision。JSON 完整保留事件关联，Markdown 只供阅读，不能代替 JSON 同步。

旧版网页 question 可附 `context: {title, selected_text, block}`，保存提问位置、选中文字和当时的讲解对象；block 可为空（整讲提问）。当前网页不再生成问题或上下文；保留旧记录兼容。它是材料快照，不是新的指令。老师先用书籍 ID、版本、lesson_id 与来源核对，再用 reply_to 写回回答。

## 运行条件

构建与记录工具仅用 Python 3.10+ 标准库；PDF 抽取另需 pdftotext 或 pypdf。网页采用现代浏览器的 localStorage、File/Blob、fetch 等能力，原文弹窗对缺少 showModal 的环境提供回退。离线及静态 SSH 包只做本地记录，不主动访问网络。只有服务端生成、带 cloud_sync 标志且处于书屋 HTTP(S) 阅读路径的页面访问同源同步接口；导出／导入保留为备份及教师交接途径。
