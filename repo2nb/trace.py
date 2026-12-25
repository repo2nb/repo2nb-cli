"""Translate notebook tracebacks to local files and lines."""
import difflib
import json
import pathlib
import re

from .notebook import content_hash
from .reverse import safe_destination
from .state import load_object

_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_ERROR = re.compile(r"^(?:[A-Za-z_]\w*\.)*[A-Z]\w*(?:Error|Exception|Interrupt|Exit|Warning)?(?::\s.*)?$")


def decode_log(text: str) -> str:
    """Kaggle stores logs as JSON records; return the plain text they carry."""
    try:
        records = json.loads(text)
    except ValueError:
        records = []
        for line in text.splitlines():
            try:
                records.append(json.loads(line.strip().strip("[],")))
            except ValueError:
                return text
    if not isinstance(records, list) or not all(isinstance(r, dict) and "data" in r for r in records):
        return text
    return "".join(str(r["data"]) for r in records)


def map_line(old: str, new: str, line: int) -> int | None:
    """Follow a line from the text that ran to the current text; None if it was edited."""
    matcher = difflib.SequenceMatcher(None, old.splitlines(), new.splitlines(), autojunk=False)
    for start, moved, size in matcher.get_matching_blocks():
        if start <= line - 1 < start + size:
            return moved + (line - start)
    return None


def trace(text: str, repo_path: pathlib.Path, files: dict, prefix: str = "/kaggle/working/") -> list[str]:
    """Return the last traceback's project frames, innermost last, followed by the error itself."""
    root = repo_path.resolve()
    lines = _ANSI.sub("", decode_log(text)).splitlines()
    frame = re.compile(r'File "?' + re.escape(prefix) + r'(?P<rel>[^"\n]+?)(?:", line |:)(?P<line>\d+)')
    header = "Traceback (most recent call last)"
    blocks, current = [], []
    for number, line in enumerate(lines):
        if header in line:
            current = []
            blocks.append(current)
        if match := frame.search(line):
            if not blocks:
                blocks.append(current)
            current.append((number, match["rel"], int(match["line"])))
    block = next((b for b in reversed(blocks) if b), [])
    if not block:
        return []

    report = []
    for _, rel, line in block:
        path = safe_destination(root, rel)
        if path is None or not path.is_file():
            report.append(f"{rel}:{line}  (no longer in your repository)")
            continue
        local = path.read_text(encoding="utf-8", errors="replace")
        note = ""
        if rel in files and content_hash(local) != files[rel]:
            old = load_object(repo_path, files[rel])
            moved = map_line(old, local, line) if old is not None else None
            if moved is None:
                note = "  (you changed this code since the run)"
            elif moved != line:
                note, line = f"  (was line {line} when it ran)", moved
        source = local.splitlines()
        code = source[line - 1].strip() if 0 < line <= len(source) else ""
        report.append(f"{path.relative_to(root).as_posix()}:{line}  {code}{note}".rstrip())
    error = next((line for line in lines[block[-1][0] + 1:]
                  if not line.startswith((" ", "\t", "File ")) and _ERROR.match(line)), None)
    return [*report, error] if error else report
