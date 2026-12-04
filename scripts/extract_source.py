#!/usr/bin/env python3
"""Extract local sources with real locators. No network or model calls."""
from __future__ import annotations
import argparse
import hashlib
import json
import posixpath
import shutil
import subprocess
import sys
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree as ET


class TextHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.skip += 1
        if tag in ('p', 'div', 'br', 'li', 'h1', 'h2', 'h3', 'h4') and not self.skip:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in ('script', 'style') and self.skip:
            self.skip -= 1
        if tag in ('p', 'div', 'li', 'h1', 'h2', 'h3', 'h4') and not self.skip:
            self.parts.append('\n')

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_text(raw):
    p = TextHTML()
    p.feed(raw)
    return '\n'.join(line.strip() for line in ''.join(p.parts).splitlines() if line.strip())


def extract(path: Path):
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
            manifest = {e.get('id'): e.get('href') for e in opf.iter() if e.tag.endswith('}item')}
            units = []
            for e in opf.iter():
                if not e.tag.endswith('}itemref'):
                    continue
                href = manifest.get(e.get('idref'))
                if href is None:
                    raise ValueError('EPUB spine 引用缺失。')
                filename = posixpath.normpath(posixpath.join(posixpath.dirname(rootfile), unquote(href.split('#')[0])))
                units.append((f'EPUB {filename}', html_text(z.read(filename).decode('utf-8-sig'))))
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
    units, warnings = extract(path)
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
