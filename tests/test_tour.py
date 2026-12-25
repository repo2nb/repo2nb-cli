import nbformat

from repo2nb.converter import convert
from repo2nb.sync import sync


def _paths(nb):
    return [c.metadata["repo2nb"]["path"] for c in nb.cells
            if "repo2nb" in c.metadata and c.metadata["repo2nb"]["path"] != ".gitignore"]


def test_tour_orders_explains_and_stays_in_sync(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    (repo / "README.md").write_text("hi")
    (repo / "a_main.py").write_text('"""Start here."""\nimport z_model\n')
    (repo / "z_model.py").write_text('import util\n\ndef net():\n    """Build it."""\n')
    (repo / "util.py").write_text("import a_main\n")  # cycle
    out = tmp_path / "n.ipynb"
    convert(repo, out, tour=True)
    nb = nbformat.read(str(out), as_version=4)
    assert _paths(nb)[0] == "README.md"
    assert sorted(_paths(nb)) == ["README.md", "a_main.py", "util.py", "z_model.py"]

    (repo / "util.py").write_text("")
    convert(repo, out, tour=True)
    nb = nbformat.read(str(out), as_version=4)
    assert _paths(nb) == ["README.md", "util.py", "z_model.py", "a_main.py"]
    text = "\n".join(c.source for c in nb.cells if c.cell_type == "markdown")
    assert "Start here." in text and "- `net`: Build it." in text

    (repo / "a_main.py").write_text('"""Changed intro."""\n')
    (repo / "z_model.py").unlink()
    (repo / "extra.py").write_text('"""Brand new."""\n')
    sync(repo)
    text = "\n".join(c.source for c in nbformat.read(str(out), as_version=4).cells if c.cell_type == "markdown")
    assert "Changed intro." in text and "Brand new." in text
    assert "Start here." not in text and "z_model" not in text
