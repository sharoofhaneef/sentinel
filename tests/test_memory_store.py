"""Embedding storage and cosine recall.

`search()` is the retrieval half of the memory system. It relies on a specific
invariant: `pack()` L2-normalizes on write, so similarity can be a plain dot
product (`matrix @ query`) with no per-query normalization of the corpus. If
normalization ever moved or was dropped, recall would silently rank by vector
magnitude instead of direction -- wrong, but not obviously wrong. These tests
pin that invariant down.
"""

import numpy as np
import pytest

from backend import memory_store


class TestPacking:
    def test_pack_normalizes_to_unit_length(self):
        blob = memory_store.pack([3.0, 4.0, 0.0])  # magnitude 5

        assert np.linalg.norm(memory_store.unpack(blob)) == pytest.approx(1.0, abs=1e-6)

    def test_pack_preserves_direction(self):
        packed = memory_store.unpack(memory_store.pack([3.0, 4.0, 0.0]))

        assert packed[0] == pytest.approx(0.6, abs=1e-6)
        assert packed[1] == pytest.approx(0.8, abs=1e-6)

    def test_scaled_vectors_pack_to_the_same_direction(self):
        # The direct consequence of normalizing on write: magnitude is discarded,
        # so only direction survives. Compared numerically rather than byte-wise
        # because float32 division is not bit-exact across magnitudes -- the two
        # blobs differ by 1 ULP, which is correct behavior, not a bug.
        small = memory_store.unpack(memory_store.pack([1.0, 2.0, 3.0]))
        large = memory_store.unpack(memory_store.pack([10.0, 20.0, 30.0]))

        assert np.allclose(small, large, atol=1e-6)

    def test_zero_vector_does_not_divide_by_zero(self):
        assert np.all(memory_store.unpack(memory_store.pack([0.0, 0.0, 0.0])) == 0.0)

    def test_roundtrip_is_float32(self):
        assert memory_store.unpack(memory_store.pack([1.0, 0.0])).dtype == np.float32


class TestSearch:
    def test_ranks_by_cosine_similarity(self, db, vec):
        memory_store.insert_memory("fact", "far", embedding=vec["b"])
        memory_store.insert_memory("fact", "close", embedding=vec["near_a"])
        memory_store.insert_memory("fact", "middle", embedding=vec["mid"])

        results = memory_store.search(vec["a"], kinds=("fact",), top_k=3, min_sim=-1.0)

        assert [r["content"] for r in results] == ["close", "middle", "far"]

    def test_similarity_is_reported_and_bounded(self, db, vec):
        memory_store.insert_memory("fact", "identical", embedding=vec["a"])

        results = memory_store.search(vec["a"], kinds=("fact",), top_k=1, min_sim=-1.0)

        assert results[0]["similarity"] == pytest.approx(1.0, abs=1e-5)

    def test_min_sim_excludes_weak_matches(self, db, vec):
        memory_store.insert_memory("fact", "orthogonal", embedding=vec["b"])

        assert memory_store.search(vec["a"], kinds=("fact",), top_k=5, min_sim=0.35) == []

    def test_top_k_caps_results(self, db, vec):
        for i in range(5):
            memory_store.insert_memory("fact", f"m{i}", embedding=vec["near_a"])

        results = memory_store.search(vec["a"], kinds=("fact",), top_k=2, min_sim=-1.0)

        assert len(results) == 2

    def test_kind_filter_is_applied(self, db, vec):
        memory_store.insert_memory("fact", "a fact", embedding=vec["a"])
        memory_store.insert_memory("episode", "an episode", embedding=vec["a"])
        memory_store.insert_memory("profile", "a profile", embedding=vec["a"])

        results = memory_store.search(vec["a"], kinds=("fact", "episode"), top_k=10, min_sim=-1.0)

        assert {r["content"] for r in results} == {"a fact", "an episode"}

    def test_exclude_ids_drops_the_sessions_own_episode(self, db, vec):
        # context._recall passes the current session's episode here so the
        # conversation cannot recall a summary of itself.
        keep = memory_store.insert_memory("episode", "other session", embedding=vec["a"])
        drop = memory_store.insert_memory("episode", "this session", embedding=vec["a"])

        results = memory_store.search(
            vec["a"], kinds=("episode",), top_k=10, min_sim=-1.0, exclude_ids=(drop,)
        )

        assert [r["id"] for r in results] == [keep]

    def test_rows_without_embeddings_are_skipped(self, db, vec):
        memory_store.insert_memory("fact", "no embedding", embedding=None)
        memory_store.insert_memory("fact", "embedded", embedding=vec["a"])

        results = memory_store.search(vec["a"], kinds=("fact",), top_k=10, min_sim=-1.0)

        assert [r["content"] for r in results] == ["embedded"]

    def test_empty_store_returns_empty(self, db, vec):
        assert memory_store.search(vec["a"], kinds=("fact",), top_k=4, min_sim=0.35) == []

    def test_query_vector_need_not_be_normalized(self, db, vec):
        # search() normalizes the query itself; callers pass raw embeddings.
        memory_store.insert_memory("fact", "target", embedding=vec["a"])

        scaled = memory_store.search([100.0, 0.0, 0.0], kinds=("fact",), top_k=1, min_sim=-1.0)

        assert scaled[0]["similarity"] == pytest.approx(1.0, abs=1e-5)

    def test_results_never_leak_raw_embeddings(self, db, vec):
        # _row_to_dict strips the BLOB; it would otherwise be serialized to the
        # UI on every /api/memories call.
        memory_store.insert_memory("fact", "x", embedding=vec["a"])

        result = memory_store.search(vec["a"], kinds=("fact",), top_k=1, min_sim=-1.0)[0]

        assert "embedding" not in result
        assert result["has_embedding"] is True


