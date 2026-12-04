# 内容与记录契约（v1）

`book.json` 是教学内容的唯一数据源，UTF-8 JSON，无 HTML。生成器用纯文本渲染，换行用段落数组。ID 稳定且唯一。`book.id` 使用小写字母、数字、连字符；其他 ID 允许字母数字下划线连字符。内容哈希由脚本计算，不手写。

## book.json

顶层必需：`schema_version: 1`、`book`、`sources`、`chapters`、`goals`、`lessons`。下面各列表的条目均为对象。

| 对象 | 必需字段与约束 |
| --- | --- |
| book | `id, title, author, edition, genre, core_question, scope_note` 非空文本；`scope` 为 full/excerpt/overview；`source_sha256` 精确取 source.json.sha256 |
| sources[] | `id, locator` 精确复制 source.json.units 中使用到的 ID 与定位。不能自拟页码；不必收录未引用的空白单元 |
| chapters[] | `id, title, role, source_ids[], coverage, coverage_note`；coverage 为 covered/partial/not_covered。full 范围全部 covered，且每章有教学主题对应 |
| goals[] | `id, description, evidence, lesson_ids[]`；evidence 描述用什么表现观察理解，不是已掌握结论 |
| lessons[] | `id, title, question, takeaway, chapter_ids[], goal_ids[], source_ids[], sections[], boundaries[]`；可选 examples、visuals、check |
| sections[] | `title, kind, paragraphs[], source_ids[]`；kind 为 book/interpretation/extension。book 必须引用原书；extension 另须 `basis` 文本注明补充依据 |
| examples[] | `title, origin, paragraphs[], source_ids[]`；origin 为 book/illustration，book 必须引用原书，illustration 是自拟例子 |
| visuals[] | `type, title, items[]`；type 为 chain/comparison/timeline，items 至少两项，每项 `label, text`。只在有助解释时生成 |
| check | `question, hint, answer, source_ids[]`；可选，提示与答案在网页折叠 |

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

| type | 额外字段 | 含义 |
| --- | --- | --- |
| position | 无 | 最近学习位置 |
| review | `value` 布尔值 | 用户自行标记读过；绝不转换成掌握 |
| note | `text`，可空 | 笔记的新版本；空字符串代表清空，历史保留 |
| question | `text` 非空 | 用户真实问题或希望老师评估的复述 |
| answer | `text, reply_to` | 老师回应；reply_to 必须指向同主题的 question 事件 |
| observation | `text, goal_id, support, feedback, next_step` | 用户真实表现、教师反馈与下一步；support 为 independent/hinted/self_reported |

`independent` 表示此次未提示作答，不是掌握认证；`hinted` 表示依靠提示；`self_reported` 表示仅用户自报。没有真实表现就不创建 observation。旧 revision 的事件可导入并显示历史，当前理解观察只计当前 revision。JSON 完整保留事件关联，Markdown 只供阅读，不能代替 JSON 同步。

## 运行条件

构建与记录工具仅用 Python 3.10+ 标准库；PDF 抽取另需 pdftotext 或 pypdf。网页需要支持 dialog、localStorage、File/Blob 的现代浏览器。文件在本地，剪贴板可能被限制，页面会提供选中全文的手动复制方式。没有后台服务，不会主动访问网络。
