"""Deterministic checks. The model never has to guess these facts: tools compute them."""
from __future__ import annotations

import os
import re
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".mypy_cache", ".pytest_cache"}
MAX_FILES = 400
MAX_READ_BYTES = 6000

SECRET_PATTERNS = [
    ("private key block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |)PRIVATE KEY-----")),
    ("OpenAI-style key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    ("AWS access key id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Telegram bot token", re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b")),
    ("hex private key assignment", re.compile(r"(?i)(private[_-]?key|secret|mnemonic|seed)\s*[:=]\s*['\"]?(0x)?[0-9a-f]{32,}")),
    ("generic secret assignment", re.compile(r"(?i)\b(api[_-]?key|token|password|secret)\s*[:=]\s*['\"][^'\"\s]{12,}['\"]")),
]

README_SECTIONS = {
    "what_it_does": [r"what it does", r"overview", r"about", r"description", r"introduction"],
    "how_to_run": [r"how to run", r"getting started", r"quick ?start", r"usage", r"setup", r"installation", r"install"],
    "demo": [r"demo", r"video", r"screenshot", r"youtu"],
    "limitations": [r"limitation", r"known issues", r"not (yet )?(done|implemented)", r"mocked", r"todo", r"work[- ]in[- ]progress"],
    "license": [r"license"],
}


def _root(path: str) -> Path:
    root = Path(path).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"not a directory: {path}")
    return root


def iter_files(path: str):
    root = _root(path)
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            count += 1
            if count > MAX_FILES:
                return
            yield Path(dirpath, name)


def project_tree(path: str) -> dict:
    root = _root(path)
    files = [str(p.relative_to(root)) for p in iter_files(path)]
    names = {f.lower() for f in files}
    lower_basenames = {Path(f).name.lower() for f in files}
    return {
        "file_count": len(files),
        "files": files[:120],
        "has_readme": any(n.startswith("readme") for n in lower_basenames),
        "has_license": any(n.startswith(("license", "licence", "copying")) for n in lower_basenames),
        "has_tests": any(("test" in Path(f).name.lower() and f.endswith((".py", ".js", ".ts", ".rs", ".go"))) or f.startswith("tests/") for f in names),
        "has_gitignore": ".gitignore" in names,
        "has_env_file": any(Path(f).name in {".env", ".env.local", ".env.production"} for f in files),
        "has_env_example": any(Path(f).name.lower() in {".env.example", ".env.sample", "env.example"} for f in files),
        "dependency_manifests": sorted(
            f for f in files if Path(f).name in {"requirements.txt", "pyproject.toml", "package.json", "Cargo.toml", "go.mod", "Pipfile"}
        ),
    }


def readme_report(path: str) -> dict:
    root = _root(path)
    candidates = [p for p in root.iterdir() if p.is_file() and p.name.lower().startswith("readme")]
    if not candidates:
        return {"found": False, "sections": {k: False for k in README_SECTIONS}, "word_count": 0, "commands": []}
    text = candidates[0].read_text(encoding="utf-8", errors="replace")
    low = text.lower()
    sections = {key: any(re.search(p, low) for p in pats) for key, pats in README_SECTIONS.items()}
    commands = re.findall(r"^\s*(?:\$ )?((?:pip|python|python3|npm|pnpm|yarn|cargo|go|docker|make|uv|poetry)\b[^\n]{0,100})", text, re.M)
    return {
        "found": True,
        "file": candidates[0].name,
        "word_count": len(re.findall(r"\w+", text)),
        "sections": sections,
        "commands": commands[:10],
    }


def secret_scan(path: str) -> dict:
    root = _root(path)
    findings = []
    for p in iter_files(path):
        if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".zip", ".mp4", ".ico", ".woff", ".woff2"}:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for label, rx in SECRET_PATTERNS:
                if rx.search(line):
                    findings.append({"file": str(p.relative_to(root)), "line": lineno, "kind": label})
                    break
    # Never return the secret value itself: only where it is and what it looks like.
    return {"count": len(findings), "findings": findings[:25]}


def read_text_file(path: str, relative: str) -> str:
    root = _root(path)
    target = (root / relative).resolve()
    if root not in target.parents and target != root:
        raise ValueError("path escapes the project folder")
    if not target.is_file():
        raise ValueError(f"no such file: {relative}")
    data = target.read_bytes()[:MAX_READ_BYTES]
    return data.decode("utf-8", errors="replace")


def score(tree: dict, readme: dict, secrets: dict) -> dict:
    """Simple, explainable rubric so every run is comparable."""
    checks = {
        "README present": readme["found"],
        "README says what it does": readme["sections"].get("what_it_does", False),
        "README has run instructions": readme["sections"].get("how_to_run", False) and bool(readme.get("commands")),
        "README links a demo": readme["sections"].get("demo", False),
        "README is honest about limitations": readme["sections"].get("limitations", False),
        "LICENSE present": tree["has_license"],
        "Tests present": tree["has_tests"],
        "Dependency manifest present": bool(tree["dependency_manifests"]),
        "No committed .env file": not tree["has_env_file"],
        "No secret-looking strings": secrets["count"] == 0,
    }
    passed = sum(1 for v in checks.values() if v)
    return {"checks": checks, "passed": passed, "total": len(checks), "percent": round(100 * passed / len(checks))}
