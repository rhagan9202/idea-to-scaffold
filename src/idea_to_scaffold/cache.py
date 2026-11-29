"""Results `its` can work out again from commit ids alone, kept in the state folder (see `locking.state_dir`) so
that `its status` works each one out once: a dry-run merge of two commits, and what a review of a branch tip would
judge. The keys are commit ids, so an entry never goes stale while the code that computed it is the same; a cache
`code`-stamped is dropped whenever any of `its`'s own source files changes (an upgrade). Each cache keeps its newest
`size` entries. One that can't be read or written only makes the next run slower: nothing depends on it."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import locking

_stamp: str | None = None


def code_stamp() -> str:
    """A digest of the name, size and modification time of every source file of `its`."""
    global _stamp
    if _stamp is None:
        digest = hashlib.sha1()
        for path in sorted(Path(__file__).parent.rglob("*.py")):
            info = path.stat()
            digest.update(f"{path.name}\0{info.st_size}\0{info.st_mtime_ns}\n".encode())
        _stamp = digest.hexdigest()[:16]
    return _stamp


class Cache:
    """One named cache file: `get`, `put`, then `save` (which writes only when something was added)."""

    def __init__(self, root: Path, name: str, *, size: int = 4096, code: bool = False):
        store = locking.state_dir(root)
        self.path = store / f"{name}-cache.json" if store is not None else None
        self.size = size
        self.stamp = code_stamp() if code else None
        self.data: dict[str, object] = {}
        self.changed = False
        if self.path is None:
            return
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if loaded.get("stamp") == self.stamp:
                self.data = {str(k): v for k, v in loaded["entries"]}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.data = {}

    def get(self, key: str) -> object | None:
        return self.data.get(key)

    def put(self, key: str, value: object) -> None:
        self.data.pop(key, None)
        self.data[key] = value  # newest last
        self.changed = True

    def save(self) -> None:
        if self.path is None or not self.changed:
            return
        entries = [[k, v] for k, v in list(self.data.items())[-self.size:]]
        try:
            locking.write_json(self.path, {"stamp": self.stamp, "entries": entries})
        except OSError:
            pass
        self.changed = False
