#!/usr/bin/env python3
"""Extract local sources with real locators. No network or model calls."""
from __future__ import annotations
import argparse
import hashlib
import json
import posixpath
import re
import shutil
import subprocess
import sys
import zipfile
from bisect import bisect_right
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET


class TextHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip = [], 0
        self.anchors, self.length = {}, 0

    def append(self, text):
        self.parts.append(text)
        self.length += len(text)

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.skip += 1
        if tag in ('p', 'div', 'br', 'li', 'h1', 'h2', 'h3', 'h4') and not self.skip:
            self.append('\n')
        if not self.skip:
            for name, value in attrs:
                if name in ('id', 'name') and value:
                    self.anchors.setdefault(value, self.length)

    def handle_endtag(self, tag):
        if tag in ('script', 'style') and self.skip:
            self.skip -= 1
        if tag in ('p', 'div', 'li', 'h1', 'h2', 'h3', 'h4') and not self.skip:
            self.append('\n')

    def handle_data(self, data):
        if not self.skip:
            self.append(data)


def html_text(raw):
    return html_document(raw)[0]


def html_document(raw):
    p = TextHTML()
    p.feed(raw)
    p.close()
    paragraphs, ends = [], []
    offset = 0
    # Index only the lines that survive extraction. Anchors on blank lines
    # point to the next paragraph, or one past the end if none follows.
    for line in ''.join(p.parts).splitlines(keepends=True):
        offset += len(line)
        if text := line.strip():
            paragraphs.append(text)
            ends.append(offset)
    anchors = {name: bisect_right(ends, pos) + 1 for name, pos in p.anchors.items()}
    return '\n'.join(paragraphs), anchors


def epub_navigation(path, units, anchors=None):
    """Preserve spine unit IDs; map real NCX/nav anchors to extracted paragraph ranges."""
    warnings, entries = [], []
    by_file = {loc.removeprefix('EPUB '): (f'u{i:05d}', len(text.splitlines()))
               for i, (loc, text) in enumerate(units, 1)}
    with zipfile.ZipFile(path) as z:
        container = ET.fromstring(z.read('META-INF/container.xml'))
        rootfile = next(e.get('full-path') for e in container.iter() if e.tag.endswith('rootfile'))
        opf = ET.fromstring(z.read(rootfile))
        manifest = {e.get('id'): e for e in opf.iter() if e.tag.endswith('}item')}
        nav = next((e for e in manifest.values() if 'nav' in e.get('properties', '').split()), None)
        spine = next((e for e in opf.iter() if e.tag.endswith('}spine')), None)
        ncx = manifest.get(spine.get('toc')) if spine is not None else None
        if ncx is None:
            ncx = next((e for e in manifest.values() if e.get('media-type') == 'application/x-dtbncx+xml'), None)
        cached = {} if anchors is None else anchors

        def add(title, href, depth, nav_path):
            link = urlsplit(href)
            filename = posixpath.normpath(posixpath.join(posixpath.dirname(nav_path), unquote(link.path)))
            if link.scheme or filename not in by_file:
                warnings.append(f'目录目标不在可读 spine 中：{title}，未生成段落定位。')
                return
            uid, count = by_file[filename]
            fragment = unquote(link.fragment)
            if fragment and filename not in cached:
                cached[filename] = html_document(z.read(filename).decode('utf-8-sig'))[1]
            start = cached[filename].get(fragment) if fragment else 1
            if start is None or not 1 <= start <= count:
                warnings.append(f'目录锚点缺失或无正文：{title}，未猜测位置。')
                return
            entries.append({'title': title, 'href': filename + ('#' + fragment if fragment else ''),
                            'depth': depth, 'source_id': uid, 'start_paragraph': start,
                            'end_paragraph': count})

        target = nav if nav is not None else ncx
        if target is None:
            return [], ['EPUB 无可读导航目录；spine 文件不等于章节，请核对正文标题。']
        nav_path = posixpath.normpath(posixpath.join(posixpath.dirname(rootfile), unquote(target.get('href', ''))))
        root = ET.fromstring(z.read(nav_path))
        if nav is not None:
            toc = next((e for e in root.iter() if e.tag.endswith('}nav') and
                        ('toc' in e.get('{http://www.idpf.org/2007/ops}type', '').split() or e.get('role') == 'doc-toc')), None)
            if toc is not None:
                def walk(node, depth=0):
                    for child in node:
                        if child.tag.endswith('}li'):
                            a = next((e for e in child if e.tag.endswith('}a')), None)
                            if a is not None:
                                add(''.join(a.itertext()).strip(), a.get('href', ''), depth, nav_path)
                            for nested in child:
                                if nested.tag.endswith('}ol'):
                                    walk(nested, depth + 1)
                        elif child.tag.endswith('}ol'):
                            walk(child, depth)
                walk(toc)
        else:
            def walk(node, depth=0):
                for child in node:
                    if child.tag.endswith('}navPoint'):
                        label = next((e for e in child if e.tag.endswith('}navLabel')), None)
                        content = next((e for e in child if e.tag.endswith('}content')), None)
                        if label is not None and content is not None:
                            add(''.join(label.itertext()).strip(), content.get('src', ''), depth, nav_path)
                        walk(child, depth + 1)
                    else:
                        walk(child, depth)
            walk(root)
    following = {}
    for entry in reversed(entries):
        same_file = following.setdefault(entry['source_id'], [])
        for later in reversed(same_file):
            if later['depth'] <= entry['depth'] and later['start_paragraph'] > entry['start_paragraph']:
                entry['end_paragraph'] = later['start_paragraph'] - 1
                break
        same_file.append(entry)
    if not entries:
        warnings.append('未解析到有效目录条目；请人工核对章节，不把内部文件数当章节数。')
    return entries, warnings


