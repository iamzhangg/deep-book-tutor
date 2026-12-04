#!/usr/bin/env python3
"""Build offline book packages and merge append-only learning records."""
from __future__ import annotations
import argparse
import copy
import hashlib
import html
import json
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TYPES = {'note', 'review', 'position', 'question', 'answer', 'observation'}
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


def validate(book, source=None):
    require(isinstance(book, dict) and book.get('schema_version') == 1, 'book schema_version 必须为 1')
    meta = book.get('book', {})
    require(isinstance(meta, dict), 'book 必须是对象')
    for key in ('id', 'title', 'author', 'edition', 'genre', 'core_question', 'scope_note'):
        string(meta.get(key), 'book.' + key)
    require(re.fullmatch(r'[a-z0-9][a-z0-9-]{0,79}', meta['id']), 'book.id 使用小写字母、数字和连字符')
    require(meta.get('scope') in ('full', 'excerpt', 'overview'), 'scope 必须是 full/excerpt/overview')
    string(meta.get('source_sha256'), 'book.source_sha256')
    require(re.fullmatch(r'[a-f0-9]{64}', meta['source_sha256']), 'source_sha256 必须是真实来源哈希')
    sources = records(book.get('sources'), 'sources')
    chapters = records(book.get('chapters'), 'chapters')
    goals = records(book.get('goals'), 'goals')
    lessons = records(book.get('lessons'), 'lessons')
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
        string(c.get('role'), 'chapter.role')
        refs(c.get('source_ids'), sources, 'chapter.source_ids')
        require(c.get('coverage') in ('covered', 'partial', 'not_covered'), 'chapter.coverage 无效')
        string(c.get('coverage_note'), 'chapter.coverage_note')
        if meta['scope'] == 'full':
            require(c['coverage'] == 'covered', 'full 范围不能包含未覆盖章节；修复缺口或标为 excerpt')
    for g in book['goals']:
        string(g.get('description'), 'goal.description')
        string(g.get('evidence'), 'goal.evidence')
        refs(g.get('lesson_ids'), lessons, 'goal.lesson_ids')
    reached = set()
    for lesson in book['lessons']:
        for key in ('title', 'question', 'takeaway'):
            string(lesson.get(key), 'lesson.' + key)
        refs(lesson.get('chapter_ids'), chapters, 'lesson.chapter_ids')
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
            for item in visual['items']:
                require(isinstance(item, dict), 'visual item 必须是对象')
                string(item.get('label'), 'visual.label')
                string(item.get('text'), 'visual.text')
        for gid in lesson['goal_ids']:
            goal = next(g for g in book['goals'] if g['id'] == gid)
            require(lesson['id'] in goal['lesson_ids'], f'目标与课表双向映射不一致: {gid}')
    for g in book['goals']:
        require(all(g['id'] in next(l for l in book['lessons'] if l['id'] == lid)['goal_ids'] for lid in g['lesson_ids']), '目标课表映射不一致')
    require(all(c['id'] in reached for c in book['chapters'] if c['coverage'] == 'covered'), '已覆盖章节没有对应教学主题')
    return revision(book)


def empty_session(book):
    return {'schema_version': 1, 'book_id': book['book']['id'], 'events': []}


