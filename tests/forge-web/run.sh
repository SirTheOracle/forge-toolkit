#!/bin/bash
# Launcher/installer contract tests. All writes and command targets are disposable.
set -euo pipefail
TEST_ROOT="${FORGE_WEB_TEST_ROOT:-$(cd "$(dirname "$0")/../.." && pwd -P)}"
python3 - "$TEST_ROOT" <<'PY'
import json, os, pathlib, re, shutil, subprocess, sys, tempfile
root = pathlib.Path(sys.argv[1]).resolve()
launcher = (root / 'bin/forge-web').read_text()
assert 'SECRETS = re.compile' not in launcher, 'launcher added a redactor'
subprocess.run(['bash', '-n', str(root / 'bin/forge-web')], check=True)
for variable in ('TMUX', 'TMUX_PANE', 'TMUX_SESSION', 'FORGE_ROLE', 'FORGE_SENDER',
                 'FORGE_INITIATIVE', 'FORGE_TMUX_LIST', 'FORGE_DISPATCH_DRY_RUN'):
    assert re.search(r'-u\s+' + variable + r'\b', launcher), f'ambient {variable} not cleared'
exported = set(re.findall(r'^\s+(FORGE_[A-Z0-9_]*BIN)=', launcher, re.M))
reads = set()
for name in ('forge', 'forge-bridge', 'forge-watch', 'forge-start', 'forge-broker'):
    reads.update(re.findall(r'^(FORGE_[A-Z0-9_]*BIN)="\$\{\1:-',
                           (root / 'bin' / name).read_text(), re.M))
assert reads <= exported, f'unpinned nested binaries: {sorted(reads - exported)}'

