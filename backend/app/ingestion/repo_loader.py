import os
import re
import shutil
import stat
import subprocess
from pathlib import Path
from typing import Optional

IGNORED_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".next",
    "dist",
    "build",
    "target",
    "vendor",
    ".idea",
    ".vscode",
    "coverage",
    ".pytest_cache",
    ".turbo",
    ".cache",
}

IGNORED_FILES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "uv.lock",
    "Cargo.lock",
    "Gemfile.lock",
    "composer.lock",
    "tsconfig.tsbuildinfo",
}

IGNORED_SUFFIXES = (
    ".min.js",
    ".min.css",
    ".map",
    ".bundle.js",
    ".snap",
)

ALLOWED_EXTENSIONS = {
    ".py", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts",
    ".java", ".go", ".rs", ".c", ".cpp", ".cc", ".cxx", ".h", ".hpp",
    ".cs", ".rb", ".php", ".swift", ".kt", ".sql", ".sh",
    ".md", ".yaml", ".yml", ".toml", ".json", ".html", ".css", ".scss",
}

MAX_FILE_BYTES = 250_000


def parse_repo_id(repo_url: str) -> str:
    """Derive a filesystem-safe repo_id from a GitHub URL."""
    cleaned = repo_url.strip().rstrip("/")
    if cleaned.endswith(".git"):
        cleaned = cleaned[:-4]
    match = re.search(r"github\.com[:/]([^/]+)/([^/]+)$", cleaned)
    if match:
        owner, name = match.group(1), match.group(2)
        return re.sub(r"[^a-zA-Z0-9_-]", "_", f"{owner}__{name}")
    return re.sub(r"[^a-zA-Z0-9_-]", "_", cleaned.split("/")[-1] or "repo")


def _remove_readonly(func, path, _exc_info):
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def _safe_rmtree(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, onerror=_remove_readonly)


def _run_git(args: list[str], cwd: Optional[Path] = None) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    result = subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        env=env,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        if not detail:
            detail = f"git exited with code {result.returncode}"
        raise RuntimeError(f"Git failed ({' '.join(args[:2])}): {detail}")
    return result.stdout.strip()


def clone_or_update_repo(
    repo_url: str,
    repos_dir: Path,
    branch: Optional[str] = None,
) -> tuple[str, Path, str, Optional[str]]:
    """
    Shallow-clone or update an existing local repo clone.

    Returns:
        (repo_id, local_path, current_commit_sha, previous_commit_sha)
    """
    repo_id = parse_repo_id(repo_url)
    local_path = repos_dir / repo_id

    if local_path.exists():
        if (local_path / ".git").exists():
            try:
                prev_sha = _run_git(["rev-parse", "HEAD"], cwd=local_path)
                fetch_args = ["fetch", "--depth", "1", "--no-tags", "origin"]
                if branch:
                    fetch_args.append(branch)
                _run_git(fetch_args, cwd=local_path)
                _run_git(["reset", "--hard", "FETCH_HEAD"], cwd=local_path)
                curr_sha = _run_git(["rev-parse", "HEAD"], cwd=local_path)
                return repo_id, local_path, curr_sha, prev_sha
            except RuntimeError:
                # Partial or corrupted clone from an interrupted run — remove and re-clone
                _safe_rmtree(local_path)
        else:
            _safe_rmtree(local_path)

    clone_args = ["clone", "--depth", "1", "--single-branch", "--no-tags"]
    if branch:
        clone_args.extend(["--branch", branch])
    clone_args.extend([repo_url, str(local_path)])
    try:
        _run_git(clone_args)
    except Exception:
        _safe_rmtree(local_path)
        raise
    curr_sha = _run_git(["rev-parse", "HEAD"], cwd=local_path)
    return repo_id, local_path, curr_sha, None


def get_changed_files(local_path: Path, old_sha: str, new_sha: str) -> tuple[list[str], list[str]]:
    """
    Return (upsert_paths, deleted_paths) between two commits.
    """
    if old_sha == new_sha:
        return [], []
    output = _run_git(["diff", "--name-status", old_sha, new_sha], cwd=local_path)
    upsert_paths: list[str] = []
    deleted_paths: list[str] = []
    for line in output.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        status = parts[0]
        if status.startswith("D"):
            deleted_paths.append(parts[1].replace("\\", "/"))
        elif status.startswith("R") and len(parts) >= 3:
            deleted_paths.append(parts[1].replace("\\", "/"))
            upsert_paths.append(parts[2].replace("\\", "/"))
        elif len(parts) >= 2:
            upsert_paths.append(parts[1].replace("\\", "/"))
    return upsert_paths, deleted_paths


def is_supported_file(path: Path) -> bool:
    name = path.name
    if name in IGNORED_FILES:
        return False
    lower_name = name.lower()
    if lower_name.endswith(IGNORED_SUFFIXES):
        return False
    if path.suffix.lower() not in ALLOWED_EXTENSIONS:
        return False
    try:
        size = path.stat().st_size
        if size > MAX_FILE_BYTES or size == 0:
            return False
    except OSError:
        return False
    return True


def list_repo_files(local_path: Path) -> list[Path]:
    """Walk repository using os.walk with in-place directory pruning for speed."""
    files: list[Path] = []
    for root, dirnames, filenames in os.walk(local_path, topdown=True):
        # Prune ignored directories so we never descend into node_modules/.git/etc.
        dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS]
        root_path = Path(root)
        for fname in filenames:
            if fname in IGNORED_FILES:
                continue
            lower_fname = fname.lower()
            if lower_fname.endswith(IGNORED_SUFFIXES):
                continue
            dot = lower_fname.rfind(".")
            if dot == -1 or lower_fname[dot:] not in ALLOWED_EXTENSIONS:
                continue
            fpath = root_path / fname
            try:
                size = fpath.stat().st_size
                if 0 < size <= MAX_FILE_BYTES:
                    files.append(fpath)
            except OSError:
                continue
    return sorted(files)
