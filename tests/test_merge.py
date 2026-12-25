import shutil
import subprocess

import nbformat
import pytest

from repo2nb.converter import convert
from repo2nb.merge import merge
from repo2nb.notebook import edited_in_notebook, file_body
from repo2nb.sync import sync

BASE = "a = 1\nb = 2\nc = 3\nd = 4\ne = 5\n"


@pytest.fixture
def project(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "t.py").write_text(BASE)
    nb = tmp_path / "n.ipynb"
    convert(repo, nb)
    return repo, nb


def _edit(nb_path, old, new, path="t.py"):
    nb = nbformat.read(str(nb_path), as_version=4)
    cell = next(c for c in nb.cells if c.metadata.get("repo2nb", {}).get("path") == path)
    cell.source = cell.source.replace(old, new)
    nbformat.write(nb, str(nb_path))


def _file(nb_path):
    nb = nbformat.read(str(nb_path), as_version=4)
    return next(c.source for c in nb.cells if c.metadata.get("repo2nb", {}).get("path") == "t.py")


def test_sync_refuses_to_discard_notebook_edits(project):
    repo, nb = project
    _edit(nb, "a = 1", "a = 100")
    before = nb.read_text()
    with pytest.raises(SystemExit, match="t.py"):
        sync(repo)
    assert nb.read_text() == before
    sync(repo, force=True)
    assert "a = 1\n" in _file(nb)


def test_notebook_only_edit_updates_repo_then_syncs(project):
    repo, nb = project
    _edit(nb, "a = 1", "a = 100")
    assert merge(repo, dry_run=True)
    assert (repo / "t.py").read_text() == BASE
    assert merge(repo)
    assert (repo / "t.py").read_text() == BASE.replace("a = 1", "a = 100")
    (repo / "t.py").write_text((repo / "t.py").read_text() + "f = 6\n")
    sync(repo)
    assert "a = 100" in _file(nb) and "f = 6" in _file(nb)


def test_edits_on_both_sides_merge_and_repeat_is_harmless(project):
    repo, nb = project
    _edit(nb, "a = 1", "a = 100")
    (repo / "t.py").write_text(BASE.replace("e = 5", "e = 500"))
    assert merge(repo)
    expected = BASE.replace("a = 1", "a = 100").replace("e = 5", "e = 500")
    assert (repo / "t.py").read_text() == expected
    assert merge(repo)
    assert (repo / "t.py").read_text() == expected


@pytest.mark.parametrize("mode", ["markers", "copy", "abort"])
def test_conflicts(project, mode):
    repo, nb = project
    _edit(nb, "a = 1", "a = 100")
    local = BASE.replace("a = 1", "a = 7")
    (repo / "t.py").write_text(local)
    assert merge(repo, on_conflict=mode) is False
    text = (repo / "t.py").read_text()
    if mode == "markers":
        assert "<<<<<<< local\na = 7" in text and "a = 100\n>>>>>>> notebook" in text
    else:
        assert text == local
        assert (repo / "t.py.notebook").exists() == (mode == "copy")


def test_base_found_in_git_history(project):
    repo, nb = project
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
           "-c", "commit.gpgsign=false"]
    for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "x"]):
        subprocess.run([*git, *args], check=True)
    shutil.rmtree(repo / ".repo2nb/objects")
    _edit(nb, "a = 1", "a = 100")
    (repo / "t.py").write_text(BASE.replace("e = 5", "e = 500"))
    assert merge(repo)


def test_unsafe_and_unknown_paths_are_not_written(project, capsys):
    repo, nb_path = project
    nb = nbformat.read(str(nb_path), as_version=4)
    source = next(c for c in nb.cells if "repo2nb" in c.metadata)
    for path in ("../evil.py", ".git/hooks/pre-commit", "new.py"):
        cell = nbformat.from_dict(dict(source, id=None))
        cell.id = nbformat.v4.new_code_cell().id
        cell.metadata = nbformat.from_dict({"repo2nb": {"path": path, "hash": "sha256:0"}})
        nb.cells.append(cell)
    nbformat.write(nb, str(nb_path))
    merge(repo)
    assert not (repo.parent / "evil.py").exists()
    assert not (repo / ".git").exists() and not (repo / "new.py").exists()
    assert capsys.readouterr().out.count("  ! ") == 3


def test_lost_final_newline_is_not_an_edit(project):
    repo, nb = project
    _edit(nb, "e = 5\n", "e = 5")
    sync(repo)
    assert merge(repo)
    assert (repo / "t.py").read_text() == BASE


def test_crlf_file_keeps_its_line_endings(tmp_path):
    (tmp_path / "t.py").write_bytes(b"a = 1\r\nb = 2\r\n")
    nb = tmp_path / "n.ipynb"
    convert(tmp_path, nb)
    _edit(nb, "a = 1", "a = 9")
    assert merge(tmp_path)
    assert (tmp_path / "t.py").read_bytes() == b"a = 9\r\nb = 2\r\n"


def test_empty_file_cell_has_a_body_but_is_still_an_empty_file(tmp_path):
    (tmp_path / "__init__.py").write_text("")
    nb_path = tmp_path / "n.ipynb"
    convert(tmp_path, nb_path)
    nb = nbformat.read(str(nb_path), as_version=4)
    cell = next(c for c in nb.cells if c.metadata.get("repo2nb", {}).get("path") == "__init__.py")
    assert cell.source.split("\n", 1)[1] == "\n"
    assert file_body(cell) == "" and not edited_in_notebook(cell)
    _edit(nb_path, "\n\n", "\nx = 1\n", "__init__.py")
    assert merge(tmp_path)
    assert (tmp_path / "__init__.py").read_text() == "x = 1\n"
