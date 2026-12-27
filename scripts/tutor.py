#!/usr/bin/env python3
"""Build offline book packages and merge append-only learning records."""
from __future__ import annotations
import argparse
import hashlib
import html
import json
import math
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
TYPES = {'note', 'review', 'position', 'question', 'answer', 'observation', 'annotation'}
SUPPORT = {'independent', 'hinted', 'self_reported'}


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def revision(book):
    return hashlib.sha256(canonical(book).encode('utf-8')).hexdigest()


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temp.replace(path)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def string(value, where):
    require(isinstance(value, str) and bool(value.strip()), f'{where} 必须是非空文本')


def records(value, where, allow_empty=False):
    require(isinstance(value, list) and (allow_empty or bool(value)), f'{where} 必须是列表' + ('' if allow_empty else '且非空'))
    ids = set()
    for item in value:
        require(isinstance(item, dict), f'{where} 条目必须是对象')
        ident = item.get('id')
        require(isinstance(ident, str) and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}', ident), f'{where} ID 无效: {ident}')
        require(ident not in ids, f'{where} ID 重复: {ident}')
        ids.add(ident)
    return ids


def refs(value, allowed, where, empty=False):
    require(isinstance(value, list) and (empty or bool(value)), f'{where} 必须是引用列表')
    require(all(isinstance(v, str) and v in allowed for v in value), f'{where} 存在未知引用')
    require(len(set(value)) == len(value), f'{where} 引用重复')


def paragraphs(value, where):
    require(isinstance(value, list) and bool(value), f'{where} 缺少连续讲解')
    for text in value:
        string(text, where)


def validate_spans(item):
    require(isinstance(item.get('source_spans', []), list), 'source_spans 必须为列表')
    for span in item.get('source_spans', []):
        require(isinstance(span, dict) and span.get('source_id') in item['source_ids'], '段落定位必须属于本段来源')
        start, end = span.get('start_paragraph'), span.get('end_paragraph')
        require(type(start) is int and type(end) is int and 1 <= start <= end, '抽取段落区间无效')


def citation_items(book):
    yield from book['chapters']
    for c in book['chapters']:
        if c.get('guide'): yield c['guide']
    for chapter in book['chapters']:
        if chapter.get('reading_spans'):
            yield {'source_ids': chapter['source_ids'], 'source_spans': chapter['reading_spans']}
    for visual in book.get('orientation', []):
        yield from visual['items']
    for lesson in book['lessons']:
        yield from lesson['sections']
        for visual in lesson.get('visuals', []):
            if 'kind' in visual:
                yield from visual['items']
        for visual in lesson.get('orientation', []):
            yield from visual['items']


def validate_orientation(items, sources, *, whole=False):
    require(isinstance(items, list), 'orientation 必须为列表')
    for v in items:
        require(isinstance(v, dict), 'orientation 条目必须为对象')
        allowed = ('timeline', 'relationships', 'chain', 'comparison')
        if whole:
            allowed += ('mindmap', 'causal')
        require(v.get('type') in allowed, 'orientation.type 无效')
        string(v.get('title'), 'orientation.title')
        require(v.get('kind') in ('book', 'interpretation', 'extension'), 'orientation.kind 无效')
        if v['kind'] == 'extension':
            string(v.get('basis'), 'orientation.basis')
        require(isinstance(v.get('items'), list) and bool(v['items']), 'orientation.items 缺失')
        for item in v['items']:
            require(isinstance(item, dict), 'orientation item 必须为对象')
            string(item.get('label'), 'orientation.label')
            string(item.get('text'), 'orientation.text')
            refs(item.get('source_ids'), sources, 'orientation.source_ids', empty=v['kind'] != 'book')
            validate_spans(item)


def source_reader(path, source):
    """Verify and index extracted text. Embedding it is a separate build option."""
    raw = Path(path).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == source.get('text_sha256'), 'source.txt 已变化')
    lines = raw.decode('utf-8').splitlines()
    reader, next_line = {}, 1
    for index, unit in enumerate(source['units'], 1):
        uid, locator = unit['id'], unit['locator']
        start, end = unit['start_line'], unit['end_line']
        require(type(start) is int and type(end) is int and start == next_line and start < end <= len(lines)
                and uid == f'u{index:05d}' and lines[start-1] == f'===== {uid} | {locator} =====',
                '原文单元索引与 source.txt 不符，请重新抽取并核对')
        reader[uid] = {'locator': locator, 'paragraphs': [line for line in lines[start:end] if line.strip()]}
        next_line = end + 1
    require(next_line == len(lines) + 1, '原文单元索引不完整，请重新抽取并核对')
    return reader


