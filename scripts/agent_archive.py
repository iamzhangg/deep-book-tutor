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
    return _validate(path, 'giometry-agent', AGENT_FILES, '0.1.2', allow_candidate=True)


def validate_tutor_zip(path, files):
    return _validate(path, 'deep-book-tutor', files, '0.10.1')


def _validate(path, skill, files, version, *, allow_candidate=False):
    limit = 4 * 1024 * 1024
    with Path(path).open('rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f'{skill} 压缩包过大')
    # Preserve only the exact original M6 and M7 downloads during a staged upgrade.
    from hashlib import sha256
    previous = {
        'deep-book-tutor': {
            '1664cde666474fb0bd5a9f42e18f2d75825919e5850776df0972ab0dbfdb5172',
            '3fefbd6d964ab5723f421ec27c1f9477c71f7cb6f59a552294e0d539c0caa236',
        },
        'giometry-agent': {
            'c5f1603272946c866168135b064cd7539c0df89338f8e7dad99c034597d7d74e',
            'f478c609423523308607abe62f324f8c86ac1c3231e7e0d8ca2e99481a5f25a1',
        },
    }
    if sha256(raw).hexdigest() in previous[skill]:
        return raw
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
                if info.filename.endswith('.webp'):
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
