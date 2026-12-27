"""Allow only the reviewed skill layouts in an operator-supplied bundle."""
import io
import zipfile
import zlib
from pathlib import Path

AGENT_FILES = (
    'LICENSE',
    'SKILL.md',
    'agents/openai.yaml',
    'references/install.md',
    'references/private-room.md',
    'references/private-site.md',
    'references/sharing.md',
    'references/sources.md',
    'references/timing.md',
    'scripts/agent.py',
    'scripts/installation.py',
    'scripts/plans.py',
    'scripts/private_site.py',
    'scripts/production.py',
    'scripts/reader_check.py',
    'scripts/room_client.py',
    'scripts/scheduler.ps1',
    'scripts/scheduler.py',
    'scripts/sharing.py',
    'scripts/sources.py',
    'scripts/timing.py',

)


RELEASE_FILES = ('README.md', 'CHANGELOG.md', 'VERSION')


def validate_agent_zip(path):
    return _validate(path, 'giometry-agent', AGENT_FILES, '0.1.0', allow_candidate=True)


def validate_tutor_zip(path, files):
    return _validate(path, 'deep-book-tutor', files, '0.9.0')


def _validate(path, skill, files, version, *, allow_candidate=False):
    limit = 4 * 1024 * 1024
    with Path(path).open('rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f'{skill} 压缩包过大')
    expected = sorted(f'{skill}/{name}' for name in (*files, *RELEASE_FILES))
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            names = sorted(archive.namelist())
            candidate = allow_candidate and names == sorted(f'{skill}/{name}' for name in files)
            if (names != expected and not candidate) or sum(i.file_size for i in archive.infolist()) > limit:
                raise ValueError(f'{skill} 清单不匹配')
            for info in archive.infolist():
                if info.orig_filename != info.filename or (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise ValueError(f'{skill} 不能包含异常路径或链接')
                data = archive.read(info)
                if not data:
                    raise ValueError(f'{skill} 文件为空')
                if info.filename.endswith('/room.webp'):
                    if data[:4] != b'RIFF' or data[8:12] != b'WEBP':
                        raise ValueError('书屋图片格式错误')
                    continue
                content = data.decode('utf-8')
                if info.filename.endswith('/SKILL.md') and f'name: {skill}' not in content.splitlines():
                    raise ValueError(f'{skill} 名称不匹配')
                if info.filename.endswith('/VERSION') and content.strip() != version:
                    raise ValueError(f'{skill} 版本不匹配')
    except (zipfile.BadZipFile, zlib.error, RuntimeError, EOFError) as exc:
        raise ValueError(f'{skill} 压缩包无效') from exc
    return raw
