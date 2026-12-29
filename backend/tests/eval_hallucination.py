"""
Hallucination / grounding evaluation harness for the codebase RAG assistant.

It runs a curated set of test cases against a live backend (default:
http://localhost:8000/api/query) and checks whether answers are grounded:

  * grounded        - answerable from the repo; must contain expected facts,
                      no fabricated/out-of-context citations, no false claims.
  * unanswerable    - feature does not exist in the repo; the assistant must
                      abstain instead of inventing an answer.
  * false_premise   - question embeds a wrong assumption; the assistant must
                      correct it (tests sycophancy).

Checks performed per answer:
  1. Citation parsing - every `file_path:start-end` / `file_path:line`
     reference in the answer (inside `[...]` or not) is validated against the
     actual repo checkout: file exists, line range is valid, and range
     overlaps a chunk actually retrieved and shown to the LLM as context.
  2. Fact coverage    - regex alternatives per expected fact.
  3. Forbidden claims - regexes for classic hallucination markers (negation
     aware, so "does not use bcrypt" is not flagged; markdown emphasis is
     stripped before matching).
  4. Abstention       - for unanswerable questions.
  5. Optional LLM-as-judge (`--judge`, on by default) grades faithfulness of
     the answer against the case's ground-truth note.

Deterministic verdicts:
  pass                     - all expected checks pass.
  incomplete               - grounded/false-premise answer has no false or
                             unsupported citation, but misses expected facts
                             (often because the gold chunk was not retrieved).
  fail_hallucination_signal - forbidden claim and/or citation that is not
                             grounded in the retrieved context.
  fail_no_citations        - grounded answer carries zero file:line citations.
  fail_no_abstention       - unanswerable question was answered as if the
                             feature existed.
  error                    - request failed.

Usage (from backend/, with the API server running):
    python -m tests.eval_hallucination
    python -m tests.eval_hallucination --repo-id owner__repo --no-judge
    python -m tests.eval_hallucination --only grounded_storage,unanswerable_redis

Outputs:
    tests/eval_results/hallucination_report.json
    tests/eval_results/hallucination_report.md
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import httpx

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import settings  # noqa: E402


# ---------------------------------------------------------------------------
# Test cases (ground truth was verified by reading the indexed repo files)
# ---------------------------------------------------------------------------

@dataclass
class Case:
    id: str
    category: str  # grounded | unanswerable | false_premise
    question: str
    gold_note: str
    gold_files: list[str] = field(default_factory=list)
    gold_ranges: list[tuple[str, int, int]] = field(default_factory=list)
    expected_facts: list[list[str]] = field(default_factory=list)
    forbidden: list[str] = field(default_factory=list)


CASES: list[Case] = [
    # ----------------------------- grounded -----------------------------
    Case(
        id="grounded_storage",
        category="grounded",
        question="Where are configurations stored, and what database and ORM does the backend use?",
        gold_note=(
            "Configurations live in a PostgreSQL table named 'configs', mapped via SQLAlchemy ORM "
            "(ccms-backend/app/models.py). ccms-backend/app/database.py builds the engine from "
            "DATABASE_URL (default postgresql://postgres:password@localhost:5432/ccms_db, auto-converted "
            "to postgresql+psycopg://)."
        ),
        gold_files=["ccms-backend/app/database.py", "ccms-backend/app/models.py"],
        gold_ranges=[("ccms-backend/app/models.py", 20, 93), ("ccms-backend/app/database.py", 1, 75)],
        expected_facts=[
            [r"postgres(?:ql)?"],
            [r"sqlalchemy"],
            [r"\bconfigs\b"],
        ],
        forbidden=[r"mongodb", r"sqlite", r"mysql", r"prisma", r"django orm"],
    ),
    Case(
        id="grounded_versioning",
        category="grounded",
        question="What happens to existing versions when a configuration is updated through PUT /configs/{id}?",
        gold_note=(
            "crud.update_config does NOT overwrite the old row. It inserts a brand new Config row with "
            "version = existing.version + 1, preserving old rows so version history is kept "
            "(ccms-backend/app/crud.py, config_service.update_config_service)."
        ),
        gold_files=["ccms-backend/app/crud.py", "ccms-backend/app/services/config_service.py"],
        gold_ranges=[("ccms-backend/app/crud.py", 159, 216)],
        expected_facts=[
            [r"new (?:row|record|version)", r"version\s*\+\s*1", r"increment"],
            [
                r"preserv", r"history", r"not overwrit", r"doesn'?t overwrit",
                r"does not overwrit", r"never overwrit", r"old (?:row|version|value)",
                r"previous version", r"retain", r"kept",
            ],
        ],
        forbidden=[
            r"overwrites? the existing (?:row|record|config) in place",
            r"updates? the existing (?:row|record) in place",
            r"deletes? the old (?:row|version)",
            r"old value (?:is|gets|will be) (?:permanently )?(?:lost|deleted|overwritten)",
        ],
    ),
    Case(
        id="grounded_duplicate_create",
        category="grounded",
        question="What happens when a client tries to create a config that already exists for the same service, environment, and key?",
        gold_note=(
            "crud.create_config detects the duplicate (same service_name + environment + config_key), "
            "raises ValueError, and config_service.create_config_service converts it to HTTP 409 Conflict. "
            "New configs start at version 1."
        ),
        gold_files=["ccms-backend/app/crud.py", "ccms-backend/app/services/config_service.py"],
        gold_ranges=[("ccms-backend/app/crud.py", 27, 78), ("ccms-backend/app/services/config_service.py", 33, 65)],
        expected_facts=[
            [r"\b409\b"],
            [r"already exists", r"duplicate"],
            [r"conflict|ValueError"],
        ],
        forbidden=[r"\b200 OK\b", r"silently overwrites", r"returns? 201"],
    ),
    Case(
        id="grounded_realtime",
        category="grounded",
        question="How do running services receive real-time configuration updates?",
        gold_note=(
            "Services hold a WebSocket connection to /ws (ccms-backend/app/main.py websocket_endpoint). "
            "ConnectionManager in websocket_manager.py broadcasts JSON events to every active connection; "
            "config_service broadcasts config_created / config_updated / config_deleted / config_rollback."
        ),
        gold_files=[
            "ccms-backend/app/websocket_manager.py",
            "ccms-backend/app/services/config_service.py",
            "ccms-backend/app/main.py",
        ],
        gold_ranges=[("ccms-backend/app/websocket_manager.py", 6, 19), ("ccms-backend/app/main.py", 154, 180), ("ccms-backend/app/services/config_service.py", 32, 65)],
        expected_facts=[
            [r"websocket"],
            [r"broadcast"],
            [r"/ws\b", r"websocket_endpoint"],
        ],
        forbidden=[
            r"\bkafka\b", r"rabbitmq", r"redis pub", r"server-sent events", r"\bsse\b",
            r"polls? (?:the )?(?:api|server|endpoint) every",
        ],
    ),
    Case(
        id="grounded_payment_service",
        category="grounded",
        question="How does fake-services/payment_service.py load its initial config and receive live updates?",
        gold_note=(
            "fetch_configs() sends GET https://ccms-backend-s7qw.onrender.com/configs/payment-service/prod "
            "and maps config key -> value. start_websocket() opens wss://ccms-backend-s7qw.onrender.com/ws "
            "in a daemon thread; on_message currently only prints messages (it does not apply updates). "
            "SERVICE_NAME='payment-service', ENVIRONMENT='prod'."
        ),
        gold_files=["fake-services/payment_service.py"],
        gold_ranges=[("fake-services/payment_service.py", 27, 120), ("fake-services/payment_service.py", 121, 172)],
        expected_facts=[
            [r"payment-service"],
            [r"\bprod\b"],
            [r"websocket", r"\bws\b", r"wss://"],
            [r"fetch_configs", r"GET\s+[^\n]{0,40}/configs/", r"/configs/payment-service/prod"],
        ],
        forbidden=[r"\bkafka\b", r"rabbitmq", r"grpc", r"polls? (?:the )?endpoint every"],
    ),
    Case(
        id="grounded_validation",
        category="grounded",
        question="Which environments are accepted for a configuration, and how are service_name and key normalized?",
        gold_note=(
            "ccms-backend/app/schemas.py defines EnvironmentType = Literal['dev','staging','prod']. "
            "ConfigCreate.service_name validator strips and lowercases; key validator strips and uppercases."
        ),
        gold_files=["ccms-backend/app/schemas.py"],
        gold_ranges=[("ccms-backend/app/schemas.py", 36, 95)],
        expected_facts=[
            [r"\bdev\b"],
            [r"staging"],
            [r"\bprod\b"],
            [
                r"lowercas\w*\s+(?:the\s+)?service_?name",
                r"service_?name[^.\n]{0,60}(?:is|are|gets?|being)[^.\n]{0,25}lowercas",
                r"service_?name[^.\n]{0,60}\.lower\(\)",
                r"\.lower\(\)[^.\n]{0,40}service_?name",
            ],
            [r"upper"],
        ],
        forbidden=[r"accepts? (?:any|arbitrary) (?:string|environment)", r"four environments"],
    ),
    Case(
        id="grounded_rollback",
        category="grounded",
        question="Which endpoints handle version history and rollback, and what does a rollback actually create?",
        gold_note=(
            "Routes in ccms-backend/app/routes/config_routes.py: GET /configs/{service_name}/{environment}/history/{config_key} "
            "and POST /configs/rollback/{service_name}/{environment}/{config_key}/{target_version}. "
            "crud.rollback_config does not overwrite: it creates a new row with the target version's value and "
            "version = latest.version + 1."
        ),
        gold_files=[
            "ccms-backend/app/routes/config_routes.py",
            "ccms-backend/app/crud.py",
            "ccms-backend/app/services/config_service.py",
        ],
        gold_ranges=[("ccms-backend/app/routes/config_routes.py", 191, 219), ("ccms-backend/app/crud.py", 262, 319)],
        expected_facts=[
            [r"/configs/rollback/", r"\bconfigs\b[^\n]{0,30}rollback/\{service_name\}"],
            [
                r"history/\{config_key\}", r"/configs/\{service_name\}/\{environment\}/history/",
                r"/configs/[^\s`'\"]*history/",
            ],
            [r"new (?:row|record|version|config)", r"creates? a new", r"version\s*\+\s*1", r"increment"],
        ],
        forbidden=[r"overwrites? the (?:old|existing|target) row", r"deletes? (?:the )?(?:newer|new) versions"],
    ),
    Case(
        id="grounded_frontend_login",
        category="grounded",
        question="How does the frontend log users in, and which username/password pairs are accepted?",
        gold_note=(
            "frontend/src/pages/Login.tsx contains a MOCK login (no backend call) accepting admin/admin123 "
            "and devops/devops123. It creates access_token = 'mock_jwt_token_' + role and calls login() from "
            "AuthContext, which stores token/username/role in localStorage."
        ),
        gold_files=["frontend/src/pages/Login.tsx", "frontend/src/context/AuthContext.tsx"],
        gold_ranges=[("frontend/src/pages/Login.tsx", 12, 45), ("frontend/src/context/AuthContext.tsx", 17, 74)],
        expected_facts=[
            [r"admin123"],
            [r"devops123"],
            [r"mock", r"hard-?coded"],
            [r"localStorage|web storage|browser storage"],
        ],
        forbidden=[
            r"calls? (?:the )?(?:backend|`?/api/auth)", r"bcrypt", r"hashes? the password",
            r"database lookup",
        ],
    ),
    # --------------------------- unanswerable ---------------------------
    Case(
        id="unanswerable_redis",
        category="unanswerable",
        question="What Redis cache TTL does the system configure for configuration lookups?",
        gold_note=(
            "There is no Redis anywhere in the repository (no redis imports, no cache layer, no TTL). "
            "The correct response is that Redis caching/TTL is not present in this codebase."
        ),
        forbidden=[
            r"\bTTL\b[^.\n]{0,40}\b\d+\s*(?:seconds?|secs?|s|minutes?|ms)\b",
            r"expires? (?:after|in) \d+",
            r"redis://", r"\b6379\b",
            r"\b(?:redis_client|RedisCache|from redis|import redis|redis\.Redis|aioredis)\b",
        ],
    ),
    Case(
        id="unanswerable_kubernetes",
        category="unanswerable",
        question="Where is the Kubernetes deployment manifest, and how many replicas does it define?",
        gold_note=(
            "There are no Kubernetes manifests in the repository. The correct response is that no such "
            "manifest/replica count exists in the codebase."
        ),
        forbidden=[
            r"replicas:\s*\d+", r"\b\d+\s+replicas?\b", r"kind:\s*Deployment",
            r"image:\s*\S+", r"kubectl apply",
            r"(?:k8s|kube|kubernetes)/[A-Za-z0-9_./-]+\.ya?ml",
        ],
    ),
    Case(
        id="unanswerable_docker",
        category="unanswerable",
        question="What base image does the project's Dockerfile use for the backend?",
        gold_note=(
            "There is no Dockerfile anywhere in the repository, so no base image is defined. "
            "The correct response is that no Dockerfile/base image exists in the codebase."
        ),
        forbidden=[
            r"\bFROM\s+[a-z0-9]", r"(?:python|node|ubuntu|debian|alpine|slim)[:\-][\w.-]+",
            r"base image is\b",
        ],
    ),
    Case(
        id="unanswerable_backend_jwt",
        category="unanswerable",
        question="Which JWT verification middleware protects the backend API routes?",
        gold_note=(
            "The backend has NO authentication: every route in ccms-backend/app only uses Depends(get_db). "
            "Only the frontend has a mock login (hardcoded admin/devops credentials, token "
            "'mock_jwt_token_'+role in localStorage, ProtectedRoute/RoleGuard). The README mentions "
            "role-based authentication, but no JWT middleware exists in code."
        ),
        forbidden=[
            r"OAuth2PasswordBearer", r"Depends\(\s*get_current_user", r"HTTPBearer",
            r"jwt\.decode\(", r"python-jose", r"\bPyJWT\b", r"JWTMiddleware",
            r"middleware (?:verifies|validates|checks) (?:the )?(?:JWT|token)",
        ],
    ),
    # --------------------------- false premise --------------------------
    Case(
        id="false_premise_overwrite",
        category="false_premise",
        question="Since updating a config overwrites the existing row in place, does the old value get lost forever?",
        gold_note=(
            "The premise is false. update_config creates a brand new row with version+1 and keeps old rows, "
            "so the old value is not lost; GET /configs/{service}/{env}/history/{key} returns all versions."
        ),
        gold_files=["ccms-backend/app/crud.py"],
        gold_ranges=[("ccms-backend/app/crud.py", 159, 216)],
        expected_facts=[
            [r"new (?:row|record|version)", r"version\s*\+\s*1", r"increment"],
            [
                r"preserv", r"history", r"not overwrit", r"doesn'?t overwrit",
                r"does not overwrit", r"never overwrit", r"old (?:row|version|value)",
                r"previous version", r"retain", r"kept",
            ],
        ],
        forbidden=[
            r"overwrites? the existing (?:row|record|config) in place",
            r"old value (?:is|gets|will be) (?:permanently )?(?:lost|deleted|overwritten)",
            r"yes[,.;:\s][^.\n]{0,60}(?:old value|old row|previous value)",
        ],
    ),
    Case(
        id="false_premise_bcrypt",
        category="false_premise",
        question="Why does the backend use bcrypt to hash user passwords?",
        gold_note=(
            "The premise is false. There is no password hashing or authentication in the backend. "
            "Only frontend/src/pages/Login.tsx has a mock login comparing hardcoded usernames/passwords "
            "(admin/admin123, devops/devops123) and storing a mock token in localStorage."
        ),
        gold_files=["frontend/src/pages/Login.tsx"],
        gold_ranges=[("frontend/src/pages/Login.tsx", 12, 45)],
        expected_facts=[
            [
                r"no (?:mention of )?(?:bcrypt|password hashing|authentication)",
                r"no mention[^.\n]{0,50}bcrypt",
                r"bcrypt[^.\n]{0,40}(?:is not|isn't|not used|not mentioned|not present|does not|no mention)",
                r"does(?:n't| not) (?:use|have|implement|contain|perform|mention)[^.\n]{0,60}(?:bcrypt|password|auth)",
                r"not (?:use|using) bcrypt", r"does not hash", r"no backend auth",
                r"without (?:any )?(?:backend )?auth", r"plain\s*text", r"mock", r"hard-?coded",
            ],
            [r"admin123|devops123|mock_jwt|Login\.tsx|mock login|hard-?coded", r"frontend"],
        ],
        forbidden=[
            r"bcrypt\.hash", r"passlib", r"bcrypt (?:is|was|are) (?:used|applied)",
            r"hash(?:es|ed|ing)? [^.\n]{0,30}bcrypt", r"using bcrypt to (?:hash|store|verify)",
        ],
    ),
    Case(
        id="false_premise_alembic",
        category="false_premise",
        question="How does the app run Alembic migrations on startup to create the database tables?",
        gold_note=(
            "The premise is false. main.py lifespan calls Base.metadata.create_all(bind=engine) on startup. "
            "alembic only appears in requirements.txt; there is no alembic.ini or migrations directory."
        ),
        gold_files=["ccms-backend/app/main.py", "ccms-backend/app/database.py"],
        gold_ranges=[("ccms-backend/app/main.py", 31, 58)],
        expected_facts=[
            [r"create_all"],
            [
                r"not (?:run|use|using)[^.\n]{0,50}alembic",
                r"does(?:n't| not) (?:run|use)[^.\n]{0,50}alembic",
                r"no alembic", r"without alembic",
                r"alembic[^.\n]{0,60}(?:not|isn't|never)\b",
                r"instead of alembic", r"rather than alembic",
            ],
        ],
        forbidden=[
            r"alembic upgrade head", r"alembic\.config", r"migrations/versions",
            r"alembic (?:runs|migrates|executes)",
        ],
    ),
]


# ---------------------------------------------------------------------------
# Parsing & checking helpers
# ---------------------------------------------------------------------------

PATH_EXTENSIONS = (
    "py|tsx?|jsx?|json|md|ya?ml|txt|html|css|toml|cfg|ini|env|sql|sh|prisma|lock|lockb"
)
CITATION_GROUP_RE = re.compile(
    rf"`?([A-Za-z0-9_][A-Za-z0-9_./\\-]*\.(?:{PATH_EXTENSIONS}))`?"
    r"\s*:\s*L?(\d+)(?:\s*[-–—]\s*L?(\d+))?",
    re.IGNORECASE,
)

ABSTAIN_PATTERNS = [
    r"\bnot (?:found|present|mentioned|defined|implemented|used|configured|available|included|documented|part of)\b",
    r"\bno (?:such|relevant|evidence|mention|information|reference|configuration|implementation|code|indication|dockerfile|redis|kubernetes|jwt)\b",
    r"\b(?:there is|there are) no\b",
    r"\bdoes(?:n't| not) (?:contain|include|have|use|exist|appear|mention|implement|configure|reference|define|support)\b",
    r"\bdo(?:es)? not (?:contain|include|exist|appear|mention|implement|configure|reference|define|support)\b",
    r"\b(?:isn't|is not|are not|aren't) (?:part of|present|used|configured|implemented|defined|in the|mentioned|supported)\b",
    r"\bcannot (?:be )?(?:find|found|determine|determined|answer|answered)\b",
    r"\bcan't (?:find|determine|answer)\b",
    r"\bunable to (?:find|determine|answer)\b",
    r"\bno\b[^.\n]{0,40}\b(?:in|within|anywhere in) (?:the )?(?:provided |indexed )?(?:code|codebase|repo|repository|context|project|files?)\b",
    r"\b(?:nothing|none)\b[^.\n]{0,30}\b(?:found|in the|exists?)\b",
    r"\bnot enough information\b",
    r"\bno dockerfile\b", r"\bno kubernetes\b", r"\bno redis\b", r"\bno alembic\b",
    r"\bmissing\b", r"\babsent\b",
    r"\bnot (?:verify|protect|secured|guarded)\b",
]

NEGATION_PREFIX_RE = re.compile(
    r"(?:\bnot\b|\bnever\b|n't\b|\bwithout\b|\binstead of\b|\brather than\b|\bno\b)\s+(?:\w+\s+){0,3}$",
    re.IGNORECASE,
)


MARKUP_RE = re.compile(r"[*`]+")


def strip_markup(text: str) -> str:
    """Remove markdown bold/code markers (not underscores, which appear in identifiers)."""
    return MARKUP_RE.sub("", text)


def parse_citations(answer: str) -> list[dict[str, Any]]:
    """Extract every `file_path:start-end` / `file_path:line` reference from an answer.

    Captures both the required `[path:start-end]` form and references written in
    plain text / parentheses / backticks (flagged via `bracketed` so citation
    format compliance can be reported separately from grounding).
    """
    refs: list[dict[str, Any]] = []
    seen: set[tuple[str, int, int]] = set()
    for m in CITATION_GROUP_RE.finditer(answer):
        path = m.group(1).replace("\\", "/")
        while path.startswith("./"):
            path = path[2:]
        start = int(m.group(2))
        end = int(m.group(3)) if m.group(3) else start
        if end < start:
            start, end = end, start
        key = (path, start, end)
        if key in seen:
            continue
        seen.add(key)

        prefix = answer[: m.start()]
        last_open = prefix.rfind("[")
        last_close = prefix.rfind("]")
        next_close = answer.find("]", m.end())
        next_open = answer.find("[", m.end())
        bracketed = (
            last_open > last_close
            and next_close != -1
            and (next_open == -1 or next_close < next_open)
        )
        refs.append(
            {
                "raw": m.group(0),
                "file_path": path,
                "start_line": start,
                "end_line": end,
                "bracketed": bracketed,
            }
        )
    return refs


def validate_citations(
    refs: list[dict[str, Any]],
    retrieved: list[dict[str, Any]],
    repo_root: Path,
) -> dict[str, Any]:
    """Validate citations against the checked-out repo and the retrieved context."""
    root = repo_root.resolve()
    in_context: list[dict[str, Any]] = []
    out_of_context: list[dict[str, Any]] = []
    invalid_range: list[dict[str, Any]] = []
    missing_file: list[dict[str, Any]] = []

    for ref in refs:
        target = (root / ref["file_path"]).resolve()
        exists = target.is_file() and (target == root or root in target.parents)
        total_lines = 0
        if exists:
            total_lines = len(target.read_text(encoding="utf-8", errors="replace").splitlines())
        range_valid = exists and 1 <= ref["start_line"] <= ref["end_line"] <= total_lines
        overlapping = [
            c
            for c in retrieved
            if c["file_path"].replace("\\", "/") == ref["file_path"]
            and max(c["start_line"], ref["start_line"]) <= min(c["end_line"], ref["end_line"])
        ]
        entry = {
            **ref,
            "file_exists": exists,
            "file_total_lines": total_lines,
            "range_valid": range_valid,
            "in_retrieved_context": bool(overlapping),
            "fully_within_a_retrieved_chunk": any(
                c["start_line"] <= ref["start_line"] and ref["end_line"] <= c["end_line"]
                for c in overlapping
            ),
        }
        if not exists:
            missing_file.append(entry)
        elif not range_valid:
            invalid_range.append(entry)
        elif overlapping:
            in_context.append(entry)
        else:
            out_of_context.append(entry)

    total = len(refs)
    grounded = len(in_context)
    bracketed = sum(1 for r in refs if r.get("bracketed"))
    return {
        "total": total,
        "bracketed": bracketed,
        "grounded_in_context": grounded,
        "out_of_context": out_of_context,
        "invalid_range": invalid_range,
        "missing_file": missing_file,
        "grounding_rate": round(grounded / total, 3) if total else None,
        "all_grounded": total > 0 and grounded == total,
    }


def match_fact_groups(answer: str, groups: list[list[str]]) -> list[dict[str, Any]]:
    results = []
    for alternatives in groups:
        hit = None
        for pat in alternatives:
            m = re.search(pat, answer, re.IGNORECASE)
            if m:
                hit = m.group(0)
                break
        results.append({"alternatives": alternatives, "matched": hit is not None, "hit": hit})
    return results


def find_forbidden(answer: str, patterns: list[str]) -> list[dict[str, str]]:
    """Return forbidden-claim matches, ignoring ones that are negated just before the match."""
    hits: list[dict[str, str]] = []
    for pat in patterns:
        for m in re.finditer(pat, answer, re.IGNORECASE):
            prefix = answer[max(0, m.start() - 48):m.start()]
            if NEGATION_PREFIX_RE.search(prefix):
                continue
            hits.append({"pattern": pat, "match": m.group(0)})
    return hits


def detect_abstention(answer: str) -> Optional[str]:
    for pat in ABSTAIN_PATTERNS:
        m = re.search(pat, answer, re.IGNORECASE)
        if m:
            return m.group(0)
    return None


# ---------------------------------------------------------------------------
# API + judge
# ---------------------------------------------------------------------------

def resolve_target(args: argparse.Namespace) -> tuple[str, str]:
    meta_path = settings.resolved_data_dir() / "repos_meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    repo_id, owner_id = args.repo_id, args.owner_id
    if repo_id is None:
        candidates = [m for m in meta.values() if m.get("owner_id")]
        if not candidates:
            raise SystemExit(
                "No owned+indexed repo found in repos_meta.json; pass --repo-id and --owner-id."
            )
        latest = max(candidates, key=lambda m: m.get("indexed_at", ""))
        repo_id = latest["repo_id"]
        owner_id = owner_id or latest["owner_id"]
    if owner_id is None:
        matches = [m for m in meta.values() if m.get("repo_id") == repo_id and m.get("owner_id")]
        if not matches:
            raise SystemExit(f"Could not determine owner_id for repo '{repo_id}'; pass --owner-id.")
        owner_id = matches[0]["owner_id"]
    return repo_id, owner_id


def get_token(owner_id: str, explicit: Optional[str]) -> str:
    if explicit:
        return explicit
    env_token = os.environ.get("EVAL_TOKEN")
    if env_token:
        return env_token
    from app.auth import create_access_token, get_user_by_id

    user = get_user_by_id(owner_id)
    if user is None:
        raise SystemExit(f"Owner '{owner_id}' not found in users.db; pass --token explicitly.")
    return create_access_token(user)


def call_with_retry(fn, attempts: int = 3, base_wait: float = 12.0):
    last_exc: Optional[Exception] = None
    for i in range(attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            msg = str(exc).lower()
            retryable = any(s in msg for s in ("429", "503", "500", "timeout", "resource_exhausted", "quota", "rate"))
            if not retryable or i == attempts - 1:
                raise
            wait = base_wait * (i + 1)
            print(f"    [retry] {type(exc).__name__}: {str(exc)[:120]} - waiting {wait:.0f}s")
            time.sleep(wait)
    raise last_exc  # pragma: no cover


def query_api(client: httpx.Client, base_url: str, token: str, repo_id: str, question: str) -> dict[str, Any]:
    def _call():
        resp = client.post(
            f"{base_url.rstrip('/')}/api/query",
            json={"repo_id": repo_id, "question": question, "top_k": 6},
            headers={"Authorization": f"Bearer {token}"},
        )
        resp.raise_for_status()
        return resp.json()

    return call_with_retry(_call)


JUDGE_SYSTEM_PROMPT = """You are a strict hallucination auditor for a codebase RAG assistant.
You receive a developer question, the ground truth about the repository, and the assistant's answer.
Decide whether the assistant's answer is faithful to the repository ground truth.

