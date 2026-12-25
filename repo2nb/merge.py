"""Bring notebook-side edits back into the repository with a three-way merge."""
import pathlib
import subprocess
import sys
import tempfile

import nbformat

from .notebook import content_hash, edited_in_notebook, file_body, file_tag
from .reverse import safe_destination
from .state import STATE_DIR, load_manifest, load_object, save_manifest
from .targets import get_target


def _git(repo_path, *args) -> bytes | None:
    try:
        result = subprocess.run(["git", "-C", str(repo_path), *args], capture_output=True, check=False)
    except FileNotFoundError:
        return None
    return result.stdout if result.returncode == 0 else None


def find_base(repo_path: pathlib.Path, rel: str, digest: str) -> str | None:
    """The text repo2nb originally generated: from its own store, else from Git history."""
    stored = load_object(repo_path, digest)
    if stored is not None:
        return stored
    commits = _git(repo_path, "log", "-n", "200", "--format=%H", "--", rel) or b""
    for commit in commits.decode().split():
        blob = _git(repo_path, "show", f"{commit}:./{rel}")
        if blob is None:
            continue
        try:
            text = blob.decode("utf-8").replace("\r\n", "\n")
        except UnicodeDecodeError:
            continue
        if content_hash(text) == digest:
            return text
    return None


def three_way(local: str, base: str, remote: str) -> tuple[str, bool] | None:
    """Return (merged text, has conflicts), or None when git cannot do it."""
    with tempfile.TemporaryDirectory() as folder:
        paths = []
        for name, text in (("local", local), ("base", base), ("notebook", remote)):
            path = pathlib.Path(folder) / name
            path.write_bytes(text.encode("utf-8"))
            paths.append(str(path))
        try:
            result = subprocess.run(
                ["git", "merge-file", "-p", "-L", "local", "-L", "original", "-L", "notebook", *paths],
                capture_output=True, check=False,
            )
        except FileNotFoundError:
            return None
    # git returns the number of conflicts, or a value above 127 on failure.
    if result.returncode > 127 or result.returncode < 0:
        return None
    return result.stdout.decode("utf-8"), result.returncode > 0


def _write(path: pathlib.Path, text: str):
    crlf = path.is_file() and b"\r\n" in path.read_bytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))


def merge(repo_path: pathlib.Path, notebook_path: pathlib.Path = None, dry_run: bool = False,
          on_conflict: str = "markers") -> bool:
    """Merge notebook edits into the repository. Returns False if conflicts need attention."""
    try:
        manifest = load_manifest(repo_path)
        converted = True
    except FileNotFoundError:
        if notebook_path is None:
            raise
        # Notebooks made by 'repo2nb run' need no earlier conversion, so there is no manifest.
        manifest, converted = {}, False
    nb_path = pathlib.Path(notebook_path or manifest.get("notebook", ""))
    try:
        nb = nbformat.read(str(nb_path), as_version=4)
    except Exception as error:
        sys.exit(f"[repo2nb] Could not read notebook '{nb_path}': {error}")

    root = repo_path.resolve()
    merged = manifest.get("merged") or {}
    prefix = get_target(manifest.get("target", "kaggle")).WORKDIR_PREFIX
    writes, notes, conflicts, tagged, seen = [], [], [], 0, set()

    for cell in nb.cells:
        tag = file_tag(cell)
        if tag is None:
            first = cell.source.split("\n", 1)[0]
            if cell.cell_type == "code" and first.startswith("%%writefile") and prefix in first:
                notes.append(f"  ? not merged: a cell added in the notebook ({first}); copy it by hand")
            continue
        tagged += 1
        rel = tag["path"]
        if rel in seen:
            sys.exit(f"[repo2nb] Duplicate file cell for '{rel}': remove the duplicate before merging.")
        seen.add(rel)
        if not edited_in_notebook(cell):
            continue
        remote = file_body(cell)
        remote_hash = content_hash(remote)
        if merged.get(rel) == remote_hash:
            continue

        dest = safe_destination(root, rel)
        if dest is None or {".git", STATE_DIR} & {p.lower() for p in dest.relative_to(root).parts}:
            notes.append(f"  ! refused unsafe path '{rel}'")
            continue
        if not dest.is_file():
            if rel not in manifest.get("files", {}):
                notes.append(f"  ! ignored '{rel}': not a file this repository generated")
                continue
            local = None
        else:
            try:
                local = dest.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                notes.append(f"  ! skipped '{rel}': the local file is not UTF-8 text")
                continue

        base = find_base(repo_path, rel, tag["hash"])
        if not remote.endswith("\n") and (base if base is not None else local or "").endswith("\n"):
            remote += "\n"
        if local is None:
            writes.append((rel, dest, remote, remote_hash))
            notes.append(f"  + restored: {rel} (deleted locally, edited in the notebook)")
        elif local == remote:
            writes.append((rel, None, None, remote_hash))
        elif content_hash(local) == tag["hash"]:
            writes.append((rel, dest, remote, remote_hash))
            notes.append(f"  ~ updated:  {rel}")
        else:
            result = three_way(local, base, remote) if base is not None else None
            if result and not result[1]:
                writes.append((rel, dest, result[0], remote_hash))
                notes.append(f"  ~ merged:   {rel} (changed on both sides)")
                continue
            conflicts.append(rel)
            if result and on_conflict == "markers":
                writes.append((rel, dest, result[0], remote_hash))
                notes.append(f"  ! conflict: {rel} (resolve the <<<<<<< markers)")
            else:
                copy = dest.with_name(dest.name + ".notebook")
                writes.append((rel, copy, remote, remote_hash))
                why = "" if base is not None else "; original version not found"
                notes.append(f"  ! conflict: {rel} (notebook version saved as {copy.name}{why})")

    if not tagged:
        sys.exit(f"[repo2nb] No repo2nb file cells found in {nb_path}.")
    print(f"[repo2nb] {'Would merge' if dry_run else 'Merging'} {nb_path} into {repo_path}:")
    print("\n".join(notes) if notes else "  (no new notebook edits)")
    if dry_run:
        print("[repo2nb] Dry run: no changes written.")
        return not conflicts
    if conflicts and on_conflict == "abort":
        print("[repo2nb] Stopped because of conflicts: no changes written.")
        return False

    for rel, dest, text, remote_hash in writes:
        if dest is not None:
            _write(dest, text)
        merged[rel] = remote_hash
    if converted:
        manifest["merged"] = merged
        save_manifest(repo_path, manifest)
    if conflicts:
        print(f"[repo2nb] {len(conflicts)} conflict(s) to resolve by hand.")
    return not conflicts
