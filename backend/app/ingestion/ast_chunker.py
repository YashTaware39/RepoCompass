import ast
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

ENABLE_TREESITTER_DOWNLOAD = os.getenv("ENABLE_TREESITTER_DOWNLOAD", "false").lower() == "true"

EXTENSION_TO_LANG = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".mts": "typescript",
    ".java": "java",
    ".go": "go",
    ".rs": "rust",
    ".c": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".h": "c",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".kt": "kotlin",
    ".swift": "swift",
    ".php": "php",
}

BRACE_LANGS = {
    "javascript", "typescript", "tsx", "java", "go", "rust",
    "c", "cpp", "csharp", "kotlin", "swift", "php",
}

TARGET_NODE_TYPES = {
    "function_definition",
    "async_function_definition",
    "class_definition",
    "function_declaration",
    "class_declaration",
    "method_definition",
    "method_declaration",
    "arrow_function",
    "function_item",
    "impl_item",
    "struct_item",
    "interface_declaration",
    "type_declaration",
}

MAX_CHUNK_LINES = 120
MAX_CHUNK_CHARS = 6000
WINDOW_OVERLAP_LINES = 15
HEADER_LOOKAHEAD_LINES = 6
SMALL_CHUNK_MERGE_LINES = 25
TINY_TOPLEVEL_LINES = 8

# Pre-compiled patterns for brace-language top-level declarations
_DECL_PATTERNS = [
    # JS/TS: export default? async? function name
    re.compile(
        r"^(?:export\s+(?:default\s+)?)?(?:declare\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][A-Za-z0-9_$]*)"
    ),
    # JS/TS/Java/C#/Kotlin/Swift: class / interface / enum / record / abstract class
    re.compile(
        r"^(?:export\s+(?:default\s+)?)?(?:public|private|protected|internal|abstract|final|static|open|data|sealed|\s)*"
        r"(?:class|interface|enum|record)\s+([A-Za-z_$][A-Za-z0-9_$]*)"
    ),
    # TS: export? type Foo =
    re.compile(r"^(?:export\s+)?type\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*(?:<[^>]*>)?\s*="),
    # JS/TS arrow fn, fn expression, React component, schema, slice, router, object literal
    re.compile(r"^(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*(?::[^=]+)?=\s*(.*)$"),
    # Go: func (recv)? Name(
    re.compile(r"^func\s+(?:\([^)]*\)\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*\("),
    # Rust: pub(...) async? fn / struct / enum / trait / impl
    re.compile(
        r"^(?:pub(?:\([^)]*\))?\s+)?(?:async\s+|unsafe\s+|const\s+)*"
        r"(?:fn|struct|enum|trait|impl(?:<[^>]*>)?)\s+([A-Za-z_][A-Za-z0-9_]*)"
    ),
    # Express/Fastify/Hono top-level route handlers: router.get("/path", ...)
    re.compile(r"^([A-Za-z_$][A-Za-z0-9_$]*\.(?:get|post|put|patch|delete|use|all|route))\s*\("),
    # C/C++/Java/C# top-level typed function/method signatures
    re.compile(
        r"^(?:(?:public|private|protected|static|final|inline|virtual|extern|async|override|constexpr)\s+)*"
        r"[A-Za-z_][A-Za-z0-9_<>\[\]*&\s:]*?\s+([A-Za-z_][A-Za-z0-9_]*)\s*\([^;]*$"
    ),
]

_IGNORED_FUNC_NAMES = {
    "if", "for", "while", "switch", "catch", "return", "new", "sizeof", "else", "try", "do",
}

_MD_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$")
_MD_FENCE_RE = re.compile(r"^\s*(```|~~~)")
# C-accelerated token scanner for braces, strings, template literals, and comments
_LEX_TOKEN_RE = re.compile(r"//|/\*|\*/|\$\{|\\.|[\"'`{}]")


@dataclass
class CodeChunk:
    file_path: str
    start_line: int
    end_line: int
    symbol_name: Optional[str]
    language: str
    content: str


