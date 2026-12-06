# ai_layer/policy_store.py

"""Complete contingency policies and the shared contract for their Chroma index.

The manual is authoritative. One named paragraph is one retrievable policy;
neither indexing nor retrieval paraphrases its conditions. This module has no
simulation logic, API clients, or database writes at import time.
"""

import hashlib
from pathlib import Path
import re

from langchain_core.documents import Document


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MANUAL_PATH = PROJECT_ROOT / "contingency_manual.txt"
DATABASE_PATH = PROJECT_ROOT / "chroma_db"
EMBEDDING_MODEL = "all-MiniLM-L6-v2"
RETRIEVAL_K = 2
INDEX_VERSION = "complete-policy-v1"
REBUILD_MESSAGE = "Policy index is missing, stale or incomplete. Run 'python build_vector_db.py'."


def policy_documents(manual_path=None):
    """Keep full paragraphs, normalize layout whitespace, and deduplicate rules.

    The supported manual format is NAME POLICY: text, separated by blank lines.
    Reject conflicting definitions under one heading rather than choosing one.
    """
    path = Path(manual_path) if manual_path is not None else MANUAL_PATH
    text = path.read_text(encoding="utf-8-sig")
    documents, seen = [], {}
    for paragraph in re.split(r"\n\s*\n", text.strip()):
        content = " ".join(paragraph.split())
        if not content:
            continue
        heading, separator, body = content.partition(":")
        if not separator or not heading.endswith(" POLICY") or not body.strip():
            raise ValueError("Each manual paragraph must contain a named 'POLICY: text' rule.")
        if heading in seen:
            if seen[heading] != content:
                raise ValueError(f"Conflicting definitions for {heading}.")
            continue
        seen[heading] = content
        documents.append(Document(page_content=content, metadata={
            "source": path.name,
            "policy_id": heading,
            "content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        }))
    if not documents:
        raise ValueError("The contingency manual contains no policies.")
    return documents


def collection_name(documents=None):
    """Version by complete content and embedding model; never overwrite old collections."""
    documents = policy_documents() if documents is None else documents
    identity = "\n".join([INDEX_VERSION, EMBEDDING_MODEL] + sorted(
        document.metadata["content_sha256"] for document in documents
    ))
    return "contingency_v1_" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]


def verify_policy_documents(documents, expected=None, *, require_all=True):
    """Reject partial text, duplicates, wrong provenance, or missing evidence.

    Full-index checks require every manual policy. Search-result checks require
    the configured number of distinct complete policies, in similarity order.
    """
    expected = policy_documents() if expected is None else expected
    by_id = {document.metadata["policy_id"]: document for document in expected}
    required_count = len(expected) if require_all else min(RETRIEVAL_K, len(expected))
    seen = set()
    if len(documents) != required_count:
        raise RuntimeError(REBUILD_MESSAGE)
    for document in documents:
        policy_id = document.metadata.get("policy_id")
        reference = by_id.get(policy_id)
        if (reference is None or policy_id in seen
                or document.page_content != reference.page_content
                or any(document.metadata.get(key) != value
                       for key, value in reference.metadata.items())):
            raise RuntimeError(REBUILD_MESSAGE)
        seen.add(policy_id)


def verify_policy_index(vector_store, expected):
    """Read back the complete small corpus and its stable IDs; never repair it silently."""
    stored = vector_store.get(include=["documents", "metadatas"])
    if any(len(stored[key]) != len(expected) for key in ("ids", "documents", "metadatas")):
        raise RuntimeError(REBUILD_MESSAGE)
    documents = [Document(page_content=content, metadata=metadata or {})
                 for content, metadata in zip(stored["documents"], stored["metadatas"])]
    verify_policy_documents(documents, expected)
    for stored_id, document in zip(stored["ids"], documents):
        if stored_id != document.metadata["content_sha256"]:
            raise RuntimeError(REBUILD_MESSAGE)


def open_policy_store(embeddings):
    """Open only the prepared collection and validate it before any agent call."""
    from chromadb.errors import NotFoundError
    from langchain_chroma import Chroma

    expected = policy_documents()
    try:
        store = Chroma(
            collection_name=collection_name(expected),
            persist_directory=str(DATABASE_PATH), embedding_function=embeddings,
            create_collection_if_not_exists=False,
        )
    except NotFoundError as error:
        raise RuntimeError(REBUILD_MESSAGE) from error
    verify_policy_index(store, expected)
    return store
