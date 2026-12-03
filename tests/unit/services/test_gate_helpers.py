"""What the gate needs around its containers (R12): the variables the checks read, which files the containers are
made from, and the failed check a start that didn't work becomes (R14)."""
from __future__ import annotations

import yaml
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold import gate
from idea_to_scaffold.checks import Check, Settings, run_check
from idea_to_scaffold.services import (
    NOTHING_STARTED,
    Port,
    ServiceError,
    Services,
    build_folders,
    check_variables,
    failed_check,
    protects,
)

from ...test_landing import py

COMPOSE = """\
services:
  db:
    image: postgres
  browser:
    build: ./containers/browser
  api:
    build:
      context: apps/api/
      dockerfile: Dockerfile
"""


# --- the variables the checks read ---------------------------------------------------------------------------------

def test_r12_each_service_gives_the_checks_its_host_and_port():
    ports = [Port("db", 5432, "127.0.0.1", 32768), Port("browser", 3000, "0.0.0.0", 32769)]
    assert check_variables(ports) == {"DB_HOST": "127.0.0.1", "DB_PORT": "32768",
                                      "BROWSER_HOST": "127.0.0.1", "BROWSER_PORT": "32769"}


def test_r12_a_service_with_two_ports_gives_its_first_and_a_dash_becomes_an_underscore():
    ports = [Port("mail-hog", 1025, "", 40001), Port("mail-hog", 8025, "", 40002)]
    assert check_variables(ports) == {"MAIL_HOG_HOST": "127.0.0.1", "MAIL_HOG_PORT": "40001"}
    assert check_variables([]) == {}


def test_r12_a_check_runs_with_the_variables_the_gate_sets_and_they_win_over_the_callers(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PORT", "5432")  # the lead's own shell has one too: the gate's is the one the check reads
    seen = tmp_path / "seen.txt"
    code = f"import os, pathlib; pathlib.Path({str(seen)!r}).write_text(os.environ['DB_HOST'] + ':' + os.environ['DB_PORT'])"
    settings = Settings(env=("DB_PORT",), values=(("DB_HOST", "127.0.0.1"), ("DB_PORT", "32768")))
    assert run_check(Check("test", py(code)), tmp_path, settings)["passed"]
    assert seen.read_text() == "127.0.0.1:32768"


def test_r12_without_them_a_check_sees_no_such_variable(tmp_path, monkeypatch):
    monkeypatch.delenv("DB_HOST", raising=False)
    assert Settings().values == () and Settings.of({"env": ["A"], "timeout": 5}).values == ()
    result = run_check(Check("test", py("import os, sys; sys.exit('DB_HOST' in os.environ)")), tmp_path, Settings())
    assert result["passed"], result


# --- which files the containers are made from ----------------------------------------------------------------------

def test_r12_the_build_folders_of_a_compose_file_are_read_in_both_forms():
    assert build_folders(COMPOSE) == ["apps/api", "containers/browser"]


def test_r12_a_build_with_no_context_builds_from_the_compose_files_own_folder():
    assert build_folders("services:\n  api:\n    build:\n      dockerfile: Dockerfile\n") == ["."]
    assert build_folders("services:\n  api:\n    build: .\n") == ["."]


def test_r12_a_context_outside_the_repository_is_left_out():
    for context in ("https://github.com/x/y.git", "/srv/images/db", "../elsewhere", "..", "~/images", "a\\\\b",
                    "git://host/x", "apps/../../up"):
        text = yaml.safe_dump({"services": {"x": {"build": context}, "y": {"build": {"context": context}}}})
        assert build_folders(text) == [], context
    assert build_folders(yaml.safe_dump({"services": {"x": {"build": "apps/../containers/db"}}})) == ["containers/db"]


def test_r12_a_file_that_isnt_a_compose_file_builds_from_nowhere():
    for text in (None, "", "- a\n- b\n", "services: [db]\n", "services:\n  db: postgres\n", "{unclosed",
                 "services:\n  db:\n    build: 3\n", "services:\n  db:\n    build:\n      context: [a]\n", "a: 1\n"):
        assert build_folders(text) == [], text


@given(st.one_of(st.none(), st.text(max_size=200)))
def test_r12_reading_build_folders_never_raises(text):
    assert all(isinstance(folder, str) and not folder.startswith(("/", "..")) for folder in build_folders(text))


@given(st.recursive(st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=12)),
                    lambda inner: st.one_of(st.lists(inner, max_size=3),
                                            st.dictionaries(st.sampled_from(["services", "build", "context", "db"]),
                                                            inner, max_size=3)), max_leaves=12))