def validate_bibliography(meta):
    for key, limit in {'subtitle': 240, 'original_title': 240, 'translator': 240,
                       'publisher': 240, 'author_bio': 1200, 'audience': 400}.items():
        if key in meta:
            text = meta[key]
            string(text, 'book.' + key)
            require(text.isprintable() and len(text) <= limit, f'book.{key} 应为最多 {limit} 字的单行文本')
    for key in ('publication_year', 'original_year'):
        if key in meta:
            year = meta[key]
            require(isinstance(year, str) and re.fullmatch(r'[1-9][0-9]{3}', year),
                    f'book.{key} 应为四位年份字符串')
    if 'isbn' in meta:
        string(meta['isbn'], 'book.isbn')
        code = re.sub(r'[- ]', '', meta['isbn']).upper()
        if re.fullmatch(r'[0-9]{9}[0-9X]', code):
            valid = sum((10 - i) * (10 if d == 'X' else int(d)) for i, d in enumerate(code)) % 11 == 0
        else:
            valid = re.fullmatch(r'97[89][0-9]{10}', code) and sum(
                (1 if i % 2 == 0 else 3) * int(d) for i, d in enumerate(code)) % 10 == 0
        require(valid and len(meta['isbn']) <= 32, 'book.isbn 请核对 ISBN-10 或 ISBN-13 及校验位')
    tags = meta.get('tags', [])
    require(isinstance(tags, list) and len(tags) <= 8, 'book.tags 应为最多 8 个主题的数组')
    for tag in tags:
        string(tag, 'book.tags')
        require(tag == tag.strip() and tag.isprintable() and len(tag) <= 24, 'book.tags 每项最多 24 字，单行且无首尾空格')
    require(len(set(tags)) == len(tags), 'book.tags 主题重复')


