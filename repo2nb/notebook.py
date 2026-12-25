import hashlib
import pathlib
import shlex
import tempfile
from datetime import datetime, timezone

import nbformat
import nbformat.v4 as nbf

from . import __version__

SETUP_HEADER = "## 🔧 repo2nb setup (safe to collapse)\n\nDependency installation and platform setup. Collapsed where the viewer supports it — expand if you need to debug."


def content_hash(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def make_markdown_cell(text: str) -> nbformat.NotebookNode:
    return nbf.new_markdown_cell(text)


def make_code_cell(code: str) -> nbformat.NotebookNode:
    return nbf.new_code_cell(code)


def make_writefile_cell(filepath: str, content: str, prefix: str = "/kaggle/working/") -> nbformat.NotebookNode:
    # IPython rejects %%writefile with an empty body, so an empty file is written as one blank line.
    code = f"%%writefile {shlex.quote(prefix + filepath)}\n{content or chr(10)}"
    cell = make_code_cell(code)
    cell.metadata["repo2nb"] = {
        "path": filepath,
        "hash": content_hash(content),
        "generated_by": __version__,
    }
    return cell


def file_tag(cell) -> dict | None:
    """The repo2nb metadata of a generated file cell, or None for any other cell."""
    tag = cell.get("metadata", {}).get("repo2nb")
    return tag if isinstance(tag, dict) and tag.get("path") and isinstance(tag["path"], str) else None


def file_body(cell) -> str:
    """File content held by a cell, without the %%writefile line.

    Notebook editors may drop the final newline; restore it when the recorded hash proves
    that is the only difference.
    """
    first, _, rest = cell.source.partition("\n")
    body = rest if first.startswith("%%writefile") else cell.source
    recorded = (file_tag(cell) or {}).get("hash")
    if not body.strip() and recorded == content_hash(""):
        return ""
    if content_hash(body + "\n") == recorded:
        body += "\n"
    return body


def edited_in_notebook(cell) -> bool:
    recorded = (file_tag(cell) or {}).get("hash")
    return bool(recorded) and content_hash(file_body(cell)) != recorded


def make_pip_cell(requirements: list) -> nbformat.NotebookNode:
    cell = make_code_cell("%pip install -q " + shlex.join(requirements))
    cell.metadata["repo2nb_setup"] = "dependencies"
    return cell


def make_directory_cell(paths, prefix: str) -> nbformat.NotebookNode | None:
    directories = sorted({str(pathlib.PurePosixPath(prefix) / pathlib.PurePosixPath(path).parent)
                          for path in paths if pathlib.PurePosixPath(path).parent != pathlib.PurePosixPath(".")})
    if not directories:
        return None
    cell = make_code_cell(
        "from pathlib import Path\n"
        f"for directory in {directories!r}:\n"
        "    Path(directory).mkdir(parents=True, exist_ok=True)"
    )
    cell.metadata["repo2nb_setup"] = "directories"
    return cell


def write_notebook(notebook: nbformat.NotebookNode, path: pathlib.Path):
    stream = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent,
        prefix=f".{path.name}.", suffix=".tmp", delete=False,
    )
    tmp = pathlib.Path(stream.name)
    try:
        with stream:
            nbformat.write(notebook, stream)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def ensure_kernel(nb) -> bool:
    """Name the Python kernel. Kaggle refuses to run a pushed notebook without it."""
    if nb.metadata.get("kernelspec", {}).get("name"):
        return False
    nb.metadata["kernelspec"] = {"display_name": "Python 3", "language": "python", "name": "python3"}
    nb.metadata.setdefault("language_info", {"name": "python"})
    return True


def assemble_notebook(cells: list, target: str = "kaggle") -> nbformat.NotebookNode:
    nb = nbf.new_notebook()
    nb.cells = cells
    ensure_kernel(nb)
    nb.metadata["repo2nb"] = {
        "version": __version__,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "target": target,
    }
    return nb
