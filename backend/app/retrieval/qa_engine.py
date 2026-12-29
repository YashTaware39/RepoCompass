from typing import AsyncIterator, Optional

from app.llm_client import generate_answer, stream_answer
from app.models.schemas import ChatMessage, Citation, QueryResponse
from app.retrieval.hybrid_search import RetrievedChunk, hybrid_search

SYSTEM_PROMPT = """You are a senior software architect helping an engineer onboard onto a codebase.
Answer the user's question using ONLY the provided code context and prior conversation history.
Rules:
1. Cite every technical claim with exact file paths and line ranges in the format `[file_path:start_line-end_line]`.
2. If the provided context does not contain enough information to answer, clearly state what is missing instead of guessing.
3. When explaining a multi-step flow, architecture, or request lifecycle, include a concise ```mermaid diagram (flowchart or sequenceDiagram) to visualize it.
4. Keep explanations clear, structured, and directly grounded in the code."""

REWRITE_SYSTEM_PROMPT = """You rewrite follow-up codebase questions into standalone search queries.
Given recent conversation history and a follow-up question, output ONLY a single concise standalone search query that resolves pronouns/references (like "it", "that function", "the previous file") using the conversation context.
Do not answer the question. Output only the rewritten query."""


def rewrite_query_with_history(question: str, history: list[ChatMessage]) -> str:
    """Condense a follow-up question into a standalone query for retrieval."""
    recent = [m for m in history[-6:] if m.content.strip()]
    if not recent:
        return question

    history_text = "\n".join(
        f"{m.role.upper()}: {m.content[:600]}" for m in recent
    )
    prompt = f"Conversation history:\n{history_text}\n\nFollow-up question: {question}"
    try:
        rewritten = generate_answer(REWRITE_SYSTEM_PROMPT, prompt).strip()
        return rewritten if rewritten else question
    except Exception:
        return question


def _build_context_prompt(
    question: str,
    chunks: list[RetrievedChunk],
    history: Optional[list[ChatMessage]] = None,
) -> str:
    blocks = []
    for idx, c in enumerate(chunks, start=1):
        sym = f" | Symbol: {c.symbol_name}" if c.symbol_name else ""
        blocks.append(
            f"### Snippet {idx}: `{c.file_path}:{c.start_line}-{c.end_line}`{sym}\n"
            f"```{c.language}\n{c.content}\n```"
        )
    context_text = "\n\n".join(blocks)

    history_section = ""
    if history:
        recent = [m for m in history[-6:] if m.content.strip()]
        if recent:
            formatted = "\n".join(
                f"**{m.role.capitalize()}:** {m.content[:800]}" for m in recent
            )
            history_section = f"## Recent Conversation\n\n{formatted}\n\n"

    return (
        f"## Retrieved Code Context\n\n{context_text}\n\n"
        f"{history_section}"
        f"## Current Question\n{question}"
    )


def _to_citations(chunks: list[RetrievedChunk]) -> list[Citation]:
    return [
        Citation(
            file_path=c.file_path,
            start_line=c.start_line,
            end_line=c.end_line,
            symbol_name=c.symbol_name,
            snippet=c.content,
        )
        for c in chunks
    ]


def answer_question(
    repo_id: str,
    question: str,
    owner_id: str,
    top_k: int = 6,
    history: Optional[list[ChatMessage]] = None,
) -> QueryResponse:
    history_list = history or []
    search_query = rewrite_query_with_history(question, history_list)
    chunks = hybrid_search(repo_id=repo_id, query=search_query, owner_id=owner_id, top_k=top_k)
    if not chunks:
        return QueryResponse(
            answer="No relevant code snippets were found in the indexed repository.",
            citations=[],
            retrieved_count=0,
            rewritten_query=search_query if search_query != question else None,
        )
    user_prompt = _build_context_prompt(question, chunks, history_list)
    answer = generate_answer(SYSTEM_PROMPT, user_prompt)
    return QueryResponse(
        answer=answer,
        citations=_to_citations(chunks),
        retrieved_count=len(chunks),
        rewritten_query=search_query if search_query != question else None,
    )


async def stream_question(
    repo_id: str,
    question: str,
    owner_id: str,
    top_k: int = 6,
    history: Optional[list[ChatMessage]] = None,
) -> tuple[list[Citation], Optional[str], AsyncIterator[str]]:
    history_list = history or []
    search_query = rewrite_query_with_history(question, history_list)
    rewritten = search_query if search_query != question else None

    chunks = hybrid_search(repo_id=repo_id, query=search_query, owner_id=owner_id, top_k=top_k)
    citations = _to_citations(chunks)
    if not chunks:
        async def _empty():
            yield "No relevant code snippets were found in the indexed repository."
        return citations, rewritten, _empty()

    user_prompt = _build_context_prompt(question, chunks, history_list)
    return citations, rewritten, stream_answer(SYSTEM_PROMPT, user_prompt)