def validate_session(state, book):
    require(isinstance(state, dict) and state.get('schema_version') == 1, 'session schema_version 无效')
    require(state.get('book_id') == book['book']['id'], '学习记录属于另一本书')
    events = state.get('events')
    require(isinstance(events, list), 'session.events 必须是列表')
    ids = set()
    current = revision(book)
    lesson_ids = {l['id'] for l in book['lessons']}
    goal_ids = {g['id'] for g in book['goals']}
    for e in events:
        require(isinstance(e, dict), '事件必须是对象')
        for key in ('id', 'at', 'revision', 'lesson_id', 'type'):
            string(e.get(key), 'event.' + key)
        require(e['id'] not in ids, '事件 ID 重复')
        ids.add(e['id'])
        require(e['type'] in TYPES, '未知事件类型')
        require(re.fullmatch('[a-f0-9]{64}', e['revision']), '事件版本无效')
        try:
            dt = datetime.fromisoformat(e['at'].replace('Z', '+00:00'))
            require(dt.tzinfo is not None, '时间需包含时区')
        except ValueError:
            raise ValueError('事件时间无效')
        if e['revision'] == current:
            require(e['lesson_id'] in lesson_ids, '当前版本含未知主题')
        require(isinstance(e.get('text', ''), str), 'event.text 必须为文本')
        if e['type'] in ('question', 'answer', 'observation'):
            string(e.get('text'), 'event.text')
        if e['type'] == 'review':
            require(e.get('value') in (True, False) and isinstance(e.get('value'), bool), 'review.value 必须为布尔值')
        if e['type'] == 'observation':
            string(e.get('goal_id'), 'observation.goal_id')
            if e['revision'] == current:
                require(e['goal_id'] in goal_ids, '观察对应的目标不存在')
                lesson = next(l for l in book['lessons'] if l['id'] == e['lesson_id'])
                require(e['goal_id'] in lesson['goal_ids'], '观察目标不属于该主题')
            require(e.get('support') in SUPPORT, 'observation.support 无效')
            string(e.get('feedback'), 'observation.feedback')
            string(e.get('next_step'), 'observation.next_step')
    by_id = {e['id']: e for e in events}
    for e in events:
        if e['type'] == 'answer':
            q = by_id.get(e.get('reply_to'))
            require(q is not None and q['type'] == 'question' and q['lesson_id'] == e['lesson_id'], '回答必须关联同主题的真实问题')
    return state


def merge_sessions(book, left, right):
    validate_session(left, book)
    validate_session(right, book)
    merged = {e['id']: e for e in left['events']}
    for event in right['events']:
        require(event['id'] not in merged or merged[event['id']] == event, '同一事件 ID 内容冲突；保留原文件，人工核对')
        merged[event['id']] = event
    return {'schema_version': 1, 'book_id': book['book']['id'],
            'events': sorted(merged.values(), key=lambda e: (datetime.fromisoformat(e['at'].replace('Z', '+00:00')), e['id']))}


def load_session(path, book):
    state = read(path) if path and Path(path).exists() else empty_session(book)
    return validate_session(state, book)


def notes_markdown(book, state):
    titles = {l['id']: l['title'] for l in book['lessons']}
    lines = [f'# {book["book"]["title"]} · 学习记录', '', '阅读标记不等于掌握。记录保留历史版本与修改。', '']
    for e in sorted(state['events'], key=lambda e: (e['at'], e['id'])):
        lines += [f'## {titles.get(e["lesson_id"], e["lesson_id"])} · {e["type"]}',
                  f'{e["at"]} · {"当前版本" if e["revision"] == revision(book) else "历史版本"}',
                  '', e.get('text', str(e.get('value', ''))), '']
        if e['type'] == 'observation':
            lines += [f'支持程度：{e["support"]}', f'反馈：{e["feedback"]}', f'下一步：{e["next_step"]}', '']
    return '\n'.join(lines)


def book_markdown(book):
    m = book['book']
    locators = {s['id']: s['locator'] for s in book['sources']}
    def cite(ids):
        return '来源：' + '；'.join(locators[i] for i in ids)
    out = [f'# {m["title"]}', f'{m["author"]} · {m["edition"]}', '', m['scope_note'], '', m['core_question'], '', '## 学习目标']
    for g in book['goals']:
        out += [f'- {g["description"]}；观察方式：{g["evidence"]}']
    out += ['', '## 原书地图']
    for c in book['chapters']:
        out += [f'- {c["title"]}：{c["role"]}（{c["coverage"]}：{c["coverage_note"]}）']
    for l in book['lessons']:
        out += ['', f'## {l["title"]}', l['question'], '']
        for s in l['sections']:
            out += [f'### {s["title"]}', f'归属：{s["kind"]}', '', *s['paragraphs'], cite(s['source_ids']), s.get('basis', ''), '']
        for e in l.get('examples', []):
            out += [f'### {e["title"]}', f'归属：{e["origin"]}', *e['paragraphs'], cite(e['source_ids']), '']
        for v in l.get('visuals', []):
            out += [f'### {v["title"]}', *[f'- {i["label"]}：{i["text"]}' for i in v['items']], '']
        out += ['### 条件与边界', *l['boundaries'], '### 回顾', l['takeaway']]
        if l.get('check'):
            c = l['check']
            out += ['### 可选思考', c['question'], '', '<details><summary>提示与参考思路</summary>', '', c['hint'], '', c['answer'], cite(c['source_ids']), '', '</details>']
    return '\n\n'.join(out)