def _split_lines_bounded(
    file_path: str,
    lines: list[str],
    base_start_line: int,
    symbol_name: Optional[str],
    language: str,
) -> list[CodeChunk]:
    """Split lines into chunks bounded by both MAX_CHUNK_LINES and MAX_CHUNK_CHARS."""
    if not lines:
        return []

    chunks: list[CodeChunk] = []
    n = len(lines)
    idx = 0

    while idx < n:
        end = idx
        char_count = 0
        while end < n and (end - idx) < MAX_CHUNK_LINES:
            line_len = len(lines[end]) + 1
            if end > idx and (char_count + line_len) > MAX_CHUNK_CHARS:
                break
            char_count += line_len
            end += 1

        if end == idx:
            end = idx + 1

        window = lines[idx:end]
        content = "\n".join(window)
        if content.strip():
            # Hard-cap single monstrous line (e.g., minified data)
            if len(content) > MAX_CHUNK_CHARS * 2:
                content = content[: MAX_CHUNK_CHARS * 2]
            chunks.append(
                CodeChunk(
                    file_path=file_path,
                    start_line=base_start_line + idx,
                    end_line=base_start_line + end - 1,
                    symbol_name=symbol_name,
                    language=language,
                    content=content,
                )
            )

        if end >= n:
            break
        # Apply overlap while guaranteeing forward progress
        next_idx = max(idx + 1, end - WINDOW_OVERLAP_LINES)
        idx = next_idx

    return chunks


def _emit_uncovered_spans(
    file_path: str,
    all_lines: list[str],
    covered: list[bool],
    language: str,
    symbol_label: Optional[str] = "<module_top_level>",
    bridge_gap: int = 2,
) -> list[CodeChunk]:
    """
    Group ALL uncovered non-empty lines into contiguous spans (bridging tiny blank gaps)
    and emit them with exact 1-based start/end line numbers. Zero lines are dropped.
    """
    n = len(all_lines)
    spans: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if covered[i] or not all_lines[i].strip():
            i += 1
            continue
        start = i
        end = i
        j = i + 1
        while j < n:
            if covered[j]:
                break
            if all_lines[j].strip():
                end = j
                j += 1
            else:
                # Bridge up to `bridge_gap` blank lines only if another uncovered code line follows
                k = j
                while k < n and not covered[k] and not all_lines[k].strip():
                    k += 1
                if k < n and not covered[k] and (k - j) <= bridge_gap:
                    end = k
                    j = k + 1
                else:
                    break
        spans.append((start, end))
        i = end + 1

    chunks: list[CodeChunk] = []
    for start, end in spans:
        span_lines = all_lines[start:end + 1]
        chunks.extend(
            _split_lines_bounded(
                file_path=file_path,
                lines=span_lines,
                base_start_line=start + 1,
                symbol_name=symbol_label,
                language=language,
            )
        )
    return chunks


