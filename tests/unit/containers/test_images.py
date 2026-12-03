"""The pinned container images and the compose file a full-stack scaffold gets (R11)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from string import Template

import pytest
import yaml

from idea_to_scaffold.containers import BROWSER, PLAYWRIGHT, POSTGRES, Image, variables

WORKSPACE = Path(__file__).resolve().parents[3] / "src/idea_to_scaffold/templates/workspace"
COMPOSE = (WORKSPACE / "compose.yaml.tmpl").read_text(encoding="utf-8")
DOCKERFILE = (WORKSPACE / "containers/browser/Dockerfile.tmpl").read_text(encoding="utf-8")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
VALUES = {**variables(), "slug": "streak"}


def _compose(**environment: str) -> dict:
    """The compose file as a scaffold has it, with Compose's own `${NAME:-default}` filled in from `environment`."""
    text = Template(COMPOSE).safe_substitute(VALUES)
    text = re.sub(r"\$\{(\w+):-([^}]*)\}", lambda m: environment.get(m.group(1), m.group(2)), text)
    assert "$" not in text
    return yaml.safe_load(text)


@pytest.mark.parametrize("image", [POSTGRES, BROWSER])
def test_r11_each_image_is_pinned_to_a_version_and_a_digest(image):
    assert DIGEST.fullmatch(image.digest) and re.search(r"\d+\.\d+", image.tag)
    assert "latest" not in image.tag and image.reference == f"{image.name}:{image.tag}@{image.digest}"


def test_r11_the_images_are_postgres_and_playwrights_browsers():
    assert POSTGRES.name == "postgres" and POSTGRES.tag.startswith("17.") and POSTGRES.tag.endswith("-alpine")
    assert BROWSER.name == "mcr.microsoft.com/playwright" and BROWSER.tag == f"v{PLAYWRIGHT}-noble"
    assert re.fullmatch(r"\d+\.\d+\.\d+", PLAYWRIGHT)


def test_r11_a_reference_is_name_tag_and_digest():
    assert Image("a/b", "1.2", "sha256:" + "0" * 64).reference == "a/b:1.2@sha256:" + "0" * 64


def test_r11_the_templates_are_filled_in_from_the_images():
    assert variables() == {"postgres_image": POSTGRES.reference, "browser_image": BROWSER.reference,
                           "playwright_version": PLAYWRIGHT}
    for text in (COMPOSE, DOCKERFILE):
        asked = set(re.findall(r"\$\{(\w+)\}", text))
        assert asked <= set(VALUES), asked


def test_r11_the_compose_file_is_one_project_with_a_database_and_a_browser():
    compose = _compose()
    assert compose["name"] == "streak" and list(compose["services"]) == ["db", "browser"]
    assert compose["services"]["db"]["image"] == POSTGRES.reference


def test_r11_plain_up_starts_the_database_only_and_the_browser_is_asked_for():
    services = _compose()["services"]
    assert "profiles" not in services["db"] and services["browser"]["profiles"] == ["e2e"]


def test_r11_the_browser_is_built_on_the_pinned_image_with_playwright_from_a_lockfile():
    assert _compose()["services"]["browser"]["build"] == "./containers/browser"
    filled = Template(DOCKERFILE).substitute(VALUES)
    froms = [line for line in filled.splitlines() if line.startswith("FROM ")]
    assert froms == [f"FROM {BROWSER.reference}"]
    assert "COPY package.json package-lock.json ./" in filled and "RUN npm ci --ignore-scripts" in filled
    assert "npx" not in filled and "npm install" not in filled  # nothing fetched that the lockfile doesn't name
    assert filled.index("USER pwuser") > filled.index("RUN npm ci")  # the server doesn't run as root


def test_r11_the_browser_images_playwright_is_the_browser_images_version():
    folder = WORKSPACE / "containers/browser"
    package = json.loads((folder / "package.json").read_text())
    lock = json.loads((folder / "package-lock.json").read_text())
    assert package["dependencies"] == {"@playwright/test": PLAYWRIGHT} and package["private"] is True
    locked = {name: entry for name, entry in lock["packages"].items() if name}
    assert set(locked) == {"node_modules/@playwright/test", "node_modules/playwright", "node_modules/playwright-core"}
    for name, entry in locked.items():
        assert entry["version"] == PLAYWRIGHT and entry["integrity"].startswith("sha512-"), name
        assert entry["resolved"].startswith("https://registry.npmjs.org/"), name
    assert lock["packages"][""]["dependencies"] == package["dependencies"]


def test_r11_each_service_says_when_it_is_healthy():
    services = _compose()["services"]
    assert services["db"]["healthcheck"]["test"] == ["CMD-SHELL", "pg_isready -U app -d app"]
    check = services["browser"]["healthcheck"]["test"]
    assert check[:3] == ["CMD", "node", "-e"] and "connect(3000)" in check[3]
    for service in services.values():
        assert {"interval", "timeout", "retries"} <= set(service["healthcheck"])


def test_r11_the_ports_are_open_to_this_machine_only_and_can_be_moved():
    assert _compose()["services"]["db"]["ports"] == ["127.0.0.1:5432:5432"]
    assert _compose()["services"]["browser"]["ports"] == ["127.0.0.1:3000:3000"]
    moved = _compose(DB_PORT="0", BROWSER_PORT="4000")["services"]
    assert moved["db"]["ports"] == ["127.0.0.1:0:5432"] and moved["browser"]["ports"] == ["127.0.0.1:4000:3000"]


def test_r11_the_database_is_the_one_its_health_check_asks_for():
    env = _compose()["services"]["db"]["environment"]
    assert env == {"POSTGRES_USER": "app", "POSTGRES_PASSWORD": "app", "POSTGRES_DB": "app"}


def test_r11_the_browser_server_listens_where_its_port_and_health_check_look():
    filled = Template(DOCKERFILE).substitute(VALUES)
    assert 'CMD ["node_modules/.bin/playwright", "run-server", "--port", "3000", "--host", "0.0.0.0"]' in filled
    assert _compose()["services"]["browser"]["init"] is True


def test_r11_a_pinned_image_cant_be_changed_in_place():
    import dataclasses
    with pytest.raises(dataclasses.FrozenInstanceError):
        POSTGRES.digest = "sha256:" + "1" * 64  # type: ignore[misc]
