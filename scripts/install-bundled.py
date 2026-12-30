"""Per-user setup for Trailcam's separate Essence package. Called by install.sh."""
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import tempfile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

REPO = Path(__file__).resolve().parents[1]
# Fingerprints from the last standalone Trailcam installer (b51cb5b).
OLD_ADAPTER = 'b2d9ffb2200ad8fbc95f41ea8d68883c8e0ef02e5284a0f88bb2ac91ce3e44db'
OLD_SYNTH = 'cc41d22ccc0530d017761f4515e4afb370de530c82a9d8a71a171edd0eace8e4'
OLD_START = '19cc30c31d425ce99816f392fdddda211cf042f6462a012ca983c3973be206fe'
SYNTH_DISABLED = b"#!/bin/sh\necho 'Essence: synthesis is disabled for Trailcam 1.0.2.' >&2\nexit 4\n"


def inspect(path, directory=False):
    try:
        s = path.lstat()
    except FileNotFoundError:
        return False
    correct_type = stat.S_ISDIR(s.st_mode) if directory else stat.S_ISREG(s.st_mode) and s.st_nlink == 1
    if not correct_type or s.st_uid != os.getuid() or s.st_mode & 0o022:
        raise ValueError(f'unsafe owner, type or permissions: {path}')
    return True


def directory(path):
    home = Path.home()
    if not path.is_absolute() or '..' in path.parts or path == home:
        raise ValueError(f'expected a folder under the user home: {path}')
    relative = path.relative_to(home)
    for parent in (*(home / p for p in reversed(relative.parents)), path):
        inspect(parent, directory=True)


