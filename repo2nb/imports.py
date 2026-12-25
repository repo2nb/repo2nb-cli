"""Static analysis of a project's imports: what is ours, what is a package, what is unclear."""
import ast
import importlib.metadata
import os
import pathlib
import sys
from dataclasses import dataclass, field

# Import name (or dotted prefix) -> distribution name, where the two differ.
_ALIASES = {
    "Bio": "biopython", "Crypto": "pycryptodome", "OpenSSL": "pyopenssl", "PIL": "pillow",
    "attr": "attrs", "bs4": "beautifulsoup4", "cv2": "opencv-python", "dateutil": "python-dateutil",
    "docx": "python-docx", "dotenv": "python-dotenv", "faiss": "faiss-cpu", "fitz": "pymupdf",
    "git": "gitpython", "google.auth": "google-auth", "google.cloud.bigquery": "google-cloud-bigquery",
    "google.cloud.storage": "google-cloud-storage", "google.genai": "google-genai",
    "google.generativeai": "google-generativeai", "google.protobuf": "protobuf",
    "hydra": "hydra-core", "igraph": "python-igraph", "jwt": "pyjwt", "magic": "python-magic",
    "pl_bolts": "lightning-bolts", "psycopg2": "psycopg2-binary",
    "pytorch_lightning": "pytorch-lightning", "segmentation_models_pytorch": "segmentation-models-pytorch",
    "sentence_transformers": "sentence-transformers", "serial": "pyserial", "skimage": "scikit-image",
    "sklearn": "scikit-learn", "skopt": "scikit-optimize", "stable_baselines3": "stable-baselines3",
    "tensorflow_datasets": "tensorflow-datasets", "tensorflow_hub": "tensorflow-hub",
    "torch_geometric": "torch-geometric", "umap": "umap-learn", "yaml": "pyyaml",
}
# Popular packages whose import name is the distribution name. The project's packages may not be
# installed where repo2nb runs (pipx, for instance), so local metadata alone is not enough.
_SAME_NAME = set("""
accelerate aiohttp albumentations altair anthropic bitsandbytes bokeh boto3 catboost click dash dask
datasets deepspeed diffusers einops evaluate fastai fastapi fire flask flax gensim gradio gym gymnasium h5py
httpx huggingface_hub imageio imblearn jax jaxlib joblib kaggle keras kornia langchain librosa lightgbm lightning
llvmlite loguru lxml matplotlib mlflow monai nibabel nltk numba numpy omegaconf onnx onnxruntime openai
openpyxl optax optuna pandas patsy peft plotly polars prophet psutil pyarrow pydantic pydicom pygame pytest
pywt rasterio ray regex requests rich safetensors scipy seaborn sentencepiece shap shapely six soundfile spacy
sqlalchemy statsmodels streamlit sympy tabulate tensorboard tensorboardX tensorflow termcolor tiktoken timm
tokenizers torch torchaudio torchinfo torchmetrics torchtext torchvision tqdm transformers triton trl typer
ultralytics uvicorn vllm wandb xarray xformers xgboost
""".split())
_ALIASES |= {"imblearn": "imbalanced-learn", "pywt": "PyWavelets"}
# Supplied by the notebook runtime; not installable from PyPI.
_PLATFORM = {"google.colab", "kaggle_datasets", "kaggle_secrets", "kaggle_web_client"}

_NOT_SOURCE = {".git", ".repo2nb", "__pycache__", "node_modules", "site-packages", ".tox", ".nox",
               ".ipynb_checkpoints"}


@dataclass
class ImportReport:
    requirements: dict = field(default_factory=dict)  # distribution -> reason
    project: dict = field(default_factory=dict)       # import name -> where it lives
    excluded: dict = field(default_factory=dict)      # project module missing from the notebook -> path
    uncertain: dict = field(default_factory=dict)     # import name -> file importing it
    skipped: dict = field(default_factory=dict)       # import name -> why it is not required
    shadowed: dict = field(default_factory=dict)      # package name -> local file hiding it


def parse(source: str) -> ast.Module | None:
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError):
        return None


