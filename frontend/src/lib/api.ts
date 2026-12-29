import { AuthUser, clearStoredAuth, getStoredToken } from "./auth";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

function authHeaders(extra?: Record<string, string>): Record<string, string> {
  const token = getStoredToken();
  const headers: Record<string, string> = { ...(extra || {}) };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  return headers;
}

function handleUnauthorized(status: number): void {
  if (status === 401 && typeof window !== "undefined") {
    clearStoredAuth();
    if (window.location.pathname !== "/login") {
      window.location.replace("/login");
    }
  }
}

export interface AuthResponse {
  token: string;
  user: AuthUser;
}

export async function registerUser(
  name: string,
  email: string,
  password: string
): Promise<AuthResponse> {
  const res = await fetch(`${API_BASE}/api/auth/register`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, email, password }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Registration failed" }));
    throw new Error(err.detail || "Registration failed");
  }
  return res.json();
}

export async function loginUser(
  email: string,
  password: string
): Promise<AuthResponse> {
  const res = await fetch(`${API_BASE}/api/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Invalid email or password" }));
    throw new Error(err.detail || "Invalid email or password");
  }
  return res.json();
}

export async function fetchMe(): Promise<AuthUser> {
  const res = await fetch(`${API_BASE}/api/auth/me`, {
    headers: authHeaders(),
  });
  if (!res.ok) {
    throw new Error("Session expired");
  }
  return res.json();
}

export interface RepoInfo {
  repo_id: string;
  repo_url: string;
  commit_sha: string;
  files_indexed: number;
  chunks_indexed: number;
  indexed_at: string;
  embed_model?: string | null;
  chunk_ms?: number | null;
  coverage_pct?: number | null;
}

export interface IngestResponse {
  repo_id: string;
  repo_url: string;
  commit_sha: string;
  files_indexed: number;
  chunks_indexed: number;
  status: string;
  incremental: boolean;
  chunk_ms?: number;
  embed_ms?: number;
  chunks_reused?: number;
  chunks_embedded?: number;
  coverage_pct?: number;
}

export interface IngestProgress {
  stage: string;
  message: string;
  done?: number;
  total?: number;
}

export interface Citation {
  file_path: string;
  start_line: number;
  end_line: number;
  symbol_name?: string | null;
  snippet: string;
}

export interface FileResponse {
  repo_id: string;
  file_path: string;
  content: string;
  total_lines: number;
}

export async function fetchRepos(): Promise<RepoInfo[]> {
  const res = await fetch(`${API_BASE}/api/repos`, {
    headers: authHeaders(),
  });
  if (!res.ok) {
    handleUnauthorized(res.status);
    throw new Error("Failed to fetch repositories");
  }
  return res.json();
}

export async function ingestRepo(
  repoUrl: string,
  forceReindex = false
): Promise<IngestResponse> {
  const res = await fetch(`${API_BASE}/api/ingest`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ repo_url: repoUrl, force_reindex: forceReindex }),
  });
  if (!res.ok) {
    handleUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: "Ingestion failed" }));
    throw new Error(err.detail || "Ingestion failed");
  }
  return res.json();
}

export async function streamIngestRepo(
  repoUrl: string,
  forceReindex: boolean,
  onProgress: (progress: IngestProgress) => void,
  signal?: AbortSignal
): Promise<IngestResponse> {
  const res = await fetch(`${API_BASE}/api/ingest/stream`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ repo_url: repoUrl, force_reindex: forceReindex }),
    signal,
  });
  if (!res.ok || !res.body) {
    handleUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: "Ingestion failed" }));
    throw new Error(err.detail || "Ingestion failed");
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finalResult: IngestResponse | null = null;

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const lines = buffer.split("\n");
    buffer = lines.pop() || "";

    for (const line of lines) {
      if (!line.startsWith("data: ")) continue;
      const payload = JSON.parse(line.slice(6));
      if (payload.type === "progress") {
        onProgress({
          stage: payload.stage || "working",
          message: payload.message || "Working...",
          done: payload.done,
          total: payload.total,
        });
      } else if (payload.type === "error") {
        throw new Error(payload.detail || "Ingestion failed");
      } else if (payload.type === "done" && payload.result) {
        finalResult = payload.result as IngestResponse;
      }
    }
  }

  if (!finalResult) {
    throw new Error("Ingestion stream ended unexpectedly");
  }
  return finalResult;
}

export async function fetchFile(
  repoId: string,
  filePath: string
): Promise<FileResponse> {
  const params = new URLSearchParams({ repo_id: repoId, file_path: filePath });
  const res = await fetch(`${API_BASE}/api/file?${params.toString()}`, {
    headers: authHeaders(),
  });
  if (!res.ok) {
    handleUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: "Failed to load file" }));
    throw new Error(err.detail || "Failed to load file");
  }
  return res.json();
}

export interface ChatMessagePayload {
  role: "user" | "assistant";
  content: string;
}

export async function streamQuery(
  repoId: string,
  question: string,
  history: ChatMessagePayload[],
  onCitations: (citations: Citation[], rewrittenQuery?: string | null) => void,
  onToken: (token: string) => void,
  onDone: () => void
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/query/stream`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ repo_id: repoId, question, top_k: 6, history }),
  });

  if (!res.ok || !res.body) {
    handleUnauthorized(res.status);
    const err = await res.json().catch(() => ({ detail: "Query failed" }));
    throw new Error(err.detail || "Query failed");
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const lines = buffer.split("\n");
    buffer = lines.pop() || "";

    for (const line of lines) {
      if (!line.startsWith("data: ")) continue;
      const payload = JSON.parse(line.slice(6));
      if (payload.type === "citations") {
        onCitations(payload.citations || [], payload.rewritten_query ?? null);
      } else if (payload.type === "token") {
        onToken(payload.token || "");
      } else if (payload.type === "done") {
        onDone();
      }
    }
  }
}
