import re
from dataclasses import dataclass
from typing import Optional

from rank_bm25 import BM25Okapi

from app.ingestion.indexer import collection_name, get_qdrant
from app.llm_client import embed_texts


@dataclass
class RetrievedChunk:
    file_path: str
    start_line: int
    end_line: int
    symbol_name: Optional[str]
    language: str
    content: str
    score: float


def _tokenize_code(text: str) -> list[str]:
    """Split identifiers (camelCase, snake_case, punctuation) for BM25."""
    tokens = re.findall(r"[A-Za-z0-9_]+", text)
    expanded: list[str] = []
    for tok in tokens:
        expanded.append(tok.lower())
        # Split camelCase tokens as well
        sub = re.sub(r"([a-z])([A-Z])", r"\1 \2", tok).lower().split()
        if len(sub) > 1:
            expanded.extend(sub)
    return expanded


def _chunk_key(payload: dict) -> str:
    return f"{payload['file_path']}:{payload['start_line']}-{payload['end_line']}"


def hybrid_search(
    repo_id: str,
    query: str,
    owner_id: str,
    top_k: int = 6,
) -> list[RetrievedChunk]:
    """
    Combine Qdrant dense vector search with BM25 lexical search using
    Reciprocal Rank Fusion (RRF).
    """
    client = get_qdrant()
    col_name = collection_name(repo_id, owner_id)
    if not client.collection_exists(col_name):
        raise ValueError(f"Repository '{repo_id}' is not indexed yet.")

    # 1. Dense vector search
    query_vec = embed_texts([query])[0]
    vec_hits = client.query_points(
        collection_name=col_name,
        query=query_vec,
        limit=max(top_k * 3, 15),
    ).points

    # 2. Fetch payloads for BM25 lexical search
    all_points, _ = client.scroll(
        collection_name=col_name,
        limit=5000,
        with_payload=True,
        with_vectors=False,
    )

    payload_by_key: dict[str, dict] = {}
    rrf_scores: dict[str, float] = {}
    k_rrf = 60.0

    for rank, point in enumerate(vec_hits, start=1):
        payload = point.payload or {}
        key = _chunk_key(payload)
        payload_by_key[key] = payload
        rrf_scores[key] = rrf_scores.get(key, 0.0) + 1.0 / (k_rrf + rank)

    if all_points:
        corpus_payloads = [p.payload or {} for p in all_points]
        tokenized_corpus = [
            _tokenize_code(
                f"{p.get('file_path', '')} {p.get('symbol_name', '')} {p.get('content', '')}"
            )
            for p in corpus_payloads
        ]
        bm25 = BM25Okapi(tokenized_corpus)
        query_tokens = _tokenize_code(query)
        bm25_scores = bm25.get_scores(query_tokens)

        ranked_bm25 = sorted(
            zip(corpus_payloads, bm25_scores),
            key=lambda x: x[1],
            reverse=True,
        )[: max(top_k * 3, 15)]

        for rank, (payload, score) in enumerate(ranked_bm25, start=1):
            if score <= 0:
                continue
            key = _chunk_key(payload)
            payload_by_key[key] = payload
            rrf_scores[key] = rrf_scores.get(key, 0.0) + 1.0 / (k_rrf + rank)

    sorted_keys = sorted(rrf_scores.keys(), key=lambda k: rrf_scores[k], reverse=True)[:top_k]

    results: list[RetrievedChunk] = []
    for key in sorted_keys:
        p = payload_by_key[key]
        results.append(
            RetrievedChunk(
                file_path=p["file_path"],
                start_line=int(p["start_line"]),
                end_line=int(p["end_line"]),
                symbol_name=p.get("symbol_name"),
                language=p.get("language", "text"),
                content=p["content"],
                score=round(rrf_scores[key], 5),
            )
        )
    return results
