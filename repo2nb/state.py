import json
import os
import pathlib
import re
import tempfile

from .notebook import content_hash

STATE_DIR = ".repo2nb"
MANIFEST_NAME = "manifest.json"


def load_manifest(repo_path: pathlib.Path):
    manifest_path = repo_path / STATE_DIR / MANIFEST_NAME
    if not manifest_path.is_file():
        raise FileNotFoundError(
            f"[repo2nb] No manifest found at {manifest_path} — run a full generation first "
            f"(python -m repo2nb {repo_path})."
        )
    try:
        with open(manifest_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ValueError(f"[repo2nb] Manifest at {manifest_path} is corrupted ({e}) — delete it and re-run a full generation.") from e


def save_manifest(repo_path: pathlib.Path, manifest: dict):
    state_dir = repo_path / STATE_DIR
    state_dir.mkdir(exist_ok=True)
    stream = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=state_dir, suffix=".tmp", delete=False,
    )
    tmp = pathlib.Path(stream.name)
    try:
        with stream:
            json.dump(manifest, stream, indent=2, sort_keys=True)
        os.replace(tmp, state_dir / MANIFEST_NAME)
    finally:
        tmp.unlink(missing_ok=True)


def save_objects(repo_path: pathlib.Path, contents):
    """Keep generated file contents by hash; merge and trace need the original text later."""
    folder = repo_path / STATE_DIR / "objects"
    folder.mkdir(parents=True, exist_ok=True)
    for text in contents:
        path = folder / content_hash(text).removeprefix("sha256:")
        if not path.is_file():
            path.write_bytes(text.encode("utf-8"))


def load_object(repo_path: pathlib.Path, digest: str) -> str | None:
    name = str(digest).removeprefix("sha256:")
    if not re.fullmatch(r"[0-9a-f]{64}", name):
        return None
    path = repo_path / STATE_DIR / "objects" / name
    return path.read_bytes().decode("utf-8") if path.is_file() else None


def ensure_gitignore_entries(repo_path: pathlib.Path, entries: list):
    """Idempotently append entries to .gitignore, logging every write to the terminal."""
    gitignore = repo_path / ".gitignore"
    existing_lines = []
    existing_text = ""
    created = False
    if gitignore.is_file():
        existing_text = gitignore.read_text(encoding="utf-8", errors="replace")
        existing_lines = existing_text.splitlines()
    else:
        created = True

    to_add = [e for e in entries if e not in existing_lines]
    if not to_add:
        return

    with open(gitignore, "a", encoding="utf-8") as f:
        if existing_text and not existing_text.endswith("\n"):
            f.write("\n")
        if existing_lines and existing_lines[-1].strip():
            f.write("\n")
        for entry in to_add:
            f.write(entry + "\n")
            print(f"[repo2nb] Added '{entry}' to .gitignore")
    if created:
        print("[repo2nb] Created .gitignore")