class TestLifecycle:
    def test_insert_then_list(self, db, vec):
        memory_store.insert_memory("profile", "The user's name is Ada.", embedding=vec["a"])

        assert [m["content"] for m in memory_store.list_memories("profile")] == ["The user's name is Ada."]

    def test_delete_is_a_soft_delete(self, db, vec):
        memory_id = memory_store.insert_memory("fact", "obsolete", embedding=vec["a"])

        memory_store.delete_memory(memory_id)

        assert memory_store.list_memories("fact") == []
        assert memory_store.search(vec["a"], kinds=("fact",), top_k=5, min_sim=-1.0) == []

    def test_update_replaces_content_and_embedding(self, db, vec):
        memory_id = memory_store.insert_memory("fact", "old", embedding=vec["a"])

        memory_store.update_memory(memory_id, "new", embedding=vec["b"])

        assert memory_store.list_memories("fact")[0]["content"] == "new"
        assert memory_store.search(vec["b"], kinds=("fact",), top_k=1, min_sim=0.9)

    def test_profile_contents_returns_only_active_profiles(self, db, vec):
        memory_store.insert_memory("profile", "kept", embedding=vec["a"])
        memory_store.insert_memory("fact", "not a profile", embedding=vec["a"])
        gone = memory_store.insert_memory("profile", "deleted", embedding=vec["a"])
        memory_store.delete_memory(gone)

        assert memory_store.profile_contents() == ["kept"]

    def test_mark_recalled_increments_count(self, db, vec):
        memory_id = memory_store.insert_memory("fact", "x", embedding=vec["a"])

        memory_store.mark_recalled([memory_id])
        memory_store.mark_recalled([memory_id])

        assert memory_store.list_memories("fact")[0]["recall_count"] == 2

    def test_mark_recalled_tolerates_empty_list(self, db):
        memory_store.mark_recalled([])  # must not open a connection or raise


class TestMemoryState:
    def test_unknown_session_returns_zeroed_state(self, db):
        state = memory_store.get_state("never-seen")

        assert state["extracted_upto"] == 0
        assert state["summarized_upto"] == 0
        assert state["episode_memory_id"] is None

    def test_set_state_upserts_and_preserves_unset_fields(self, db):
        memory_store.set_state("s1", extracted_upto=4)
        memory_store.set_state("s1", summarized_upto=2)

        state = memory_store.get_state("s1")

        assert state["extracted_upto"] == 4  # not clobbered by the second write
        assert state["summarized_upto"] == 2

    def test_episode_for_session_follows_the_pointer(self, db, vec):
        memory_id = memory_store.insert_memory("episode", "summary text", embedding=vec["a"])
        memory_store.set_state("s1", episode_memory_id=memory_id)

        assert memory_store.episode_for_session("s1")["content"] == "summary text"

    def test_episode_for_session_is_none_without_a_pointer(self, db):
        assert memory_store.episode_for_session("s1") is None

    def test_deleted_episode_is_not_returned(self, db, vec):
        memory_id = memory_store.insert_memory("episode", "summary", embedding=vec["a"])
        memory_store.set_state("s1", episode_memory_id=memory_id)
        memory_store.delete_memory(memory_id)

        assert memory_store.episode_for_session("s1") is None