with tempfile.TemporaryDirectory(prefix='forge-web-launcher-') as work:
    base = pathlib.Path(work).resolve()
    checkout, home, tools = (base / n for n in ('checkout with space', 'home', 'tools'))
    checkout.mkdir(); home.mkdir(); tools.mkdir()
    # Copy installer inputs: install/uninstall/drift never use the real checkout or home.
    for name in ('bin', 'lib', 'skills', 'codex-skills', 'commands', 'agents', 'config', 'prompts', 'digests'):
        src = root / name
        if src.is_dir(): shutil.copytree(src, checkout / name, symlinks=False)
    shutil.copy2(root / 'install.sh', checkout / 'install.sh')
    shutil.copy2(root / '.gitignore', checkout / '.gitignore')
    (checkout / 'web/backend/src/forge_web').mkdir(parents=True)
    (checkout / 'web/frontend/dist').mkdir(parents=True)
    (checkout / 'web/frontend/dist/index.html').write_text('<!doctype html><title>fixture</title>')
    env = {'PATH': str(tools) + ':' + os.environ.get('PATH', '/usr/bin:/bin'),
           'HOME': str(home), 'FORGE_CONFIG_DIR': str(home / '.config/forge'),
           'LANG': 'en_US.UTF-8', 'FORGE_WATCH_TRIGGER': '0'}
    def run(argv, *, expected=0):
        p = subprocess.run(argv, env=env, cwd=checkout, capture_output=True, text=True, timeout=60)
        assert p.returncode == expected, (argv, p.returncode, p.stdout[-2000:], p.stderr[-2000:])
        return p
    drift = run(['bash', 'install.sh', '--check-drift'], expected=1)
    assert 'bin/forge-web' in drift.stdout and 'not installed' in drift.stdout
    run(['bash', 'install.sh', '--skip-checks', '--skip-command-center', '--claude-only'])
    installed = home / 'bin/forge-web'
    assert installed.is_symlink() and installed.resolve() == (checkout / 'bin/forge-web').resolve()
    drift = subprocess.run(['bash', 'install.sh', '--check-drift'], env=env, cwd=checkout,
                           capture_output=True, text=True, timeout=60)
    assert re.search(r'bin/forge-web.*linked', drift.stdout), drift.stdout
    run(['bash', 'install.sh', '--uninstall'])
    assert not installed.exists() and not installed.is_symlink()

    # A deterministic interpreter shim tests launcher routing, not runtime dependencies.
    # Actual Python/dependency/build readiness is covered by backend + served-browser tests.
    real_python = sys.executable
    capture = base / 'launch.json'
    probes = base / 'probes.log'
    shim = tools / 'python3'
    shim.write_text('#!' + real_python + '\n' + '''import json, os, sys
from pathlib import Path
if sys.argv[1:3] == ['-m', 'forge_web']:
    Path(os.environ['TEST_CAPTURE']).write_text(
        json.dumps(dict(os.environ, TEST_LAUNCHED_VIA=str(Path(__file__)))))
    sys.exit(0)
body = sys.stdin.read()
if 'importlib' in body:
    with Path(os.environ['TEST_PROBES']).open('a') as out:
        print(__file__, file=out)
    print('path=' + os.environ['TEST_PACKAGE'])
    print('missing=')
    sys.exit(0)
if 'socket' in body: sys.exit(0 if os.environ.get('TEST_PORT_IN_USE') == sys.argv[2] else 1)
os.execv(os.environ['TEST_REAL_PYTHON'], [os.environ['TEST_REAL_PYTHON'], *sys.argv[1:]])
''')
    shim.chmod(0o755)
    tmux = tools / 'tmux'
    tmux.write_text('#!/bin/sh\nexit 1\n'); tmux.chmod(0o755)
    env.update(TEST_CAPTURE=str(capture), TEST_PROBES=str(probes), TEST_PACKAGE=str(checkout / 'web/backend/src/forge_web'),
               TEST_REAL_PYTHON=real_python)
    # Contract probes go only to these fixture binaries.
    real_forge = (checkout / 'bin/forge').read_bytes()
    for name in ('forge', 'forge-bridge', 'forge-watch', 'forge-start', 'forge-broker'):
        p = checkout / 'bin' / name
        p.write_text('#!/bin/sh\nprintf "forge-web-contract/1\\n"\n'); p.chmod(0o755)
    help_result = run(['bash', 'bin/forge-web', '--help'])
    assert '--check' in help_result.stdout and 'set -euo' not in help_result.stdout
    for args in (['--nope'], ['--port', '0'], ['--port']):
        run(['bash', 'bin/forge-web', *args], expected=1)
    ready = run(['bash', 'bin/forge-web', '--check', '--port', '18765'])
    assert 'checkout=' + str(checkout) in ready.stdout
    assert 'port=8765\n' in run(['bash', 'bin/forge-web', '--check']).stdout
    env['FORGE_WEB_PORT'] = '18766'
    assert 'port=18766\n' in run(['bash', 'bin/forge-web', '--check']).stdout
    assert 'port=58730\n' in run(['bash', 'bin/forge-web', '--app', '--check']).stdout
    assert 'port=18765\n' in ready.stdout
    assert run(['bash', 'bin/forge-web', '--print-app-url']).stdout == 'http://127.0.0.1:58730\n'
    del env['FORGE_WEB_PORT']

    # Report the listener identity when the interpreter reports the app port is occupied.
    lsof = tools / 'lsof'
    lsof.write_text('#!/bin/sh\nprintf "p8123\ncforge-listener\n"\n')
    lsof.chmod(0o755)
    env['TEST_PORT_IN_USE'] = '58730'
    conflict = run(['bash', 'bin/forge-web', '--app', '--check'], expected=1)
    assert '127.0.0.1:58730 is already in use (pid=8123 command=forge-listener)' in conflict.stderr
    del env['TEST_PORT_IN_USE']
    for name in ('forge', 'forge-bridge', 'forge-watch', 'forge-start', 'forge-broker'):
        assert f'pinned={name}={checkout}/bin/{name}' in ready.stdout
    (home / 'bin').mkdir(exist_ok=True)
    installed.symlink_to(checkout / 'bin/forge-web')
    env.update(TMUX='poison', TMUX_PANE='%999', TMUX_SESSION='wrong', FORGE_ROLE='wrong',
               FORGE_TMUX_LIST='/poison', FORGE_DISPATCH_DRY_RUN='1')
    run(['bash', str(installed), '--port', '18765'])
    launched = json.loads(capture.read_text())
    for name in ('TMUX', 'TMUX_PANE', 'TMUX_SESSION', 'FORGE_ROLE', 'FORGE_TMUX_LIST',
                 'FORGE_DISPATCH_DRY_RUN'):
        assert name not in launched, name
    assert launched['FORGE_WEB_HOST'] == '127.0.0.1'
    assert pathlib.Path(launched['FORGE_TMUX_BIN']).resolve() == tmux.resolve()
    assert pathlib.Path(launched['TEST_LAUNCHED_VIA']) == shim
    assert pathlib.Path(probes.read_text().splitlines()[-1]) == shim
    assert launched['PATH'].split(':')[:3] == [
        str(home / 'bin'), str(home / '.local/share/forge/venv/bin'), '/opt/homebrew/bin']
    venv_shim = checkout / 'web/.venv/bin/python3'
    venv_shim.parent.mkdir(parents=True)
    shutil.copy2(shim, venv_shim)
    for _ in range(2):
        run(['bash', str(installed), '--app'])
        app_env = json.loads(capture.read_text())
        assert app_env['FORGE_WEB_PORT'] == '58730'
        assert pathlib.Path(app_env['TEST_LAUNCHED_VIA']) == venv_shim
        assert pathlib.Path(probes.read_text().splitlines()[-1]) == venv_shim
    for variable in reads - {'FORGE_TMUX_BIN'}:
        assert pathlib.Path(launched[variable]).parent == checkout / 'bin', variable

    # Real copied forge -> recording bridge, with a poisoned HOME/bin copy present.
    (checkout / 'bin/forge').write_bytes(real_forge)
    chain = base / 'chain.log'
    bridge = checkout / 'bin/forge-bridge'
    bridge.write_text('#!/bin/sh\nprintf "PINNED %s\\n" "$*" >> ' + repr(str(chain)) + '\n')
    bridge.chmod(0o755)
    poisoned = home / 'bin/forge-bridge'
    poisoned.write_text('#!/bin/sh\nexit 97\n'); poisoned.chmod(0o755)
    project = base / 'project'; (project / '.dev/attention').mkdir(parents=True)
    topology = base / 'tmux.tsv'; topology.write_text(f'forge-fixture\t{project}\t$1\t1700000000\n')
    chainenv = dict(launched)
    chainenv.update(PATH=str(home / 'bin') + ':' + os.environ.get('PATH', ''),
                    FORGE_TMUX_LIST=str(topology), FORGE_WATCH_TRIGGER='0')
    p = subprocess.run(['bash', str(checkout / 'bin/forge'), 'dispatch', '@forge-fixture',
                        '--allow-api-billing', '--', 'chain-probe'], env=chainenv, cwd=project,
                       capture_output=True, text=True, timeout=30)
    assert p.returncode == 0 and 'send ' in chain.read_text(), (p.returncode, p.stderr)

    # Test ignore rules in an initialized disposable Git repository, including archive runs.
    run(['git', 'init', '-q'])
    for name in ('web/frontend/node_modules/', 'web/frontend/dist/', 'web/backend/.pytest_cache/'):
        run(['git', 'check-ignore', '-q', '--no-index', name])
    for name in ('web/frontend/package-lock.json', 'web/backend/pyproject.toml'):
        run(['git', 'check-ignore', '-q', '--no-index', name], expected=1)
    if sys.platform == 'darwin':
        import plistlib

        app_installer = root / 'desktop/install-command-center.sh'
        icon_installer = root / 'desktop/install-app-icon.sh'
        for script in (app_installer, icon_installer):
            run(['bash', '-n', str(script)])
        dry = run(['bash', str(app_installer), '--dry-run'])
        assert 'COMMAND_CENTER_APP dry-run' in dry.stdout and not (home / 'Applications').exists()

        # Run the guard without --dry-run, using trap executables that mark premature mutation.
        app = home / 'Applications/Forge Gate.app'
        contents = app / 'Contents'
        contents.mkdir(parents=True)
        plist = contents / 'Info.plist'
        plist.write_bytes(plistlib.dumps({'CFBundleIdentifier': 'com.forge.gate-probe'}))
        before = plist.read_bytes()
        marker = base / 'unexpected-app-build'
        for tool in ('npm', 'swiftc', 'codesign'):
            tripwire = tools / tool
            tripwire.write_text('#!/bin/sh\ntouch ' + repr(str(marker)) + '\nexit 98\n')
            tripwire.chmod(0o755)
        blocked = run(['bash', str(app_installer)], expected=1)
        assert 'COMMAND_CENTER_APP refused' in blocked.stderr and 'com.forge.gate-probe' in blocked.stderr
        assert not marker.exists() and plist.read_bytes() == before
        assert not (home / 'Applications/.forge-gate-install.lock').exists()
        assert 'COMMAND_CENTER_APP dry-run' in run(['bash', str(app_installer), '--dry-run', '--replace']).stdout
        assert plist.read_bytes() == before
        missing_icon = run(['bash', str(icon_installer), str(home / 'missing.app')], expected=1)
        assert 'no app' in missing_icon.stderr
        plist.write_bytes(plistlib.dumps({'CFBundleIdentifier': 'com.forge.gate', 'CFBundleIconFile': 'AppIcon'}))
        (contents / 'Resources').mkdir()
        shutil.copyfile(root / 'desktop/icon/AppIcon.icns', contents / 'Resources/AppIcon.icns')
        assert 'icon unchanged' in run(['bash', str(icon_installer), str(app)]).stdout
        assert not marker.exists()

        if subprocess.run(['xcode-select', '-p'], capture_output=True).returncode == 0:
            cache = str(base / 'swift-cache')
            subprocess.run(['swiftc', '-module-cache-path', cache, '-Xcc',
                            '-fmodules-cache-path=' + cache, '-typecheck', '-framework', 'Cocoa',
                            '-framework', 'WebKit', str(root / 'desktop/ForgeGate/main.swift')], check=True)
print('forge-web launcher: install, port and interpreter routing, pinning, and native app guards passed')
PY
