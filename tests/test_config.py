"""Config deep-merge.

The merge is what lets `data/config.json` hold only overrides. If it stopped
merging recursively, a user file containing just `{"memory": {"enabled": false}}`
would silently drop every other memory setting and the app would run on
undefined keys.
"""

from backend.config import DEFAULTS, _deep_merge


def test_merge_is_recursive_not_replacing():
    merged = _deep_merge(DEFAULTS, {"memory": {"recall_top_k": 9}})

    assert merged["memory"]["recall_top_k"] == 9
    # Siblings inside the overridden dict must survive.
    assert merged["memory"]["enabled"] == DEFAULTS["memory"]["enabled"]
    assert merged["memory"]["dedupe_similarity"] == DEFAULTS["memory"]["dedupe_similarity"]


def test_merge_does_not_mutate_base():
    original = DEFAULTS["context"]["num_ctx"]

    _deep_merge(DEFAULTS, {"context": {"num_ctx": 16384}})

    assert DEFAULTS["context"]["num_ctx"] == original


def test_merge_reaches_arbitrary_depth():
    base = {"a": {"b": {"c": 1, "d": 2}}}

    merged = _deep_merge(base, {"a": {"b": {"c": 99}}})

    assert merged["a"]["b"] == {"c": 99, "d": 2}


def test_lists_replace_rather_than_concatenate():
    # allowed_roots is a list; a user overriding it means "use exactly these",
    # not "add to the defaults". Appending would silently widen the sandbox.
    merged = _deep_merge(DEFAULTS, {"tools": {"allowed_roots": ["C:/projects"]}})

    assert merged["tools"]["allowed_roots"] == ["C:/projects"]


def test_unknown_keys_pass_through():
    merged = _deep_merge(DEFAULTS, {"experimental_flag": True})

    assert merged["experimental_flag"] is True


def test_defaults_cover_every_block_the_app_reads():
    # A missing block would raise KeyError at request time rather than startup.
    for block in ("models", "memory", "context", "tools", "heartbeat"):
        assert block in DEFAULTS, f"DEFAULTS is missing the {block!r} block"


def test_num_ctx_stays_within_the_vram_budget():
    # Guards ADR-0004: 4096 is the tested ceiling on 4 GB of VRAM. Raising it
    # is a real decision, not a tweak -- this test exists to force that
    # conversation rather than to assert a magic number.
    assert DEFAULTS["context"]["num_ctx"] <= 4096
    assert DEFAULTS["context"]["input_budget_tokens"] < DEFAULTS["context"]["num_ctx"]