def validate(book, source=None):
    require(isinstance(book, dict) and book.get('schema_version') == 1, 'book schema_version 必须为 1')
    meta = book.get('book', {})
    require(isinstance(meta, dict), 'book 必须是对象')
    for key in ('id', 'title', 'author', 'edition', 'genre', 'core_question', 'scope_note'):
        string(meta.get(key), 'book.' + key)
    validate_bibliography(meta)
    if 'generated_by' in meta:
        model = meta['generated_by']
        require(isinstance(model, str) and 0 < len(model.strip()) <= 80 and model == model.strip()
                and model.isprintable(), '生成模型应为 1–80 字符的单行名称')
    if 'introduction' in meta:
        require(isinstance(meta['introduction'], list), 'book.introduction 必须是数组')
        for part in meta['introduction']:
            require(isinstance(part, dict), 'introduction 段落必须是对象')
            string(part.get('text'), 'introduction.text')
            intro_refs = part.get('references', [])
            require(isinstance(intro_refs, list), 'introduction.references 必须是数组')
            for ref in intro_refs:
                require(isinstance(ref, dict), 'introduction reference 必须是对象')
                string(ref.get('title'), 'reference.title')
                string(ref.get('url'), 'reference.url')
                url = urlsplit(ref['url'])
                require(url.scheme in ('https', 'http') and url.hostname and not url.username and not url.password,
                        'reference.url 必须是无凭据的 HTTP(S) 来源链接')
    if 'reading_notice' in meta:

        string(meta['reading_notice'], 'book.reading_notice')
    require(re.fullmatch(r'[a-z0-9][a-z0-9-]{0,79}', meta['id']), 'book.id 使用小写字母、数字和连字符')
    require(meta.get('scope') in ('full', 'excerpt', 'overview'), 'scope 必须是 full/excerpt/overview')
    string(meta.get('source_sha256'), 'book.source_sha256')
    require(re.fullmatch(r'[a-f0-9]{64}', meta['source_sha256']), 'source_sha256 必须是真实来源哈希')
    sources = records(book.get('sources'), 'sources')
    require(meta.get('reading_order', 'legacy') in ('original', 'thematic', 'legacy'), 'reading_order 无效')
    validate_orientation(book.get('orientation', []), sources, whole=True)
    chapters = records(book.get('chapters'), 'chapters')
    goals = records(book.get('goals'), 'goals')
    lessons = records(book.get('lessons'), 'lessons')
    for chart in book.get('orientation', []):
        if chart['type'] in ('mindmap','causal'):
            records(chart['items'], '地图节点')
            earlier = set()
            for node in chart['items']:
                parents = node.get('parents', [])
                refs(parents, earlier, '地图上游节点', empty=True)
                if chart['type']=='mindmap':
                    require(len(parents)==int(bool(earlier)), '思维导图须有一个根节点，其余节点各有一个上级')
                if parents and chart['type']=='causal':
                    string(node.get('relation'), '分支关系')
                require(node['source_ids'], '地图节点须有原书或补充来源')
                earlier.add(node['id'])
            if chart['type']=='causal':
                linked = {pid for node in chart['items'] for pid in node.get('parents', [])}
                require(linked and all(n.get('parents') or n['id'] in linked for n in chart['items']), '分支图不能包含孤立节点')
        if 'loop_label' in chart:
            require(chart['type']=='chain' and len(chart['items'])>1, 'loop_label 仅适用于多节点主线')
            string(chart['loop_label'], 'loop_label')
        for node in chart['items']:
            if 'lesson_id' in node:
                string(node['lesson_id'], 'orientation.lesson_id')
                require(node['lesson_id'] in lessons, 'orientation.lesson_id 无对应讲次')
            if 'detail' in node:
                string(node['detail'], 'orientation.detail')
            if 'people' in node:
                pair = node['people']
                require(chart['type']=='relationships' and isinstance(pair,list) and len(pair)==2, 'orientation.people 需要两个关系端点')
                for name in pair:
                    string(name, 'orientation.people')
    for s in book['sources']:
        string(s.get('locator'), 'source.locator')
    if source is not None:
        require(source.get('sha256') == meta['source_sha256'], '来源哈希与 book.json 不一致')
        source_units = {u['id']: u for u in source.get('units', [])}
        for s in book['sources']:
            require(s['id'] in source_units, f'来源单位不存在: {s["id"]}')
            require(s['locator'] == source_units[s['id']]['locator'], f'来源定位被改变: {s["id"]}')
    for c in book['chapters']:
        string(c.get('title'), 'chapter.title')
        require(type(c.get('counts_for_progress', True)) is bool, 'counts_for_progress 必须为布尔值')
        require(type(c.get('teaching_required', True)) is bool, 'teaching_required 必须为布尔值')
        if not c.get('teaching_required', True):
            require(c.get('counts_for_progress') is False, '免独立教学仅适用于明确标记的辅助内容')
        string(c.get('role'), 'chapter.role')
        refs(c.get('source_ids'), sources, 'chapter.source_ids')
        validate_spans(c)
        if 'reading_spans' in c:
            require(bool(c['reading_spans']), 'chapter.reading_spans 不应为空；未定位时省略')
            validate_spans({'source_ids': c['source_ids'], 'source_spans': c['reading_spans']})
            ends = {}
            for span in c['reading_spans']:
                require(span['start_paragraph'] > ends.get(span['source_id'], 0), '章节原文区间不能重叠或倒序')
                ends[span['source_id']] = span['end_paragraph']
        require(c.get('coverage') in ('covered', 'partial', 'not_covered', 'reviewed'), 'chapter.coverage 无效')
        if c['coverage'] == 'reviewed':
            require(c.get('teaching_required') is False, 'reviewed 仅用于已核对且无需独立教学的辅助内容')
        string(c.get('coverage_note'), 'chapter.coverage_note')
        if 'guide' in c:
            guide=c['guide']
            require(isinstance(guide,dict), 'chapter.guide 必须为对象')
            paragraphs(guide.get('paragraphs'), 'guide.paragraphs')
            refs(guide.get('source_ids'), sources, 'guide.source_ids')
            validate_spans(guide)
            require(isinstance(guide.get('steps'),list) and len(guide['steps'])>=2, 'guide.steps 至少两步')
            for step in guide['steps']:
                require(isinstance(step,dict), 'guide.step 必须为对象')
                string(step.get('label'),'guide.step.label')
                string(step.get('text'),'guide.step.text')
        if meta['scope'] == 'full':
            require(c['coverage'] in ('covered', 'reviewed'), 'full 范围不能包含未覆盖章节；修复缺口或标为 excerpt')
    for g in book['goals']:
        string(g.get('description'), 'goal.description')
        string(g.get('evidence'), 'goal.evidence')
        refs(g.get('lesson_ids'), lessons, 'goal.lesson_ids')
    chapter_order = {c['id']: i for i, c in enumerate(book['chapters'])}
    goal_links = {(g['id'], lid) for g in book['goals'] for lid in g['lesson_ids']}
    reached = set()
    last_chapter = -1
    for lesson in book['lessons']:
        for key in ('title', 'question', 'takeaway'):
            string(lesson.get(key), 'lesson.' + key)
        refs(lesson.get('chapter_ids'), chapters, 'lesson.chapter_ids')
        if meta.get('reading_order') == 'original':
            require(len(lesson['chapter_ids']) == 1, '原书路线不跨章合并')
            chapter_index = chapter_order[lesson['chapter_ids'][0]]
            require(chapter_index >= last_chapter, '原书路线不能倒序或跨章跳回')
            last_chapter = chapter_index
        validate_orientation(lesson.get('orientation', []), sources)
        refs(lesson.get('goal_ids'), goals, 'lesson.goal_ids')
        refs(lesson.get('source_ids'), sources, 'lesson.source_ids')
        reached.update(lesson['chapter_ids'])
        require(isinstance(lesson.get('sections'), list) and bool(lesson['sections']), 'lesson.sections 缺失')
        for section in lesson['sections']:
            require(isinstance(section, dict), 'section 必须是对象')
            require(section.get('kind') in ('book', 'interpretation', 'extension'), 'section.kind 无效')
            string(section.get('title'), 'section.title')
            paragraphs(section.get('paragraphs'), 'section.paragraphs')
            refs(section.get('source_ids'), sources, 'section.source_ids', empty=section['kind'] != 'book')
            validate_spans(section)
            if 'paragraph_kinds' in section:
                kinds=section['paragraph_kinds']
                require(isinstance(kinds,list) and len(kinds)==len(section['paragraphs']), 'paragraph_kinds 必须逐段对应')
                require(all(k in ('quote','book','interpretation','extension') for k in kinds), '段落归属无效')
                if any(k in ('quote','book') for k in kinds):
                    require(bool(section['source_ids']), '原书段落必须有来源')
                if 'quote' in kinds:
                    require(bool(section.get('source_spans')), '原文摘录必须有精确来源范围')
                if 'extension' in kinds:
                    string(section.get('basis'), 'extension.basis')
            if section['kind'] == 'extension':
                string(section.get('basis'), 'extension.basis（注明自拟示例或真实外部来源）')
        require(isinstance(lesson.get('examples', []), list), 'examples 必须为列表')
        for example in lesson.get('examples', []):
            require(isinstance(example, dict), 'example 必须是对象')
            string(example.get('title'), 'example.title')
            paragraphs(example.get('paragraphs'), 'example.paragraphs')
            require(example.get('origin') in ('book', 'illustration'), 'example.origin 无效')
            refs(example.get('source_ids'), sources, 'example.source_ids', empty=example['origin'] == 'illustration')
        require(isinstance(lesson.get('boundaries'), list), 'boundaries 必须为列表，可为空')
        for b in lesson['boundaries']:
            string(b, 'boundary')
        check = lesson.get('check')
        if check is not None:
            require(isinstance(check, dict), 'check 必须是对象')
            for key in ('question', 'hint', 'answer'):
                string(check.get(key), 'check.' + key)
            refs(check.get('source_ids'), sources, 'check.source_ids')
        require(isinstance(lesson.get('visuals', []), list), 'visuals 必须为列表')
        for visual in lesson.get('visuals', []):
            require(isinstance(visual, dict), 'visual 必须是对象')
            require(visual.get('type') in ('chain', 'comparison', 'timeline'), 'visual.type 无效')
            string(visual.get('title'), 'visual.title')
            require(isinstance(visual.get('items'), list) and len(visual['items']) >= 2, 'visual.items 至少两项')
            if 'kind' in visual:
                validate_orientation([visual], sources)
            else:
                require('basis' not in visual and all(not any(k in item for k in ('source_ids', 'source_spans')) for item in visual['items'] if isinstance(item, dict)), '带来源的图解必须明确 kind；旧版未标注图解需回源核对')
            for item in visual['items']:
                require(isinstance(item, dict), 'visual item 必须是对象')
                string(item.get('label'), 'visual.label')
                string(item.get('text'), 'visual.text')
        for gid in lesson['goal_ids']:
            link = (gid, lesson['id'])
            require(link in goal_links, f'目标与课表双向映射不一致: {gid}')
            goal_links.remove(link)
    evidence=[re.sub(r'\s+','',g['evidence']) for g in book['goals']]
    require(len(evidence)==len(set(evidence)), '不同目标不能复用相同自查套话；请写明各目标具体表现')
    require(not goal_links, '目标课表映射不一致')
    require(all(c['id'] in reached for c in book['chapters'] if c['coverage'] == 'covered'), '已覆盖章节没有对应教学主题')
    return revision(book)