def epub_candidates(opf):
    """Local evidence only. Preserve alternatives for the author to check against the imprint."""
    fields = {}
    metadata = opf.find('{*}metadata')
    if metadata is None:
        return fields
    roles = {m.get('refines'): (m.text or '').strip() for m in metadata.findall('{*}meta')
             if m.get('property') == 'role' and m.get('refines')}
    for node in metadata:
        field = node.tag.removeprefix('{http://purl.org/dc/elements/1.1/}')
        value = ' '.join((node.text or '').split())
        if not value or len(value) > 240:
            continue
        if field in ('creator', 'contributor'):
            role = node.get('{http://www.idpf.org/2007/opf}role') or roles.get('#' + node.get('id', ''))
            if role == 'trl':
                field = 'translator'
            elif role == 'aut' or (not role and field == 'creator'):
                field = 'author'
            else:
                continue
        elif field == 'identifier':
            value = re.sub(r'^(?:urn:)?isbn:\s*', '', value, flags=re.I)
            if not re.fullmatch(r'(?:97[89][0-9]{10}|[0-9]{9}[0-9Xx])', re.sub('[- ]', '', value)):
                continue
            field = 'isbn'
        elif field not in ('title', 'publisher', 'date', 'subject'):
            continue
        values = fields.setdefault(field, [])
        if value not in values and len(values) < 20:
            values.append(value)
    return fields


def extract(path: Path):
    return _extract(path, None)