def build(book, out, state=None, source=None):
    rev = validate(book, source)
    state = validate_session(state or empty_session(book), book)
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / 'manifest.json'
    if manifest_path.exists():
        require(read(manifest_path).get('book_id') == book['book']['id'], '输出目录属于另一本书')
    elif any(out.iterdir()):
        raise ValueError('输出目录非空且没有学习包清单；请使用独立目录')
    payload = canonical({'book': book, 'revision': rev, 'session': state})
    # Prevent closing the JSON script even when source content contains HTML.
    payload = payload.replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    css = (ROOT / 'assets/reader.css').read_text(encoding='utf-8') + '\n' + (ROOT / 'assets/tutor.css').read_text(encoding='utf-8')
    js = (ROOT / 'assets/tutor.js').read_text(encoding='utf-8')
    page = (ROOT / 'assets/reader.html').read_text(encoding='utf-8')
    page = page.replace('<!--TITLE-->', html.escape(book['book']['title']))
    page = page.replace('/*STYLES*/', css).replace('/*APP*/', js).replace('<!--DATA-->', payload)
    (out / 'index.html').write_text(page, encoding='utf-8')
    (out / 'book.md').write_text(book_markdown(book), encoding='utf-8')
    save(out / 'book.json', book)
    save(out / 'session.json', state)
    (out / '学习记录.md').write_text(notes_markdown(book, state), encoding='utf-8')
    (out / '使用说明.txt').write_text('打开 index.html 离线学习。追问按钮复制上下文，请贴回 AI 对话。\n笔记自动保存在当前浏览器；换设备、移动文件或交回老师前，请导出学习记录 JSON。\n老师用 merge 导入记录，回答后重建学习包；网页可导入返回的 session.json，历史按事件合并。\n阅读标记不表示掌握。完整原书不嵌入学习包；book.json 与 book.md 是同一讲解的两种形式。\n修订内容后，旧观察保留为历史；本地笔记不会因修订被删除。\n', encoding='utf-8')
    notice = ROOT / 'LICENSE'
    if notice.exists():
        (out / '来源与许可.txt').write_text(notice.read_text(encoding='utf-8'), encoding='utf-8')
    save(manifest_path, {'schema_version': 1, 'book_id': book['book']['id'], 'revision': rev,
                         'source_sha256': book['book']['source_sha256'], 'source_checked': source is not None})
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
        if name == 'merge':
            p.add_argument('--incoming', required=True)
        if name == 'record':
            p.add_argument('--type', required=True, choices=sorted(TYPES))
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
        if source is not None:
            source_text = Path(args.source).parent / 'source.txt'
            require(source_text.exists(), 'source.txt 缺失')
            require(hashlib.sha256(source_text.read_bytes()).hexdigest() == source.get('text_sha256'), 'source.txt 已变化，请重新核对来源')
        rev = validate(book, source)
        session_path = getattr(args, 'session', None) or str(Path(args.book).parent / 'session.json')
        if args.command == 'validate':
            result = {'valid': True, 'revision': rev, 'source_checked': source is not None,
                      'note': '结构与来源定位检查通过；不代表语义忠实或用户已掌握'}
        elif args.command == 'build':
            result = build(book, args.out, load_session(session_path, book), source)
        elif args.command == 'merge':
            state = merge_sessions(book, load_session(session_path, book), read(args.incoming))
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
            state = load_session(session_path, book)
            positions = [e for e in state['events'] if e['type'] == 'position' and e['revision'] == rev]
            positions.sort(key=lambda e: (e['at'], e['id']))
            answered = {e['reply_to'] for e in state['events'] if e['type'] == 'answer'}
            result = {'book_id': book['book']['id'], 'revision': rev,
                      'current_lesson': positions[-1]['lesson_id'] if positions else book['lessons'][0]['id'],
                      'unanswered_questions': [e for e in state['events'] if e['type'] == 'question' and e['id'] not in answered],
                      'current_observations': [e for e in state['events'] if e['type'] == 'observation' and e['revision'] == rev],
                      'historical_events': sum(e['revision'] != rev for e in state['events']),
                      'notes': [e for e in state['events'] if e['type'] == 'note'],
                      'recent_events': state['events'][-12:]}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, OSError, KeyError, TypeError) as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