def empty_session(book):
    return {'schema_version': 1, 'book_id': book['book']['id'], 'events': []}


def event_order(event):
    at = re.sub(r'([+-]\d{2})(\d{2})$', r'\1:\2', event['at'])
    return datetime.fromisoformat(at.replace('Z', '+00:00')), event['id']


def validate_reading_cursor(cursor, book, *, current=None):
    require(isinstance(cursor, dict) and set(cursor) == {'id','at','revision','lesson_id','anchor','offset'}, '阅读位置格式无效')
    require(all(isinstance(cursor[k],str) and 0 < len(cursor[k]) <= 160 for k in ('id','at','revision','lesson_id','anchor')), '阅读位置字段无效')
    validate_session({'schema_version':1,'book_id':book['book']['id'],
                      'events':[{k:v for k,v in cursor.items() if k not in ('anchor','offset')} | {'type':'position'}]}, book, current=current)
    require(re.fullmatch(r'(lesson-start|section-\d+-paragraph-\d+|takeaway)', cursor['anchor']), '段落位置无效')
    require(type(cursor['offset']) in (int,float) and math.isfinite(cursor['offset']) and 0 <= cursor['offset'] <= 1, '段落偏移无效')
    return cursor


def validate_session(state, book, *, current=None):
    require(isinstance(state, dict) and state.get('schema_version') == 1, 'session schema_version 无效')
    require(state.get('book_id') == book['book']['id'], '学习记录属于另一本书')
    events = state.get('events')
    require(isinstance(events, list), 'session.events 必须是列表')
    ids = set()
    current = current or revision(book)
    lessons = {l['id']: l for l in book['lessons']}
    chapter_ids = {c['id'] for c in book['chapters']}
    goal_ids = {g['id'] for g in book['goals']}
    for e in events:
        require(isinstance(e, dict), '事件必须是对象')
        for key in ('id', 'at', 'revision', 'type'):
            string(e.get(key), 'event.' + key)
        require(e['id'] not in ids, '事件 ID 重复')
        ids.add(e['id'])
        require(e['type'] in TYPES, '未知事件类型')
        require(re.fullmatch('[a-f0-9]{64}', e['revision']), '事件版本无效')
        try:
            dt, _ = event_order(e)
            require(dt.tzinfo is not None, '时间需包含时区')
        except ValueError:
            raise ValueError('事件时间无效')
        if e['type'] == 'annotation':
            target=e.get('target')
            require(isinstance(target,dict) and target.get('scope') in ('lesson','original'), '划线位置无效')
            string(target.get('id'), 'target.id')
            string(target.get('title'), 'target.title')
            string(e.get('quote'), 'annotation.quote')
            parts=target.get('parts')
            require(isinstance(parts,list) and bool(parts), '划线范围缺失')
            for part in parts:
                require(isinstance(part,dict), '划线段落无效')
                string(part.get('anchor'), 'annotation.anchor')
                string(part.get('text'), 'annotation.part.text')
                require(type(part.get('start')) is int and type(part.get('end')) is int and 0<=part['start']<part['end'], '划线偏移无效')
            if e['revision']==current:
                valid_ids=lessons if target['scope']=='lesson' else chapter_ids
                require(target['id'] in valid_ids, '划线对应章节不存在')
        else:
            string(e.get('lesson_id'), 'event.lesson_id')
            if e['revision'] == current:
                require(e['lesson_id'] in lessons, '当前版本含未知主题')
        require(isinstance(e.get('text', ''), str), 'event.text 必须为文本')
        if e['type'] in ('question', 'answer', 'observation'):
            string(e.get('text'), 'event.text')
        if e['type'] == 'review':
            require(e.get('value') in (True, False) and isinstance(e.get('value'), bool), 'review.value 必须为布尔值')
        if e['type'] == 'observation':
            string(e.get('goal_id'), 'observation.goal_id')
            if e['revision'] == current:
                require(e['goal_id'] in goal_ids, '观察对应的目标不存在')
                lesson = lessons[e['lesson_id']]
                require(e['goal_id'] in lesson['goal_ids'], '观察目标不属于该主题')
            require(e.get('support') in SUPPORT, 'observation.support 无效')
            string(e.get('feedback'), 'observation.feedback')
            string(e.get('next_step'), 'observation.next_step')
    by_id = {e['id']: e for e in events}
    for e in events:
        if e['type'] == 'answer':
            q = by_id.get(e.get('reply_to'))
            require(q is not None and q['type'] == 'question' and q['lesson_id'] == e['lesson_id'], '回答必须关联同主题的真实问题')
    if 'reading_cursor' in state:
        validate_reading_cursor(state['reading_cursor'], book, current=current)
    return state