def replace(path, data, mode=0o600):
    fd, tmp = tempfile.mkstemp(prefix='.essence-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            os.fchmod(f.fileno(), mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def obj(path):
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise ValueError(f'expected a JSON object in {path}')
    return data


def encode(data):
    return (json.dumps(data, indent=2) + '\n').encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def entries(name, prefix):
    hooks = obj(REPO / 'examples' / name)['hooks']
    for event, groups in hooks.items():
        for group in groups:
            if event == 'SessionStart':
                group['matcher'] = 'startup|resume|compact'
            for hook in group['hooks']:
                hook['command'] = hook['command'].replace('ESSENCE_TZ=YOUR_TIME_ZONE ', '').replace('~/.claude/scripts/', prefix)
    return hooks


def setup(root, dry, tz, person, agent, scope, reread, sources):
    scripts = root / 'scripts'
    config = root / 'essence-hooks.json'
    directory(scripts)
    exists = inspect(config)
    old_config = obj(config) if exists else {}
    prefix = shlex.quote(str(scripts)) + '/'
    settings = copy.deepcopy(old_config) if exists else {'hooks': entries('settings-hooks.json', prefix)}
    hooks = settings.setdefault('hooks', {})
    # Even an edited script or saved runner must not receive a transcript on these events.
    for event in ('PreCompact', 'SessionEnd'):
        groups = hooks.pop(event, [])
        if exists and groups:
            settings.setdefault('disabledSynthesisHooks', {}).setdefault(event, []).extend(groups)
    env = settings.setdefault('env', {})
    if not isinstance(env, dict):
        raise ValueError('expected an object in essence-hooks.json env')
    state = root / 'essence'
    memory = Path(os.environ.get('ESSENCE_DIR') or env.get('ESSENCE_DIR') or state)
    if not memory.is_relative_to(state) or '..' in memory.parts:
        raise ValueError(f'ESSENCE_DIR must be inside {state}')
    seed_memory = memory == state or bool(os.environ.get('ESSENCE_DIR'))
    folders = [scripts / '.package', state]
    memory_folders = [memory, *(memory / k for k in ('landscapes', 'strokes', 'brushes', 'sketchbook'))]
    for folder in folders + memory_folders:
        directory(folder)
    if seed_memory:
        folders.extend(memory_folders)
    elif not memory.is_dir():
        raise ValueError('saved ESSENCE_DIR does not exist')
    for key, default in [('ESSENCE_REREAD_FILE', 'landscapes/action-rules.md'), ('ESSENCE_BRUSH_RULES', 'brush-rules.json')]:
        path = Path(os.environ.get(key) or env.get(key) or memory / default)
        if not path.is_relative_to(memory) or path == memory or '..' in path.parts:
            raise ValueError(f'{key} must be inside {memory}')
        directory(path.parent)
        inspect(path)
        if os.environ.get(key):
            env[key] = str(path)
    for name in ('.drift-check-due', 'synthesis-status.json', 'nudge-state.json',
                 'reread-state.json', 'check-count.json', 'sketchbook/.lock', 'sketchbook/.size-warning'):
        inspect(memory / name)
    for folder in ('landscapes', 'brushes', 'sketchbook'):
        for path in (memory / folder).glob('*.md'):
            if folder != 'sketchbook' or path.name != 'current.md':
                inspect(path)
    env['ESSENCE_DIR'] = str(memory)
    # Archive each distinct saved selection as data, never as an exported environment.
    saved = {key: env.pop(key) for key in ('ESSENCE_SYNTH_RUNNER', 'ESSENCE_SYNTH_CMD', 'ESSENCE_MODEL')
             if key in env}
    if saved:
        archive = settings.setdefault('disabledSynthesisSelections', [])
        if not isinstance(archive, list):
            raise ValueError('expected a list in disabledSynthesisSelections')
        if saved not in archive:
            archive.append(saved)
    for key, value in [('TZ', tz), ('PERSON', person), ('AGENT', agent), ('SKETCHBOOK_SCOPE', scope)]:
        if value:
            env['ESSENCE_' + key] = value
    if env.get('ESSENCE_TZ'):
        try:
            ZoneInfo(env['ESSENCE_TZ'])
        except (TypeError, ValueError, ZoneInfoNotFoundError):
            raise ValueError('unknown ESSENCE_TZ (use an IANA time zone)') from None
    if reread:
        # jq @sh in the standalone installer always single-quoted, even for safe paths.
        legacy_prefix = "'" + str(scripts).replace("'", "'\\''") + "'/"
        legacy = entries('settings-hooks-reread.json', legacy_prefix)
        for event, groups in entries('settings-hooks-reread.json', prefix).items():
            kept = [g for g in hooks.get(event, []) if g not in groups and g not in legacy[event]]
            hooks[event] = kept + (groups if reread == 'on' else [])
    manifest = state / '.package-files.json'
    previous = obj(manifest) if inspect(manifest) else {}
    stamp = state / '.package-version'
    inspect(stamp)
    version = obj(REPO / 'package.json')['version']
    copies = []
    hashes = {}

    def script(name, data, legacy=None):
        hashes[name] = digest(data)
        dst = scripts / name
        if inspect(dst):
            current = digest(dst.read_bytes())
            if current == hashes[name]:
                return
            if current != previous.get(name, legacy):
                print(f'kept edited script: {dst}')
                return
        elif name in previous:
            return  # a user removed it after installation
        copies.append((dst, data, 0o700))

    for relative in sources:
        src = REPO / relative
        name = src.name
        if name == 'essence-synthesize.sh':
            script(name, SYNTH_DISABLED, OLD_SYNTH)
        elif name in ('note', 'sketchbook-rotate'):
            data = src.read_bytes()
            implementation = '.package/' + name
            script(implementation, data)
            exports = ''.join(f'export {k}={shlex.quote(env.get(k, ""))}\n'
                              for k in ('ESSENCE_DIR', 'ESSENCE_TZ', 'ESSENCE_SKETCHBOOK_SCOPE'))
            wrapper = f'#!/bin/sh\n{exports}exec {shlex.quote(str(scripts / implementation))} "$@"\n'
            script(name, wrapper.encode(), digest(data))
        else:
            script(name, src.read_bytes(), OLD_START if name == 'session-start-verify.sh' else None)
    for src, dst in [('templates/portrait.md', 'portrait.md'), ('examples/checks-example.json', 'checks.json')]:
        if not inspect(memory / dst) and seed_memory:
            copies.append((memory / dst, (REPO / src).read_bytes(), 0o600))
    sketchbook = memory / 'sketchbook'
    current = sketchbook / 'current.md'
    if current.is_symlink():
        target = os.readlink(current)
        if not re.fullmatch(r'\d{4}-\d{2}(?:-\d{2})?\.md', target) or not inspect(sketchbook / target):
            raise ValueError('unsafe sketchbook/current.md target')
    elif current.exists():
        raise ValueError('sketchbook/current.md is not a month link')
    directory(root / 'agent' / 'extensions')
    adapter = root / 'agent' / 'extensions' / 'essence-hooks.ts'
    retire = inspect(adapter) and digest(adapter.read_bytes()) in {
        OLD_ADAPTER, digest((REPO / 'adapters/omp/essence-hooks.ts').read_bytes())}
    if dry:
        print(f'would: set up Essence {version} in {root}; preserve user files')
        return
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700)
    for folder in folders:
        folder.mkdir(parents=True, exist_ok=True)
    for dst, data, mode in copies:
        replace(dst, data, mode)
    if seed_memory and not current.exists():
        child_env = {**os.environ, 'ESSENCE_DIR': str(memory), 'ESSENCE_TZ': env.get('ESSENCE_TZ', '')}
        subprocess.run([sys.executable, '-I', REPO / 'scripts/sketchbook-rotate', '--init'], env=child_env, check=True)
    if settings != old_config:
        replace(config, encode(settings))
    elif stat.S_IMODE(config.stat().st_mode) != 0o600:
        config.chmod(0o600)
    if previous != hashes:
        replace(manifest, encode(hashes))
    if retire:
        adapter.unlink()  # the identical extension is now built in
    replace(stamp, (version + '\n').encode())
    print(f'Essence {version} ready in {root}')


def main():
    root, dry, *options = sys.argv[1:]
    home = Path.home()
    root = home / root
    dry = dry == '1'
    os.umask(0o077)
    # Validate from / down. A sticky shared parent (e.g. /tmp) protects each
    # already existing, trusted owner's child; a non-sticky shared parent does not.
    for parent in reversed(home.parents):
        s = parent.lstat()
        if (not stat.S_ISDIR(s.st_mode) or s.st_uid not in (0, os.getuid())
                or s.st_mode & 0o022 and not s.st_mode & stat.S_ISVTX):
            raise ValueError(f'unsafe home ancestor: {parent}')
    if not inspect(home, directory=True):
        raise ValueError('home must exist')
    fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        directory(root)
        setup(root, dry, *options[:5], options[5:])
    finally:
        os.close(fd)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f'Essence setup refused: {exc}')