def _chunk_python_builtin_ast(file_path: str, content: str, all_lines: list[str]) -> list[CodeChunk]:
    """
    Parse Python using stdlib ast (zero external deps, ultra fast).
    Includes decorators with their functions/classes and preserves 100% of non-empty lines.
    """
    tree = ast.parse(content)
    n = len(all_lines)
    covered = [False] * n
    chunks: list[CodeChunk] = []

    top_defs = [
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    if not top_defs:
        return _split_lines_bounded(file_path, all_lines, 1, None, "python")

    for node in top_defs:
        # Attach decorators (@router.get, @staticmethod, etc.) to the symbol chunk
        start_line = min(
            [d.lineno for d in getattr(node, "decorator_list", ())],
            default=node.lineno,
        )
        end_line = node.end_lineno or node.lineno
        start_line = max(1, start_line)
        end_line = min(n, end_line)
        if start_line > end_line:
            continue

        node_lines = all_lines[start_line - 1:end_line]
        for idx in range(start_line - 1, end_line):
            covered[idx] = True

        chunks.extend(
            _split_lines_bounded(file_path, node_lines, start_line, node.name, "python")
        )

    chunks.extend(
        _emit_uncovered_spans(
            file_path=file_path,
            all_lines=all_lines,
            covered=covered,
            language="python",
            symbol_label="<module_top_level>",
        )
    )
    chunks.sort(key=lambda c: (c.start_line, c.end_line))
    return chunks


def _compute_brace_line_info(lines: list[str]) -> tuple[list[int], list[int], list[int]]:
    """
    Fast C-regex lexer scan ignoring braces inside strings, template literals,
    and // or /* */ comments.

    Returns:
        (open_depth_after_line, opens_on_line, closes_on_line)
    """
    n = len(lines)
    depth_after = [0] * n
    opens = [0] * n
    closes = [0] * n

    depth = 0
    in_block_comment = False
    in_template = False
    template_expr_stack: list[int] = []
    finditer = _LEX_TOKEN_RE.finditer

    for row, line in enumerate(lines):
        if "{" not in line and "}" not in line and "/" not in line and "*" not in line and "`" not in line and "'" not in line and '"' not in line:
            depth_after[row] = depth
            continue

        in_str: Optional[str] = None
        line_opens = 0
        line_closes = 0

        for m in finditer(line):
            tok = m.group(0)

            if in_block_comment:
                if tok == "*/":
                    in_block_comment = False
                continue

            if in_str:
                if tok == in_str:
                    in_str = None
                continue

            if in_template:
                if tok == "`":
                    in_template = False
                elif tok == "${":
                    template_expr_stack.append(depth)
                    depth += 1
                    line_opens += 1
                    in_template = False
                continue

            if tok == "//":
                break
            if tok == "/*":
                in_block_comment = True
            elif tok == "'" or tok == '"':
                in_str = tok
            elif tok == "`":
                in_template = True
            elif tok == "{":
                depth += 1
                line_opens += 1
            elif tok == "}":
                depth = depth - 1 if depth > 0 else 0
                line_closes += 1
                if template_expr_stack and depth == template_expr_stack[-1]:
                    template_expr_stack.pop()
                    in_template = True

        depth_after[row] = depth
        opens[row] = line_opens
        closes[row] = line_closes

    return depth_after, opens, closes


def _match_declaration(stripped: str) -> Optional[str]:
    """Return symbol name if line starts a recognizable top-level declaration."""
    if not stripped or stripped.startswith(("//", "/*", "*", "import ", "package ", "#")):
        return None

    for pat_idx, pat in enumerate(_DECL_PATTERNS):
        m = pat.match(stripped)
        if not m:
            continue
        name = m.group(1)
        if name in _IGNORED_FUNC_NAMES:
            continue
        # For `const/let/var`, skip simple primitive assignments (no =>, {, (, new, function)
        if pat_idx == 3:
            rhs = m.group(2)
            if not any(tok in rhs for tok in ("=>", "{", "(", "function", "class", "createSlice")):
                continue
        return name
    return None


def _chunk_brace_structural(file_path: str, all_lines: list[str], language: str) -> list[CodeChunk]:
    """
    Fast, lexer-aware structural chunker for JS/TS/TSX/JSX/Java/Go/Rust/C/C++/C#/Kotlin/Swift.
    Detects top-level functions, arrow functions, React components, classes, interfaces,
    schemas, and routes — including multi-line headers — with 100% non-empty line coverage.
    """
    n = len(all_lines)
    depth_after, opens, closes = _compute_brace_line_info(all_lines)
    covered = [False] * n
    chunks: list[CodeChunk] = []

    i = 0
    while i < n:
        prev_depth = depth_after[i - 1] if i > 0 else 0
        # Only start blocks at top level (depth 0)
        if prev_depth != 0:
            i += 1
            continue

        stripped = all_lines[i].strip()
        symbol_name = _match_declaration(stripped)
        if not symbol_name:
            i += 1
            continue

        # Find the line where the opening brace appears (supports multi-line signatures)
        open_line = -1
        look_limit = min(n, i + HEADER_LOOKAHEAD_LINES)
        for j in range(i, look_limit):
            if opens[j] > 0:
                open_line = j
                break
            if j > i and all_lines[j].strip().endswith(";"):
                break

        if open_line == -1:
            i += 1
            continue

        # Find matching close line where depth returns to 0
        end_idx = open_line
        if depth_after[open_line] > 0:
            for j in range(open_line + 1, n):
                end_idx = j
                if depth_after[j] == 0 and closes[j] > 0:
                    break

        block_lines = all_lines[i:end_idx + 1]
        for k in range(i, end_idx + 1):
            covered[k] = True

        chunks.extend(
            _split_lines_bounded(file_path, block_lines, i + 1, symbol_name, language)
        )
        i = end_idx + 1

    if not chunks:
        return _split_lines_bounded(file_path, all_lines, 1, None, language)

    chunks.extend(
        _emit_uncovered_spans(
            file_path=file_path,
            all_lines=all_lines,
            covered=covered,
            language=language,
            symbol_label="<module_top_level>",
        )
    )
    chunks.sort(key=lambda c: (c.start_line, c.end_line))
    return chunks


def _chunk_markdown(file_path: str, all_lines: list[str]) -> list[CodeChunk]:
    """Heading-aware Markdown chunker that ignores headings inside fenced code blocks."""
    n = len(all_lines)
    if n <= MAX_CHUNK_LINES and sum(len(l) + 1 for l in all_lines) <= MAX_CHUNK_CHARS:
        return _split_lines_bounded(file_path, all_lines, 1, None, "md")

    sections: list[tuple[int, int, Optional[str]]] = []
    in_fence = False
    sec_start = 0
    sec_title: Optional[str] = None

    for idx, line in enumerate(all_lines):
        if _MD_FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            m = _MD_HEADING_RE.match(line)
            if m and idx > sec_start:
                sections.append((sec_start, idx - 1, sec_title))
                sec_start = idx
                sec_title = m.group(2).strip()[:60]
            elif m and sec_title is None:
                sec_title = m.group(2).strip()[:60]

    sections.append((sec_start, n - 1, sec_title))

    # Merge tiny adjacent sections so we don't spam embeddings with 3-line sections
    merged: list[tuple[int, int, Optional[str]]] = []
    for s_start, s_end, s_title in sections:
        if not merged:
            merged.append((s_start, s_end, s_title))
            continue
        prev_start, prev_end, prev_title = merged[-1]
        combined_lines = s_end - prev_start + 1
        combined_chars = sum(len(l) + 1 for l in all_lines[prev_start:s_end + 1])
        if combined_lines <= MAX_CHUNK_LINES and combined_chars <= MAX_CHUNK_CHARS and (prev_end - prev_start + 1) < 60:
            merged[-1] = (prev_start, s_end, prev_title or s_title)
        else:
            merged.append((s_start, s_end, s_title))

    chunks: list[CodeChunk] = []
    for s_start, s_end, s_title in merged:
        sec_lines = all_lines[s_start:s_end + 1]
        if any(l.strip() for l in sec_lines):
            chunks.extend(
                _split_lines_bounded(file_path, sec_lines, s_start + 1, s_title, "md")
            )
    return chunks


def _try_treesitter_chunk(file_path: str, content: str, all_lines: list[str], lang: str) -> Optional[list[CodeChunk]]:
    """Optional Tree-sitter path when ENABLE_TREESITTER_DOWNLOAD=true."""
    try:
        from tree_sitter import Parser
        from tree_sitter_language_pack import get_language

        parser = Parser(get_language(lang))
        source_bytes = content.encode("utf-8", errors="replace")
        tree = parser.parse(source_bytes)

        def _collect(node) -> list:
            out = []
            for child in node.children:
                if child.type in TARGET_NODE_TYPES:
                    out.append(child)
                else:
                    out.extend(_collect(child))
            return out

        def _sym(node) -> Optional[str]:
            for child in node.children:
                if child.type in {"identifier", "property_identifier", "type_identifier"}:
                    return source_bytes[child.start_byte:child.end_byte].decode("utf-8", errors="replace")
            return None

        nodes = _collect(tree.root_node)
        if not nodes:
            return None

        n = len(all_lines)
        covered = [False] * n
        chunks: list[CodeChunk] = []
        for node in nodes:
            start_line = max(1, node.start_point[0] + 1)
            end_line = min(n, node.end_point[0] + 1)
            node_lines = all_lines[start_line - 1:end_line]
            if not any(l.strip() for l in node_lines):
                continue
            for k in range(start_line - 1, end_line):
                covered[k] = True
            chunks.extend(
                _split_lines_bounded(file_path, node_lines, start_line, _sym(node), lang)
            )

        chunks.extend(
            _emit_uncovered_spans(file_path, all_lines, covered, lang, "<module_top_level>")
        )
        chunks.sort(key=lambda c: (c.start_line, c.end_line))
        return chunks or None
    except Exception:
        return None


def _join_symbols(a: Optional[str], b: Optional[str]) -> Optional[str]:
    names: list[str] = []
    for raw in (a, b):
        if not raw or raw == "<module_top_level>":
            continue
        for part in raw.split(", "):
            if part and part not in names:
                names.append(part)
    if not names:
        return a or b
    return ", ".join(names[:6])


def _coalesce_chunks(chunks: list[CodeChunk], all_lines: list[str]) -> list[CodeChunk]:
    """
    Merge tiny adjacent chunks (like 1-line `export default`, 3-line comment banners,
    or clusters of tiny UI/helper functions) while preserving exact contiguous line ranges,
    100% line coverage, and symbol names. Reduces chunk count ~2-3x for faster embedding.
    Only activates when a file has > 3 chunks so small files keep exact per-symbol spans.
    """
    if len(chunks) <= 3:
        return chunks

    sorted_chunks = sorted(chunks, key=lambda c: (c.start_line, c.end_line))
    merged: list[CodeChunk] = [sorted_chunks[0]]

    for nxt in sorted_chunks[1:]:
        prev = merged[-1]
        prev_len = prev.end_line - prev.start_line + 1
        nxt_len = nxt.end_line - nxt.start_line + 1
        gap = nxt.start_line - prev.end_line - 1

        # Never merge overlapping windows produced by splitting a large block
        if gap < 0 or gap > 4:
            merged.append(nxt)
            continue

        new_start = prev.start_line
        new_end = nxt.end_line
        combined_lines = new_end - new_start + 1
        if combined_lines > MAX_CHUNK_LINES:
            merged.append(nxt)
            continue

        should_merge = (
            (prev.symbol_name == "<module_top_level>" and prev_len <= TINY_TOPLEVEL_LINES)
            or (nxt.symbol_name == "<module_top_level>" and nxt_len <= TINY_TOPLEVEL_LINES)
            or (prev_len <= SMALL_CHUNK_MERGE_LINES and nxt_len <= SMALL_CHUNK_MERGE_LINES)
        )
        if not should_merge:
            merged.append(nxt)
            continue

        combined_content = "\n".join(all_lines[new_start - 1:new_end])
        if len(combined_content) > MAX_CHUNK_CHARS:
            merged.append(nxt)
            continue

        merged[-1] = CodeChunk(
            file_path=prev.file_path,
            start_line=new_start,
            end_line=new_end,
            symbol_name=_join_symbols(prev.symbol_name, nxt.symbol_name),
            language=prev.language,
            content=combined_content,
        )

    return merged


def chunk_file(file_path: str, content: str) -> list[CodeChunk]:
    """
    Split a source file into fast, structure-aware chunks with exact 1-based line numbers
    and 100% coverage of non-empty lines.
    """
    if not content or not content.strip():
        return []

    ext = Path(file_path).suffix.lower()
    lang = EXTENSION_TO_LANG.get(ext)
    all_lines = content.splitlines()

    if lang == "python":
        try:
            chunks = _chunk_python_builtin_ast(file_path, content, all_lines)
            if chunks:
                return _coalesce_chunks(chunks, all_lines)
        except SyntaxError:
            pass

    if ext == ".md":
        chunks = _chunk_markdown(file_path, all_lines)
        if chunks:
            return chunks

    if lang and ENABLE_TREESITTER_DOWNLOAD:
        ts_chunks = _try_treesitter_chunk(file_path, content, all_lines, lang)
        if ts_chunks:
            return _coalesce_chunks(ts_chunks, all_lines)

    if lang in BRACE_LANGS:
        chunks = _chunk_brace_structural(file_path, all_lines, lang)
        if chunks:
            return _coalesce_chunks(chunks, all_lines)

    return _split_lines_bounded(
        file_path=file_path,
        lines=all_lines,
        base_start_line=1,
        symbol_name=None,
        language=lang or ext.lstrip(".") or "text",
    )
