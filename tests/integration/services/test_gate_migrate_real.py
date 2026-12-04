"""R13 against real Postgres: every gate run finds an empty database, migrates it, and the checks see the schema.

The migration creates a table, which Postgres refuses when the table is already there, so a second gate run passes
only if its database started empty. The test command inserts a row, which needs the table. Both speak Postgres's
own protocol over a socket, so nothing has to be installed; the database trusts local connections, in this test
only."""
from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from idea_to_scaffold.containers import POSTGRES

from ...test_landing import git_identity, py, repo  # noqa: F401 - fixtures
from ...test_parallel import git, run_json, set_field
from ..stacks.real import real_tools

pytestmark = real_tools

COMPOSE = f"""services:
  db:
    image: {POSTGRES.reference}
    environment: {{POSTGRES_USER: app, POSTGRES_DB: app, POSTGRES_HOST_AUTH_METHOD: trust}}
    ports: ["127.0.0.1:${{DB_PORT:-5432}}:5432"]
    healthcheck: {{test: ["CMD-SHELL", "pg_isready -U app -d app"], interval: 1s, timeout: 3s, retries: 60}}
"""

# Run one SQL statement: `python sql.py "<statement>"`. Exit 1, with Postgres's message, when it is refused.
SQL = r'''import os, socket, struct, sys


def message(conn):
    kind = conn.recv(1)
    size = struct.unpack("!I", conn.recv(4))[0] - 4
    body = b""
    while len(body) < size:
        body += conn.recv(size - len(body))
    return kind, body


def until_ready(conn):
    while True:
        kind, body = message(conn)
        if kind == b"E":
            sys.exit("postgres: " + body.replace(b"\0", b" ").decode(errors="replace"))
        if kind == b"Z":
            return


conn = socket.create_connection((os.environ["DB_HOST"], int(os.environ["DB_PORT"])), 15)
start = struct.pack("!I", 196608) + b"user\0app\0database\0app\0\0"
conn.sendall(struct.pack("!I", len(start) + 4) + start)
until_ready(conn)
query = sys.argv[1].encode() + b"\0"
conn.sendall(b"Q" + struct.pack("!I", len(query) + 4) + query)
until_ready(conn)
'''


@pytest.fixture(params=["off", "require"])
def served(repo: Path, request) -> Path:  # noqa: F811
    manifest = repo / "docs/planning/package.yaml"
    text = manifest.read_text()
    assert "\ngate:\n" in text
    python = shlex.quote(sys.executable)
    migrate = json.dumps(f"{python} sql.py 'CREATE TABLE habit (id int PRIMARY KEY)'")
    text = text.replace("\ngate:\n", f"\ngate:\n  sandbox: {request.param}\n  services:\n    start: [db]\n"
                                     f"    migrate: {migrate}\n", 1)
    old = json.dumps(py("print(1)"))
    assert old in text
    manifest.write_text(text.replace(old, json.dumps(f"{python} sql.py 'INSERT INTO habit VALUES (1)'")))
    (repo / "compose.yaml").write_text(COMPOSE)
    (repo / "sql.py").write_text(SQL)
    set_field(repo, "T-2.1", "Touches", "`src/**`")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "a database, a migration and a test that needs its table")
    git(repo, "checkout", "-q", "-b", "claude/T-2.1-work")
    (repo / "src/streak/store.py").write_text("x = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "work [T-2.1]")
    return repo


def _left() -> set[str]:
    exe = shutil.which("docker")
    assert exe
    out = subprocess.run([exe, "ps", "-a", "--filter", "label=com.docker.compose.project", "--format",
                          '{{.Label "com.docker.compose.project"}}'], capture_output=True, text=True, timeout=60)
    return {name for name in out.stdout.split("\n") if name.startswith("its-streak-")}


def test_r13_real_every_gate_run_starts_empty_is_migrated_and_its_checks_see_the_schema(served, capsys):
    before = _left()
    for run in ("first", "second"):  # the second would be refused its CREATE TABLE if the first's database were kept
        code, out = run_json(capsys, "gate", "HEAD", str(served))
        assert code == 0 and out["passed"], (run, out)
        names = [c["name"] for c in out["checks"]]
        assert names[0] == "migrate" and "test" in names and all(c["passed"] for c in out["checks"]), (run, out)
    assert _left() == before


def test_r13_real_without_the_migration_the_check_that_needs_the_table_fails(served, capsys):
    manifest = served / "docs/planning/package.yaml"
    lines = [line for line in manifest.read_text().splitlines(keepends=True) if not line.startswith("    migrate: ")]
    git(served, "checkout", "-q", "main")
    manifest.write_text("".join(lines))
    git(served, "commit", "-qam", "no migration")
    git(served, "checkout", "-q", "claude/T-2.1-work")
    code, out = run_json(capsys, "gate", "HEAD", str(served))
    assert code == 5 and out["reason"] == "check_failed", out
    failed = next(c for c in out["checks"] if not c["passed"])
    assert failed["name"] == "test" and 'relation "habit" does not exist' in failed["output"]