def test_r12_reading_build_folders_never_raises_on_any_yaml_shape(data):
    assert isinstance(build_folders(yaml.safe_dump(data)), list)


def test_r12_the_compose_file_and_what_it_builds_from_are_protected():
    wanted = Services("compose.yaml", ("db",))
    assert protects(wanted, COMPOSE, "compose.yaml")
    assert protects(wanted, COMPOSE, "containers/browser/Dockerfile")
    assert protects(wanted, COMPOSE, "containers/browser/deep/er/package.json")
    assert protects(wanted, COMPOSE, "apps/api/main.py") and protects(wanted, COMPOSE, "apps/api")
    assert not protects(wanted, COMPOSE, "containers/browser-old/Dockerfile")  # a name that only starts the same
    assert not protects(wanted, COMPOSE, "apps/web/main.ts") and not protects(wanted, COMPOSE, "docs/compose.yaml")
    assert not protects(wanted, COMPOSE, "containers/README.md")
    assert protects(wanted, COMPOSE, "docs/guide.md") is False and protects(wanted, COMPOSE, "compose.yaml") is True


def test_r12_build_folders_are_counted_from_the_compose_files_folder():
    wanted = Services("deploy/compose.yaml", ("db",))
    assert protects(wanted, COMPOSE, "deploy/compose.yaml") and not protects(wanted, COMPOSE, "compose.yaml")
    assert protects(wanted, COMPOSE, "deploy/containers/browser/Dockerfile")
    assert not protects(wanted, COMPOSE, "containers/browser/Dockerfile")
    up = "services:\n  api:\n    build: ../apps/api\n"  # leaves deploy/, stays in the repository... but is refused
    assert not protects(wanted, up, "apps/api/main.py")


def test_r12_a_compose_file_that_builds_from_its_own_folder_protects_every_file_at_the_root():
    wanted = Services("compose.yaml", ("db",))
    assert protects(wanted, "services:\n  api:\n    build: .\n", "anything/at/all.py")
    nested = Services("deploy/compose.yaml", ("db",))
    assert protects(nested, "services:\n  api:\n    build: .\n", "deploy/Dockerfile")
    assert not protects(nested, "services:\n  api:\n    build: .\n", "src/app.py")


def test_r12_without_the_integration_branchs_compose_file_only_the_file_itself_is_protected():
    wanted = Services("compose.yaml", ("db",))
    assert protects(wanted, None, "compose.yaml") and not protects(wanted, None, "containers/browser/Dockerfile")


# --- a start that didn't work ---------------------------------------------------------------------------------------

def test_r14_a_failed_start_is_a_failed_check_that_says_why():
    error = ServiceError("docker_missing", "the gate's containers didn't start: Docker isn't installed")
    assert failed_check(error, Services("compose.yaml", ("db", "browser"))) == {
        "name": "services", "command": "docker compose -f compose.yaml -p its-<run> up -d --wait db browser",
        "exit_code": 1, "passed": False, "kind": "docker_missing",
        "output": "[its] the gate's containers didn't start: Docker isn't installed"}


def test_r14_the_failures_that_start_nothing_are_the_ones_before_docker_creates_anything():
    assert NOTHING_STARTED == {"docker_missing", "docker_not_running", "compose_missing", "compose_invalid"}


# --- the policy --------------------------------------------------------------------------------------------------------

def test_r12_the_policy_reads_gate_services_and_starts_nothing_without_it_or_when_it_is_malformed():
    assert gate.Policy.of({"gate": {"services": {"start": ["db"]}}}, "main").services == Services("compose.yaml", ("db",))
    assert gate.Policy.of({"gate": {}}, "main").services is None and gate.Policy().services is None
    assert gate.Policy.of({"gate": {"services": {"start": "db"}}}, "main").services is None
    assert gate.Policy.of([], "main").services is None  # type: ignore[arg-type]


def test_r12_the_new_finding_is_a_test_change_that_always_enforces_and_left_behind_only_warns():
    assert "services_changed" in gate.TEST_KINDS and "services_changed" not in gate.RELAXABLE
    assert gate.Policy.of({"gate": {"checks": {"services_changed": "off"}}}, "main").mode("services_changed") == "enforce"
    found = gate.Inspection()
    found.add({"kind": "services_left_behind", "message": "x"})
    assert found.warnings == [{"kind": "services_left_behind", "message": "x", "mode": "warn"}] and not found.blocking()

