"""Shared fixtures.

Two rules govern everything in this directory:

1. Tests never touch the real `data/sentinel.db`. It holds the user's actual
   conversations and the personal facts the extraction worker has learned.
   Every DB-backed test redirects `config.DB_PATH` at a `tmp_path`.
2. Tests never need a GPU, a network, or a running Ollama. That is what keeps
   the suite runnable in CI, and it is why the tests target pure logic --
   config merging, embedding storage, ranking, budgeting, sandboxing -- rather
   than anything that requires a model.
"""

import copy

import pytest

from backend import config, memory_store


@pytest.fixture
def conf(monkeypatch):
    """A config dict seeded from DEFAULTS, isolated from the user's real file.

    `config.cfg()` caches into a module global, so seeding that global keeps
    `_load()` from ever reading or writing `data/config.json`. The returned dict
    is live -- mutate it to change what the code under test sees.
    """
    fresh = copy.deepcopy(config.DEFAULTS)
    monkeypatch.setattr(config, "_cached", fresh)
    return fresh


@pytest.fixture
def db(tmp_path, monkeypatch):
    """An initialized, empty sentinel.db in a temp directory.

    `config.DB_PATH` is the one definition every store reads, so patching it
    here redirects memory_store, reminders, and sessions_store at once.
    """
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "sentinel.db")
    memory_store.init_db()
    return tmp_path / "sentinel.db"


@pytest.fixture
def vec():
    """Deterministic unit-ish vectors for similarity tests.

    Small and hand-written rather than 768-dim random noise, so an assertion
    failure is readable. `search()` does not care about dimensionality.
    """
    return {
        "a": [1.0, 0.0, 0.0],
        "b": [0.0, 1.0, 0.0],
        "near_a": [0.98, 0.2, 0.0],
        "mid": [0.7, 0.7, 0.0],
    }
