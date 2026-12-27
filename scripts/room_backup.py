"""Offline bookroom maintenance. Never replace the source directory."""
import argparse
import hashlib
import json
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import agent_room
from hosting_common import require
from hosting_server import Store


def check(db):
    require(db.execute('PRAGMA integrity_check').fetchall() == [('ok',)], '数据库完整性检查失败')
    db.execute('SELECT id FROM users LIMIT 1')


def fingerprint(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot(source, target):
    """Use a consistent SQLite snapshot including committed WAL frames."""
    with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True)) as src, \
            closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
        check(dst)
    target.chmod(0o600)


def backup(room, output):
    # Deliberately avoid Store here. It migrates legacy databases on open.
    config = (room / 'config.json').read_bytes()
    json.loads(config)['base_url']
    output.mkdir(mode=0o700)
    database = output / 'snapshot.sqlite'
    snapshot(room / 'hosting.sqlite', database)
    (output / 'settings.json').write_bytes(config)
    manifest = {name: fingerprint(output / name) for name in ('snapshot.sqlite', 'settings.json')}
    (output / 'checks.json').write_text(json.dumps(manifest), encoding='utf8')


def switch(room, mode, pilot_owners=None):
    require((room / 'hosting.sqlite').is_file(), '缺少书屋数据库')
    require(mode in ('off', 'private', 'dynamic'), '开关无效')
    store = Store(room)
    with store.db() as c:
        if pilot_owners is not None:
            require(not c.execute('SELECT enabled FROM agent_pilot WHERE id=1').fetchone()[0],
                    '请先暂停自动分享再修改试点范围')
            for uid in pilot_owners:
                require(c.execute('SELECT 1 FROM users WHERE id=? AND active=1', (uid,)).fetchone(),
                        '试点账号不存在或不可用')
            c.execute('DELETE FROM agent_pilot_owners')
            c.executemany('INSERT INTO agent_pilot_owners VALUES(?)', [(uid,) for uid in set(pilot_owners)])
        agent_room.set_access(c, mode != 'off', mode == 'dynamic')


def restore(backup_dir, stopped_room, output):
    """Require the authoritative final state. An older snapshot alone is unsafe."""
    require({p.name for p in backup_dir.iterdir()} == {'settings.json', 'snapshot.sqlite', 'checks.json'},
            '备份目录包含未核验的文件，请隔离核对')
    manifest = json.loads((backup_dir / 'checks.json').read_text(encoding='utf8'))
    for name in ('snapshot.sqlite', 'settings.json'):
        require(fingerprint(backup_dir / name) == manifest[name], '备份校验失败')
    settings = (stopped_room / 'config.json').read_bytes()
    original = json.loads((backup_dir / 'settings.json').read_bytes())
    require(json.loads(settings)['base_url'] == original['base_url'], '站点地址不匹配')
    require(not output.exists(), '恢复目录必须不存在')
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / 'room'
        stage.mkdir(mode=0o700)
        database = stage / 'hosting.sqlite'
        final = Path(tmp) / 'final.sqlite'
        snapshot(stopped_room / 'hosting.sqlite', final)
        # Reconcile by full replacement from the frozen authority. A table union
        # would bring back deleted accounts, removed shares and revoked tokens.
        if fingerprint(final) == manifest['snapshot.sqlite']:
            shutil.copyfile(backup_dir / 'snapshot.sqlite', database)
            database.chmod(0o600)
            require(fingerprint(database) == manifest['snapshot.sqlite'], '备份校验失败')
        else:
            final.rename(database)
        (stage / 'config.json').write_bytes(settings)
        switch(stage, 'off')
        with Store(stage).db() as c:
            c.execute('DELETE FROM sessions')
            c.execute('UPDATE agent_jobs SET lease=NULL,deadline=NULL')
        with closing(sqlite3.connect(database)) as db:
            check(db)
        stage.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('backup', 'restore', 'access'):
        command = commands.add_parser(name)
        if name == 'restore':
            command.add_argument('backup', type=Path)
            command.add_argument('--confirmed-final', action='store_true', required=True,
                                  help='已停写并确认 room 是同站可信最终库')
        command.add_argument('room', type=Path)
        if name == 'access':
            command.add_argument('mode', choices=['off', 'private', 'dynamic'])
            audience = command.add_mutually_exclusive_group()
            audience.add_argument('--pilot-owner', action='append', help='限制自动分享的账号 ID，可重复')
            audience.add_argument('--site-wide', action='store_true', help='显式取消自动分享账号限制')
        else:
            command.add_argument('output', type=Path)
    args = parser.parse_args()
    if args.command == 'access':
        switch(args.room, args.mode, [] if args.site_wide else args.pilot_owner)
    elif args.command == 'backup':
        backup(args.room, args.output)
    else:
        restore(args.backup, args.room, args.output)
    print('完成', args.command)


if __name__ == '__main__':
    main()
