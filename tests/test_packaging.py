"""Guards on the repository's own safety machinery.

Two classes of thing are checked here:

- `requirements.lock` drifting out of sync with `requirements.txt`, which is
  silent until someone tries to reproduce the environment months later.
- The protections themselves. `.gitignore` and `.pre-commit-config.yaml` are the
  only things stopping `data/sentinel.db` -- real conversations, real personal
  facts -- from being published. Nothing else notices if a line is deleted from
  them, so these tests notice.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def requirement_names(text: str) -> set[str]:
    names = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # Strip extras and any version specifier: "uvicorn[standard]>=0.1" -> "uvicorn"
        name = re.split(r"[\[<>=!;~]", line, maxsplit=1)[0].strip()
        if name:
            names.add(name.lower().replace("_", "-"))
    return names


class TestLockfile:
    def test_every_runtime_dependency_is_pinned_in_the_lock(self):
        declared = requirement_names(read("requirements.txt"))
        locked = requirement_names(read("requirements.lock"))

        missing = declared - locked

        assert not missing, (
            f"In requirements.txt but not requirements.lock: {sorted(missing)}. "
            "Regenerate the lock after changing dependencies:\n"
            "    pip freeze > requirements.lock   (then re-add the header comment)"
        )

    def test_lock_entries_are_all_pinned(self):
        unpinned = [
            line.strip()
            for line in read("requirements.lock").splitlines()
            if line.strip() and not line.startswith("#") and "==" not in line
        ]

        assert not unpinned, f"requirements.lock must pin exact versions; found: {unpinned}"

    def test_dev_tools_are_not_in_the_runtime_lock(self):
        locked = requirement_names(read("requirements.lock"))

        for tool in ("pytest", "ruff", "mypy", "pre-commit"):
            assert tool not in locked, (
                f"{tool} is a dev dependency and should live in requirements-dev.txt, not the runtime lock"
            )


class TestGitignoreProtections:
    def test_data_directory_is_excluded(self):
        ignored = read(".gitignore")

        # Must be `data/*`, not `data/`. Git does not descend into an excluded
        # directory, so the `!data/config.example.json` negation below would be
        # silently ignored with the bare form.
        assert "data/*" in ignored, (
            "data/ must be excluded as `data/*` for the example-config negation to work"
        )
        assert "!data/config.example.json" in ignored

    def test_vendored_binaries_are_excluded(self):
        assert "backend/bin/" in read(".gitignore")

    def test_virtualenv_is_excluded(self):
        assert "venv/" in read(".gitignore")


class TestPreCommitProtections:
    def test_large_file_guard_is_present_and_tight(self):
        config = read(".pre-commit-config.yaml")

        assert "check-added-large-files" in config
        match = re.search(r"--maxkb=(\d+)", config)
        assert match, "check-added-large-files must set an explicit --maxkb"
        assert int(match.group(1)) <= 500, "the large-file cap should stay at or below 500 KB"

    def test_user_data_guard_is_present(self):
        config = read(".pre-commit-config.yaml")

        assert "no-user-data" in config, (
            "the hook blocking `git add -f data/` is missing -- it is the last line of "
            "defense for the user's personal database"
        )

    def test_private_key_detection_is_enabled(self):
        assert "detect-private-key" in read(".pre-commit-config.yaml")


class TestCiCoverage:
    def test_ci_runs_every_local_gate(self):
        ci = read(".github/workflows/ci.yml")

        for gate in ("ruff check", "ruff format --check", "mypy", "pytest", "pre-commit"):
            assert gate in ci, f"CI does not run {gate!r}; it would only be enforced on machines that opt in"

    def test_import_smoke_job_is_not_muted(self):
        # It was continue-on-error while hardware_monitor crashed at import on
        # GPU-less runners. That is fixed, so the job must gate now.
        ci = read(".github/workflows/ci.yml")

        assert "continue-on-error" not in ci, (
            "a CI job is marked continue-on-error, so it reports without gating -- "
            "remove it or document why in docs/KNOWN_ISSUES.md"
        )

    def test_format_check_covers_the_whole_repo(self):
        ci = read(".github/workflows/ci.yml")

        assert "ruff format --check ." in ci, (
            "the format check is scoped to a subset; backend/ style would drift unenforced"
        )