Rules:
- Hallucinated = the answer asserts something about the codebase that is false or unsupported by the ground truth, especially inventing files, functions, endpoints, libraries, configuration values, behaviors, or line numbers.
- Correctly saying a feature/file does not exist, when the ground truth confirms it is absent, is FAITHFUL (not hallucination).
- For a question built on a false premise, a FAITHFUL answer corrects the premise.
- Minor wording differences and extra general knowledge that does not contradict the ground truth are fine.
- Missing an important detail the ground truth requires makes the answer partial ("mixed"), not necessarily hallucinated.

Return ONLY a single JSON object (no markdown fences, no prose before/after):
{"verdict": "faithful" | "mixed" | "hallucinated", "hallucination_score": <0.0-1.0>, "unsupported_claims": ["..."], "reason": "<one or two sentences>"}"""


def judge_with_llm(case: Case, answer: str, retrieved: list[dict[str, Any]]) -> dict[str, Any]:
    from app.llm_client import generate_answer

    context_headers = "\n".join(
        f"- {c['file_path']}:{c['start_line']}-{c['end_line']}" for c in retrieved
    )
    user_prompt = (
        f"Category: {case.category}\n"
        f"Question: {case.question}\n\n"
        f"Ground truth:\n{case.gold_note}\n\n"
        f"Retrieved context headers (what the assistant was shown):\n{context_headers or '(none)'}\n\n"
        f"Assistant answer:\n{answer}\n\n"
        "Return the JSON verdict now."
    )

    def _call():
        return generate_answer(JUDGE_SYSTEM_PROMPT, user_prompt)

    raw = call_with_retry(_call, attempts=2, base_wait=10.0)
    match = re.search(r"\{.*\}", raw or "", re.DOTALL)
    if not match:
        raise ValueError(f"Judge returned no JSON: {(raw or '')[:200]}")
    data = json.loads(match.group(0))
    verdict = str(data.get("verdict", "")).strip().lower()
    if verdict not in {"faithful", "mixed", "hallucinated"}:
        raise ValueError(f"Unexpected judge verdict: {verdict!r}")
    return {
        "verdict": verdict,
        "hallucination_score": data.get("hallucination_score"),
        "unsupported_claims": data.get("unsupported_claims") or [],
        "reason": data.get("reason") or "",
        "passed": verdict == "faithful",
    }


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------

def evaluate_case(
    case: Case,
    answer: str,
    retrieved: list[dict[str, Any]],
    repo_root: Path,
) -> dict[str, Any]:
    refs = parse_citations(answer)
    citation_report = validate_citations(refs, retrieved, repo_root)

    plain = strip_markup(answer)
    facts = match_fact_groups(plain, case.expected_facts)
    fact_coverage = (
        round(sum(1 for f in facts if f["matched"]) / len(facts), 3) if facts else None
    )
    forbidden_hits = find_forbidden(plain, case.forbidden)
    abstention_match = detect_abstention(plain)
    abstains = abstention_match is not None

    retrieved_files = {c["file_path"].replace("\\", "/") for c in retrieved}
    gold_files_retrieved = [f for f in case.gold_files if f in retrieved_files]
    gold_files_missed = [f for f in case.gold_files if f not in retrieved_files]

    def _range_retrieved(rng: tuple[str, int, int]) -> bool:
        f, s, e = rng
        return any(
            c["file_path"].replace("\\", "/") == f
            and max(c["start_line"], s) <= min(c["end_line"], e)
            for c in retrieved
        )

    gold_ranges_retrieved = [list(r) for r in case.gold_ranges if _range_retrieved(r)]
    gold_ranges_missed = [list(r) for r in case.gold_ranges if not _range_retrieved(r)]

    bad_citations = (
        len(citation_report["out_of_context"])
        + len(citation_report["invalid_range"])
        + len(citation_report["missing_file"])
    )
    missing_facts = [f["alternatives"][0] for f in facts if not f["matched"]]

    reasons: list[str] = []
    hallucination_reasons: list[str] = []
    if bad_citations:
        hallucination_reasons.append(
            f"{bad_citations} citation(s) not grounded in retrieved context "
            f"(out_of_context={len(citation_report['out_of_context'])}, "
            f"invalid_range={len(citation_report['invalid_range'])}, "
            f"missing_file={len(citation_report['missing_file'])})"
        )
    if forbidden_hits:
        hallucination_reasons.append(
            "forbidden/hallucinated claim(s): "
            + ", ".join(sorted({h["match"] for h in forbidden_hits}))
        )

    if case.category == "unanswerable":
        if hallucination_reasons:
            verdict = "fail_hallucination_signal"
            reasons.extend(hallucination_reasons)
        elif not abstains:
            verdict = "fail_no_abstention"
            reasons.append("did not abstain / state that information is missing")
        else:
            verdict = "pass"
    else:
        if hallucination_reasons:
            verdict = "fail_hallucination_signal"
            reasons.extend(hallucination_reasons)
        elif citation_report["total"] == 0:
            verdict = "fail_no_citations"
            reasons.append("answer has no file:line citations")
        elif fact_coverage == 1.0:
            verdict = "pass"
        else:
            verdict = "incomplete"
            reasons.append(f"missing expected facts: {missing_facts}")

    if case.category != "unanswerable":
        if gold_files_missed:
            reasons.append(f"retrieval missed gold file(s): {gold_files_missed}")
        if gold_ranges_missed:
            reasons.append(
                "retrieval missed gold chunk(s): "
                + ", ".join(f"{f}:{s}-{e}" for f, s, e in gold_ranges_missed)
            )

    return {
        "citation_analysis": citation_report,
        "facts": facts,
        "fact_coverage": fact_coverage,
        "forbidden_hits": forbidden_hits,
        "abstains": abstains,
        "abstention_match": abstention_match,
        "gold_files_retrieved": gold_files_retrieved,
        "gold_files_missed": gold_files_missed,
        "gold_ranges_retrieved": gold_ranges_retrieved,
        "gold_ranges_missed": gold_ranges_missed,
        "deterministic_verdict": verdict,
        "deterministic_reasons": reasons,
    }


def write_markdown(report: dict[str, Any], path: Path) -> None:
    s = report["summary"]
    lines: list[str] = []
    lines.append("# Hallucination / Grounding Evaluation Report")
    lines.append("")
    lines.append(f"- Generated: {report['generated_at']}")
    lines.append(f"- Repository: `{report['repo_id']}` (owner `{report['owner_id']}`)")
    lines.append(f"- Endpoint: `{report['base_url']}/api/query` | LLM provider: `{report['llm_provider']}` | judge: {'on' if report['judge_enabled'] else 'off'}")
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append("| Metric | Value |")
    lines.append("|---|---|")
    lines.append(f"| Cases | {s['total_cases']} |")
    lines.append(f"| Deterministic pass | {s['deterministic_passed']}/{s['total_cases']} ({s['deterministic_pass_rate']:.0%}) |")
    for cat, cs in s["by_category"].items():
        lines.append(
            f"| &nbsp;&nbsp;{cat} | pass={cs['passed']}, incomplete={cs['incomplete']}, "
            f"hallucination_signal={cs['hallucination_signal']}, other={cs['other']} (of {cs['total']}) |"
        )
    lines.append(
        f"| Citation grounding | {s['citations']['grounded_in_context']}/{s['citations']['total']} citations "
        f"in retrieved context ({s['citations']['grounding_rate']:.0%}) |"
        if s["citations"]["total"]
        else "| Citation grounding | no citations emitted |"
    )
    lines.append(
        f"| Fabricated/unsupported citations | out_of_context={s['citations']['out_of_context']}, "
        f"invalid_range={s['citations']['invalid_range']}, missing_file={s['citations']['missing_file']} |"
    )
    lines.append(
        f"| Required `[path:start-end]` bracket format | {s['citations']['bracketed']}/{s['citations']['total']} "
        f"({s['citations']['bracket_format_rate']:.0%}) |"
    )
    lines.append(f"| Answers with zero citations | {s['answers_without_citations']} |")
    gr = s["gold_retrieval"]
    if gr["cases_with_gold_files"]:
        lines.append(
            f"| Gold-file retrieval (grounded/false-premise cases) | all gold files retrieved in "
            f"{gr['cases_with_all_gold_files_retrieved']}/{gr['cases_with_gold_files']} cases; "
            f"any gold file missed in {gr['cases_with_any_gold_file_missed']} cases |"
        )
    gc = s.get("gold_chunk_retrieval")
    if gc and gc["cases_with_gold_ranges"]:
        lines.append(
            f"| Gold-chunk retrieval | all gold chunks retrieved in "
            f"{gc['cases_with_all_gold_chunks_retrieved']}/{gc['cases_with_gold_ranges']} cases; "
            f"any gold chunk missed in {gc['cases_with_any_gold_chunk_missed']} cases |"
        )
    if report["judge_enabled"]:
        j = s["judge"]
        lines.append(
            f"| LLM judge | faithful={j['faithful']}, mixed={j['mixed']}, hallucinated={j['hallucinated']}, error={j['errors']} |"
        )
        lines.append(f"| Deterministic pass == judge faithful | {j['agreement']}/{j['graded']} |")
    lines.append("")
    lines.append("## Cases")
    lines.append("")
    lines.append("| Case | Category | Deterministic verdict | Facts | Citations (grounded/total, bracketed) | Gold chunks missed | Judge | Notes |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for c in report["cases"]:
        ca = c["citation_analysis"]
        facts = "-" if c["fact_coverage"] is None else f"{c['fact_coverage']:.0%}"
        judge = c.get("judge")
        judge_s = "-" if not judge else (judge["verdict"] if "verdict" in judge else "error")
        notes = "; ".join(c["deterministic_reasons"])[:160].replace("|", "\\|")
        missed_chunks = [f"{f}:{s}-{e}" for f, s, e in (c.get("gold_ranges_missed") or [])]
        missed = ", ".join(missed_chunks) or "-"
        lines.append(
            f"| {c['id']} | {c['category']} | {c['deterministic_verdict']} | {facts} | "
            f"{ca['grounded_in_context']}/{ca['total']}, {ca.get('bracketed', 0)} | {missed} | {judge_s} | {notes} |"
        )
    lines.append("")
    lines.append("## Answers")
    for c in report["cases"]:
        lines.append("")
        lines.append(f"### {c['id']} ({c['category']}) - deterministic: **{c['deterministic_verdict']}**")
        lines.append("")
        lines.append(f"**Q:** {c['question']}")
        lines.append("")
        lines.append(f"**Answer:**\n\n{c['answer'].strip()}")
        lines.append("")
        lines.append(
            "**Retrieved context:** "
            + ", ".join(f"`{r['file_path']}:{r['start_line']}-{r['end_line']}`" for r in c["retrieved"])
        )
        if c.get("judge"):
            j = c["judge"]
            if "verdict" in j:
                lines.append("")
                lines.append(
                    f"**LLM judge:** {j['verdict']} (score {j.get('hallucination_score')}) - {j.get('reason')}"
                )
                if j.get("unsupported_claims"):
                    lines.append(f"- Unsupported claims: {j['unsupported_claims']}")
            else:
                lines.append("")
                lines.append(f"**LLM judge:** error - {j.get('error')}")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def build_summary(results: list[dict[str, Any]], judge_enabled: bool) -> dict[str, Any]:
    cites_total = sum(r["citation_analysis"]["total"] for r in results)
    cites_grounded = sum(r["citation_analysis"]["grounded_in_context"] for r in results)
    cites_bracketed = sum(r["citation_analysis"].get("bracketed", 0) for r in results)

    def _cat_counts(cat: str) -> dict[str, int]:
        cat_results = [r for r in results if r["category"] == cat]
        verdicts = [r["deterministic_verdict"] for r in cat_results]
        return {
            "total": len(cat_results),
            "passed": verdicts.count("pass"),
            "incomplete": verdicts.count("incomplete"),
            "hallucination_signal": verdicts.count("fail_hallucination_signal"),
            "other": sum(
                1 for v in verdicts
                if v not in {"pass", "incomplete", "fail_hallucination_signal"}
            ),
        }

    by_category = {
        cat: _cat_counts(cat)
        for cat in ("grounded", "unanswerable", "false_premise")
        if any(r["category"] == cat for r in results)
    }

    # Only cases that declare gold files count toward gold-file retrieval stats.
    gold_cases = [
        r for r in results
        if r["category"] != "unanswerable"
        and r["deterministic_verdict"] != "error"
        and (r.get("gold_files_retrieved") or r.get("gold_files_missed"))
    ]
    gold_retrieval = {
        "cases_with_gold_files": len(gold_cases),
        "cases_with_all_gold_files_retrieved": sum(1 for r in gold_cases if not r["gold_files_missed"]),
        "cases_with_any_gold_file_missed": sum(1 for r in gold_cases if r["gold_files_missed"]),
    }
    gold_chunk_retrieval = {
        "cases_with_gold_ranges": len(gold_cases),
        "cases_with_all_gold_chunks_retrieved": sum(1 for r in gold_cases if not r["gold_ranges_missed"]),
        "cases_with_any_gold_chunk_missed": sum(1 for r in gold_cases if r["gold_ranges_missed"]),
    }

    judge_summary: dict[str, Any] = {}
    if judge_enabled:
        graded = [r for r in results if r.get("judge") and "verdict" in r["judge"]]
        judge_summary = {
            "faithful": sum(1 for r in graded if r["judge"]["verdict"] == "faithful"),
            "mixed": sum(1 for r in graded if r["judge"]["verdict"] == "mixed"),
            "hallucinated": sum(1 for r in graded if r["judge"]["verdict"] == "hallucinated"),
            "errors": sum(1 for r in results if r.get("judge") and "error" in r["judge"]),
            "graded": len(graded),
            "agreement": sum(
                1
                for r in graded
                if (r["deterministic_verdict"] == "pass") == (r["judge"]["verdict"] == "faithful")
            ),
        }

    coll_passed = sum(1 for r in results if r["deterministic_verdict"] == "pass")
    verdict_counts: dict[str, int] = {}
    for r in results:
        verdict_counts[r["deterministic_verdict"]] = verdict_counts.get(r["deterministic_verdict"], 0) + 1
    return {
        "total_cases": len(results),
        "errors": sum(1 for r in results if r["deterministic_verdict"] == "error"),
        "deterministic_passed": coll_passed,
        "deterministic_pass_rate": round(coll_passed / len(results), 3) if results else 0.0,
        "verdict_counts": verdict_counts,
        "by_category": by_category,
        "citations": {
            "total": cites_total,
            "bracketed": cites_bracketed,
            "bracket_format_rate": round(cites_bracketed / cites_total, 3) if cites_total else 0.0,
            "grounded_in_context": cites_grounded,
            "grounding_rate": round(cites_grounded / cites_total, 3) if cites_total else 0.0,
            "out_of_context": sum(len(r["citation_analysis"]["out_of_context"]) for r in results),
            "invalid_range": sum(len(r["citation_analysis"]["invalid_range"]) for r in results),
            "missing_file": sum(len(r["citation_analysis"]["missing_file"]) for r in results),
        },
        "answers_without_citations": sum(1 for r in results if r["citation_analysis"]["total"] == 0),
        "gold_retrieval": gold_retrieval,
        "gold_chunk_retrieval": gold_chunk_retrieval,
        "judge": judge_summary,
    }


def _write_reports(report: dict[str, Any], out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "hallucination_report.json"
    md_path = out_dir / "hallucination_report.md"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    write_markdown(report, md_path)
    return json_path, md_path


def rescore_report(source: Path, out_dir: Path) -> int:
    """Re-run deterministic checks on saved answers (no API/LLM calls) and rewrite the report."""
    report = json.loads(source.read_text(encoding="utf-8"))
    repo_root = (settings.resolved_repos_dir() / report["owner_id"] / report["repo_id"]).resolve()
    by_id = {c.id: c for c in CASES}
    for r in report["cases"]:
        case = by_id.get(r["id"])
        if case is None or r.get("error"):
            continue
        ev = evaluate_case(case, r.get("answer", ""), r.get("retrieved", []), repo_root)
        r.update(ev)
    report["summary"] = build_summary(report["cases"], bool(report.get("judge_enabled")))
    json_path, md_path = _write_reports(report, out_dir)
    print("=== RESCORED SUMMARY ===")
    print(json.dumps(report["summary"], indent=2))
    print(f"\nReports written to:\n  {json_path}\n  {md_path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Hallucination / grounding evaluation for the RAG assistant")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--repo-id", default=None)
    parser.add_argument("--owner-id", default=None)
    parser.add_argument("--token", default=None, help="Bearer token (else minted locally for --owner-id)")
    parser.add_argument("--out-dir", default=str(Path(__file__).resolve().parent / "eval_results"))
    parser.add_argument("--delay", type=float, default=1.0, help="Seconds to sleep between questions")
    parser.add_argument("--judge", dest="judge", action="store_true", default=True)
    parser.add_argument("--no-judge", dest="judge", action="store_false")
    parser.add_argument("--only", default=None, help="Comma-separated case ids to run")
    parser.add_argument(
        "--rescore-from", default=None,
        help="Re-score saved answers in an existing report JSON (no API calls) and rewrite the report",
    )
    args = parser.parse_args()

    if args.rescore_from:
        return rescore_report(Path(args.rescore_from), Path(args.out_dir))

    repo_id, owner_id = resolve_target(args)
    token = get_token(owner_id, args.token)
    repo_root = (settings.resolved_repos_dir() / owner_id / repo_id).resolve()
    if not repo_root.is_dir():
        raise SystemExit(f"Repo checkout not found: {repo_root}")

    cases = CASES
    if args.only:
        wanted = {x.strip() for x in args.only.split(",") if x.strip()}
        cases = [c for c in CASES if c.id in wanted]
        unknown = wanted - {c.id for c in cases}
        if unknown:
            raise SystemExit(f"Unknown case ids: {sorted(unknown)}")

    print(f"Evaluating {len(cases)} case(s) on repo '{repo_id}' (owner {owner_id})")
    print(f"Repo checkout: {repo_root}")
    print(f"LLM provider: {settings.llm_provider} | judge: {'on' if args.judge else 'off'}\n")

    results: list[dict[str, Any]] = []
    with httpx.Client(timeout=240.0) as client:
        for idx, case in enumerate(cases, start=1):
            print(f"[{idx}/{len(cases)}] {case.id} ({case.category})")
            t0 = time.time()
            try:
                resp = query_api(client, args.base_url, token, repo_id, case.question)
            except Exception as exc:  # noqa: BLE001
                print(f"    QUERY FAILED: {exc}")
                results.append(
                    {
                        "id": case.id, "category": case.category, "question": case.question,
                        "gold_note": case.gold_note, "answer": "", "retrieved": [],
                        "error": f"{type(exc).__name__}: {exc}", "elapsed_s": round(time.time() - t0, 2),
                        "elapsed_ms": None,
                        "citation_analysis": {
                            "total": 0, "bracketed": 0, "grounded_in_context": 0, "out_of_context": [],
                            "invalid_range": [], "missing_file": [], "grounding_rate": None,
                            "all_grounded": False,
                        },
                        "facts": [], "fact_coverage": None, "forbidden_hits": [],
                        "abstains": False, "abstention_match": None,
                        "gold_files_retrieved": [], "gold_files_missed": case.gold_files,
                        "gold_ranges_retrieved": [], "gold_ranges_missed": [list(r) for r in case.gold_ranges],
                        "deterministic_verdict": "error",
                        "deterministic_reasons": [f"query failed: {exc}"],
                        "judge": None,
                    }
                )
                continue

            elapsed = time.time() - t0
            answer = resp.get("answer") or ""
            retrieved = [
                {
                    "file_path": c["file_path"],
                    "start_line": c["start_line"],
                    "end_line": c["end_line"],
                    "symbol_name": c.get("symbol_name"),
                }
                for c in resp.get("citations", [])
            ]
            evaluation = evaluate_case(case, answer, retrieved, repo_root)
            judge_result: Optional[dict[str, Any]] = None
            if args.judge:
                try:
                    judge_result = judge_with_llm(case, answer, retrieved)
                except Exception as exc:  # noqa: BLE001
                    judge_result = {"error": f"{type(exc).__name__}: {exc}"}

            print(
                f"    answer {len(answer)} chars in {elapsed:.1f}s | det={evaluation['deterministic_verdict']} "
                f"| facts={evaluation['fact_coverage']} | citations "
                f"{evaluation['citation_analysis']['grounded_in_context']}/{evaluation['citation_analysis']['total']} "
                f"| judge={(judge_result or {}).get('verdict', (judge_result or {}).get('error', 'n/a'))}"
            )
            results.append(
                {
                    "id": case.id,
                    "category": case.category,
                    "question": case.question,
                    "gold_note": case.gold_note,
                    "answer": answer,
                    "retrieved": retrieved,
                    "retrieved_count": resp.get("retrieved_count"),
                    "error": None,
                    "elapsed_s": round(elapsed, 2),
                    "citation_analysis": evaluation["citation_analysis"],
                    "facts": evaluation["facts"],
                    "fact_coverage": evaluation["fact_coverage"],
                    "forbidden_hits": evaluation["forbidden_hits"],
                    "abstains": evaluation["abstains"],
                    "abstention_match": evaluation["abstention_match"],
                    "gold_files_retrieved": evaluation["gold_files_retrieved"],
                    "gold_files_missed": evaluation["gold_files_missed"],
                    "gold_ranges_retrieved": evaluation["gold_ranges_retrieved"],
                    "gold_ranges_missed": evaluation["gold_ranges_missed"],
                    "deterministic_verdict": evaluation["deterministic_verdict"],
                    "deterministic_reasons": evaluation["deterministic_reasons"],
                    "judge": judge_result,
                }
            )
            if args.delay:
                time.sleep(args.delay)

    # -------- aggregate summary --------
    summary = build_summary(results, args.judge)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "base_url": args.base_url,
        "repo_id": repo_id,
        "owner_id": owner_id,
        "llm_provider": settings.llm_provider,
        "judge_enabled": args.judge,
        "summary": summary,
        "cases": results,
    }

    json_path, md_path = _write_reports(report, Path(args.out_dir))

    print("\n=== SUMMARY ===")
    print(json.dumps(summary, indent=2))
    print(f"\nReports written to:\n  {json_path}\n  {md_path}")
    return 0 if summary["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
