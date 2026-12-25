import pytest

from repo2nb.deps import resolve_dependencies
from repo2nb.imports import classify_imports, local_graph
from repo2nb.traversal import traverse


def _repo(tmp_path, files):
    repo = tmp_path / "my_project"
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return repo


def _classify(repo):
    return classify_imports(repo, [f for _, files in traverse(repo)[0] for f in files if f.suffix == ".py"])


@pytest.mark.parametrize("files, name", [
    ({"backend/app/core.py": "", "backend/scripts/run.py": "from app import core\nimport numpy"}, "app"),
    ({"lib/helpers.py": "", "jobs/t.py": "import sys\nsys.path.append('../lib')\nimport helpers, numpy"}, "helpers"),
    ({"__init__.py": "", "t.py": "from my_project.t import x\nimport numpy"}, "my_project"),
])
def test_project_modules_are_never_installed(tmp_path, files, name):
    report = _classify(_repo(tmp_path, files))
    assert name in report.project
    assert list(report.requirements) == ["numpy"]


def test_excluded_project_module_is_reported_not_installed(tmp_path, capsys):
    repo = _repo(tmp_path, {"private/__init__.py": "", ".repo2nbignore": "private/\n", "t.py": "import private"})
    assert resolve_dependencies(repo, traverse(repo)[0])[0] == []
    assert "'private' is your own module" in capsys.readouterr().out


def test_unknown_import_is_reported_not_installed(tmp_path, capsys):
    repo = _repo(tmp_path, {"t.py": "import zz_not_a_package"})
    assert resolve_dependencies(repo, traverse(repo)[0])[0] == []
    assert "zz_not_a_package (t.py)" in capsys.readouterr().out


def test_project_virtualenv_identifies_packages(tmp_path):
    info = ".venv/lib/python3.12/site-packages/odd_dist-1.0.dist-info"
    repo = _repo(tmp_path, {
        "t.py": "import oddname", ".venv/pyvenv.cfg": "",
        f"{info}/METADATA": "Metadata-Version: 2.1\nName: odd-dist\nVersion: 1.0\n",
        f"{info}/top_level.txt": "oddname\n",
    })
    assert list(_classify(repo).requirements) == ["odd-dist"]


def test_import_context_and_names(tmp_path):
    repo = _repo(tmp_path, {
        "t.py": (
            "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import pandas\n"
            "try:\n    import apex\nexcept ImportError:\n    apex = None\n"
            "try:\n    import torch\nexcept ImportError:\n    raise SystemExit('need torch')\n"
            "import Crypto, attr, wandb\nfrom google.cloud import storage\n"
            "from kaggle_secrets import UserSecretsClient\n"
        ),
        "tests/test_t.py": "import pytest",
        "wandb/run-1/code/t.py": "",  # a plain folder must not hide the installed package
        "examples/torch.py": "", "examples/run.py": "import torch",
    })
    report = _classify(repo)
    assert sorted(report.requirements) == ["attrs", "google-cloud-storage", "pycryptodome", "torch", "wandb"]
    assert set(report.skipped) == {"pandas", "apex", "pytest", "kaggle_secrets"}
    assert report.shadowed == {"torch": "examples/torch.py"}


def test_requirements_drop_local_paths_and_comments(tmp_path):
    repo = _repo(tmp_path, {"requirements.txt": (
        "numpy==2.0  # pinned\nme @ file:///home/me\n./libs/foo\n../bar\nC:\\x\\y\nlocal.whl\n"
        "good @ https://example.com/good.whl\ngit+https://example.com/r.git#egg=r\n")})
    assert resolve_dependencies(repo, traverse(repo)[0])[0] == [
        "numpy==2.0", "good @ https://example.com/good.whl", "git+https://example.com/r.git#egg=r"]


def test_local_graph_resolves_absolute_relative_and_src_imports():
    graph = local_graph({
        "main.py": "from pkg.model import M\nimport acme", "pkg/__init__.py": "",
        "pkg/model.py": "from . import util\nfrom .util import f", "pkg/util.py": "", "src/acme/__init__.py": "",
    })
    assert graph["main.py"] == ["pkg/model.py", "src/acme/__init__.py"]
    assert graph["pkg/model.py"] == ["pkg/util.py"]
