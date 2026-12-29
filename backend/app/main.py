import asyncio
import json
import threading
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from app.auth import authenticate_user, get_current_user, register_user
from app.config import settings
from app.ingestion.indexer import (
    IngestCancelledError,
    ingest_repository,
    list_indexed_repos,
    user_repos_dir,
)
from app.models.schemas import (
    AuthResponse,
    FileResponse,
    IngestRequest,
    IngestResponse,
    LoginRequest,
    QueryRequest,
    QueryResponse,
    RegisterRequest,
    RepoInfo,
    UserPublic,
)
from app.retrieval.qa_engine import answer_question, stream_question

app = FastAPI(
    title="Codebase Onboarding & Architecture Assistant",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health():
    return {"status": "ok", "llm_provider": settings.llm_provider}


@app.post("/api/auth/register", response_model=AuthResponse)
def auth_register(req: RegisterRequest):
    token, user = register_user(req.name, req.email, req.password)
    return AuthResponse(token=token, user=user)


@app.post("/api/auth/login", response_model=AuthResponse)
def auth_login(req: LoginRequest):
    token, user = authenticate_user(req.email, req.password)
    return AuthResponse(token=token, user=user)


@app.get("/api/auth/me", response_model=UserPublic)
def auth_me(current_user: UserPublic = Depends(get_current_user)):
    return current_user


@app.get("/api/repos", response_model=list[RepoInfo])
def get_repos(current_user: UserPublic = Depends(get_current_user)):
    return list_indexed_repos(current_user.id)


@app.post("/api/ingest", response_model=IngestResponse)
def ingest_repo(
    req: IngestRequest,
    current_user: UserPublic = Depends(get_current_user),
):
    try:
        return ingest_repository(
            repo_url=req.repo_url,
            owner_id=current_user.id,
            branch=req.branch,
            force_reindex=req.force_reindex,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/ingest/stream")
async def ingest_repo_stream(
    req: IngestRequest,
    request: Request,
    current_user: UserPublic = Depends(get_current_user),
):
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[dict | None] = asyncio.Queue()
    cancel_event = threading.Event()

    def emit(event: dict) -> None:
        if not cancel_event.is_set():
            loop.call_soon_threadsafe(queue.put_nowait, event)

    def worker() -> None:
        try:
            result = ingest_repository(
                repo_url=req.repo_url,
                owner_id=current_user.id,
                branch=req.branch,
                force_reindex=req.force_reindex,
                progress=emit,
                cancel_event=cancel_event,
            )
            emit({"type": "done", "result": result.model_dump()})
        except IngestCancelledError:
            pass
        except Exception as exc:
            emit({"type": "error", "detail": str(exc)})
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, None)

    threading.Thread(target=worker, daemon=True).start()

    async def event_generator():
        try:
            while True:
                if await request.is_disconnected():
                    cancel_event.set()
                    break
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=0.5)
                except asyncio.TimeoutError:
                    continue
                if item is None:
                    break
                yield f"data: {json.dumps(item)}\n\n"
        finally:
            cancel_event.set()

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.post("/api/query", response_model=QueryResponse)
def query_repo(
    req: QueryRequest,
    current_user: UserPublic = Depends(get_current_user),
):
    try:
        return answer_question(
            repo_id=req.repo_id,
            question=req.question,
            owner_id=current_user.id,
            top_k=req.top_k,
            history=req.history,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/query/stream")
async def query_repo_stream(
    req: QueryRequest,
    current_user: UserPublic = Depends(get_current_user),
):
    try:
        citations, rewritten_query, token_stream = await stream_question(
            repo_id=req.repo_id,
            question=req.question,
            owner_id=current_user.id,
            top_k=req.top_k,
            history=req.history,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    async def event_generator():
        citations_payload = [c.model_dump() for c in citations]
        yield f"data: {json.dumps({'type': 'citations', 'citations': citations_payload, 'rewritten_query': rewritten_query})}\n\n"
        async for token in token_stream:
            yield f"data: {json.dumps({'type': 'token', 'token': token})}\n\n"
        yield f"data: {json.dumps({'type': 'done'})}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.get("/api/file", response_model=FileResponse)
def get_file(
    repo_id: str = Query(...),
    file_path: str = Query(...),
    current_user: UserPublic = Depends(get_current_user),
):
    repo_root = (user_repos_dir(current_user.id) / repo_id).resolve()
    if not repo_root.exists():
        raise HTTPException(status_code=404, detail=f"Repository '{repo_id}' not found.")

    target = (repo_root / file_path).resolve()
    if not str(target).startswith(str(repo_root)) or not target.is_file():
        raise HTTPException(status_code=404, detail=f"File '{file_path}' not found.")

    content = target.read_text(encoding="utf-8", errors="replace")
    return FileResponse(
        repo_id=repo_id,
        file_path=file_path,
        content=content,
        total_lines=len(content.splitlines()),
    )
