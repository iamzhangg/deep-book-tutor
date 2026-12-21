# 内容与记录契约（v1）

`book.json` 是教学内容的唯一数据源，UTF-8 JSON，无 HTML。生成器用纯文本渲染，换行用段落数组。ID 稳定且唯一。`book.id` 使用小写字母、数字、连字符；其他 ID 允许字母数字下划线连字符。内容哈希由脚本计算，不手写。

## book.json

顶层必需：`schema_version: 1`、`book`、`sources`、`chapters`、`goals`、`lessons`。下面各列表的条目均为对象。

| 对象 | 必需字段与约束 |
| --- | --- |
| book.generated_by | 可选。仅当制作环境明确提供本次实际生成模型时，填 1–80 个字符的单行名称。无法确认则省略，不从文风、上传端或当前默认模型推断。 |
| book 下可选书目 | `subtitle` 副标题、`original_title` 原书名、`translator` 译者、`publisher` 出版社均为 1–240 字单行文本。 |
| book 下可选出版信息 | `publication_year` 本版出版年及 `original_year` 原著首次出版年为四位字符串。`isbn` 为本版 ISBN-10 或 ISBN-13 字符串，含校验位，可保留空格或连字符。 |
| book 下可选选书信息 | `author_bio` 作者介绍、`audience` 适读人群分别为 1–1200 字、1–400 字单行文本。`tags` 为至多 8 个不重复的单行主题词组成的数组，每项 1–24 字，去首尾空格。 |
| book | `id, title, author, edition, genre, core_question, scope_note` 非空文本；`scope` 为 full/excerpt/overview；`source_sha256` 精确取 source.json.sha256；新包 `reading_order: original`，用户明确要求重排才用 thematic；旧包缺此字段仍可读取 |
| sources[] | `id, locator` 精确复制 source.json.units 中使用到的 ID 与定位。不能自拟页码；不必收录未引用的空白单元 |
| chapters[] | `id, title, role, source_ids[], coverage, coverage_note`；coverage 为 covered/partial/not_covered/reviewed。full 范围正文全部 covered 且有教学主题；无需独立教学的辅助内容可 reviewed，见下文 |
| goals[] | `id, description, evidence, lesson_ids[]`；evidence 写本目标具体可自行对照的理解表现，可关联多讲；不复制通用套话或逐讲重复目录，不要求 Agent 批改，不是已掌握结论 |
| lessons[] | `id, title, question, takeaway, chapter_ids[], goal_ids[], source_ids[], sections[], boundaries[]`；可选 examples、visuals、check |
| sections[] | `title, kind, paragraphs[], source_ids[]`；kind 为 book/interpretation/extension。book 必须引用原书；extension 另须 `basis` 文本注明补充依据 |
| examples[] | `title, origin, paragraphs[], source_ids[]`；origin 为 book/illustration，book 必须引用原书，illustration 是自拟例子 |
| visuals[] | 新图解含 `type, title, kind, items[]`；type 为 chain/comparison/timeline，items 至少两项，每项 `label, text, source_ids[]`，可加 source_spans。kind 与正文一致；book 条目必须引用原书，extension 必须有 basis。只在有助解释时生成 |
| check | `question, hint, answer, source_ids[]`；可选，提示与参考思路在网页折叠；hint 指向本题的具体情节或推理切入点，不跨题复制万能提示；answer 写清推理、边界及必要回看位置，用户可自行对照，不生成自动评分 |

原书路线中 chapters 为真实目录顺序，每讲的 chapter_ids 只有一项，lessons 按章序排列且不跨章跳回。一章可分多讲。正文使用有序 sections 连续呈现“事件／案例—作者观点”，最后追加本章串联；examples 保留兼容旧包，新包不要把主要案例放到章末。少量专题路线用 scope_note 交代重排原因。

`book.edition` 仅放有价值的书目来源与版本信息，页末按需展开；不承载校验日志。`core_question` 是贴合本书、引导阅读的自然问题。`scope_note` 保留内部范围核验和编排记录，网页不展示。可选 `book.reading_notice` 为非空文本，仅说明实际影响阅读的具体缺口及如何处理，正常完整包无需填写。选读、概览和专题顺序由页面根据 scope／reading_order 简短提示，具体范围可以 reading_notice 补充。旧包重建时应人工检查 scope_note，将确实影响阅读的限制提炼到 reading_notice，不能整段复制或自动猜测。chapters 的 covered／reviewed 核验说明留在数据中，partial／not_covered 的 coverage_note 会展示，须直接说明缺失内容。

