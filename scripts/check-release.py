"""Inspect the release tarball, then exercise its bundled installer offline."""
import fnmatch
import gzip
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parents[1]
REQUIRED = {'package.json', 'LICENSE', 'README.md',
            'adapters/omp/essence-hooks.ts', 'install.sh', 'scripts/install-bundled.py',
            'templates/portrait.md', 'examples/settings-hooks.json'}


def tree_snapshot(root):
    entries = {}
    for path in root.rglob('*'):
        name = path.relative_to(root)
        if path.is_symlink():
            entries[name] = ('link', os.readlink(path))
        elif path.is_dir():
            entries[name] = ('directory',)
        elif path.is_file():
            entries[name] = ('file', hashlib.sha256(path.read_bytes()).digest())
        else:
            raise ValueError('unexpected entry in disposable home')
    return entries


def check(archive_path, tag):
    manifest = json.loads((ROOT / 'package.json').read_bytes())
    if (not re.fullmatch(r'v(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)', tag, re.ASCII)
            or tag != 'v' + manifest['version'] or manifest['name'] != '@thesiclab/essence'
            or manifest['repository']['url'] != 'git+https://github.com/thesiclab/essence.git'):
        raise ValueError('release tag, package version, name or repository does not match')
    # Derive the complete package from the reviewed Git tree, not the worktree
    # after running packaging tools, and verify each member's original bytes.
    entries = subprocess.check_output(['git', 'ls-tree', '-rz', 'HEAD'], cwd=ROOT).split(b'\0')
    expected = {}
    for entry in filter(None, entries):
        metadata, filename = entry.split(b'\t', 1)
        name = filename.decode()
        if name in REQUIRED or any(name.startswith(p) if p.endswith('/') else fnmatch.fnmatchcase(name, p)
                                   for p in manifest['files']):
            mode, typ, oid = metadata.split()
            if mode not in (b'100644', b'100755') or typ != b'blob':
                raise ValueError(f'not a tracked regular file: {name}')
            expected[name] = oid.decode()
    algorithm = subprocess.check_output(['git', 'rev-parse', '--show-object-format'], cwd=ROOT).decode().strip()
    with gzip.open(archive_path, 'rb') as gz:
        while gz.read(65536):
            pass  # verify the gzip footer; tar stops at its own end marker
    seen = set()
    with tempfile.TemporaryDirectory() as temp, tarfile.open(archive_path, mode='r:gz') as arc:
        for member in arc:
            prefix = 'package/'
            name = member.name.removeprefix(prefix)
            parts = PurePosixPath(name).parts
            if (not member.name.startswith(prefix) or not parts or any(p.startswith('.') for p in parts)
                    or name not in expected or name in seen or not member.isfile()):
                raise ValueError(f'unexpected archive member: {name}')
            h = hashlib.new(algorithm, f'blob {member.size}\0'.encode())
            with arc.extractfile(member) as stream:
                while chunk := stream.read(65536):
                    h.update(chunk)
            if h.hexdigest() != expected[name]:
                raise ValueError(f'archive bytes do not match Git: {name}')
            seen.add(name)
        if missing := (REQUIRED | expected.keys()) - seen:
            raise ValueError(f'missing required files: {sorted(missing)}')
        if json.load(arc.extractfile('package/package.json')) != manifest:
            raise ValueError('packed manifest differs from release manifest')
        arc.extractall(temp, filter='data')
        home = Path(temp) / 'home'
        home.mkdir(mode=0o700)
        subprocess.run(['/bin/bash', 'install.sh', '--harness', 'trailcam', '--bundled-adapter'],
                       cwd=Path(temp) / 'package', env={'HOME': str(home), 'PATH': os.defpath}, check=True)
        stamp = home / '.trailcam/essence/.package-version'
        if stamp.read_text().strip() != manifest['version'] or (home / '.claude').exists():
            raise ValueError('bundled installation did not initialize the expected store')
        claude = home / '.claude'
        claude.mkdir()
        (claude / 'settings.json').write_text('{"release-test":"leave unchanged"}\n')
        legacy = home / '.trailcam'
        before = [tree_snapshot(root) for root in (legacy, claude)]
        subprocess.run([sys.executable, '-I', '-S', ROOT / 'scripts/check-native-release.py',
                        Path(temp) / 'package', manifest['version']], cwd=home,
                       env={'HOME': str(home), 'PATH': os.defpath}, check=True)
        if not all(root.is_dir() and not root.is_symlink() and tree_snapshot(root) == saved
                   for root, saved in zip((legacy, claude), before)):
            raise ValueError('native operations changed legacy Trailcam or Claude state')


if __name__ == '__main__':
    check(*sys.argv[1:])
