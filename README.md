# Codebase Onboarding & Architecture Assistant

An AST-aware Retrieval-Augmented Generation (RAG) developer tool that indexes any GitHub repository and answers architectural and implementation questions with **exact `file_path:start_line-end_line` citations**, a **side-by-side code inspector**, and **Mermaid.js flow diagrams**.

---

## Architecture

```mermaid
flowchart LR
    A[GitHub Repo URL] --> B[Shallow Git Clone & Diff]
    B --> C[Tree-sitter AST Chunker]
    C --> D[Embeddings + Qdrant Vector Store]
    C --> E[BM25 Lexical Index]
    Q[Developer Question] --> F[Hybrid Search: Vector + BM25 RRF]
    D --> F
    E --> F
    F --> G[LLM Synthesis with Citations & Mermaid]
    G --> H[Next.js Chat UI + Highlighted Code Viewer]
```

## Key Engineering Features
- **AST-Aware Code Chunking:** Uses `tree-sitter` to split Python, JS/TS, Java, Go, Rust, and C/C++ files by complete functions and classes with exact 1-based line numbers.
- **Hybrid Search (Vector + BM25 RRF):** Combines semantic similarity (Qdrant) with exact symbol/identifier matching (BM25) via Reciprocal Rank Fusion.
- **Incremental Re-Indexing:** Tracks the last indexed `commit_sha` and uses `git diff --name-status` to re-index only modified/added files.
- **Clickable Citations & Code Inspector:** Every answer cites `[file_path:start_line-end_line]`; clicking a citation opens the file and highlights the exact lines.
- **Streaming SSE & Mermaid Diagrams:** Streams responses via Server-Sent Events and renders ` ```mermaid ` diagrams inline.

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
copy .env.example .env   # Add your GEMINI_API_KEY (or OpenAI / Ollama config)
uvicorn app.main:app --reload --port 8000
```

### 2. Frontend (Next.js)
```bash
cd frontend
npm install
npm run dev
```

Open [http://localhost:3000](http://localhost:3000), paste a GitHub repository URL, and start asking questions.

---

## Running Tests & Retrieval Evaluation
```bash
cd backend
pytest -v
python -m tests.eval_retrieval

# Hallucination / grounding evaluation against a running API server + indexed repo
python -m tests.eval_hallucination
# Reports: tests/eval_results/hallucination_report.{json,md}
```
