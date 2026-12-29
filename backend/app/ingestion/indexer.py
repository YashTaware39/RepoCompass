import hashlib
import json
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
    VectorParams,
)

from app.config import settings
from app.ingestion.ast_chunker import CodeChunk, chunk_file
from app.ingestion.repo_loader import (
    clone_or_update_repo,
    get_changed_files,
    is_supported_file,
    list_repo_files,
)
from app.llm_client import current_embed_signature, embed_texts
from app.models.schemas import IngestResponse, RepoInfo

_qdrant_client: Optional[QdrantClient] = None

ProgressCallback = Callable[[dict], None]


class IngestCancelledError(Exception):
    """Raised when an in-progress repository ingestion is canceled by the client."""


def _check_cancelled(cancel_event: Optional[threading.Event]) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise IngestCancelledError("Indexing canceled by user.")

# Pack up to Gemini's 100-item API limit and ~250k chars (~60k tokens/batch)
# so an entire repo embeds in just 1–3 API calls instead of 13+.
INDEX_EMBED_BATCH_SIZE = 100
INDEX_MAX_BATCH_CHARS = 250_000


def get_qdrant() -> QdrantClient:
    global _qdrant_client
    if _qdrant_client is None:
        _qdrant_client = QdrantClient(path=str(settings.resolved_qdrant_path()))
    return _qdrant_client


def _meta_file() -> Path:
    return settings.resolved_data_dir() / "repos_meta.json"


def _meta_key(owner_id: str, repo_id: str) -> str:
    return f"{owner_id}:{repo_id}"


def user_repos_dir(owner_id: str) -> Path:
    p = (settings.resolved_repos_dir() / owner_id).resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def load_all_repos_meta() -> dict[str, dict]:
    path = _meta_file()
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_repo_meta(owner_id: str, repo_id: str, meta: dict) -> None:
    all_meta = load_all_repos_meta()
    all_meta[_meta_key(owner_id, repo_id)] = {**meta, "owner_id": owner_id}
    _meta_file().write_text(json.dumps(all_meta, indent=2), encoding="utf-8")


def list_indexed_repos(owner_id: str) -> list[RepoInfo]:
    all_meta = load_all_repos_meta()
    results: list[RepoInfo] = []
    for meta in all_meta.values():
        if meta.get("owner_id") == owner_id:
            clean = {k: v for k, v in meta.items() if k != "owner_id"}
            results.append(RepoInfo(**clean))
    return results


def collection_name(repo_id: str, owner_id: str) -> str:
    short_uid = hashlib.sha1(owner_id.encode("utf-8")).hexdigest()[:12]
    return f"u_{short_uid}__{repo_id}"


def _format_chunk_for_embedding(chunk: CodeChunk) -> str:
    header = f"File: {chunk.file_path} (lines {chunk.start_line}-{chunk.end_line})"
    if chunk.symbol_name:
        header += f" | Symbol: {chunk.symbol_name}"
    body = chunk.content
    if len(body) > 2500:
        body = body[:2500]
    return f"{header}\n{body}"


def _format_payload_for_hash(payload: dict) -> str:
    header = f"File: {payload.get('file_path', '')} (lines {payload.get('start_line', 0)}-{payload.get('end_line', 0)})"
    sym = payload.get("symbol_name")
    if sym:
        header += f" | Symbol: {sym}"
    body = payload.get("content", "")
    if len(body) > 2500:
        body = body[:2500]
    return f"{header}\n{body}"


def _hash_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", errors="replace")).hexdigest()[:16]


def _chunk_point_id(chunk: CodeChunk) -> str:
    return str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"{chunk.file_path}:{chunk.start_line}:{chunk.end_line}",
        )
    )


def _chunk_file_worker(args: tuple[Path, Path]) -> tuple[list[CodeChunk], int, int]:
    fpath, local_path = args
    rel_path = fpath.relative_to(local_path).as_posix()
    text = fpath.read_text(encoding="utf-8", errors="replace")
    all_lines = text.splitlines()
    nonempty = sum(1 for line in all_lines if line.strip())
    chunks = chunk_file(rel_path, text)
    if not chunks:
        return [], nonempty, 0
    covered: set[int] = set()
    for c in chunks:
        for ln in range(c.start_line, c.end_line + 1):
            covered.add(ln)
    covered_nonempty = sum(1 for idx, line in enumerate(all_lines, 1) if line.strip() and idx in covered)
    return chunks, nonempty, covered_nonempty