def _names(node) -> list[str]:
    return [n.id if isinstance(n, ast.Name) else n.attr
            for n in ast.walk(node) if isinstance(n, (ast.Name, ast.Attribute))] if node else []


def _gives_up(handler: ast.ExceptHandler) -> bool:
    """A handler that raises or exits means the import was required after all."""
    return any(isinstance(n, ast.Raise) or (isinstance(n, ast.Call) and _names(n.func)[:1] == ["exit"])
               for n in ast.walk(handler))


def collect_imports(tree: ast.Module) -> tuple[set[str], dict[str, str]]:
    """Return absolute imports as (required dotted names, {optional dotted name: reason})."""
    required, optional = set(), {}

    def visit(node, reason):
        found = []
        if isinstance(node, ast.Import):
            found = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found = [f"{node.module}.{alias.name}" for alias in node.names]
        for name in found:
            if reason:
                optional[name] = reason
            else:
                required.add(name)

        if isinstance(node, ast.If) and "TYPE_CHECKING" in _names(node.test) \
                and not isinstance(node.test, ast.UnaryOp):
            for child in node.body:
                visit(child, "type checking only")
            for child in node.orelse:
                visit(child, reason)
            return
        if isinstance(node, ast.Try):
            guards = [h for h in node.handlers
                      if {"ImportError", "ModuleNotFoundError"} & set(_names(h.type))]
            if guards and not any(_gives_up(h) for h in guards):
                for child in [*node.body, *guards]:
                    visit(child, reason or "optional (guarded by except ImportError)")
                for child in [*node.orelse, *node.finalbody,
                              *(h for h in node.handlers if h not in guards)]:
                    visit(child, reason)
                return
        for child in ast.iter_child_nodes(node):
            visit(child, reason)

    visit(tree, None)
    return required, optional


def _is_test(rel: pathlib.PurePath) -> bool:
    return bool({"tests", "test"} & set(rel.parts[:-1])) or rel.name == "conftest.py" \
        or rel.name.startswith("test_") or rel.name.endswith("_test.py")


def _all_python_files(repo_path: pathlib.Path) -> list[pathlib.Path]:
    """Every project .py file, including ones excluded from the notebook."""
    found = []
    for directory, subdirs, files in os.walk(repo_path):
        here = pathlib.Path(directory)
        subdirs[:] = sorted(d for d in subdirs if d not in _NOT_SOURCE
                            and not (here / d / "pyvenv.cfg").is_file())
        found.extend(here / name for name in sorted(files) if name.endswith(".py"))
    return found


def _module_index(repo_path, files) -> dict[pathlib.Path, dict[str, pathlib.Path]]:
    """Map each directory to the module/package names importable from it."""
    index: dict[pathlib.Path, dict[str, pathlib.Path]] = {}
    for path in files:
        if path.name != "__init__.py":
            index.setdefault(path.parent, {})[path.stem] = path
        for directory in path.parents:
            if directory == repo_path:
                break
            index.setdefault(directory.parent, {}).setdefault(directory.name, directory)
    return index


def _installed(repo_path: pathlib.Path) -> dict[str, set[str]]:
    """Import name -> distributions, from this environment and the project's own virtualenv."""
    found: dict[str, set[str]] = {}
    paths = [str(p) for venv in (".venv", "venv")
             for pattern in ("lib/python*/site-packages", "Lib/site-packages")
             for p in (repo_path / venv).glob(pattern)]
    for dist in [*importlib.metadata.distributions(),
                 *(importlib.metadata.distributions(path=paths) if paths else [])]:
        name = dist.metadata["Name"]
        if not name:
            continue
        tops = (dist.read_text("top_level.txt") or "").split()
        if not tops:
            tops = {f.parts[0].removesuffix(".py") for f in dist.files or []
                    if f.suffix == ".py" and ".." not in f.parts}
        for top in tops:
            found.setdefault(top, set()).add(name)
    return found


def _known(dotted: str) -> str | None:
    parts = dotted.split(".")
    for end in range(len(parts), 0, -1):
        prefix = ".".join(parts[:end])
        if prefix in _ALIASES:
            return _ALIASES[prefix]
    return parts[0] if parts[0] in _SAME_NAME else None


