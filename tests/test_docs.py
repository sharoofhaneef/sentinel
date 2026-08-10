"""Documentation coverage, enforced as tests.

`CLAUDE.md` and `CONTRIBUTING.md` both say docs are part of every change -- a new
tool goes in SECURITY.md, a new config key goes in CONFIGURATION.md. That is a
habit, and habits fail silently: nothing stopped someone from adding a twelfth
tool and never mentioning it in the threat model.

These tests turn that habit into a failing build. They are deliberately shallow
-- they check that a thing is *mentioned*, not that the prose is good, because a
test cannot judge prose. Catching "you forgot entirely" is most of the value.
"""

import re
from pathlib import Path

import pytest

from backend import tools
from backend.config import DEFAULTS

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TestToolsAreDocumented:
    def test_every_tool_appears_in_the_security_model(self):
        security = read(DOCS / "SECURITY.md")

        undocumented = [name for name in tools.REGISTRY if f"`{name}`" not in security]

        assert not undocumented, (
            f"Tools missing from docs/SECURITY.md: {undocumented}. "
            "Every tool needs a row in the capability table -- it is how a reader "
            "learns what the agent can reach and what gates it."
        )

    def test_every_tool_appears_in_the_architecture_or_readme(self):
        prose = read(DOCS / "ARCHITECTURE.md") + read(ROOT / "README.md")
        count = len(tools.REGISTRY)

        # The docs quote a tool count in a few places; keep them honest.
        assert str(count) in prose, (
            f"There are {count} tools, but that number appears nowhere in "
            "ARCHITECTURE.md or README.md. Update the count when adding a tool."
        )

    def test_confirm_required_tools_are_called_out_as_gated(self):
        security = read(DOCS / "SECURITY.md")

        for name in DEFAULTS["tools"]["confirm_required"]:
            assert f"`{name}`" in security, f"gated tool {name!r} is not described in SECURITY.md"


class TestConfigIsDocumented:
    @staticmethod
    def leaf_keys(node, prefix=""):
        for key, value in node.items():
            if isinstance(value, dict):
                yield from TestConfigIsDocumented.leaf_keys(value, f"{prefix}{key}.")
            else:
                yield f"{prefix}{key}", key

    def test_every_config_key_appears_in_the_reference(self):
        reference = read(DOCS / "CONFIGURATION.md")

        missing = [full for full, leaf in self.leaf_keys(DEFAULTS) if f"`{leaf}`" not in reference]

        assert not missing, (
            f"Config keys missing from docs/CONFIGURATION.md: {missing}. "
            "Every key needs a row saying what it does and its safe range."
        )

    def test_every_config_block_has_a_section(self):
        reference = read(DOCS / "CONFIGURATION.md")

        for key, value in DEFAULTS.items():
            if isinstance(value, dict):
                assert f"## `{key}`" in reference, f"CONFIGURATION.md has no section for the {key!r} block"

    def test_example_config_matches_the_defaults_shape(self):
        import json

        example = json.loads(read(ROOT / "data" / "config.example.json"))

        missing = set(DEFAULTS) - set(example)
        extra = set(example) - set(DEFAULTS)

        assert not missing, f"data/config.example.json is missing blocks: {sorted(missing)}"
        assert not extra, f"data/config.example.json has unknown blocks: {sorted(extra)}"


class TestAdrIndex:
    def adr_files(self):
        return sorted(p for p in (DOCS / "adr").glob("*.md") if p.name != "README.md")

    def test_there_is_at_least_one_adr(self):
        assert self.adr_files()

    def test_every_adr_is_listed_in_the_index(self):
        index = read(DOCS / "adr" / "README.md")

        unlisted = [p.name for p in self.adr_files() if p.name not in index]

        assert not unlisted, f"ADRs not linked from docs/adr/README.md: {unlisted}"

    @pytest.mark.parametrize("adr", [p.name for p in sorted((DOCS / "adr").glob("0*.md"))])
    def test_each_adr_has_a_status_and_decision(self, adr):
        body = read(DOCS / "adr" / adr)

        assert "**Status:**" in body, f"{adr} has no Status line"
        assert "## Decision" in body, f"{adr} has no Decision section"


class TestLinksResolve:
    """Relative markdown links must point at files that exist.

    Renaming a doc without updating its inbound links is the single most common
    way documentation rots, and it is trivially checkable.
    """

    LINK = re.compile(r"\[[^\]]*\]\(([^)]+)\)")

    def markdown_files(self):
        return [
            p
            for p in ROOT.rglob("*.md")
            if "venv" not in p.parts and "node_modules" not in p.parts and ".git" not in p.parts
        ]

    def test_no_broken_relative_links(self):
        broken = []
        for path in self.markdown_files():
            for target in self.LINK.findall(read(path)):
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                resolved = (path.parent / target.split("#")[0]).resolve()
                if not resolved.exists():
                    broken.append(f"{path.relative_to(ROOT)} -> {target}")

        assert not broken, "Broken relative links:\n  " + "\n  ".join(broken)


class TestKnownIssuesStaysHonest:
    def test_register_exists_and_is_not_empty(self):
        body = read(DOCS / "KNOWN_ISSUES.md")

        assert "## " in body, "KNOWN_ISSUES.md has no entries"

    def test_fixed_section_exists(self):
        # Resolved issues move here rather than vanishing, so the register shows
        # what was fixed as well as what remains.
        assert "## Fixed" in read(DOCS / "KNOWN_ISSUES.md")