def _chunk_files_parallel(
    files: list[Path],
    local_path: Path,
    cancel_event: Optional[threading.Event] = None,
) -> tuple[list[CodeChunk], float]:
    """Read and chunk repository files concurrently, returning (chunks, coverage_pct)."""
    if not files:
        return [], 100.0

    all_chunks: list[CodeChunk] = []
    total_nonempty = 0
    total_covered = 0

    max_workers = min(8, max(2, os.cpu_count() or 4), len(files))
    tasks = [(fpath, local_path) for fpath in files]

    if len(files) <= 4:
        for task in tasks:
            _check_cancelled(cancel_event)
            cs, ne, cov = _chunk_file_worker(task)
            all_chunks.extend(cs)
            total_nonempty += ne
            total_covered += cov
    else:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            for cs, ne, cov in pool.map(_chunk_file_worker, tasks):
                _check_cancelled(cancel_event)
                all_chunks.extend(cs)
                total_nonempty += ne
                total_covered += cov

    coverage_pct = round((total_covered / total_nonempty) * 100.0, 1) if total_nonempty else 100.0
    return all_chunks, coverage_pct


def _load_existing_vectors(client: QdrantClient, col_name: str) -> tuple[dict[str, list[float]], set[str]]:
    """
    Scroll existing points in Qdrant to build:
      - content_hash -> vector map (for instant reuse without re-embedding)
      - set of all existing point IDs (for stale-point cleanup)
    """
    if not client.collection_exists(col_name):
        return {}, set()

    hash_to_vec: dict[str, list[float]] = {}
    existing_ids: set[str] = set()
    offset = None

    while True:
        points, offset = client.scroll(
            collection_name=col_name,
            limit=500,
            offset=offset,
            with_payload=True,
            with_vectors=True,
        )
        for p in points:
            pid = str(p.id)
            existing_ids.add(pid)
            vec = p.vector
            if not isinstance(vec, list) or not vec:
                continue
            payload = p.payload or {}
            chash = payload.get("content_hash") or _hash_text(_format_payload_for_hash(payload))
            hash_to_vec[chash] = vec
        if offset is None:
            break

    return hash_to_vec, existing_ids


def _pack_chunk_batches(items: list[tuple[CodeChunk, str, str]]) -> list[list[tuple[CodeChunk, str, str]]]:
    batches: list[list[tuple[CodeChunk, str, str]]] = []
    cur: list[tuple[CodeChunk, str, str]] = []
    cur_chars = 0
    for item in items:
        tlen = len(item[1])
        if cur and (len(cur) >= INDEX_EMBED_BATCH_SIZE or cur_chars + tlen > INDEX_MAX_BATCH_CHARS):
            batches.append(cur)
            cur = []
            cur_chars = 0
        cur.append(item)
        cur_chars += tlen
    if cur:
        batches.append(cur)
    return batches


def _build_point(chunk: CodeChunk, chash: str, vec: list[float]) -> PointStruct:
    return PointStruct(
        id=_chunk_point_id(chunk),
        vector=vec,
        payload={
            "file_path": chunk.file_path,
            "start_line": chunk.start_line,
            "end_line": chunk.end_line,
            "symbol_name": chunk.symbol_name,
            "language": chunk.language,
            "content": chunk.content,
            "content_hash": chash,
        },
    )


