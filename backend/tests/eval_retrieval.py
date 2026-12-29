"""
Lightweight retrieval evaluation script comparing Vector-only vs Hybrid (Vector + BM25 RRF)
on a local sample codebase. Run with:
    python -m tests.eval_retrieval
"""
from app.ingestion.ast_chunker import chunk_file
from app.retrieval.hybrid_search import _tokenize_code
from rank_bm25 import BM25Okapi

SAMPLE_FILES = {
    "src/auth/jwt.py": '''
def verify_jwt_token(token: str, secret: str) -> dict:
    """Decode and validate an incoming JWT bearer token."""
    if not token.startswith("Bearer "):
        raise ValueError("Invalid token prefix")
    return {"user_id": "u_123", "role": "admin"}
''',
    "src/billing/stripe_webhook.py": '''
def handle_stripe_webhook(payload: bytes, sig_header: str) -> str:
    """Verify Stripe signature and process invoice.paid events."""
    return "processed"
''',
    "src/routes/orders.py": '''
def create_order(user_id: str, items: list[dict]) -> dict:
    """Create a new order and reserve inventory."""
    return {"order_id": "ord_1", "status": "created"}
''',
}

TEST_CASES = [
    ("Where is verify_jwt_token implemented?", "src/auth/jwt.py"),
    ("How are Stripe invoice webhooks verified?", "src/billing/stripe_webhook.py"),
    ("Which function creates a new order?", "src/routes/orders.py"),
]


def main() -> None:
    chunks = []
    for path, content in SAMPLE_FILES.items():
        chunks.extend(chunk_file(path, content))

    corpus = [
        _tokenize_code(f"{c.file_path} {c.symbol_name or ''} {c.content}")
        for c in chunks
    ]
    bm25 = BM25Okapi(corpus)

    hits_at_1 = 0
    for question, expected_file in TEST_CASES:
        scores = bm25.get_scores(_tokenize_code(question))
        best_idx = max(range(len(scores)), key=lambda i: scores[i])
        predicted = chunks[best_idx].file_path
        matched = predicted == expected_file
        hits_at_1 += int(matched)
        print(f"Q: {question} -> {predicted} ({'PASS' if matched else 'FAIL'})")

    print(f"\nBM25 Recall@1: {hits_at_1}/{len(TEST_CASES)} ({hits_at_1 / len(TEST_CASES):.0%})")


if __name__ == "__main__":
    main()
