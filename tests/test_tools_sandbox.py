"""Filesystem sandboxing for the tool layer.

`_check_path` is the only thing standing between a model-supplied path string
and the user's disk. It resolves first and compares second, which is what makes
`..` traversal and symlink escapes both fail closed -- resolution collapses them
before the containment check runs.

These tests are the regression net for that ordering. Swapping it (comparing the
raw string, then resolving) would still pass a naive "rejects /etc/passwd" test
while letting `<root>/../../secrets` through.
"""

import pytest

from backend import tools


@pytest.fixture
def sandbox(tmp_path, conf):
    """A tmp_path sandbox with a sibling directory outside it."""
    root = tmp_path / "allowed"
    root.mkdir()
    (tmp_path / "forbidden").mkdir()
    (tmp_path / "forbidden" / "secrets.txt").write_text("password123")
    conf["tools"]["allowed_roots"] = [str(root)]
    return root


class TestAllowed:
    def test_the_root_itself_is_allowed(self, sandbox):
        assert tools._check_path(str(sandbox)) == sandbox.resolve()

    def test_a_direct_child_is_allowed(self, sandbox):
        assert tools._check_path(str(sandbox / "notes.txt")) == (sandbox / "notes.txt").resolve()

    def test_a_deep_descendant_is_allowed(self, sandbox):
        target = sandbox / "a" / "b" / "c" / "file.txt"

        assert tools._check_path(str(target)) == target.resolve()

    def test_paths_need_not_exist_yet(self, sandbox):
        # write_file legitimately targets files that do not exist.
        assert tools._check_path(str(sandbox / "brand-new.txt"))

    def test_multiple_roots_are_each_honored(self, tmp_path, conf):
        first, second = tmp_path / "one", tmp_path / "two"
        first.mkdir()
        second.mkdir()
        conf["tools"]["allowed_roots"] = [str(first), str(second)]

        assert tools._check_path(str(second / "f.txt"))


class TestRejected:
    def test_a_sibling_directory_is_rejected(self, sandbox, tmp_path):
        with pytest.raises(tools.ToolError):
            tools._check_path(str(tmp_path / "forbidden" / "secrets.txt"))

    def test_parent_traversal_is_rejected(self, sandbox):
        with pytest.raises(tools.ToolError):
            tools._check_path(str(sandbox / ".." / "forbidden" / "secrets.txt"))

    def test_deep_traversal_is_rejected(self, sandbox):
        with pytest.raises(tools.ToolError):
            tools._check_path(str(sandbox / "a" / "b" / ".." / ".." / ".." / "forbidden"))

    def test_the_parent_of_the_root_is_rejected(self, sandbox):
        with pytest.raises(tools.ToolError):
            tools._check_path(str(sandbox.parent))

    def test_a_prefix_sibling_is_not_treated_as_inside(self, tmp_path, conf):
        # "allowed_evil" shares a string prefix with "allowed" but is not under
        # it. A `str.startswith` implementation would wrongly accept this.
        (tmp_path / "allowed").mkdir()
        evil = tmp_path / "allowed_evil"
        evil.mkdir()
        conf["tools"]["allowed_roots"] = [str(tmp_path / "allowed")]

        with pytest.raises(tools.ToolError):
            tools._check_path(str(evil / "file.txt"))

    def test_the_error_names_the_allowed_roots(self, sandbox, tmp_path):
        # The message is fed back to the model, which needs to know where it may
        # retry rather than guessing.
        with pytest.raises(tools.ToolError, match="outside the folders"):
            tools._check_path(str(tmp_path / "forbidden"))

    def test_an_empty_root_list_rejects_everything(self, tmp_path, conf):
        conf["tools"]["allowed_roots"] = []

        with pytest.raises(tools.ToolError):
            tools._check_path(str(tmp_path / "anything.txt"))


class TestDefinitions:
    def test_every_definition_has_an_implementation(self):
        declared = {d["function"]["name"] for d in tools.DEFINITIONS}

        assert declared <= set(tools.REGISTRY), (
            f"declared to the model but not implemented: {declared - set(tools.REGISTRY)}"
        )

    def test_destructive_tools_are_gated_by_default(self):
        from backend.config import DEFAULTS

        # Changing this set is a security decision. The test exists to make it
        # a deliberate one -- see docs/SECURITY.md. web_search and fetch_url
        # joined deliberately (2026-08-11): they send conversation-derived text
        # off the machine, and a live test showed the model doing so unprompted.
        assert set(DEFAULTS["tools"]["confirm_required"]) == {
            "write_file",
            "open_path",
            "run_command",
            "web_search",
            "fetch_url",
        }

    def test_gated_tools_actually_exist(self):
        from backend.config import DEFAULTS

        # A typo here would silently un-gate a destructive tool.
        for name in DEFAULTS["tools"]["confirm_required"]:
            assert name in tools.REGISTRY, f"{name!r} is gated but not registered"


# The command policy that guards `run_command` moved out of this module when it
# stopped being a denylist. Its tests live in test_command_policy.py, which owns
# both the refusals and the `tools.check_command` seam tested here before.