def _is_regular(path: pathlib.Path) -> bool:
    """Real module or package. Python prefers an installed package over a bare folder."""
    return path.is_file() or (path / "__init__.py").is_file()


def classify_imports(repo_path: pathlib.Path, included: list[pathlib.Path]) -> ImportReport:
    """Sort every import of the included files into an ImportReport."""
    report = ImportReport()
    everything = _all_python_files(repo_path)
    index = _module_index(repo_path, everything)
    included_set = set(included)
    installed = None

    anywhere: dict[str, pathlib.Path] = {}
    for directory in sorted(index, key=lambda d: (len(d.parts), d)):
        for name, path in index[directory].items():
            anywhere.setdefault(name, path)

    def rel(path):
        return path.relative_to(repo_path).as_posix() or "."

    def add_project(name, path):
        report.project[name] = "the repository folder itself" if path == repo_path else rel(path)
        shipped = path in included_set or any(path in f.parents for f in included_set)
        if not shipped:
            report.excluded[name] = rel(path)

    for path in included:
        tree = parse(path.read_text(encoding="utf-8", errors="replace"))
        if tree is None:
            continue
        required, optional = collect_imports(tree)
        relative = path.relative_to(repo_path)
        if _is_test(relative):
            optional |= dict.fromkeys(required, "used only by tests")
            required = set()

        for dotted in sorted(required | set(optional)):
            top = dotted.split(".")[0]
            if top in sys.stdlib_module_names or top == "__future__":
                continue
            if any(dotted == p or dotted.startswith(p + ".") for p in _PLATFORM):
                report.skipped[top] = "provided by the notebook platform"
                continue

            known = _known(dotted)
            local = next((index[d][top] for d in (path.parent, repo_path, repo_path / "src")
                          if top in index.get(d, {})), None)
            if local is None and top == repo_path.name and (repo_path / "__init__.py").is_file():
                local = repo_path
            if local is not None and (_is_regular(local) or not known):
                add_project(top, local)
                if known and local != path:
                    report.shadowed[top] = rel(local)
                continue
            if dotted not in required:
                report.skipped.setdefault(top, optional[dotted])
                continue
            if known:
                report.requirements[known] = f"import {top}"
                continue
            if top in anywhere:
                add_project(top, anywhere[top])
                continue
            if top == repo_path.name and everything:
                add_project(top, repo_path)
                continue
            if installed is None:
                installed = _installed(repo_path)
            owners = installed.get(top, set())
            if len(owners) == 1:
                report.requirements[next(iter(owners))] = f"import {top} (installed locally)"
            else:
                report.uncertain.setdefault(top, relative.as_posix())

    for name in [*report.requirements, *report.project, *report.uncertain]:
        report.skipped.pop(name, None)
    return report


def local_graph(contents: dict[str, str]) -> dict[str, list[str]]:
    """Map each included .py file to the project files it imports, by relative path."""
    files = {rel for rel in contents if rel.endswith(".py")}

    def resolve(base: pathlib.PurePosixPath, parts: list[str]) -> str | None:
        for end in range(len(parts), 0, -1):
            stem = base.joinpath(*parts[:end]).as_posix()
            for candidate in (f"{stem}.py", f"{stem}/__init__.py"):
                if candidate in files:
                    return candidate
        return None

    graph = {}
    for rel in files:
        tree = parse(contents[rel])
        parent = pathlib.PurePosixPath(rel).parent
        used = set()
        for node in ast.walk(tree) if tree else []:
            if isinstance(node, ast.Import):
                targets = [alias.name.split(".") for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                module = node.module.split(".") if node.module else []
                targets = [[*module, alias.name] for alias in node.names]
            else:
                continue
            level = getattr(node, "level", 0)
            if level:
                base = parent
                for _ in range(level - 1):
                    base = base.parent
                bases = [base]
            else:
                bases = [parent, pathlib.PurePosixPath("."), pathlib.PurePosixPath("src")]
            for parts in targets:
                hit = next((h for base in bases if (h := resolve(base, parts))), None)
                if hit and hit != rel:
                    used.add(hit)
        graph[rel] = sorted(used)
    return graph
