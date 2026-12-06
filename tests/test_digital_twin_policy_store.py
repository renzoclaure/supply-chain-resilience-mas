"""Verify whole-policy evidence without an LLM, real embeddings, or production DB writes."""

from contextlib import redirect_stdout
import copy
import io
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings

from ai_layer import policy_store
import build_vector_db


class TestEmbeddings(Embeddings):
    """Local deterministic vectors exercise Chroma mechanics, not semantic quality."""

    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text):
        return [1.0, float(len(text)), float(text.count("a") + 1)]


class PolicyStoreTests(unittest.TestCase):
    def parse(self, text):
        with patch.object(Path, "read_text", return_value=text):
            return policy_store.policy_documents(Path("fixture.txt"))

    def test_real_manual_keeps_all_three_complete_rules(self):
        documents = policy_store.policy_documents()
        self.assertEqual(len(documents), 3)
        self.assertGreater(len(documents[0].page_content), 200)
        self.assertTrue(documents[0].page_content.endswith("20% of the warehouse capacity."))
        self.assertTrue(documents[2].page_content.endswith("absorb supply chain volatility."))
        self.assertTrue(all(doc.metadata["source"] == "contingency_manual.txt" for doc in documents))

    def test_wrapped_lines_and_duplicate_paragraphs_preserve_one_rule(self):
        documents = self.parse("TEST POLICY: Keep the\nwhole condition.\n \nTEST POLICY: Keep the whole condition.")
        self.assertEqual(len(documents), 1)
        self.assertEqual(documents[0].page_content, "TEST POLICY: Keep the whole condition.")

    def test_empty_malformed_and_conflicting_manuals_are_rejected(self):
        for text in ("", "An unnamed paragraph.", "TEST POLICY:",
                     "TEST POLICY: A.\n\nTEST POLICY: B."):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.parse(text)

    def test_collection_identity_is_stable_but_changes_with_content_or_model(self):
        original = self.parse("TEST POLICY: Keep a buffer.")
        wrapped = self.parse("TEST POLICY: Keep\na buffer.")
        changed = self.parse("TEST POLICY: Keep two buffers.")
        name = policy_store.collection_name(original)
        self.assertEqual(name, policy_store.collection_name(wrapped))
        self.assertNotEqual(name, policy_store.collection_name(changed))
        with patch.object(policy_store, "EMBEDDING_MODEL", "another-model"):
            self.assertNotEqual(name, policy_store.collection_name(original))

    def test_partial_duplicate_and_stale_documents_are_rejected(self):
        expected = policy_store.policy_documents()
        partial = copy.deepcopy(expected)
        partial[0].page_content = partial[0].page_content[:200]
        stale = copy.deepcopy(expected)
        stale[0].page_content += " Changed condition."
        for invalid in ([], expected[:2], partial, stale, [expected[0]] * 3):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(RuntimeError, "build_vector_db.py"):
                policy_store.verify_policy_documents(invalid, expected)

    def test_wrong_hash_source_or_policy_id_is_rejected(self):
        expected = policy_store.policy_documents()
        for field in ("content_sha256", "source", "policy_id"):
            invalid = copy.deepcopy(expected)
            invalid[0].metadata[field] = "incorrect"
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                policy_store.verify_policy_documents(invalid, expected)

    def test_top_two_validation_preserves_rank_and_rejects_duplicates(self):
        expected = policy_store.policy_documents()
        ranked = [expected[2], expected[0]]
        policy_store.verify_policy_documents(ranked, expected, require_all=False)
        self.assertEqual(ranked[0].metadata["policy_id"], "INVENTORY RESILIENCE POLICY")
        with self.assertRaises(RuntimeError):
            policy_store.verify_policy_documents([expected[0], expected[0]], expected, require_all=False)

    def test_wrong_stored_id_is_rejected(self):
        documents = policy_store.policy_documents()
        store = Mock()
        store.get.return_value = {
            "ids": ["wrong"] * len(documents),
            "documents": [doc.page_content for doc in documents],
            "metadatas": [doc.metadata for doc in documents],
        }
        with self.assertRaises(RuntimeError):
            policy_store.verify_policy_index(store, documents)

    def test_mismatched_index_columns_are_rejected(self):
        documents = policy_store.policy_documents()
        store = Mock()
        store.get.return_value = {
            "ids": [],
            "documents": [doc.page_content for doc in documents],
            "metadatas": [doc.metadata for doc in documents],
        }
        with self.assertRaises(RuntimeError):
            policy_store.verify_policy_index(store, documents)

    def test_missing_collection_has_rebuild_instruction_without_legacy_fallback(self):
        from chromadb.errors import NotFoundError

        with patch("langchain_chroma.Chroma", side_effect=NotFoundError("Missing collection")) as constructor:
            with self.assertRaisesRegex(RuntimeError, "build_vector_db.py"):
                policy_store.open_policy_store(TestEmbeddings())
        constructor.assert_called_once()
        self.assertFalse(constructor.call_args.kwargs["create_collection_if_not_exists"])

    def test_repeated_build_upserts_three_records_and_preserves_legacy_collection(self):
        import chromadb
        from chromadb.config import Settings
        from langchain_chroma import Chroma

        # A unique, non-persistent client keeps all test data away from chroma_db.
        client = chromadb.EphemeralClient(settings=Settings(anonymized_telemetry=False))
        embeddings = TestEmbeddings()
        legacy = client.create_collection("legacy_test_" + uuid4().hex)
        legacy.add(ids=["old"], documents=["Historical fragment."], embeddings=[[1.0, 2.0, 3.0]])
        actual_constructor = Chroma

        def make_store(**kwargs):
            kwargs.pop("persist_directory", None)
            return actual_constructor(client=client, **kwargs)

        with patch("langchain_huggingface.HuggingFaceEmbeddings", return_value=embeddings), \
                patch("langchain_chroma.Chroma", side_effect=make_store), \
                redirect_stdout(io.StringIO()):
            first = build_vector_db.build_database()
            first_ids = sorted(first.get()["ids"])
            second = build_vector_db.build_database()
            opened = policy_store.open_policy_store(embeddings)
        self.assertEqual(first_ids, sorted(second.get()["ids"]))
        self.assertEqual(len(first_ids), 3)
        self.assertEqual(legacy.get()["documents"], ["Historical fragment."])
        retrieved = opened.similarity_search("factory halt", k=2)
        policy_store.verify_policy_documents(retrieved, require_all=False)


if __name__ == "__main__":
    unittest.main()
