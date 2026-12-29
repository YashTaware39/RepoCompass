from app.ingestion.ast_chunker import chunk_file


def _uncovered_nonempty(code: str, chunks) -> list[int]:
    lines = code.splitlines()
    covered = set()
    for c in chunks:
        for ln in range(c.start_line, c.end_line + 1):
            covered.add(ln)
    return [i + 1 for i, l in enumerate(lines) if l.strip() and (i + 1) not in covered]


def test_python_ast_chunker_extracts_functions_and_classes():
    code = '''import os

def greet(name: str) -> str:
    """Return greeting."""
    return f"Hello, {name}"

class AuthService:
    def verify_token(self, token: str) -> bool:
        return token == "secret"
'''
    chunks = chunk_file("app/auth.py", code)
    assert len(chunks) >= 2
    assert _uncovered_nonempty(code, chunks) == []

    symbols = {c.symbol_name for c in chunks}
    assert "greet" in symbols
    assert "AuthService" in symbols

    greet_chunk = next(c for c in chunks if c.symbol_name == "greet")
    assert greet_chunk.start_line == 3
    assert greet_chunk.end_line == 5
    assert "def greet" in greet_chunk.content


def test_python_decorators_and_full_coverage():
    code = '''from fastapi import APIRouter

router = APIRouter()

@router.get("/items", summary="List items")
def list_items():
    return []

@router.post("/items")
async def create_item(item: dict):
    return item
'''
    chunks = chunk_file("app/routes/items.py", code)
    assert _uncovered_nonempty(code, chunks) == []
    list_chunk = next(c for c in chunks if c.symbol_name == "list_items")
    assert '@router.get("/items"' in list_chunk.content
    assert list_chunk.start_line == 5


def test_python_script_no_40_line_truncation():
    lines = [f"x_{i} = {i}" for i in range(1, 65)]
    code = "\n".join(lines)
    chunks = chunk_file("backend/chat.py", code)
    assert _uncovered_nonempty(code, chunks) == []
    assert any("x_64 = 64" in c.content for c in chunks)


def test_typescript_ast_chunker_extracts_functions():
    code = '''export function calculateTotal(items: number[]): number {
  return items.reduce((a, b) => a + b, 0);
}

export class CartManager {
  clear() {
    return [];
  }
}
'''
    chunks = chunk_file("src/cart.ts", code)
    assert len(chunks) >= 2
    assert _uncovered_nonempty(code, chunks) == []
    symbols = {c.symbol_name for c in chunks}
    assert "calculateTotal" in symbols
    assert "CartManager" in symbols


def test_tsx_arrow_component_and_interface_100pct_coverage():
    code = '''import React from "react";

interface Props {
  title: string;
}

export const AdminPage = ({ title }: Props) => {
  const note = "braces { in } string";
  // comment with unmatched }
  const msg = `hello ${title}`;
  return (
    <div>
      <h1>{msg}</h1>
      <p>{note}</p>
    </div>
  );
};

export default AdminPage;
'''
    chunks = chunk_file("frontend/src/pages/AdminPage.tsx", code)
    assert _uncovered_nonempty(code, chunks) == []
    symbols = {c.symbol_name for c in chunks if c.symbol_name}
    assert any("AdminPage" in s for s in symbols)
    assert any("<div>" in c.content for c in chunks)


def test_fallback_chunker_for_markdown():
    md = "\n".join([f"Line {i}" for i in range(1, 30)])
    chunks = chunk_file("README.md", md)
    assert len(chunks) == 1
    assert chunks[0].start_line == 1
    assert chunks[0].end_line == 29
    assert _uncovered_nonempty(md, chunks) == []


def test_markdown_heading_aware_chunker():
    sections = [
        "# Title",
        *[f"intro {i}" for i in range(70)],
        "## Setup",
        *[f"setup {i}" for i in range(70)],
        "```md",
        "# Not a heading",
        "```",
    ]
    md = "\n".join(sections)
    chunks = chunk_file("docs/guide.md", md)
    assert len(chunks) >= 2
    assert _uncovered_nonempty(md, chunks) == []
    assert any(c.symbol_name == "Setup" for c in chunks)
