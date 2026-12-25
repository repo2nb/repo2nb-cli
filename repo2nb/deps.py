import pathlib
import re
import subprocess
import tomllib

from .imports import ImportReport, classify_imports

_SUBPROCESS_TIMEOUT = 60


def _is_local(requirement: str) -> bool:
    """A path or file: URL that only exists on this machine."""
    if re.search(r"(^|@)\s*file:", requirement):
        return True
    return "://" not in requirement and bool(
        re.match(r"[.~/\\]|[A-Za-z]:[\\/]", requirement) or re.search(r"\.(whl|tar\.gz|zip)$", requirement)
    )


def _clean_requirements(lines) -> list[str]:
    """Keep plain requirement specifiers; drop comments, blanks, options (-e ., -r, --hash...)."""
    reqs = []
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue
        line = re.split(r"\s#", line, maxsplit=1)[0].strip()
        if _is_local(line):
            print(f"[repo2nb] Skipping local-only requirement '{line}'.")
            continue
        reqs.append(line)
    return reqs


def _export(command: list[str], repo_path: pathlib.Path) -> list[str] | None:
    tool = command[0]
    try:
        result = subprocess.run(
            command, cwd=repo_path, capture_output=True, text=True,
            timeout=_SUBPROCESS_TIMEOUT, check=False
        )
    except FileNotFoundError:
        print(f"[repo2nb] '{tool}' not found on PATH — falling back to next dependency source.")
        return None
    except subprocess.TimeoutExpired:
        print(f"[repo2nb] '{tool}' timed out — falling back to next dependency source.")
        return None
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        msg = detail[-1] if detail else f"exit code {result.returncode}"
        print(f"[repo2nb] '{tool} export' failed ({msg}) — falling back to next dependency source.")
        return None
    return _clean_requirements(result.stdout.splitlines())


def _report_imports(report: ImportReport):
    for name, path in report.excluded.items():
        print(f"[repo2nb] WARNING: '{name}' is your own module ({path}) but it is excluded from the "
              "notebook, so importing it there will fail.")
    for name, path in report.shadowed.items():
        print(f"[repo2nb] WARNING: '{path}' hides the package '{name}'; rename it if you meant the package.")
    if report.uncertain:
        names = ", ".join(f"{name} ({path})" for name, path in sorted(report.uncertain.items()))
        print(f"[repo2nb] WARNING: not installing unrecognized imports: {names}. "
              "If they are real packages, add them to requirements.txt.")


def resolve_dependencies(repo_path: pathlib.Path, tree: list) -> tuple[list[str], str]:
    """Return requirements and their source; AST results are unpinned estimates."""
    pyproject = repo_path / "pyproject.toml"
    metadata = {}
    if pyproject.is_file():
        try:
            with pyproject.open("rb") as stream:
                metadata = tomllib.load(stream)
        except tomllib.TOMLDecodeError as error:
            raise ValueError(f"Invalid {pyproject}: {error}") from error

    project = metadata.get("project", {})
    tool = metadata.get("tool", {})
    if not isinstance(project, dict) or not isinstance(tool, dict):
        raise ValueError(f"{pyproject}: project and tool must be TOML tables")

    if (repo_path / "poetry.lock").is_file() and "poetry" in tool:
        reqs = _export(
            ["poetry", "export", "--format", "requirements.txt", "--without-hashes"], repo_path
        )
        if reqs is not None:
            return reqs, "poetry.lock (via poetry export)"

    if (repo_path / "uv.lock").is_file():
        reqs = _export(
            ["uv", "export", "--format", "requirements-txt", "--no-hashes", "--no-emit-project"],
            repo_path,
        )
        if reqs is not None:
            return reqs, "uv.lock (via uv export)"

    requirements = repo_path / "requirements.txt"
    if requirements.is_file():
        return _clean_requirements(
            requirements.read_text(encoding="utf-8", errors="replace").splitlines()
        ), "requirements.txt"

    declared = project.get("dependencies")
    if declared is not None:
        if not isinstance(declared, list) or any(
            not isinstance(requirement, str) or not requirement.strip()
            for requirement in declared
        ):
            raise ValueError(f"{pyproject}: project.dependencies must be an array of requirement strings")
        return _clean_requirements(declared), "pyproject.toml (project.dependencies)"

    py_files = [f for _, files in tree for f in files if f.suffix == ".py"]
    report = classify_imports(repo_path, py_files)
    _report_imports(report)
    return sorted(report.requirements), "AST import scan (unpinned)"
