from fastapi.testclient import TestClient

from app.main import app


def _setup_auth(tmp_path, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(settings, "qdrant_path", str(tmp_path / "data" / "qdrant"))
    monkeypatch.setattr(settings, "repos_dir", str(tmp_path / "data" / "repos"))
    monkeypatch.setattr(settings, "jwt_secret", "test-secret-for-unit-tests")


def test_health_endpoint():
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_auth_flow_and_protected_routes(tmp_path, monkeypatch):
    _setup_auth(tmp_path, monkeypatch)
    client = TestClient(app)

    # Unauthenticated access should be blocked
    assert client.get("/api/repos").status_code == 401
    assert client.get("/api/auth/me").status_code == 401

    # Register
    reg = client.post(
        "/api/auth/register",
        json={"name": "Jane Doe", "email": "jane@example.com", "password": "password123"},
    )
    assert reg.status_code == 200
    reg_data = reg.json()
    assert reg_data["user"]["email"] == "jane@example.com"
    assert reg_data["user"]["initials"] == "JD"
    token = reg_data["token"]

    # Duplicate email returns 409
    dup = client.post(
        "/api/auth/register",
        json={"name": "Jane Two", "email": "jane@example.com", "password": "password123"},
    )
    assert dup.status_code == 409

    # Wrong password returns 401
    bad_login = client.post(
        "/api/auth/login",
        json={"email": "jane@example.com", "password": "wrongpassword"},
    )
    assert bad_login.status_code == 401

    # Valid login returns token
    login = client.post(
        "/api/auth/login",
        json={"email": "jane@example.com", "password": "password123"},
    )
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {token}"}

    # /api/auth/me succeeds with token
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["name"] == "Jane Doe"

    # Bad token returns 401
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer invalid.tok.en"}).status_code == 401


def test_ingest_query_and_file_flow(tmp_path, monkeypatch):
    _setup_auth(tmp_path, monkeypatch)

    # Create a tiny local repo to ingest
    repo_dir = tmp_path / "sample_repo"
    repo_dir.mkdir()
    (repo_dir / "auth.py").write_text(
        'def verify_jwt(token: str) -> bool:\n    return token.startswith("Bearer ")\n',
        encoding="utf-8",
    )

    # Reset cached Qdrant client so it uses tmp_path
    import app.ingestion.indexer as indexer_mod
    indexer_mod._qdrant_client = None

    # Mock clone_or_update_repo to copy our local sample repo
    import shutil
    def fake_clone(repo_url, repos_dir, branch=None):
        dest = repos_dir / "owner__sample"
        if not dest.exists():
            shutil.copytree(repo_dir, dest)
        return "owner__sample", dest, "abc1234", None

    monkeypatch.setattr(indexer_mod, "clone_or_update_repo", fake_clone)

    # Deterministic 4-dim embeddings
    def fake_embed(texts):
        return [[0.1, 0.2, 0.3, 0.4] for _ in texts]

    import app.retrieval.hybrid_search as search_mod
    import app.retrieval.qa_engine as qa_mod
    monkeypatch.setattr(indexer_mod, "embed_texts", fake_embed)
    monkeypatch.setattr(search_mod, "embed_texts", fake_embed)
    monkeypatch.setattr(
        qa_mod,
        "generate_answer",
        lambda sys_p, usr_p: "JWT verification is in [auth.py:1-2].",
    )

    client = TestClient(app)
    auth_resp = client.post(
        "/api/auth/register",
        json={"name": "Test User", "email": "test@example.com", "password": "password123"},
    )
    assert auth_resp.status_code == 200
    headers = {"Authorization": f"Bearer {auth_resp.json()['token']}"}

    # 1. Ingest
    ingest_resp = client.post(
        "/api/ingest",
        json={"repo_url": "https://github.com/owner/sample"},
        headers=headers,
    )
    assert ingest_resp.status_code == 200
    data = ingest_resp.json()
    assert data["repo_id"] == "owner__sample"
    assert data["chunks_indexed"] >= 1

    # 2. List repos
    repos_resp = client.get("/api/repos", headers=headers)
    assert repos_resp.status_code == 200
    assert len(repos_resp.json()) == 1

    # 3. Query
    query_resp = client.post(
        "/api/query",
        json={"repo_id": "owner__sample", "question": "Where is JWT verified?"},
        headers=headers,
    )
    assert query_resp.status_code == 200
    qdata = query_resp.json()
    assert "[auth.py:1-2]" in qdata["answer"]
    assert len(qdata["citations"]) >= 1
    assert qdata["citations"][0]["file_path"] == "auth.py"

    # 4. Follow-up query with chat history (verifies query rewriting & history forwarding)
    captured_prompts = []

    def fake_answer_with_history(sys_p, usr_p):
        captured_prompts.append((sys_p, usr_p))
        if "Follow-up question:" in usr_p:
            return "How does verify_jwt validate Bearer tokens?"
        return "verify_jwt checks the Bearer prefix in [auth.py:1-2]."

    monkeypatch.setattr(qa_mod, "generate_answer", fake_answer_with_history)
    followup_resp = client.post(
        "/api/query",
        json={
            "repo_id": "owner__sample",
            "question": "How does it validate them?",
            "history": [
                {"role": "user", "content": "Where is JWT verified?"},
                {"role": "assistant", "content": "JWT verification is in [auth.py:1-2]."},
            ],
        },
        headers=headers,
    )
    assert followup_resp.status_code == 200
    fdata = followup_resp.json()
    assert fdata["rewritten_query"] == "How does verify_jwt validate Bearer tokens?"
    assert "Recent Conversation" in captured_prompts[-1][1]

    # 5. Force re-index on unchanged repo should reuse cached vectors (0 new embed calls)
    embed_calls = []

    def counting_embed(texts):
        embed_calls.append(len(texts))
        return [[0.1, 0.2, 0.3, 0.4] for _ in texts]

    monkeypatch.setattr(indexer_mod, "embed_texts", counting_embed)
    reindex_resp = client.post(
        "/api/ingest",
        json={"repo_url": "https://github.com/owner/sample", "force_reindex": True},
        headers=headers,
    )
    assert reindex_resp.status_code == 200
    rdata = reindex_resp.json()
    assert rdata["chunks_reused"] >= 1
    assert rdata["chunks_embedded"] == 0
    assert embed_calls == []
    assert rdata["coverage_pct"] == 100.0

    # 6. Fetch file
    file_resp = client.get(
        "/api/file",
        params={"repo_id": "owner__sample", "file_path": "auth.py"},
        headers=headers,
    )
    assert file_resp.status_code == 200
    assert "verify_jwt" in file_resp.json()["content"]

    # 7. Verify strict per-account isolation: a second user cannot see, query, or read user 1's repo
    user2_resp = client.post(
        "/api/auth/register",
        json={"name": "Second User", "email": "second@example.com", "password": "password123"},
    )
    assert user2_resp.status_code == 200
    headers2 = {"Authorization": f"Bearer {user2_resp.json()['token']}"}

    assert client.get("/api/repos", headers=headers2).json() == []
    assert client.post(
        "/api/query",
        json={"repo_id": "owner__sample", "question": "Where is JWT verified?"},
        headers=headers2,
    ).status_code == 404
    assert client.get(
        "/api/file",
        params={"repo_id": "owner__sample", "file_path": "auth.py"},
        headers=headers2,
    ).status_code == 404
