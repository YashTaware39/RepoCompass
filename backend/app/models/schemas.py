from typing import Literal, Optional
from pydantic import BaseModel, Field


class IngestRequest(BaseModel):
    repo_url: str = Field(..., description="GitHub repository HTTPS URL")
    branch: Optional[str] = Field(default=None, description="Optional branch name")
    force_reindex: bool = Field(default=False, description="Force full re-index")


class IngestResponse(BaseModel):
    repo_id: str
    repo_url: str
    commit_sha: str
    files_indexed: int
    chunks_indexed: int
    status: str
    incremental: bool = False
    chunk_ms: float = 0.0
    embed_ms: float = 0.0
    chunks_reused: int = 0
    chunks_embedded: int = 0
    coverage_pct: float = 100.0


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class QueryRequest(BaseModel):
    repo_id: str
    question: str = Field(..., min_length=1)
    top_k: int = Field(default=6, ge=1, le=20)
    history: list[ChatMessage] = Field(default_factory=list)


class Citation(BaseModel):
    file_path: str
    start_line: int
    end_line: int
    symbol_name: Optional[str] = None
    snippet: str


class QueryResponse(BaseModel):
    answer: str
    citations: list[Citation]
    retrieved_count: int
    rewritten_query: Optional[str] = None


class RepoInfo(BaseModel):
    repo_id: str
    repo_url: str
    commit_sha: str
    files_indexed: int
    chunks_indexed: int
    indexed_at: str
    embed_model: Optional[str] = None
    chunk_ms: Optional[float] = None
    coverage_pct: Optional[float] = None


class FileResponse(BaseModel):
    repo_id: str
    file_path: str
    content: str
    total_lines: int


class RegisterRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=6, max_length=128)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=1, max_length=128)


class UserPublic(BaseModel):
    id: str
    name: str
    email: str
    initials: str
    created_at: str


class AuthResponse(BaseModel):
    token: str
    user: UserPublic
