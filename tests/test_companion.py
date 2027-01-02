"""The archive, not the checkout, must work beside the released Trailcam adapter."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest


class CompanionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = tempfile.TemporaryDirectory()
        cls.addClassCleanup(scratch.cleanup)
        dest = Path(scratch.name)
        repo = Path(__file__).resolve().parents[1]
        npm, node = shutil.which('npm'), shutil.which('node')
        if not npm or not node:
            raise RuntimeError('The companion packaging check needs npm and Node.js')
        env = {'HOME': str(dest), 'PATH': str(Path(node).parent) + os.pathsep + os.defpath,
               'npm_config_cache': str(dest / 'cache')}
        result = subprocess.run([npm, 'pack', '--ignore-scripts', '--offline', '--silent', '--pack-destination', dest],
                                cwd=repo, env=env, text=True, capture_output=True, check=True)
        cls.archive = dest / result.stdout.strip()
        cls.allowed = json.loads((repo / 'package.json').read_text())['files']
        with tarfile.open(cls.archive) as archive:
            if (sorted(archive.getnames()) != sorted('package/' + name for name in cls.allowed)
                    or not all(member.isfile() for member in archive)):
                raise ValueError('archive contains missing, extra, duplicate or non-regular members')
            archive.extractall(dest, filter='data')
        cls.pkg = dest / 'package'

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(scratch.name)
        home = self.tmp / 'home'
        home.mkdir(mode=0o700)
        self.root = home / '.trailcam'
        self.env = {'HOME': str(home), 'PATH': os.defpath}

    def install(self, *args, check=True):
        result = subprocess.run(['bash', self.pkg / 'install.sh', '--harness', 'trailcam', '--bundled-adapter', *args],
                                env=self.env, capture_output=True, text=True)
        if check:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def test_pack_contains_only_named_public_files(self):
        self.assertEqual(len(set(self.allowed)), len(self.allowed))
        for name in self.allowed:
            self.assertRegex(name, r'^[\w./-]+$')
        self.assertTrue((self.pkg / 'LICENSE').is_file())

    def test_clean_install_and_upgrade_keep_user_changes(self):
        dry = self.install('--dry-run')
        self.assertIn('Beta software.', dry.stderr)
        self.assertNotIn('Beta software.', dry.stdout)
        self.assertFalse(self.root.exists())
        self.install()
        state = self.root / 'essence'
        self.assertEqual((state / '.package-version').read_text().strip(), json.loads((self.pkg / 'package.json').read_text())['version'])
        self.assertFalse((self.root.parent / '.claude').exists())
        self.assertFalse((self.root / 'agent/extensions/essence-hooks.ts').exists())
        config = self.root / 'essence-hooks.json'
        settings = json.loads(config.read_text())
        self.assertNotIn('PreCompact', settings['hooks'])
        self.assertNotIn('SessionEnd', settings['hooks'])
        settings['hooks']['Stop'] = []
        config.write_text(json.dumps(settings))
        files = [state / 'portrait.md', state / 'sketchbook/current.md', self.root / 'scripts/note']
        for file in files:
            file.write_text('My edit.\n')
        self.install()
        self.assertEqual(json.loads(config.read_text()), settings)
        self.assertTrue(all(file.read_text() == 'My edit.\n' for file in files))

    def test_unsafe_content_is_not_followed(self):
        self.root.mkdir(mode=0o700)
        (self.root / 'essence').mkdir(mode=0o700)
        other = self.tmp / 'other'
        other.write_text('unchanged')
        (self.root / 'essence/portrait.md').symlink_to(other)
        self.assertNotEqual(self.install(check=False).returncode, 0)
        self.assertEqual(other.read_text(), 'unchanged')
        self.assertFalse((self.root / 'essence/.package-version').exists())

    def test_synthesis_refuses_without_invoking_a_runner(self):
        self.install()
        for name in ('trailcam', 'claude', 'omp'):
            runner = self.tmp / name
            runner.write_text('#!/bin/sh\necho "called" >> "$HOME/invocations"\n')
            runner.chmod(0o700)
        log = self.tmp / 'session.jsonl'
        log.write_text('private test conversation')
        for selection in (None, '', 'claude', 'trailcam', 'command'):
            with self.subTest(selection=selection):
                env = dict(self.env, PATH=str(self.tmp) + ':' + self.env['PATH'], ESSENCE_SYNTH_CMD='claude')
                if selection is not None:
                    env['ESSENCE_SYNTH_RUNNER'] = selection
                p = subprocess.run([self.root / 'scripts/essence-synthesize.sh', '--transcript', log],
                                   env=env, text=True, capture_output=True)
                self.assertEqual(p.returncode, 4, p.stderr)
                self.assertFalse((self.root.parent / 'invocations').exists())
                self.assertFalse((self.root / 'essence/synth-state.json').exists())

    def test_standalone_hook_does_not_reinterpret_a_saved_runner_as_claude(self):
        for runner, model, cmd in ((None, None, ''), (None, 'selected', ''), ('', 'selected', ''),
                                   ('trailcam', 'selected', ''), ('command', 'selected', ''),
                                   ('claude', None, ''), ('claude', ' ', ''), ('claude', '--help', ''),
                                   ('claude', 'selected', 'saved-private-command')):
            with self.subTest(runner=runner, model=model):
                env = dict(self.env, PATH='', ESSENCE_SYNTH_CMD=cmd)
                if runner is not None:
                    env['ESSENCE_SYNTH_RUNNER'] = runner
                if model is not None:
                    env['ESSENCE_MODEL'] = model
                p = subprocess.run(['/bin/bash', self.pkg / 'hooks/essence-synthesize.sh'],
                                   env=env, stdin=subprocess.DEVNULL, capture_output=True)
                self.assertEqual(p.returncode, 4, p.stderr)
                self.assertNotIn(b'saved-private-command', p.stderr)

    def test_upgrade_disconnects_even_edited_synthesis(self):
        self.root.mkdir(mode=0o700)
        scripts = self.root / 'scripts'
        scripts.mkdir(mode=0o700)
        edited = scripts / 'essence-synthesize.sh'
        edited.write_text('#!/bin/sh\nexit 17\n')
        edited.chmod(0o700)
        for saved_runner in ('', 'claude', 'trailcam'):
            lifecycle = {event: [{'hooks': [{'type': 'command', 'command': f"bash '{edited}'"}]}]
                         for event in ('PreCompact', 'SessionEnd')}
            config = self.root / 'essence-hooks.json'
            saved = {'ESSENCE_SYNTH_RUNNER': saved_runner, 'ESSENCE_MODEL': 'selected',
                     'ESSENCE_SYNTH_CMD': 'touch "$HOME/invoked"'}
            config.write_text(json.dumps({'env': saved, 'hooks': lifecycle}))
            config.chmod(0o600)
            self.install()
            settings = json.loads(config.read_text())
            self.assertFalse(settings['hooks'].keys() & lifecycle.keys())
            self.assertEqual(settings['disabledSynthesisHooks'], lifecycle)
            self.assertEqual(settings['disabledSynthesisSelections'], [saved])
            self.assertFalse(settings['env'].keys() & saved.keys())
            self.install()
            self.assertEqual(json.loads(config.read_text()), settings)
            self.assertFalse((self.root.parent / 'invoked').exists())
            self.assertEqual(edited.read_text(), '#!/bin/sh\nexit 17\n')

    def test_store_confinement_applies_to_saved_and_explicit_paths(self):
        self.root.mkdir(mode=0o700)
        store = self.root / 'essence'
        store.mkdir(mode=0o700)
        other = self.root.parent / 'outside'
        other.mkdir()
        (store / 'alias').symlink_to(other)
        config = self.root / 'essence-hooks.json'
        for key, value in [('ESSENCE_DIR', other), ('ESSENCE_DIR', store / 'alias'),
                           ('ESSENCE_DIR', store / '../elsewhere'), ('ESSENCE_REREAD_FILE', other / 'rules'),
                           ('ESSENCE_BRUSH_RULES', store / 'alias/rules')]:
            for saved in (True, False):
                with self.subTest(key=key, value=value, saved=saved):
                    original = json.dumps({'env': {key: str(value)} if saved else {}})
                    config.write_text(original)
                    config.chmod(0o600)
                    if not saved:
                        self.env[key] = str(value)
                    self.assertNotEqual(self.install(check=False).returncode, 0)
                    self.env.pop(key, None)
                    self.assertEqual(config.read_text(), original)
                    self.assertFalse((store / '.package-version').exists())
                    self.assertEqual(list(other.iterdir()), [])

    def test_untrusted_home_ancestor_is_refused_before_writes(self):
        self.tmp.chmod(0o777)
        self.addCleanup(self.tmp.chmod, 0o700)
        result = self.install(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unsafe home ancestor', result.stderr)
        self.assertFalse(self.root.exists())

    def test_exact_legacy_reread_toggle_leaves_custom_group(self):
        self.root.mkdir(mode=0o700)
        config = self.root / 'essence-hooks.json'
        groups = {}
        for event, verb in [('SessionStart', 'start'), ('UserPromptSubmit', 'prompt')]:
            command = f"python3 '{self.root}/scripts'/essence-reread.py {verb}"
            hook = {'type': 'command', 'command': command, 'timeout': 5}
            group = {'hooks': [hook]}
            if verb == 'start':
                group['matcher'] = 'startup|resume|compact'
            groups[event] = [group, {**group, 'hooks': [{**hook, 'timeout': 7}]}]
        config.write_text(json.dumps({'hooks': groups}))
        config.chmod(0o600)
        for toggle in ('on', 'on', 'off'):
            self.install('--landscape-reread', toggle)
            active = json.loads(config.read_text())['hooks']
            for event, (_, custom) in groups.items():
                self.assertIn(custom, active[event])
                owned = [g for g in active[event] if g != custom]
                self.assertEqual(len(owned), int(toggle == 'on'))
                if owned:
                    self.assertEqual(owned[0]['hooks'][0]['timeout'], 5)

    def test_tools_follow_configured_store_and_timezone_outside_hooks(self):
        self.env['PI_CONFIG_DIR'] = "profile's folder"
        root = self.root.parent / self.env['PI_CONFIG_DIR']
        memory = root / 'essence' / 'work'
        self.env['ESSENCE_DIR'] = str(memory)
        self.install('--tz', 'Asia/Tokyo')
        del self.env['ESSENCE_DIR']
        current = memory / 'sketchbook/current.md'
        scripts = root / 'scripts'
        other = self.root.parent / '.claude/essence/sketchbook/current.md'
        other.parent.mkdir(parents=True)
        other.write_text('leave this alone')
        subprocess.run([scripts / 'note', 'new sketch'], env=self.env, check=True, capture_output=True)
        self.assertRegex(current.read_text(), r' JST new sketch\n$')
        subprocess.run([scripts / 'sketchbook-rotate', '--now', '2099-12-01 00:05'], env=self.env, check=True,
                       capture_output=True)
        self.assertEqual(os.readlink(current), '2099-12.md')
        self.assertEqual(other.read_text(), 'leave this alone')
        self.assertFalse(self.root.exists())

    def test_invalid_timezone_does_not_partially_install_or_modify_existing_settings(self):
        for dry in (['--dry-run'], []):
            self.assertNotEqual(self.install(*dry, '--tz', 'Invalid/Zone', check=False).returncode, 0)
            self.assertFalse(self.root.exists())
        self.install('--tz', 'UTC')
        config = self.root / 'essence-hooks.json'
        before = config.read_bytes()
        self.assertNotEqual(self.install('--tz', 'Invalid/Zone', check=False).returncode, 0)
        self.assertEqual(config.read_bytes(), before)
        settings = json.loads(before)
        settings['env']['ESSENCE_TZ'] = 'Invalid/Zone'
        config.write_text(json.dumps(settings))
        self.assertNotEqual(self.install('--dry-run', check=False).returncode, 0)