def merge_sessions(book, left, right, *, current=None):
    current = current or revision(book)
    validate_session(left, book, current=current)
    validate_session(right, book, current=current)
    merged = {e['id']: e for e in left['events']}
    for event in right['events']:
        require(event['id'] not in merged or merged[event['id']] == event, '同一事件 ID 内容冲突；保留原文件，人工核对')
        merged[event['id']] = event
    result = {'schema_version': 1, 'book_id': book['book']['id'],
              'events': sorted(merged.values(), key=event_order)}
    cursors=[s['reading_cursor'] for s in (left,right) if 'reading_cursor' in s]
    if cursors:
        result['reading_cursor'] = max(cursors, key=lambda c: (c['revision'] == current, event_order(c)))
    return result


def load_session(path, book, required=False):
    require(not required or (path and Path(path).is_file()), '指定的学习记录文件不存在；请核对 --session 路径，首次构建可省略此参数')
    state = read(path) if path and Path(path).exists() else empty_session(book)
    return validate_session(state, book)


def notes_markdown(book, state):
    current = revision(book)
    titles = {l['id']: l['title'] for l in book['lessons']}
    lines = [f'# {book["book"]["title"]} · 学习记录', '', '阅读标记不等于掌握。记录保留历史版本与修改。', '']
    for e in sorted(state['events'], key=event_order):
        title=e['target']['title'] if e['type']=='annotation' else titles.get(e['lesson_id'],e['lesson_id'])
        lines += [f'## {title} · {e["type"]}',
                  f'{e["at"]} · {"当前版本" if e["revision"] == current else "历史版本"}',
                  '', e.get('text', str(e.get('value', ''))), '']
        if e['type']=='annotation':
            lines += ['选中文字：', *('> '+line for line in e['quote'].splitlines()), '']
        if e['type'] == 'observation':
            lines += [f'支持程度：{e["support"]}', f'反馈：{e["feedback"]}', f'下一步：{e["next_step"]}', '']
    return '\n'.join(lines)


