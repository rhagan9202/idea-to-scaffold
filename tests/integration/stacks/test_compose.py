"""A full-stack scaffold's compose file: written for a package with components, and started for real with Docker
(R11)."""
from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest
import yaml

from idea_to_scaffold.containers import BROWSER, PLAYWRIGHT, POSTGRES
from idea_to_scaffold.package import templates_dir
from idea_to_scaffold.scaffold import scaffold

from .real import real_tools
from .test_fullstack_scaffold import API, WEB, _components

FILES = ["compose.yaml", "containers/browser/Dockerfile", "containers/browser/package-lock.json",
         "containers/browser/package.json"]


def test_r11_a_fullstack_scaffold_has_the_compose_file_and_the_browser_image(plan, tmp_path):
    result = scaffold(_components(plan, WEB, API), tmp_path / "out", git=False)
    for rel in FILES:
        assert (result.path / rel).is_file() and rel in result.files, rel
    assert not list(result.path.rglob("*.tmpl"))


def test_r11_the_scaffolds_compose_file_names_the_project_and_the_pinned_images(plan, tmp_path):
    root = scaffold(_components(plan, WEB, API), tmp_path / "out", git=False).path
    text = (root / "compose.yaml").read_text()
    compose = yaml.safe_load(text)
    assert compose["name"] == "streak" and compose["services"]["db"]["image"] == POSTGRES.reference
    assert '"127.0.0.1:${DB_PORT:-5432}:5432"' in text and '"127.0.0.1:${BROWSER_PORT:-3000}:3000"' in text
    dockerfile = (root / "containers/browser/Dockerfile").read_text()
    assert f"FROM {BROWSER.reference}\n" in dockerfile and f"({PLAYWRIGHT})" in dockerfile and "${" not in dockerfile


def test_r11_the_browser_images_lockfile_is_the_shipped_one(plan, tmp_path):
    root = scaffold(_components(plan, WEB, API), tmp_path / "out", git=False).path
    shipped = templates_dir() / "workspace/containers/browser"
    for name in ("package.json", "package-lock.json"):
        assert (root / "containers/browser" / name).read_bytes() == \
            (shipped / name).read_bytes().replace(b"\r\n", b"\n"), name


def test_r11_the_browser_image_is_not_a_member_of_the_pnpm_workspace(plan, tmp_path):
    root = scaffold(_components(plan, WEB, API), tmp_path / "out", git=False).path
    assert yaml.safe_load((root / "pnpm-workspace.yaml").read_text())["packages"] == ["apps/web"]


def test_r11_a_scaffold_of_one_stack_has_no_compose_file(plan, tmp_path):
    root = scaffold(plan, tmp_path / "out", git=False).path
    assert not (root / "compose.yaml").exists() and not (root / "containers").exists()


# --- with real Docker ----------------------------------------------------------------------------------------------

def _docker(root: Path, project: str, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    exe = shutil.which("docker")
    assert exe, "ITS_REAL_TOOLS=1 needs docker on PATH"
    return subprocess.run([exe, "compose", "-p", project, *args], cwd=root, capture_output=True, text=True,
                          timeout=900, env={**os.environ, **(env or {})})


@pytest.fixture
def stack(plan, tmp_path):
    """A full-stack scaffold and a compose project name of its own, torn down afterwards: (root, project)."""
    root = scaffold(_components(plan, WEB, API), tmp_path / "out", git=False).path
    project = f"its-test-{uuid.uuid4().hex[:10]}"
    yield root, project
    _docker(root, project, "--profile", "e2e", "down", "-v", "--remove-orphans")


def _up(root: Path, project: str, *profile: str) -> None:
    done = _docker(root, project, *profile, "up", "-d", "--wait", env={"DB_PORT": "0", "BROWSER_PORT": "0"})
    assert done.returncode == 0, done.stdout + done.stderr


@real_tools
def test_r11_real_docker_accepts_the_compose_file(stack):
    root, project = stack
    done = _docker(root, project, "--profile", "e2e", "config", "--format", "json")
    assert done.returncode == 0, done.stderr
    services = yaml.safe_load(done.stdout)["services"]
    assert sorted(services) == ["browser", "db"] and services["db"]["image"] == POSTGRES.reference


@real_tools
def test_r11_real_plain_up_starts_a_healthy_database_and_no_browser(stack):
    root, project = stack
    _up(root, project)
    running = _docker(root, project, "ps", "--format", "{{.Service}} {{.Health}}").stdout.split("\n")
    assert [line for line in running if line] == ["db healthy"]
    version = _docker(root, project, "exec", "-T", "db", "psql", "-U", "app", "-d", "app", "-tAc", "show server_version")
    assert version.returncode == 0 and version.stdout.strip() == POSTGRES.tag.removesuffix("-alpine")
    port = _docker(root, project, "port", "db", "5432").stdout.strip()
    assert port.startswith("127.0.0.1:") and port != "127.0.0.1:5432"  # DB_PORT=0 took a free port, on this machine only


DRIVE = ("const { chromium } = require('playwright');"
         "(async () => { const browser = await chromium.connect('ws://127.0.0.1:3000/');"
         " const page = await browser.newPage(); await page.setContent('<h1>it works</h1>');"
         " console.log(await page.textContent('h1')); await browser.close(); })()"
         ".catch((error) => { console.error(error); process.exit(1); });")


@real_tools
def test_r11_real_the_e2e_profile_starts_a_browser_that_playwright_can_drive(stack):
    root, project = stack
    _up(root, project, "--profile", "e2e")
    running = _docker(root, project, "--profile", "e2e", "ps", "--format", "{{.Service}} {{.Health}}").stdout
    assert sorted(line for line in running.split("\n") if line) == ["browser healthy", "db healthy"]
    drove = _docker(root, project, "--profile", "e2e", "exec", "-T", "browser", "node", "-e", DRIVE)
    assert drove.returncode == 0 and drove.stdout.strip() == "it works", drove.stdout + drove.stderr
    version = _docker(root, project, "--profile", "e2e", "exec", "-T", "browser", "node_modules/.bin/playwright", "--version")
    assert version.stdout.strip() == f"Version {PLAYWRIGHT}"
    who = _docker(root, project, "--profile", "e2e", "exec", "-T", "browser", "id", "-un")
    assert who.stdout.strip() == "pwuser"


@real_tools
def test_r11_real_down_removes_the_containers_and_the_databases_data(stack):
    root, project = stack
    _up(root, project)
    made = _docker(root, project, "exec", "-T", "db", "psql", "-U", "app", "-d", "app", "-c", "create table kept (n int)")
    assert made.returncode == 0, made.stderr
    assert _docker(root, project, "down", "-v").returncode == 0
    assert _docker(root, project, "ps", "-a", "--format", "{{.Service}}").stdout.strip() == ""
    _up(root, project)
    tables = _docker(root, project, "exec", "-T", "db", "psql", "-U", "app", "-d", "app", "-tAc",
                     "select count(*) from pg_tables where tablename = 'kept'")
    assert tables.stdout.strip() == "0"
