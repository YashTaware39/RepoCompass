# RepoCompass

> **AST-Aware Hybrid RAG Codebase Onboarding & Architecture Assistant**

**RepoCompass** indexes any GitHub repository and lets you ask architectural, implementation, and debugging questions—returning answers grounded in the codebase with **clickable inline `file_path:start_line-end_line` citations**, an **on-demand Code Inspector drawer**, and **interactive Mermaid.js flow diagrams**.

![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?style=flat-square&logo=fastapi&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-15-000000?style=flat-square&logo=next.js&logoColor=white)
![Qdrant](https://img.shields.io/badge/Qdrant-Vector%20DB-DC244C?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-5.7-3178C6?style=flat-square&logo=typescript&logoColor=white)

---

## Architecture

```mermaid
flowchart LR
    U[User / Next.js UI] -->|JWT Auth| API[FastAPI Backend]
    API --> G[Shallow Git Clone & Incremental Diff]
    G --> C["Parallel AST & Structure-Aware Chunker<br/>(100% Line Coverage)"]
    C --> E["Local FastEmbed ONNX<br/>(BAAI/bge-small-en-v1.5)"]
    E --> Q[("Qdrant Vector DB<br/>(Per-User Namespaced)")]
    C --> B["BM25 Lexical Index<br/>(camelCase / snake_case)"]
    Q --> R["Hybrid Search<br/>(Vector + BM25 RRF)"]
    B --> R
    M["Chat Memory & Query Rewriter"] --> R
    R --> L["LLM Synthesis (Gemini / OpenAI / Ollama)<br/>with Citations & Mermaid Diagrams"]
    L -->|SSE Token Stream| U
```

---

## Key Features

- **100%-Coverage Structure-Aware Chunking:** Uses Python stdlib `ast` (preserving decorators) and a C-regex lexer-aware brace scanner for JS/TS/TSX/Java/Go/Rust/C/C++ (handling arrow-function components, schemas, routes, strings, template literals, and comments), plus heading-aware Markdown splitting. Parallelized with `ThreadPoolExecutor`.
- **Hybrid Search (Dense Vector + BM25 RRF):** Combines Qdrant semantic similarity with BM25 lexical/identifier matching (`camelCase` and `snake_case` tokenization) fused via Reciprocal Rank Fusion.
- **Zero-Rate-Limit Local Embeddings:** Uses `fastembed` (`BAAI/bge-small-en-v1.5`) locally on CPU by default—no embedding API quotas or costs. Still supports Gemini, OpenAI, and Ollama via `.env`.
- **Content-Hash Vector Caching & Incremental Indexing:** Tracks `commit_sha` (`git diff --name-status`) and SHA-1 `content_hash` per chunk so unchanged chunks are never re-embedded.
- **Multi-Turn Chat Memory & Query Rewriting:** Automatically rewrites follow-up questions (e.g., *"How does it validate tokens?"*) into standalone search queries and preserves per-user chat history in `localStorage`.
- **Multi-Tenant JWT Authentication:** Built-in registration and login backed by **SQLite**, **`scrypt` password hashing**, and **HS256 JWT tokens**. Repositories, Qdrant collections, and chat history are strictly isolated per account.
- **Interactive UI:**
  - Floating icon rail with full-screen chat slider and **light / dark mode** toggle.
  - Embedded inline citation pills with file-type icons that open an **on-demand Code Inspector drawer** highlighting exact lines.
  - Click-to-enlarge **Mermaid.js Diagram Viewer** with scroll-wheel zoom, drag-to-pan, and SVG download.
  - Live **SSE streaming** for both chat answers and repository ingestion (with a cooperative cancel button).

---

## Evaluation & Benchmarks

Measured on a real indexed full-stack repository (`ccms-centralized-config-system`) using [eval_hallucination.py](backend/tests/eval_hallucination.py) — full output in [hallucination_report.md](backend/tests/eval_results/hallucination_report.md):

| Metric | Result |
| :--- | :--- |
| **Citation Grounding** | **77 / 77 (100%)** in retrieved context (`0` fabricated/missing) |
| **Unanswerable Question Abstention** | **4 / 4 (100%)** |
| **False-Premise Detection** | **3 / 3 (100%)** |
| **LLM-as-a-Judge Faithfulness** | **13 / 15** faithful (`1` mixed, `1` hallucinated) |
| **Deterministic Pass Rate** | **11 / 15 (73%)** |
| **Automated Unit & API Tests** | **10 passed** (`pytest -v`) |

### Parallel Chunking Performance

| Repository | Files | Chunks | Non-Empty Line Coverage | Chunk Time |
| :--- | :---: | :---: | :---: | :---: |
| `task-manager` | 29 | 55 | **100.0%** | **17.8 ms** |
| `ecommerce-app` | 65 | 129 | **100.0%** | **67.4 ms** |
| `ccms-centralized-config-system` | 119 | 285 | **100.0%** | **107.9 ms** |
| `temp-rag-chatbot` | 66 | 342 | **100.0%** | **257.3 ms** |

---

## Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Frontend** | Next.js 15 (App Router), React 19, TypeScript, Tailwind CSS, Mermaid.js, `react-markdown`, `lucide-react` |
| **Backend** | Python 3.11+, FastAPI, Uvicorn, Pydantic v2, Server-Sent Events (SSE) |
| **RAG & Search** | Qdrant (local persistent mode), `fastembed` (`BAAI/bge-small-en-v1.5`), `rank-bm25`, Reciprocal Rank Fusion (RRF) |
| **Auth & Storage** | SQLite (`users.db`), stdlib `hashlib.scrypt`, HS256 JWT |
| **LLM Providers** | Google GenAI (`gemini-3.5-flash-lite`), OpenAI, or Ollama (configurable via `.env`) |
| **Testing** | Pytest, FastAPI `TestClient`, custom retrieval & hallucination evaluators |

---

## Quick Start

### 1. Backend (FastAPI)
```bash
cd backend
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
# source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env   # Windows: copy .env.example .env
# Add your GEMINI_API_KEY (and optional JWT_SECRET) in backend/.env

python -m uvicorn app.main:app --reload --port 8000
```

### 2. Frontend (Next.js)
```bash
cd frontend
npm install
npm run dev
```

Open [http://localhost:3000](http://localhost:3000), create an account, click `+` in the sidebar to index a GitHub repository, and start asking questions.

---

## API Overview

| Method | Endpoint | Auth | Description |
| :--- | :--- | :---: | :--- |
| `GET` | `/health` | No | Health check |
| `POST` | `/api/auth/register` | No | Register a new user & return JWT |
| `POST` | `/api/auth/login` | No | Authenticate user & return JWT |
| `GET` | `/api/auth/me` | Yes | Return current authenticated user |
| `GET` | `/api/repos` | Yes | List the user's indexed repositories |
| `POST` | `/api/ingest` | Yes | Clone, chunk & index a GitHub repo |
| `POST` | `/api/ingest/stream` | Yes | Streaming SSE ingestion with live progress & cancel |
| `POST` | `/api/query` | Yes | Hybrid RAG Q&A with citations & query rewriting |
| `POST` | `/api/query/stream` | Yes | Streaming SSE Q&A |
| `GET` | `/api/file` | Yes | Fetch raw file content for the Code Inspector |

---

## Running Tests & Evaluations

```bash
cd backend
pytest -v
python -m tests.eval_retrieval

# Hallucination / grounding evaluation against a running API server + indexed repo
python -m tests.eval_hallucination
# Reports saved to: tests/eval_results/hallucination_report.{json,md}
```

---

## Project Structure

```text
RepoCompass/
├── backend/
│   ├── app/
│   │   ├── main.py                 # FastAPI routes, CORS, SSE streaming
│   │   ├── auth.py                 # SQLite users, scrypt hashing, HS256 JWT
│   │   ├── config.py               # Pydantic environment settings
│   │   ├── llm_client.py           # fastembed / Gemini / OpenAI / Ollama client
│   │   ├── ingestion/
│   │   │   ├── repo_loader.py      # Shallow git clone, diffing, pruned walk
│   │   │   ├── ast_chunker.py      # AST + lexer-aware brace + Markdown chunker
│   │   │   └── indexer.py          # Parallel chunking, hash cache, Qdrant upsert
│   │   ├── retrieval/
│   │   │   ├── hybrid_search.py    # Vector + BM25 Reciprocal Rank Fusion
│   │   │   └── qa_engine.py        # Query rewriting, strict citation prompting
│   │   └── models/schemas.py       # Pydantic request/response models
│   ├── tests/                      # Unit, API, retrieval & hallucination evals
│   ├── requirements.txt
│   └── .env.example
└── frontend/
    └── src/
        ├── app/                    # Next.js App Router (/, /login, globals.css)
        ├── components/             # ChatPanel, CodeViewer, MermaidBlock, CitationBadge
        └── lib/                    # API client, JWT auth, per-user chat history
```

---

## License

This project is open source and available for learning and portfolio use.