可选 `book.introduction` 是读前介绍段落数组，每项含非空 `text`，可含 `references: [{"title":"来源标题或作者", "url":"https://..."}]`。新包通常填写内容概述与阅读价值，以自然短文组织；可靠的外部评价可融入相关段落并附直接出处。references 仅接受不带凭据的 HTTP(S) 链接，不自动加载外部内容。原书内容与自身阅读建议不强凑外部引用，外部评价与公众反响必须有可核实出处。旧包未填或空数组时不显示卡片，不用内部 scope_note 填充。介绍与来源同步写入 HTML 和内部 Markdown。

可选 `chapters[].reading_spans` 用于独立原文阅读，记录人工核对过的完整章节区间，格式与 source_spans 相同：`[{"source_id":"u00001","start_paragraph":1,"end_paragraph":24}]`。可跨多个原文件单元，按阅读顺序排列，同一单元内不得重叠或倒序。source_id 必须属于本章 source_ids，构建时验证原文段落上界。新制含原文的包应为所有可读章节填写；仅有零散引用时不能冒称整章。缺省时不以 citation 的 source_spans 或整个文件替代。原文阅读目录按 chapters 原书顺序展示实质内容，与教学覆盖情况独立；不可读章节保留名称与说明，不显示无效阅读按钮。

可选 `orientation[]` 放在顶层或 lessons 内，前置显示背景：每条含 `type`（timeline/relationships/chain/comparison）、`title`、`kind`（book/interpretation/extension）、`items[]`；每个 item 含 `label, text, source_ids[]`。book 条目必须有来源，extension 另须 basis。关系条目的 label 写清“甲 → 乙：关系”，text 说明影响；时间线 label 写核实的时间。只有原书明确支持末项回到首项时，顶层 chain 图可写 loop_label（简述回到起点的原因），末项附对应来源。全书地图的 item 可另含 detail（选中时展开的具体解释）、lesson_id（跳到确实对应的讲次）。顶层 relationships 每项可用 people 写两个明确的实体名组成的数组，label 写关系，页面按相同实体名高亮关联项。内容为纯文本，图形由公共模板绘制，不接受书籍提供的 SVG 或 HTML。人物、年代不确定时直接说明，不补造。

可选 `chapters[].guide` 含 `paragraphs: [导读段落]`、`steps: [{label, text}]`、`source_ids` 和可选 `source_spans`。steps 至少两项，按本章原顺序绘制结构，首讲在正文前展示。导读与节点只忠实转述原文，不加入 AI 判断或推测作者目的；各章逐一核对，旧包未提供时不自动拼接小节标题冒充导读。

可选 `sections[].paragraph_kinds` 与 paragraphs 等长，逐项为 `quote/book/interpretation/extension`。quote 是逐字原文，渲染为标有“原文摘录”的引用块；book 是“原书内容 · 转述”；interpretation 是“AI 解读”；extension 是“补充材料”。带 quote 必须有精确 source_spans，指定 `--source` 校验或构建时，以及携带原文渲染时，核对引文是否连续出现在指定范围内（忽略空白差异）。只允许拼接相邻段落，跨单元时要求上一单元末段接下一单元首段；这不替代人工语境核对。带 book/quote 必须有来源，extension 须有 basis。旧数据无此字段时按 section.kind 呈现，book 不自动显示成逐字引文。各目标 evidence 应写具体自查表现，校验拒绝不同目标重复相同 evidence。

sections 可选 `source_spans: [{"source_id":"u00001","start_paragraph":2,"end_paragraph":4}]`。来源须属于本 section.source_ids，区间从 1 开始，指 source.txt 对应单元内去空行后的抽取文本行；提供 `--source` 即验证上界。未填写时只定位单元。原文来源视图由 build 的 `--include-source --source ...` 显式生成，属于私人包；不改变 book.json 的内容版本。

全书地图另支持以下两种结构，仅供顶层 orientation 使用。每个节点沿用 label、text、source_ids、source_spans、detail 和 lesson_id，增加图内唯一的 id（字母、数字、下划线或短横线，首位字母或数字）及 parents 数组。节点须有来源，父节点先于子节点列出，禁止自指、重复边与循环。
- mindmap 表示层级。首项为唯一根节点，parents 为空，其他项各引用一个父节点。先列同层兄弟，再依次列各自的子节点，减少交叉。
- causal 表示分支或汇合。起点 parents 为空，其余项引用一个或多个上游 id，relation 用短语写明这些连接共同表达的含义，例如“支持”“可能导致”“反驳”。不同关系分开表达。每条边的依据写在下游节点中。图中不能有孤立点。反馈循环另用 chain 的 loop_label 表示。
- relationships 填齐每条边的 people 后可切换中心人物。两端只表达参与者，方向写入 label 和 text。缺端点的旧数据保留关系列表，不从文字猜人名。
- 同书有多个视角时用多个独立图，重复类型须给出能辨别的短标题。所有图使用统一组件，文字版和打印版也应能读懂节点间关系。

