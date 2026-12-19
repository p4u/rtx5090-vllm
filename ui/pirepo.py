"""The pi package as a read-only git repo over git's dumb HTTP protocol.

`pi install https://<ui>/pi/rtx5090-vllm.git` runs a plain `git clone`, which
falls back to fetching static files when the server is not smart-HTTP. The
commit is deterministic, so its id changes only when the files do and
`pi update` sees exactly the real changes.
"""
import hashlib
import json
import zlib
from pathlib import Path

FILES = ("package.json", "pi/rtx5090-vllm.ts")
_IDENT = b"rtx5090-vllm <noreply@localhost> 0 +0000"


def _obj(kind: bytes, body: bytes, out: dict) -> bytes:
    raw = kind + b" %d\0" % len(body) + body
    sha = hashlib.sha1(raw).hexdigest()
    out[f"objects/{sha[:2]}/{sha[2:]}"] = zlib.compress(raw)
    return bytes.fromhex(sha)


def _tree(entries: dict, out: dict) -> bytes:
    """entries: name -> bytes (file) or dict (subdir). Git sorts dirs as 'name/'."""
    rows = []
    for name, val in entries.items():
        if isinstance(val, dict):
            rows.append((name + "/", b"40000 " + name.encode() + b"\0" + _tree(val, out)))
        else:
            rows.append((name, b"100644 " + name.encode() + b"\0" + _obj(b"blob", val, out)))
    return _obj(b"tree", b"".join(r for _, r in sorted(rows)), out)


def _package_json(raw: bytes) -> bytes:
    # The extension imports pi only for types; a peer dependency here would make
    # pi's post-clone `npm install` download pi itself from the registry.
    pkg = json.loads(raw)
    pkg.pop("peerDependencies", None)
    pkg.pop("devDependencies", None)
    return (json.dumps(pkg, indent=2) + "\n").encode()


def build(repo_dir: Path) -> dict[str, bytes]:
    """Every path a dumb-HTTP clone can request -> its bytes."""
    out: dict[str, bytes] = {}
    files = {"package.json": _package_json((repo_dir / "package.json").read_bytes()),
             "pi": {"rtx5090-vllm.ts": (repo_dir / "pi/rtx5090-vllm.ts").read_bytes()}}
    tree = _tree(files, out).hex()
    commit = _obj(b"commit", b"tree %s\nauthor %s\ncommitter %s\n\nrtx5090-vllm pi package\n"
                  % (tree.encode(), _IDENT, _IDENT), out).hex()
    out["HEAD"] = b"ref: refs/heads/main\n"
    out["info/refs"] = f"{commit}\trefs/heads/main\n".encode()
    out["refs/heads/main"] = f"{commit}\n".encode()
    out["objects/info/packs"] = b""
    return out