def book_markdown(book):
    m = book['book']
    locators = {s['id']: s['locator'] for s in book['sources']}
    def cite(ids):
        return '来源：' + '；'.join(locators[i] for i in ids)
    out = [f'# {m["title"]}', f'{m["author"]} · {m["edition"]}', '', m['scope_note'], '', m['core_question'], '']
    for part in m.get('introduction', []):
        out += [part['text'], '']
        out += [f"{ref['title']}：{ref['url']}" for ref in part.get('references', [])]
    for key, label in (('subtitle', '副标题'), ('original_title', '原书名'), ('translator', '译者'),
                       ('publisher', '出版社'), ('publication_year', '本版出版年'), ('original_year', '原著首次出版年'),
                       ('isbn', 'ISBN'), ('author_bio', '作者介绍'), ('audience', '适读人群')):
        if key in m:
            out += ['', f'{label} · {m[key]}']
    if m.get('tags'):
        out += ['', '主题 · ' + '、'.join(m['tags'])]
    out += ['', '## 学习目标']
    for g in book['goals']:
        out += [f'- {g["description"]}；观察方式：{g["evidence"]}']
    out += ['', '## 原书地图']
    for c in book['chapters']:
        out += [f'- {c["title"]}：{c["role"]}（{c["coverage"]}：{c["coverage_note"]}）']
    def orientation(items):
        for v in items:
            out.extend([f'### {v["title"]}', f'归属：{v["kind"]}', v.get('basis', '')])
            labels = {}
            for item in v['items']:
                prefix = ''
                if v['type'] in ('mindmap', 'causal'):
                    labels[item['id']] = item['label']
                    if item.get('parents'):
                        prefix = '、'.join(labels[x] for x in item['parents']) + ' → ' + item.get('relation','下分') + ' → '
                elif item.get('people'):
                    prefix = '、'.join(item['people']) + '：'
                out.append(f"- {prefix}{item['label']}：{item['text']} {item.get('detail','')}（{cite(item['source_ids'])}）")
            if v.get('loop_label'):
                out.append(v['loop_label'])
    orientation(book.get('orientation', []))
    first_lesson = {}
    for lesson in book['lessons']:
        for cid in lesson['chapter_ids']:
            first_lesson.setdefault(cid, lesson['id'])
    guides = {}
    for chapter in book['chapters']:
        first = first_lesson.get(chapter['id'])
        if first and chapter.get('guide'):
            guides.setdefault(first, []).append(chapter['guide'])
    for l in book['lessons']:
        out += ['', f'## {l["title"]}', l['question'], '']
        for guide in guides.get(l['id'], []):
            out += ['### 本章导读（依据原书转述）', *guide['paragraphs']]
            out += [f'{i+1}. {step["label"]}：{step["text"]}' for i,step in enumerate(guide['steps'])]
        orientation(l.get('orientation', []))
        for s in l['sections']:
            out += [f'### {s["title"]}']
            for text,kind in zip(s['paragraphs'],s.get('paragraph_kinds',[s['kind']]*len(s['paragraphs']))):
                out += [f'归属：{kind}', '\n'.join('> '+line for line in text.splitlines()) if kind=='quote' else text]
            out += [cite(s['source_ids']),s.get('basis',''),'']
        for e in l.get('examples', []):
            out += [f'### {e["title"]}', f'归属：{e["origin"]}', *e['paragraphs'], cite(e['source_ids']), '']
        for v in l.get('visuals', []):
            out += [f'### {v["title"]}', '归属：' + v.get('kind', '未标注（旧版图解，需回源核对）'), v.get('basis', '')]
            out += [f'- {i["label"]}：{i["text"]}' + (f'（{cite(i["source_ids"])}）' if i.get('source_ids') else '') for i in v['items']]
            out += ['']
        out += ['### 条件与边界', *l['boundaries'], '### 回顾', l['takeaway']]
        if l.get('check'):
            c = l['check']
            out += ['### 可选思考', c['question'], '', '<details><summary>提示与参考思路</summary>', '', c['hint'], '', c['answer'], cite(c['source_ids']), '', '</details>']
    return '\n\n'.join(out)


