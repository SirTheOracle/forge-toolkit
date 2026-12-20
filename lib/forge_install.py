"""Ownership-aware legacy asset installation; never refresh an existing path."""
import hashlib
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


RETIRED = {
    "prompts/coding-fix.txt": {
        "3122e9c8adc95c876f7d0d5f4656885c8411125c35fb6c9103ab2956d0150e17",
        "9d392771f8d8ae486c597913e81b328ef7b8adf6971136b9055a9474de48aee8",
        "bf454cb921ea8df88a16f12ebd51f0187f6f6d28fbfbb81bd9b63a6ef34d31a6",
        "fa586024f0869ed5d4c1a4b352c74faab3de49a76d41721f898a5fb675a951d8",
    },
    "digests/coding-fix.txt": {"16857b59b598b23a8735d37b5e186fd472cb419fbe9239976e9ead8e0086bde6"},
}


def identity(path):
    if path.is_symlink():
        return {"link": os.readlink(path)}
    if path.is_dir():
        return {p.name: identity(p) for p in sorted(path.iterdir())}
    if path.is_file():
        return {"sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    return None


def manage(action, source, target, state):
    source, target, state = map(Path, (source, target, state))
    if any(p.is_symlink() for p in (state, *state.parents, *target.parents)):
        raise ValueError("symlinked ownership store or destination parent")
    state.parent.mkdir(parents=True, exist_ok=True)
    lock = os.open(str(state) + ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        if os.fstat(lock).st_nlink != 1:
            raise ValueError("hardlinked ownership lock")
        fcntl.flock(lock, fcntl.LOCK_EX)
        _manage_locked(action, source, target, state)
    finally:
        os.close(lock)


def _manage_locked(action, source, target, state):
    if state.exists() and state.stat().st_nlink != 1:
        raise ValueError("hardlinked ownership store")
    owned = json.loads(state.read_text()) if state.exists() else {}
    key = str(target.absolute())
    if action in ("copy", "link"):
        if target.exists() or target.is_symlink():
            print("Preserved existing: " + key)
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        if action == "link":
            target.symlink_to(source)
        elif source.is_dir():
            shutil.copytree(source, target)
        else:
            with source.open("rb") as incoming, target.open("xb") as outgoing:
                shutil.copyfileobj(incoming, outgoing)
            if source.stat().st_mode & 0o100:
                target.chmod(target.stat().st_mode | 0o100)
        owned[key] = identity(target)
    elif action == "record":
        if target.exists() or target.is_symlink():
            if key not in owned or owned[key] != identity(target):
                raise ValueError("refusing to overwrite an unowned or modified install record")
        write_atomic_json(target, json.loads(source.read_text()))
        owned[key] = identity(target)
    elif action == "refresh":
        current = identity(target)
        if current is not None and (key not in owned or current != owned[key]):
            print("Preserved unowned or modified: " + key)
            return
        desired = identity(source)
        if desired is None or source.is_symlink() or target.is_symlink():
            raise ValueError("invalid refresh asset")
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".forge-refresh-", dir=target.parent) as temp:
            staged = Path(temp) / "new"
            backup = Path(temp) / "old"
            if source.is_dir():
                shutil.copytree(source, staged)
            else:
                shutil.copy2(source, staged)
            if target.exists():
                os.replace(target, backup)
            try:
                os.replace(staged, target)
            except OSError:
                if backup.exists():
                    os.replace(backup, target)
                raise
        owned[key] = desired
    elif action == "retire":
        if str(source) not in RETIRED or target != state.parent / source:
            raise ValueError("not a declared retired asset")
        if not target.exists() and not target.is_symlink():
            return
        if (target.is_symlink() or not target.is_file() or target.stat().st_nlink != 1
                or identity(target).get("sha256") not in RETIRED[str(source)]):
            print("RETIRED_MODIFIED: " + key)
            return
        target.unlink()
        owned.pop(key, None)
    elif action == "remove":
        if key not in owned or identity(target) != owned[key]:
            print("Preserved unowned or modified: " + key)
            return
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        elif target.exists() or target.is_symlink():
            target.unlink()
        del owned[key]
    else:
        raise ValueError("unknown ownership operation")
    write_atomic_json(state, owned)


def write_atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".forge-install-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(data, stream, sort_keys=True, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def installed_inventory(checkout, config, home):
    checkout, config, home = map(Path, (checkout, config, home))
    receipt = config / "install-ownership.json"
    owned = json.loads(receipt.read_text()) if receipt.exists() else {}
    paths = {Path(target) for target in owned}
    paths.update(config.glob("*"))
    paths.add(home / "Applications/Forge Gate.app/Contents/Resources")
    git_paths = subprocess.check_output(["git", "-C", str(checkout), "ls-files", "-z", "--cached"])
    paths.update(checkout / os.fsdecode(path) for path in git_paths.split(b"\0") if path)
    result = set()
    for path in paths:
        if path.is_dir() and not path.is_symlink():
            result.update(child for child in path.rglob("*") if child.is_file() or child.is_symlink())
        elif path.exists() or path.is_symlink() or checkout in path.parents:
            result.add(path)
    for path in sorted(result):
        sys.stdout.buffer.write(os.fsencode(path.absolute()) + b"\0")


def remove_owned_app(home):
    app = Path(home) / "Applications/Forge Gate.app"
    if app.is_symlink() or not app.is_dir() or app.parent.is_symlink():
        return
    identity = subprocess.run(
        ["/usr/libexec/PlistBuddy", "-c", "Print :CFBundleIdentifier", str(app / "Contents/Info.plist")],
        capture_output=True, text=True,
    )
    if identity.returncode == 0 and identity.stdout.strip() == "com.forge.gate":
        shutil.rmtree(app)


if __name__ == "__main__":
    try:
        command, *args = sys.argv[1:]
        if command == "inventory":
            installed_inventory(*args)
        elif command == "remove-app":
            remove_owned_app(*args)
        else:
            manage(command, *args)
    except (OSError, ValueError) as exc:
        sys.exit("INSTALL_REFUSED: " + str(exc))
