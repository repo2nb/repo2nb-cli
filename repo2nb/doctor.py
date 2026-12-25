"""Preflight check: find what would waste a cloud session before starting one."""
import ast
import pathlib
import re
from dataclasses import dataclass

from .deps import resolve_dependencies
from .imports import classify_imports
from .traversal import is_binary, read_text_files, traverse

_SECRET_FORMATS = {
    "OpenAI/Anthropic-style key": r"\bsk-[A-Za-z0-9_-]{16,}",
    "GitHub token": r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})",
    "Hugging Face token": r"\bhf_[A-Za-z0-9]{20,}",
    "AWS access key": r"\bAKIA[0-9A-Z]{16}\b",
    "Google API key": r"\bAIza[0-9A-Za-z_-]{30,}",
    "Slack token": r"\bxox[abprs]-[A-Za-z0-9-]{10,}",
    "Kaggle API key": r"""["']key["']\s*:\s*["'][0-9a-f]{32}["']""",
    "private key": r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----",
}
_SECRET_ASSIGNMENT = re.compile(
    r"""(?i)\b\w*(?:api_?key|secret|token|passw(?:or)?d)\w*["']?\s*[:=]\s*["']([^"'\s]{12,})["']"""
)
# Config files write values without quotes; in code, that would match ordinary expressions.
_CONFIG_SUFFIXES = {".env", ".yaml", ".yml", ".ini", ".cfg", ".conf", ".properties", ".sh"}
_UNQUOTED_ASSIGNMENT = re.compile(
    r"(?i)^\s*(?:export\s+|-\s+)?[\w.-]*(?:api_?key|access_?key|secret|token|passw(?:or)?d)"
    r"\s*[:=]\s*([^\"'\s#]{12,})\s*(?:#.*)?$"
)
_PLACEHOLDER = re.compile(r"(?i)your|example|placeholder|change_?me|xxx|\.\.\.|[<>{}$]")
_LOCAL_PATH = re.compile(r"^(?:/home/|/Users/|~/|[A-Za-z]:[\\/])")
_PREINSTALLED = {"torch", "tensorflow", "jax", "numpy"}


@dataclass
class Finding:
    level: str  # "error" | "warning"
    where: str
    message: str


def find_secrets(contents: dict[str, str]) -> list[Finding]:
    """Report likely credentials by location. The value itself is never included."""
    findings = []
    for rel, text in contents.items():
        is_config = pathlib.PurePath(rel).suffix.lower() in _CONFIG_SUFFIXES
        for number, line in enumerate(text.splitlines(), 1):
            kind = next((k for k, pattern in _SECRET_FORMATS.items() if re.search(pattern, line)), None)
            if kind:
                findings.append(Finding("error", f"{rel}:{number}", f"looks like a hardcoded {kind}"))
                continue
            match = _SECRET_ASSIGNMENT.search(line) or (is_config and _UNQUOTED_ASSIGNMENT.search(line))
            if match and not _PLACEHOLDER.search(match[1]) \
                    and re.search(r"\d", match[1]) and re.search(r"[A-Za-z]", match[1]):
                findings.append(Finding("warning", f"{rel}:{number}", "may be a hardcoded credential"))
    return findings


def warn_secrets(contents: dict[str, str]):
    for finding in find_secrets(contents):
        print(f"[repo2nb] WARNING: {finding.where} {finding.message}; it is now inside the notebook.")


def _check_strings(repo_path, rel, tree, include, shipped) -> list[Finding]:
    findings, seen = [], set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        value = node.value
        if not value or len(value) > 300 or "\n" in value or value in seen:
            continue
        seen.add(value)
        where = f"{rel}:{node.lineno}"
        if _LOCAL_PATH.match(value):
            findings.append(Finding("warning", where, f"path '{value}' exists only on your machine"))
            continue
        if value.startswith("/") or not pathlib.PurePath(value).suffix:
            continue
        for base in (repo_path, (repo_path / rel).parent):
            try:
                data = (base / value).resolve()
                inside = data.is_file() and data.is_relative_to(repo_path.resolve())
            except (OSError, ValueError):
                continue
            if inside and is_binary(data, include):
                findings.append(Finding(
                    "warning", where, f"'{value}' is a data file left out of the notebook; "
                    "attach it as a Kaggle dataset or use --include"))
                break
            if inside and data.relative_to(repo_path.resolve()).as_posix() not in shipped:
                findings.append(Finding("warning", where, f"'{value}' is excluded from the notebook"))
                break
    return findings


def inspect(repo_path: pathlib.Path, ignore_extra=None, include=None) -> list[Finding]:
    tree, _ = traverse(repo_path, extra_ignore=ignore_extra)
    contents = read_text_files(repo_path, tree, include)
    findings = find_secrets(contents)

    for rel, text in contents.items():
        if not rel.endswith(".py"):
            continue
        try:
            module = ast.parse(text)
        except SyntaxError as error:
            findings.append(Finding("error", f"{rel}:{error.lineno}", f"syntax error: {error.msg}"))
            continue
        except ValueError:
            continue
        findings.extend(_check_strings(repo_path, rel, module, include, contents))
        for node in ast.walk(module):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "input":
                findings.append(Finding("warning", f"{rel}:{node.lineno}",
                                        "input() cannot be answered in a background run"))

    py_files = [f for _, files in tree for f in files if f.suffix == ".py"]
    report = classify_imports(repo_path, py_files)
    findings.extend(Finding("error", path, f"your module '{name}' is imported but excluded from the notebook")
                    for name, path in report.excluded.items())
    findings.extend(Finding("warning", path, f"hides the package '{name}'")
                    for name, path in report.shadowed.items())
    return findings


def doctor(repo_path: pathlib.Path, ignore_extra=None, include=None) -> bool:
    """Print a preflight report. Returns False when something would certainly go wrong."""
    findings = inspect(repo_path, ignore_extra, include)
    tree, _ = traverse(repo_path, extra_ignore=ignore_extra)
    report = classify_imports(repo_path, [f for _, files in tree for f in files if f.suffix == ".py"])

    print("[repo2nb] Imports:")
    for name, where in sorted(report.project.items()):
        print(f"  {name} -> project ({where})")
    for name, reason in sorted(report.skipped.items()):
        print(f"  {name} -> not installed ({reason})")
    for name, where in sorted(report.uncertain.items()):
        print(f"  {name} -> uncertain (imported by {where})")
    requirements, source = resolve_dependencies(repo_path, tree)
    print(f"[repo2nb] Would install from {source}: {', '.join(requirements) or 'nothing'}")
    for requirement in requirements:
        name = re.split(r"[^A-Za-z0-9_.-]", requirement, maxsplit=1)[0].lower()
        if name in _PREINSTALLED and "==" in requirement:
            findings.append(Finding("warning", source, f"'{requirement}' may replace the version Kaggle "
                                    "ships, which is slow and can break its GPU build"))

    for finding in sorted(findings, key=lambda f: f.level):
        print(f"  {finding.level.upper()}: {finding.where}: {finding.message}")
    errors = sum(f.level == "error" for f in findings)
    print(f"[repo2nb] {errors} error(s), {len(findings) - errors} warning(s).")
    return not errors
