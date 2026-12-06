"""Build the complete-policy Chroma collection without deleting historical data.

Run once before the simulation, and again after editing the contingency manual.
Stable content IDs make repeated builds update the same records, not duplicate
them. A changed manual or embedding model selects a separate collection.
"""

from ai_layer.policy_store import (
    DATABASE_PATH, EMBEDDING_MODEL, collection_name, policy_documents,
    verify_policy_index,
)


def build_database():
    """Index full policies using the same paths and identity as the agent reader."""
    # Keep model construction explicit; merely importing this script is read-only.
    from langchain_huggingface import HuggingFaceEmbeddings
    from langchain_chroma import Chroma

    policies = policy_documents()
    name = collection_name(policies)
    print(f"1. Loaded {len(policies)} distinct, complete policies.")
    print("2. Loading the local embedding model (download needed only if not cached)...")
    embeddings = HuggingFaceEmbeddings(model_name=EMBEDDING_MODEL)
    store = Chroma(collection_name=name, persist_directory=str(DATABASE_PATH),
                   embedding_function=embeddings)
    # Chroma upserts explicit IDs. No delete/reset is used, including on rebuilds.
    store.add_documents(policies, ids=[doc.metadata["content_sha256"] for doc in policies])
    verify_policy_index(store, policies)
    print(f"3. Verified {len(policies)} complete policies in '{name}'.")
    print(f"Database: {DATABASE_PATH}")
    print("Historical collections are unchanged. You can now run 'python main.py --seed 42'.")
    return store


if __name__ == "__main__":
    build_database()