def _upsert_chunks_with_cache(
    client: QdrantClient,
    col_name: str,
    chunks: list[CodeChunk],
    allow_reuse: bool = True,
    prune_stale: bool = False,
    progress: Optional[ProgressCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> tuple[int, int, float]:
    """
    Embed and upsert chunks with content-hash vector reuse and checkpointed upserts.
    If an API rate-limit or failure happens mid-way, already-embedded batches stay
    safely stored in Qdrant so retrying immediately resumes instead of starting over.

    Returns:
        (chunks_reused, chunks_embedded, embed_ms)
    """
    if not chunks:
        return 0, 0, 0.0

    def _emit(event: dict) -> None:
        if progress:
            progress(event)

    cached_vectors, existing_ids = _load_existing_vectors(client, col_name) if allow_reuse else ({}, set())

    to_embed: list[tuple[CodeChunk, str, str]] = []
    reused_points: list[PointStruct] = []
    active_ids: set[str] = set()

    for chunk in chunks:
        embed_text = _format_chunk_for_embedding(chunk)
        chash = _hash_text(embed_text)
        active_ids.add(_chunk_point_id(chunk))
        cached = cached_vectors.get(chash)
        if cached is not None:
            reused_points.append(_build_point(chunk, chash, cached))
        else:
            to_embed.append((chunk, embed_text, chash))

    # Upsert reused points only if any IDs shifted (e.g., line numbers moved)
    reused_count = len(reused_points)
    if reused_points:
        for i in range(0, len(reused_points), 100):
            client.upsert(collection_name=col_name, points=reused_points[i:i + 100])

    embedded_count = 0
    embed_t0 = time.perf_counter()

    if to_embed:
        batches = _pack_chunk_batches(to_embed)
        total_to_embed = len(to_embed)

        for b_idx, batch in enumerate(batches, start=1):
            _check_cancelled(cancel_event)
            batch_texts = [item[1] for item in batch]

            def _on_retry(attempt: int, max_attempts: int, wait_s: float) -> None:
                _check_cancelled(cancel_event)
                _emit({
                    "type": "progress",
                    "stage": "retrying",
                    "message": f"Rate limit hit (attempt {attempt}/{max_attempts}) — retrying in {wait_s:.0f}s...",
                    "done": embedded_count + reused_count,
                    "total": len(chunks),
                })

            _emit({
                "type": "progress",
                "stage": "embedding",
                "message": (
                    f"Embedding batch {b_idx}/{len(batches)} "
                    f"({embedded_count}/{total_to_embed} new, {reused_count} cached)..."
                ),
                "done": embedded_count + reused_count,
                "total": len(chunks),
            })

            try:
                vectors = embed_texts(batch_texts, on_retry=_on_retry)
            except TypeError:
                vectors = embed_texts(batch_texts)

            if not vectors:
                continue

            if not client.collection_exists(col_name):
                client.create_collection(
                    collection_name=col_name,
                    vectors_config=VectorParams(size=len(vectors[0]), distance=Distance.COSINE),
                )

            points = [
                _build_point(chunk, chash, vec)
                for (chunk, _text, chash), vec in zip(batch, vectors)
            ]
            _check_cancelled(cancel_event)
            client.upsert(collection_name=col_name, points=points)
            embedded_count += len(points)

    embed_ms = round((time.perf_counter() - embed_t0) * 1000.0, 1)

    if prune_stale and existing_ids and client.collection_exists(col_name):
        stale_ids = list(existing_ids - active_ids)
        if stale_ids:
            client.delete(collection_name=col_name, points_selector=stale_ids)

    return reused_count, embedded_count, embed_ms


def _delete_file_chunks(client: QdrantClient, col_name: str, file_path: str) -> None:
    if not client.collection_exists(col_name):
        return
    client.delete(
        collection_name=col_name,
        points_selector=Filter(
            must=[FieldCondition(key="file_path", match=MatchValue(value=file_path))]
        ),
    )


def ingest_repository(
    repo_url: str,
    owner_id: str,
    branch: Optional[str] = None,
    force_reindex: bool = False,
    progress: Optional[ProgressCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> IngestResponse:
    """Clone/update a GitHub repo, chunk files in parallel, and index into Qdrant."""
    def _emit(event: dict) -> None:
        if progress:
            progress(event)

    _check_cancelled(cancel_event)
    _emit({"type": "progress", "stage": "cloning", "message": "Fetching repository..."})
    repos_dir = user_repos_dir(owner_id)
    repo_id, local_path, curr_sha, prev_sha = clone_or_update_repo(repo_url, repos_dir, branch)
    _check_cancelled(cancel_event)
    col_name = collection_name(repo_id, owner_id)
    client = get_qdrant()
    embed_sig = current_embed_signature()

    all_meta = load_all_repos_meta()
    existing_meta = all_meta.get(_meta_key(owner_id, repo_id))
    same_embed_model = (
        existing_meta is None
        or existing_meta.get("embed_model") in (None, embed_sig)
    )

    # Skip if already indexed at exact same commit and embedding model
    if (
        not force_reindex
        and existing_meta
        and existing_meta.get("commit_sha") == curr_sha
        and same_embed_model
        and client.collection_exists(col_name)
    ):
        return IngestResponse(
            repo_id=repo_id,
            repo_url=repo_url,
            commit_sha=curr_sha,
            files_indexed=existing_meta["files_indexed"],
            chunks_indexed=existing_meta["chunks_indexed"],
            status="already_up_to_date",
            incremental=False,
            chunk_ms=existing_meta.get("chunk_ms") or 0.0,
            embed_ms=0.0,
            chunks_reused=existing_meta["chunks_indexed"],
            chunks_embedded=0,
            coverage_pct=existing_meta.get("coverage_pct") or 100.0,
        )

    # Incremental update if repo was previously indexed and commit changed
    if (
        not force_reindex
        and prev_sha
        and existing_meta
        and existing_meta.get("commit_sha") == prev_sha
        and same_embed_model
        and client.collection_exists(col_name)
    ):
        try:
            upsert_rel_paths, deleted_rel_paths = get_changed_files(local_path, prev_sha, curr_sha)
        except Exception:
            upsert_rel_paths, deleted_rel_paths = None, None  # Fallback to full index below

        if upsert_rel_paths is not None and deleted_rel_paths is not None:
            for rel in deleted_rel_paths:
                _delete_file_chunks(client, col_name, rel)

            changed_files: list[Path] = []
            for rel in upsert_rel_paths:
                _delete_file_chunks(client, col_name, rel)
                full_path = local_path / rel
                if full_path.is_file() and is_supported_file(full_path):
                    changed_files.append(full_path)

            chunk_t0 = time.perf_counter()
            new_chunks, coverage_pct = _chunk_files_parallel(changed_files, local_path, cancel_event=cancel_event)
            chunk_ms = round((time.perf_counter() - chunk_t0) * 1000.0, 1)

            _emit({
                "type": "progress",
                "stage": "chunking",
                "message": f"Chunked {len(changed_files)} changed files → {len(new_chunks)} chunks in {chunk_ms}ms",
            })

            reused, embedded, embed_ms = _upsert_chunks_with_cache(
                client,
                col_name,
                new_chunks,
                allow_reuse=True,
                prune_stale=False,
                progress=progress,
                cancel_event=cancel_event,
            )
            total_chunks = client.count(col_name).count
            total_files = len(list_repo_files(local_path))

            save_repo_meta(
                owner_id,
                repo_id,
                {
                    "repo_id": repo_id,
                    "repo_url": repo_url,
                    "commit_sha": curr_sha,
                    "files_indexed": total_files,
                    "chunks_indexed": total_chunks,
                    "indexed_at": datetime.now(timezone.utc).isoformat(),
                    "embed_model": embed_sig,
                    "chunk_ms": chunk_ms,
                    "coverage_pct": coverage_pct,
                },
            )
            return IngestResponse(
                repo_id=repo_id,
                repo_url=repo_url,
                commit_sha=curr_sha,
                files_indexed=len(changed_files),
                chunks_indexed=len(new_chunks),
                status="incremental_update_complete",
                incremental=True,
                chunk_ms=chunk_ms,
                embed_ms=embed_ms,
                chunks_reused=reused,
                chunks_embedded=embedded,
                coverage_pct=coverage_pct,
            )

    # Full index (reuses existing vectors for identical chunks so retries & re-indexes are fast!)
    if not same_embed_model and client.collection_exists(col_name):
        client.delete_collection(col_name)

    files = list_repo_files(local_path)
    _emit({
        "type": "progress",
        "stage": "chunking",
        "message": f"Chunking {len(files)} files...",
    })
    chunk_t0 = time.perf_counter()
    all_chunks, coverage_pct = _chunk_files_parallel(files, local_path, cancel_event=cancel_event)
    chunk_ms = round((time.perf_counter() - chunk_t0) * 1000.0, 1)

    _emit({
        "type": "progress",
        "stage": "chunking",
        "message": f"Chunked {len(files)} files → {len(all_chunks)} chunks ({coverage_pct}% coverage) in {chunk_ms}ms",
        "done": 0,
        "total": len(all_chunks),
    })

    reused, embedded, embed_ms = _upsert_chunks_with_cache(
        client,
        col_name,
        all_chunks,
        allow_reuse=same_embed_model,
        prune_stale=True,
        progress=progress,
        cancel_event=cancel_event,
    )

    save_repo_meta(
        owner_id,
        repo_id,
        {
            "repo_id": repo_id,
            "repo_url": repo_url,
            "commit_sha": curr_sha,
            "files_indexed": len(files),
            "chunks_indexed": len(all_chunks),
            "indexed_at": datetime.now(timezone.utc).isoformat(),
            "embed_model": embed_sig,
            "chunk_ms": chunk_ms,
            "coverage_pct": coverage_pct,
        },
    )

    return IngestResponse(
        repo_id=repo_id,
        repo_url=repo_url,
        commit_sha=curr_sha,
        files_indexed=len(files),
        chunks_indexed=len(all_chunks),
        status="indexed",
        incremental=False,
        chunk_ms=chunk_ms,
        embed_ms=embed_ms,
        chunks_reused=reused,
        chunks_embedded=embedded,
        coverage_pct=coverage_pct,
    )
