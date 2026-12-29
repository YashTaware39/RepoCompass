import re
import time
from typing import AsyncIterator, Callable, Optional
import httpx
from google import genai
from openai import OpenAI

from app.config import settings

# Gemini embed_content supports up to 100 items per request.
# Packing up to ~250k chars cuts API calls dramatically and stays within RPM limits.
GEMINI_EMBED_BATCH_SIZE = 100
GEMINI_EMBED_MAX_BATCH_CHARS = 250_000
GEMINI_EMBED_PAUSE_SECONDS = 0.25
GEMINI_EMBED_MAX_RETRIES = 6

OPENAI_EMBED_BATCH_SIZE = 100

_gemini_client_cache: dict[str, genai.Client] = {}
_openai_client_cache: dict[str, OpenAI] = {}
_fastembed_model_cache: dict[str, object] = {}

RetryCallback = Callable[[int, int, float], None]


def _get_fastembed_model():
    model_name = settings.fastembed_model
    model = _fastembed_model_cache.get(model_name)
    if model is None:
        from fastembed import TextEmbedding

        model = TextEmbedding(model_name=model_name)
        _fastembed_model_cache[model_name] = model
    return model


def _get_gemini_client() -> genai.Client:
    key = settings.gemini_api_key
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not set in backend/.env")
    client = _gemini_client_cache.get(key)
    if client is None:
        client = genai.Client(api_key=key)
        _gemini_client_cache[key] = client
    return client


def _get_openai_client() -> OpenAI:
    key = settings.openai_api_key
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not set in backend/.env")
    client = _openai_client_cache.get(key)
    if client is None:
        client = OpenAI(api_key=key)
        _openai_client_cache[key] = client
    return client


def current_embed_signature() -> str:
    """Identifier tying cached vectors to the active embedding provider + model."""
    provider = settings.embedding_provider.lower()
    if provider == "fastembed":
        return f"fastembed:{settings.fastembed_model}"
    if provider == "gemini":
        return f"gemini:{settings.gemini_embed_model}"
    if provider == "openai":
        return f"openai:{settings.openai_embed_model}"
    if provider == "ollama":
        return f"ollama:{settings.ollama_embed_model}"
    return f"{provider}:unknown"


def _pack_batches(texts: list[str], max_items: int, max_chars: int) -> list[list[str]]:
    batches: list[list[str]] = []
    cur: list[str] = []
    cur_chars = 0
    for text in texts:
        tlen = len(text)
        if cur and (len(cur) >= max_items or cur_chars + tlen > max_chars):
            batches.append(cur)
            cur = []
            cur_chars = 0
        cur.append(text)
        cur_chars += tlen
    if cur:
        batches.append(cur)
    return batches


def _extract_retry_delay(err_msg: str, attempt: int) -> float:
    """Parse server retry hint (e.g., 'Please retry in 24.5s') or use exponential backoff."""
    match = re.search(r"retry\s+in\s+([\d.]+)s", err_msg, re.IGNORECASE)
    if match:
        return min(float(match.group(1)) + 1.0, 90.0)
    return min(2.0 ** (attempt + 1) * 2.0, 60.0)


def _embed_gemini_batch(
    client: genai.Client,
    batch: list[str],
    on_retry: Optional[RetryCallback] = None,
) -> list[list[float]]:
    for attempt in range(GEMINI_EMBED_MAX_RETRIES):
        try:
            resp = client.models.embed_content(
                model=settings.gemini_embed_model,
                contents=batch,
            )
            return [list(emb.values) for emb in resp.embeddings]
        except Exception as exc:
            msg = str(exc)
            is_rate_limit = (
                "429" in msg
                or "RESOURCE_EXHAUSTED" in msg
                or "quota" in msg.lower()
                or "rate" in msg.lower()
            )
            if is_rate_limit and attempt < GEMINI_EMBED_MAX_RETRIES - 1:
                wait_s = _extract_retry_delay(msg, attempt)
                print(
                    f"[embed] Gemini rate limit hit (attempt {attempt + 1}/{GEMINI_EMBED_MAX_RETRIES}); "
                    f"retrying in {wait_s:.1f}s..."
                )
                if on_retry:
                    on_retry(attempt + 1, GEMINI_EMBED_MAX_RETRIES, wait_s)
                time.sleep(wait_s)
                continue
            raise
    return []