def _extract(path, anchors, candidates=None):
    ext = path.suffix.lower()
    warnings = []
    if ext == '.pdf':
        if shutil.which('pdftotext'):
            result = subprocess.run(['pdftotext', '-layout', '-enc', 'UTF-8', str(path), '-'],
                                    capture_output=True, check=True)
            pages = result.stdout.decode('utf-8').split('\f')
            if pages and not pages[-1].strip():
                pages.pop()
        else:
            try:
                from pypdf import PdfReader
            except ImportError as exc:
                raise ValueError('PDF 需要 pdftotext 或 pypdf。安装其一后重试；扫描页另需 OCR。') from exc
            pages = [p.extract_text() or '' for p in PdfReader(path).pages]
        units = [(f'PDF 文件页 {i}', text) for i, text in enumerate(pages, 1)]
        warnings.append('PDF 文件页不是印刷页。文字提取未识别图片、图表或公式的含义；必要时回看原页。')
    elif ext == '.epub':
        with zipfile.ZipFile(path) as z:
            container = ET.fromstring(z.read('META-INF/container.xml'))
            rootfile = next((e.get('full-path') for e in container.iter() if e.tag.endswith('rootfile')), None)
            if not rootfile:
                raise ValueError('EPUB 缺少 rootfile，不能确认阅读顺序。')
            opf = ET.fromstring(z.read(rootfile))
            if candidates is not None:
                candidates.update(epub_candidates(opf))
            manifest = {e.get('id'): e.get('href') for e in opf.iter() if e.tag.endswith('}item')}
            units = []
            for e in opf.iter():
                if not e.tag.endswith('}itemref'):
                    continue
                href = manifest.get(e.get('idref'))
                if href is None:
                    raise ValueError('EPUB spine 引用缺失。')
                filename = posixpath.normpath(posixpath.join(posixpath.dirname(rootfile), unquote(href.split('#')[0])))
                text, positions = html_document(z.read(filename).decode('utf-8-sig'))
                units.append((f'EPUB {filename}', text))
                if anchors is not None:
                    anchors[filename] = positions
        warnings.append('EPUB 按 spine 文档定位，没有推算印刷页；图片和复杂公式需回源查看。')
    elif ext == '.docx':
        with zipfile.ZipFile(path) as z:
            root = ET.fromstring(z.read('word/document.xml'))
            ns = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
            paragraphs = [''.join(t.text or '' for t in p.findall('.//w:t', ns)) for p in root.findall('.//w:p', ns)]
            units = [(f'DOCX 段落 {i}', text) for i, text in enumerate(paragraphs, 1)]
        warnings.append('DOCX 使用正文段落位置；脚注、图片、公式及表格关系需回看原件。')
    elif ext in ('.txt', '.md'):
        lines = path.read_text(encoding='utf-8-sig').splitlines()
        units = [(f'文本行 {i+1}–{min(i+80, len(lines))}', '\n'.join(lines[i:i+80]))
                 for i in range(0, len(lines), 80)]
    else:
        raise ValueError('支持 PDF、EPUB、DOCX、UTF-8 TXT/Markdown。其他格式请先转换。')
    if not any(text.strip() for _, text in units):
        raise ValueError('未取得可读文字；可能是扫描文件。先修复来源，不能据此生成完整讲解。')
    return units, warnings


def run(path, out):
    path, out = Path(path).resolve(), Path(out).resolve()
    if any((out / name).exists() for name in ('source.txt', 'source.json')):
        raise ValueError('来源目录已有文件；复用现有来源，或为新版本指定另一个输出目录。')
    anchors, candidates = {}, {}
    units, warnings = _extract(path, anchors, candidates)
    rendered, index, line = [], [], 1
    for number, (locator, text) in enumerate(units, 1):
        uid = f'u{number:05d}'
        block = f'===== {uid} | {locator} =====\n{text.strip()}\n\n'
        count = len(block.splitlines())
        index.append({'id': uid, 'locator': locator, 'start_line': line,
                      'end_line': line + count - 1, 'characters': len(text.strip())})
        rendered.append(block)
        line += count
        if not text.strip():
            warnings.append(f'{uid} {locator} 没有提取到文字；确认是否为空白、图片或识别失败。')
    full = ''.join(rendered)
    manifest = {'schema_version': 1, 'input_file': str(path),
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                'text_sha256': hashlib.sha256(full.encode('utf-8')).hexdigest(),
                'format': path.suffix.lower()[1:], 'units': index, 'warnings': warnings}
    if path.suffix.lower() == '.epub':
        if candidates:
            manifest['metadata_candidates'] = candidates
        try:
            manifest['navigation'], nav_warnings = epub_navigation(path, units, anchors)
            warnings.extend(nav_warnings)
        except (ET.ParseError, KeyError, StopIteration, ValueError) as exc:
            manifest['navigation'] = []
            warnings.append(f'导航目录解析失败，请人工核对章节：{exc}')
    out.mkdir(parents=True, exist_ok=True)
    (out / 'source.txt').write_bytes(full.encode('utf-8'))
    (out / 'source.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    return manifest


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('input')
    p.add_argument('--out', required=True)
    a = p.parse_args()
    try:
        result = run(a.input, a.out)
        print(json.dumps({'units': len(result['units']), 'warnings': result['warnings'], 'out': a.out}, ensure_ascii=False))
    except (ValueError, OSError, KeyError, ET.ParseError, zipfile.BadZipFile, subprocess.CalledProcessError) as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