def continuous_passages(spans, reader):
    """Only join adjacent paragraphs, including actual consecutive extraction units."""
    previous, end = None, 0
    parts = []
    for span in spans:
        uid, start = span['source_id'], span['start_paragraph']
        adjacent = uid == previous and start == end + 1
        if previous and previous != uid and re.fullmatch(r'u[0-9]{5,}', previous):
            adjacent = (uid == f'u{int(previous[1:])+1:05d}' and start == 1
                        and end == len(reader[previous]['paragraphs']))
        if parts and not adjacent:
            yield ''.join(''.join(parts).split())
            parts = []
        previous, end = uid, span['end_paragraph']
        parts.extend(reader[uid]['paragraphs'][start-1:end])
    if parts:
        yield ''.join(''.join(parts).split())


def validate_quotes(book, reader, *, stored_snapshot=False):
    legacy_quote = False
    if reader is None:
        return False
    for item in citation_items(book):
        for span in item.get('source_spans', []):
            uid = span['source_id']
            require(uid in reader and span['end_paragraph'] <= len(reader[uid]['paragraphs']),
                    '抽取段落定位超出原文')
    for lesson in book['lessons']:
        for section in lesson['sections']:
            kinds = section.get('paragraph_kinds', [])
            if 'quote' not in kinds:
                continue
            passages = list(continuous_passages(section['source_spans'], reader))
            for text, kind in zip(section['paragraphs'], kinds):
                if kind == 'quote':
                    quote = ''.join(text.split())
                    if any(quote in passage for passage in passages):
                        continue
                    # Pre-upgrade immutable shares accepted disjoint spans. Keep the
                    # saved revision readable, but flag its excerpts for verification.
                    require(stored_snapshot and quote in ''.join(passages), '原文摘录与指定来源文字不一致')
                    legacy_quote = True
    return legacy_quote


def render_page(book, state, reader=None, namespace=None, cloud_sync=False, shared=False, can_collect=False,
                *, stored_snapshot=False):
    """Render trusted assets; uploaded HTML/JavaScript is never a template."""
    rev = validate(book)
    validate_session(state, book, current=rev)
    warning = validate_quotes(book, reader, stored_snapshot=shared and stored_snapshot)
    return _render_page(book, rev, state, reader, namespace, cloud_sync, shared, can_collect, warning)


def _render_page(book, rev, state, reader, namespace=None, cloud_sync=False, shared=False, can_collect=False,
                 quote_warning=False):
    data = {'book': book, 'revision': rev, 'session': state, 'source_reader': reader,
            'storage_namespace': namespace, 'cloud_sync': cloud_sync, 'shared': shared, 'can_collect': can_collect}
    if quote_warning:
        data['quote_warning'] = True
    payload = canonical(data)
    payload = payload.replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    css = '\n'.join((ROOT / 'assets' / name).read_text(encoding='utf-8')
                     for name in ('typography.css', 'reader.css', 'tutor.css'))
    js = (ROOT / 'assets/tutor.js').read_text(encoding='utf-8')
    page = (ROOT / 'assets/reader.html').read_text(encoding='utf-8')
    page = page.replace('<!--TITLE-->', html.escape(book['book']['title']))
    return page.replace('/*STYLES*/', css).replace('/*APP*/', js).replace('<!--DATA-->', payload)