def embed_texts(
    texts: list[str],
    on_retry: Optional[RetryCallback] = None,
) -> list[list[float]]:
    """Generate embeddings using the configured provider."""
    if not texts:
        return []

    provider = settings.embedding_provider.lower()

    if provider == "fastembed":
        model = _get_fastembed_model()
        return [vec.tolist() for vec in model.embed(texts, batch_size=64)]

    if provider == "gemini":
        client = _get_gemini_client()
        vectors: list[list[float]] = []
        batches = _pack_batches(texts, GEMINI_EMBED_BATCH_SIZE, GEMINI_EMBED_MAX_BATCH_CHARS)
        for b_idx, batch in enumerate(batches):
            vectors.extend(_embed_gemini_batch(client, batch, on_retry=on_retry))
            if b_idx < len(batches) - 1:
                time.sleep(GEMINI_EMBED_PAUSE_SECONDS)
        return vectors

    if provider == "openai":
        client = _get_openai_client()
        vectors = []
        for i in range(0, len(texts), OPENAI_EMBED_BATCH_SIZE):
            batch = texts[i:i + OPENAI_EMBED_BATCH_SIZE]
            resp = client.embeddings.create(model=settings.openai_embed_model, input=batch)
            vectors.extend([item.embedding for item in resp.data])
        return vectors

    if provider == "ollama":
        vectors = []
        base_url = settings.ollama_base_url.rstrip("/")
        with httpx.Client(timeout=120.0) as client:
            # Prefer Ollama's batch /api/embed endpoint for much faster embedding
            try:
                batches = _pack_batches(texts, 32, 60_000)
                for batch in batches:
                    resp = client.post(
                        f"{base_url}/api/embed",
                        json={"model": settings.ollama_embed_model, "input": batch},
                    )
                    if resp.status_code == 404:
                        raise FileNotFoundError("fallback to /api/embeddings")
                    resp.raise_for_status()
                    vectors.extend(resp.json()["embeddings"])
                return vectors
            except FileNotFoundError:
                vectors = []
                for text in texts:
                    resp = client.post(
                        f"{base_url}/api/embeddings",
                        json={"model": settings.ollama_embed_model, "prompt": text},
                    )
                    resp.raise_for_status()
                    vectors.append(resp.json()["embedding"])
                return vectors

    raise ValueError(f"Unsupported EMBEDDING_PROVIDER: {settings.embedding_provider}")


def generate_answer(system_prompt: str, user_prompt: str) -> str:
    """Generate a complete LLM response."""
    provider = settings.llm_provider.lower()

    if provider == "gemini":
        client = _get_gemini_client()
        resp = client.models.generate_content(
            model=settings.gemini_llm_model,
            contents=user_prompt,
            config={"system_instruction": system_prompt, "temperature": 0.2},
        )
        return resp.text or ""

    if provider == "openai":
        client = _get_openai_client()
        resp = client.chat.completions.create(
            model=settings.openai_llm_model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.2,
        )
        return resp.choices[0].message.content or ""

    if provider == "ollama":
        with httpx.Client(timeout=120.0) as client:
            resp = client.post(
                f"{settings.ollama_base_url.rstrip('/')}/api/chat",
                json={
                    "model": settings.ollama_llm_model,
                    "stream": False,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                },
            )
            resp.raise_for_status()
            return resp.json()["message"]["content"]

    raise ValueError(f"Unsupported LLM_PROVIDER: {settings.llm_provider}")


async def stream_answer(system_prompt: str, user_prompt: str) -> AsyncIterator[str]:
    """Stream LLM tokens as text chunks."""
    provider = settings.llm_provider.lower()

    if provider == "gemini":
        client = _get_gemini_client()
        for chunk in client.models.generate_content_stream(
            model=settings.gemini_llm_model,
            contents=user_prompt,
            config={"system_instruction": system_prompt, "temperature": 0.2},
        ):
            if chunk.text:
                yield chunk.text
        return

    if provider == "openai":
        client = _get_openai_client()
        stream = client.chat.completions.create(
            model=settings.openai_llm_model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.2,
            stream=True,
        )
        for chunk in stream:
            delta = chunk.choices[0].delta.content
            if delta:
                yield delta
        return

    # Fallback for ollama: yield full answer
    yield generate_answer(system_prompt, user_prompt)
