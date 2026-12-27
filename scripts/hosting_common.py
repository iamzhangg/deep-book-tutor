"""Shared publishing contract. No provider credentials belong in learning packages."""
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit
import tutor

MAX_REQUEST = 12 * 1024 * 1024
MAX_PAGE = 16 * 1024 * 1024

# The private v1 format tolerates extra authoring fields. Only reader fields
# may cross the public sharing boundary, including inside nested objects.
SHARE_FIELDS = {
    'root': 'schema_version book sources chapters goals lessons orientation',
    'book': ('id title author edition genre generated_by core_question scope scope_note source_sha256 '
             'reading_order introduction reading_notice subtitle original_title translator publisher '
             'publication_year original_year isbn author_bio audience tags'),
    'introduction': 'text references',
    'references': 'title url',
    'sources': 'id locator',
    'chapters': 'id title role source_ids source_spans reading_spans coverage coverage_note counts_for_progress teaching_required guide',
    'guide': 'paragraphs steps source_ids source_spans',
    'steps': 'label text',
    'goals': 'id description evidence lesson_ids',
    'lessons': 'id title question takeaway chapter_ids goal_ids source_ids sections boundaries examples visuals orientation check',
    'sections': 'title kind paragraphs paragraph_kinds source_ids source_spans basis',
    'examples': 'title origin paragraphs source_ids',
    'visuals': 'type title kind items basis',
    'orientation': 'type title kind items basis loop_label',
    'items': 'id label text source_ids source_spans detail lesson_id parents relation people',
    'check': 'question hint answer source_ids',
    'source_spans': 'source_id start_paragraph end_paragraph',
    'reading_spans': 'source_id start_paragraph end_paragraph',
    'unit': 'locator paragraphs',
}


def share_fields(value, section='root'):
    if isinstance(value, list):
        return [share_fields(item, section) for item in value]
    if isinstance(value, dict):
        require(section in SHARE_FIELDS, '分享内容字段格式无效，请检查学习包')
        return {key: share_fields(value[key], key) for key in SHARE_FIELDS[section].split() if key in value}
    return value


def share_evidence(book, autonomous=False):
    if (book['book'].get('scope') != 'full' or not book['chapters'] or not book['lessons']
            or not all(c.get('coverage') == 'covered' for c in book['chapters'])):
        return 'uncertain', '缺少完整的章节覆盖依据'
    if not autonomous:
        return 'share', '整书章节覆盖已核对'
    goals = {g['id'] for g in book['goals'] if g.get('evidence')}
    seen = set()
    for lesson in book['lessons']:
        sections = lesson['sections']
        question = (lesson.get('check') or {}).get('question')
        if not (question and goals.intersection(lesson['goal_ids']) and lesson.get('boundaries')
                and any(s['kind'] == 'book' and s.get('source_spans') for s in sections)
                and any(s['kind'] == 'interpretation' for s in sections)):
            return 'uncertain', '部分讲次缺少原文定位、独立解释、学习证据或适用边界'
        normalized = ''.join(question.split()).casefold()
        if normalized in seen:
            return 'private', '多讲重复使用同一自查问题，未体现逐讲迁移练习的差异'
        seen.add(normalized)
    return 'share', '适合按章自学的读者。逐讲可定位原文、对照解释和适用边界，练习各不相同。未发现本账号同源或相同内容的在架版本'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def private_write(path, data):
    path = Path(path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Never silently replace a credential/profile file.
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=2))


def base_url(value, dev=False):
    p = urlsplit(value)
    require(p.hostname and not p.username and not p.password and not p.query and not p.fragment,
            '托管地址不能包含密码、查询参数或片段')
    require(p.scheme == 'https' or (dev and p.scheme == 'http' and p.hostname in ('localhost', '127.0.0.1')),
            '托管地址必须使用 HTTPS；HTTP 仅允许显式本机测试')
    require(re.fullmatch(r'/[A-Za-z0-9/_-]*', p.path or '/') and '..' not in p.path, '网址路径无效')
    return value.rstrip('/') + '/'


def slug(value):
    require(isinstance(value, str) and re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', value),
            '书目路径只允许 1–64 个小写字母、数字和连字符')
    return value


def page_payload(raw):
    """Read only the JSON block from an offline or hosted reader."""
    marker = b'<script type="application/json" id="book-data">'
    start = raw.find(marker)
    require(start >= 0, '学习包缺少书籍数据，请重建')
    start += len(marker)
    end = raw.find(b'</script>', start)
    require(end >= 0, '学习包书籍数据不完整，请重建')
    return json.loads(raw[start:end])


def _upload_fields(data):
    """Check the upload envelope. The reader validates the book and its citations."""
    require(isinstance(data, dict) and set(data) <= {'book', 'source_reader'}, '只接受书籍数据和可选原文，不接受脚本或学习记录')
    book = data['book']
    require(isinstance(book, dict), '书籍格式无效')
    reader = data.get('source_reader')
    if reader is not None:
        require(isinstance(reader, dict), '原文格式无效')
        ids = {s['id'] for s in book['sources']}
        require(set(reader) <= ids, '原文单元不属于本书')
        for unit in reader.values():
            require(isinstance(unit, dict) and isinstance(unit.get('paragraphs'), list), '原文段落格式无效')
            require(all(isinstance(p, str) for p in unit['paragraphs']), '原文段落必须为文本')
    return {'book': book, 'source_reader': reader}


def package_data(folder, include_source=False):
    folder = Path(folder)
    payload = page_payload((folder / 'index.html').read_bytes())
    manifest = tutor.read(folder / 'manifest.json')
    book = tutor.read(folder / 'book.json')
    require(book == payload['book'] and tutor.validate(book) == manifest['revision'] == payload['revision']
            and manifest['book_id'] == book['book']['id'] and manifest['source_sha256'] == book['book']['source_sha256'],
            '学习包内容与清单不一致，请重建后发布')
    reader = payload.get('source_reader') if include_source else None
    if include_source:
        require(isinstance(reader, dict) and manifest.get('source_checked') and manifest.get('includes_source_text'),
                '包中没有已核验原文，请先用 --include-source 重建')
        # build embeds the full extraction, which may include unused cover or
        # copyright units. Only publish units that this learning book references.
        ids = {s['id'] for s in book['sources']}
        reader = {key: value for key, value in reader.items() if key in ids}
    result = _upload_fields({'book': book, 'source_reader': reader})
    tutor.validate_quotes(book, reader)
    require(len(json.dumps(result, ensure_ascii=False).encode()) <= MAX_REQUEST, '学习包超过上传大小限制')
    return result


def render(data, namespace, cloud_sync=False, shared=False, can_collect=False, *, stored_snapshot=False):
    data = _upload_fields(data)
    page = tutor.render_page(data['book'], tutor.empty_session(data['book']), data.get('source_reader'),
                             namespace, cloud_sync, shared, can_collect, stored_snapshot=stored_snapshot).encode()
    require(len(page) <= MAX_PAGE, '生成页面超过大小限制')
    return page