def build(book, out, state=None, source=None, reader=None, *, include_source=True):
    rev = validate(book, source)
    if reader is not None:
        require(source is not None, '原文阅读器需要已核验来源')
        validate_quotes(book, reader)
        if not include_source:
            reader = None
    state = validate_session(empty_session(book) if state is None else state, book, current=rev)
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / 'manifest.json'
    if manifest_path.exists():
        require(read(manifest_path).get('book_id') == book['book']['id'], '输出目录属于另一本书')
        # Rebuilding must preserve all records already delivered in this package.
        state = merge_sessions(book, load_session(out / 'session.json', book, required=True), state, current=rev)
    elif any(out.iterdir()):
        raise ValueError('输出目录非空且没有学习包清单；请使用独立目录')
    page = _render_page(book, rev, state, reader)
    (out / 'index.html').write_text(page, encoding='utf-8')
    (out / 'book.md').write_text(book_markdown(book), encoding='utf-8')
    save(out / 'book.json', book)
    save(out / 'session.json', state)
    (out / '学习记录.md').write_text(notes_markdown(book, state), encoding='utf-8')
    (out / '使用说明.txt').write_text(('本包内嵌抽取原文，仅供私人核对，请勿随技能公开发布。\n' if reader is not None else '本包未附原文，来源按钮提供定位提示。\n') + '打开 index.html，点击“开始 / 继续学习”。从问题进入讲解，按需展开提示与参考思路，记下自己的理解，再用“下一讲”前进；最后一讲提供回顾与回看入口。日常学习无需打开 Agent，也不调用模型。\n笔记与阅读位置自动保存在当前浏览器，下次直接在包内继续。换设备、移动文件或备份时可导出学习记录 JSON，并在新页面导入。\n如主动请求额外答疑或内容修订，可再联系制作学习包的 Agent；这不是继续学习的必要步骤。旧版对话记录仍可导入，历史按事件合并。\n阅读标记和查看参考思路不表示掌握。原文阅读器显示抽取文本，不保留图片和原版排版；book.json 与 book.md 是同一讲解的两种形式。\n修订内容后，旧观察保留为历史；本地笔记不会因修订被删除。\n', encoding='utf-8')
    notice = ROOT / 'LICENSE'
    if notice.exists():
        (out / '来源与许可.txt').write_text(notice.read_text(encoding='utf-8'), encoding='utf-8')
    save(manifest_path, {'schema_version': 1, 'book_id': book['book']['id'], 'revision': rev,
                         'source_sha256': book['book']['source_sha256'], 'source_checked': source is not None,
                         'includes_source_text': reader is not None})
    return {'out': str(out), 'revision': rev, 'source_checked': source is not None}


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('validate', 'build', 'resume', 'merge', 'record'):
        p = sub.add_parser(name)
        p.add_argument('book')
        if name in ('validate', 'build'):
            p.add_argument('--source')
        if name != 'validate':
            p.add_argument('--session')
        if name == 'build':
            p.add_argument('--out', required=True)
            p.add_argument('--include-source', action='store_true', help='将核验过的抽取原文嵌入私人学习包')
        if name == 'merge':
            p.add_argument('--incoming', required=True)
        if name == 'record':
            p.add_argument('--type', required=True, choices=sorted(TYPES-{'annotation'}))
            p.add_argument('--lesson', required=True)
            p.add_argument('--goal')
            p.add_argument('--text', default='')
            p.add_argument('--text-file')
            p.add_argument('--support', choices=sorted(SUPPORT))
            p.add_argument('--feedback')
            p.add_argument('--next-step')
            p.add_argument('--reply-to')
            p.add_argument('--value', choices=('true', 'false'))
    args = parser.parse_args()
    try:
        book = read(args.book)
        source = read(args.source) if getattr(args, 'source', None) else None
        reader = None
        if source is not None:
            source_text = Path(args.source).parent / 'source.txt'
            require(source_text.exists(), 'source.txt 缺失')
            reader = source_reader(source_text, source)
        if args.command != 'build':
            rev = validate(book, source)
        session_path = getattr(args, 'session', None) or str(Path(args.book).parent / 'session.json')
        if args.command == 'validate':
            validate_quotes(book, reader)
            result = {'valid': True, 'revision': rev, 'source_checked': source is not None,
                      'note': '结构与来源定位检查通过；不代表语义忠实或用户已掌握'}
        elif args.command == 'build':
            require(not args.include_source or source is not None, '--include-source 需要 --source')
            result = build(book, args.out, load_session(session_path, book, required=bool(args.session)),
                           source, reader, include_source=args.include_source)
        elif args.command == 'merge':
            state = merge_sessions(book, load_session(session_path, book), read(args.incoming), current=rev)
            save(session_path, state)
            result = {'merged_events': len(state['events']), 'session': session_path}
        elif args.command == 'record':
            state = load_session(session_path, book)
            event = {'id': str(uuid.uuid4()), 'at': datetime.now(timezone.utc).isoformat(), 'revision': rev,
                     'type': args.type, 'lesson_id': args.lesson,
                     'text': Path(args.text_file).read_text(encoding='utf-8-sig') if args.text_file else args.text}
            for name in ('support', 'feedback', 'next_step', 'reply_to'):
                if getattr(args, name):
                    event[name] = getattr(args, name)
            if args.goal:
                event['goal_id'] = args.goal
            if args.value is not None:
                event['value'] = args.value == 'true'
            state['events'].append(event)
            validate_session(state, book)
            save(session_path, state)
            result = event
        else:
            state = load_session(session_path, book, required=bool(args.session))
            events = sorted(state['events'], key=event_order)
            position = next((e for e in reversed(events) if e['type'] == 'position' and e['revision'] == rev), None)
            cursor = state.get('reading_cursor')
            if cursor and cursor['revision'] == rev and (not position or event_order(cursor) >= event_order(position)):
                position = cursor
            answered = {e['reply_to'] for e in state['events'] if e['type'] == 'answer'}
            result = {'book_id': book['book']['id'], 'revision': rev,
                      'current_lesson': position['lesson_id'] if position else book['lessons'][0]['id'],
                      'unanswered_questions': [e for e in state['events'] if e['type'] == 'question' and e['id'] not in answered],
                      'current_observations': [e for e in state['events'] if e['type'] == 'observation' and e['revision'] == rev],
                      'historical_events': sum(e['revision'] != rev for e in state['events']),
                      'notes': [e for e in state['events'] if e['type'] in ('note','annotation')],
                      'recent_events': events[-12:]}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