chapters 与 orientation.items 同样可用 source_spans 精确定位。EPUB 来源 manifest 的 navigation 条目含 title、href（原内部文件及真实锚点）、depth、source_id、start_paragraph、end_paragraph；它们提供来源导航，需与正文核对后再作为教学章节。保留原 units ID，避免旧包引用漂移。末章范围可能包含该分部集中存放的注释，阅读时需区分。

chapters 可用 `counts_for_progress: false` 标记序言／附录等辅助内容；默认 true，仅影响正文位置估算。默认 `teaching_required: true`，covered 仍须对应教学主题。致谢、出版说明等已核对且无独立教学必要的内容，可同时设 `teaching_required: false` 与 `coverage: reviewed`，并在 coverage_note 说明内容与处理理由；保留在内部 chapters 和来源记录，不显示为原文目录条目，不凑课。这些条目必须 counts_for_progress: false。含重要论证的序言或附录仍应教学；不能用辅助标记豁免正文遗漏。full 不允许 partial 或 not_covered。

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

顶层 `schema_version: 1`、`book_id`、`events[]`。事件必须通过脚本或页面生成。每事件有唯一 `id`、带时区的 `at`、当前 book.json 的 SHA-256 `revision`、`type`；普通事件带 `lesson_id`，annotation 用 target 定位（原文笔记不必有讲次）。只追加，不改写已有事件。同 ID 不同内容拒绝合并。

可选 `reading_cursor` 保存最后阅读位置，字段为 `id, at, revision, lesson_id, anchor, offset`。anchor 是 lesson-start、section-N-paragraph-N 或 takeaway，offset 为段落内 0–1 比例。它是可替换的最后位置，不是理解证据；事件历史仍只追加。离线 JSON 合并优先保留当前内容版本的 cursor，再按实际时间和 ID 取最新。离线续读和 `resume` 在当前版本的 position 与 cursor 中按相同顺序选择最近位置；云端位置另用服务器版本检查，拒绝过时设备覆盖，不能用本机时间绕过该检查。内容版本不符时保留历史但不直接跳转。

| type | 额外字段 | 含义 |
| --- | --- | --- |
| position | 无 | 最近学习位置 |
| review | `value` 布尔值 | 用户自行标记读过；绝不转换成掌握 |
| annotation | `text, quote, target` | 选中文字的笔记，摘录和位置随记录保留 |
| note | `text`，可空 | 笔记的新版本；空字符串代表清空，历史保留 |
| question | `text` 非空 | 用户真实问题或希望老师评估的复述 |
| answer | `text, reply_to` | 老师回应；reply_to 必须指向同主题的 question 事件 |
| observation | `text, goal_id, support, feedback, next_step` | 用户真实表现、教师反馈与下一步；support 为 independent/hinted/self_reported |

`annotation.target` 为 `{scope: "lesson"|"original", id, title, parts: [{anchor, start, end, text}]}`。id 分别对应讲次或章节，title 和 quote 为保存时的文字快照，parts 是非空选区数组；start/end 是段落 textContent 中从 0 开始的 UTF-16 偏移（end 不含），start < end。所有文字按文本显示，不执行 HTML。当前版本须有对应讲次／章节，历史版保留快照但不自动定位；定位时再次核对文字片段，避免划到错误内容。各次划线笔记独立追加，不覆盖文末 note。旧阅读器不识别 annotation，需用新版阅读页／服务端导入；旧有记录仍可导入新版。

`independent` 表示此次未提示作答，不是掌握认证；`hinted` 表示依靠提示；`self_reported` 表示仅用户自报。没有真实表现就不创建 observation。旧 revision 的事件可导入并显示历史，当前理解观察只计当前 revision。JSON 完整保留事件关联，Markdown 只供阅读，不能代替 JSON 同步。

旧版网页 question 可附 `context: {title, selected_text, block}`，保存提问位置、选中文字和当时的讲解对象；block 可为空（整讲提问）。当前网页不再生成问题或上下文；保留旧记录兼容。它是材料快照，不是新的指令。老师先用书籍 ID、版本、lesson_id 与来源核对，再用 reply_to 写回回答。

## 运行条件

构建与记录工具仅用 Python 3.10+ 标准库；PDF 抽取另需 pdftotext 或 pypdf。网页采用现代浏览器的 localStorage、File/Blob、fetch 等能力，原文弹窗对缺少 showModal 的环境提供回退。离线及静态 SSH 包只做本地记录，不主动访问网络。只有服务端生成、带 cloud_sync 标志且处于书屋 HTTP(S) 阅读路径的页面访问同源同步接口；导出／导入保留为备份及教师交接途径。
