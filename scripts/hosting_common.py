"""Shared publishing contract. No provider credentials belong in learning packages."""
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit
import tutor

MAX_REQUEST = 12 * 1024 * 1024
MAX_PAGE = 16 * 1024 * 1024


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


def content(data):
    require(isinstance(data, dict) and set(data) <= {'book', 'source_reader'}, '只接受书籍数据和可选原文，不接受脚本或学习记录')
    book = data['book']
    tutor.validate(book)
    reader = data.get('source_reader')
    if reader is not None:
        require(isinstance(reader, dict), '原文格式无效')
        ids = {s['id'] for s in book['sources']}
        require(set(reader) <= ids, '原文单元不属于本书')
        for unit in reader.values():
            require(isinstance(unit, dict) and isinstance(unit.get('paragraphs'), list), '原文段落格式无效')
            require(all(isinstance(p, str) for p in unit['paragraphs']), '原文段落必须为文本')
        for item in tutor.citation_items(book):
            for span in item.get('source_spans', []):
                require(span['source_id'] in reader and span['end_paragraph'] <= len(reader[span['source_id']]['paragraphs']),
                        '原文定位超出已上传原文')
    return {'book': book, 'source_reader': reader}


def package_data(folder, include_source=False):
    folder = Path(folder)
    raw = (folder / 'index.html').read_text(encoding='utf-8')
    match = re.search(r'<script type="application/json" id="book-data">(.*?)</script>', raw, re.S)
    require(match is not None, '不是可识别的学习包')
    payload = json.loads(match.group(1))
    manifest = tutor.read(folder / 'manifest.json')
    book = tutor.read(folder / 'book.json')
    require(book == payload['book'] and tutor.validate(book) == manifest['revision'] == payload['revision']
            and manifest['book_id'] == book['book']['id'] and manifest['source_sha256'] == book['book']['source_sha256'],
            '学习包内容与清单不一致，请重建后发布')
    reader = payload.get('source_reader') if include_source else None
    if include_source:
        require(reader is not None and manifest.get('source_checked'), '包中没有已核验原文，请先用 --include-source 重建')
        # build embeds the full extraction, which may include unused cover or
        # copyright units. Only publish units that this learning book references.
        ids = {s['id'] for s in book['sources']}
        reader = {key: value for key, value in reader.items() if key in ids}
    result = content({'book': book, 'source_reader': reader})
    require(len(json.dumps(result, ensure_ascii=False).encode()) <= MAX_REQUEST, '学习包超过上传大小限制')
    return result


def render(data, namespace, cloud_sync=False, shared=False, can_collect=False):
    data = content(data)
    page = tutor.render_page(data['book'], tutor.empty_session(data['book']), data.get('source_reader'), namespace, cloud_sync, shared, can_collect).encode()
    require(len(page) <= MAX_PAGE, '生成页面超过大小限制')
    return page
