# Changelog

## Unreleased

### Added
- **`repo2nb logs`** follows a run's Kaggle log live, for a project's latest run or any `OWNER/NOTEBOOK[/VERSION]`.

### Changed
- `run` and `collect` print the log while Kaggle produces it, including the setup messages, instead of printing the command's output at the end.
- The docs and the notebook's workspace note use repo2nb commands instead of Kaggle ones; `kaggle auth login` is the only Kaggle command left.

## 0.3.2 — 2026-12-25

### Security
- Credential files such as `.env.local`, `kaggle.json`, `credentials.json`, SSH keys and `*.pem` are no longer put in notebooks. `sync` removes them from existing ones. Add `!filename` to `.repo2nbignore` if you need one. See [SECURITY.md](SECURITY.md#if-a-secret-was-already-embedded) if you used an earlier version with these files.
- `doctor`, conversion and `sync` recognize Kaggle API keys in any file, and unquoted credentials in config files such as YAML and INI.

### Documentation
- Added a start-to-finish example, troubleshooting, and sections on `--tour` and what is left out of notebooks.
- Corrected repository links, the branch name for contributions and how to report a vulnerability.

## 0.3.1 — 2026-12-25

### Added
- **`repo2nb run REPO -- COMMAND`** runs a local command on Kaggle in a private notebook, waits, downloads the results and points failures at your local files. `--detach` with `repo2nb collect` fetches results later.
- **`--resume` and `--max-hours`** interrupt a long run before the session limit so its outputs are kept, then restore those files into the next run.
- **`repo2nb sweep`** runs one command with several settings and collects metrics, run and Git commit in a CSV table.
- **`repo2nb merge`** brings notebook edits back into the repository with a three-way merge. `--pull OWNER/NOTEBOOK` downloads the notebook first.
- **`repo2nb trace`** translates a notebook traceback to local files and lines, following lines you have moved since the run.
- **`repo2nb doctor`** checks for hardcoded secrets, missing data files, local-only paths and dependency problems, and explains how each import was classified. `run` and `sweep` do these checks before uploading.
- **`--tour`** orders files by their imports and introduces each with its docstring, for teaching.

### Changed
- **`sync` no longer overwrites files edited inside the notebook.** It stops and names them; use `merge` to keep the edits or `--force` to discard them.
- Imports that cannot be identified as a package are now reported instead of being passed to pip. Add them to `requirements.txt` if they are real packages.
- Generated file contents are kept by hash in `.repo2nb/objects`, so merge and trace can find the original text.
- Conversion and sync warn when a likely credential is embedded in the notebook.

### Fixed
- Project modules are recognized anywhere in the repository (nested source roots, `sys.path` additions, the repository folder itself, excluded modules) and never installed from PyPI.
- Optional, type-checking-only and test-only imports, and modules supplied by Kaggle or Colab, are no longer installed.
- Correct package names for more imports, such as `Crypto`, `attr` and `google.cloud.storage`.
- Local paths and trailing comments in `requirements.txt` no longer break the install cell.
- Notebooks name their Python kernel. Kaggle refused to run notebooks pushed with `kaggle kernels push` without it; `sync` adds it to existing notebooks.
- Empty files such as `__init__.py` no longer stop the notebook: IPython rejects `%%writefile` with an empty body, so they are written as one blank line. Run `sync` to repair existing notebooks.
- `reverse` skips symlink loops on Python 3.13 and newer instead of crashing.

## 0.3.0 — 2026-11-12

### Added
- Bundle the official `kaggle>=2.2.5` CLI for local authentication and notebook push/pull. Document private notebook metadata, local edit/sync/push, and downloads into a separate directory.
- Read PEP 621 `[project].dependencies` before falling back to import scanning.

### Changed
- Kaggle notebooks are execution workspaces: remove GitHub token setup, Git initialization, and notebook-side Git push/pull. Colab keeps its existing Git workflow. Regenerate pre-0.3 notebooks after saving any manual run cells: this removes old Kaggle Git cells and enables managed setup refresh on both platforms. Incremental sync preserves untagged legacy setup cells.
- Minimum Python version is now 3.11, matching the bundled Kaggle CLI.
- Keep platform-specific Git handling in Colab instead of making it depend on Kaggle internals.

### Fixed
- Exclude project modules, packages, and relative imports from inferred pip dependencies; run local dependency exports from the project directory.
- Sync retains generation filters and refreshes dependency setup after local dependency changes.
- Create nested directories before reconstructing files, and validate notebook file paths before updating cells.


## 0.2.1 — 2026-08-23

Hot-fix release on top of 0.2.0.

### Fixed
- **`reverse` hardened against symlink-based path traversal.** Each write target is now canonicalized against the real filesystem at write time and rejected if it resolves outside the destination root — including escapes through a symlinked subdirectory or file planted inside `--output` (previously reachable under `--force`). Symlink loops are skipped gracefully with a warning instead of crashing. Regression-tested for all three cases.

### Changed
- Project renamed to **repo2nb CLI** (PyPI package and repo name unchanged).
- Documentation reorganized: README is now a quick-start overview; full command details moved to `TUTORIAL.md`, plus new `CONTRIBUTING.md`, `SECURITY.md`, and `SUPPORT.md`.
- README badges added: license, release, Made-with-Python, PyPI downloads/month.

## 0.2.0

Seven features, all backward-compatible with the existing `python -m repo2nb ./my_project` invocation.

### Added
- **`.repo2nbignore` support**, optional gitignore-syntax file (globs + `!` negation, via `pathspec`) to exclude files from the generated notebook. Applied after the built-in defaults and `--ignore-extra`, so its negations override both. Malformed lines are skipped with a warning. repo2nb still never reads your real `.gitignore`.
- **Dependency auto-detection**, resolves dependencies locally at generation time: `poetry export` → `uv export` → `requirements.txt` → AST import scan (unpinned). Output is always a plain `%pip install` cell; poetry/uv are optional local tools, never required on Kaggle/Colab. Disable with `--no-deps`.
- **Reverse mode (`repo2nb reverse <notebook>`)**, reconstruct the local file tree from a generated notebook ("nb2repo"). Validates cell-metadata paths against directory traversal, refuses non-empty output dirs without `--force`, tolerates deleted cells.
- **Incremental sync (`repo2nb sync <repo>`)**, one-directional (repo → notebook) incremental update: added files get appended cells, modified files updated in place, deleted files removed entirely. `--dry-run` previews changes; state lives in `.repo2nb/manifest.json`, written atomically only after a successful notebook write.
- **Colab target (`--target colab`)**, auth cell uses `google.colab.userdata.get` with a Colab-specific secrets tutorial written against Colab's actual UI. Colab's auto-generated `sample_data/` directory is added to `.gitignore` (just like `.virtual_documents/` for Kaggle). Drive mounting intentionally not included.
- **Hidden/collapsed setup cells**, injected setup cells grouped under a `## 🔧 repo2nb setup (safe to collapse)` header with best-effort per-platform collapse metadata (`jupyter.source_hidden` / Colab `cellView: form`). Cells always still run on Run All.
- Every generated file cell is now tagged in cell metadata (`repo2nb.path` / `hash` / `generated_by`), the foundation for reverse and sync.

### Changed
- The in-notebook security/gitignore warning cell has been **removed**; `.gitignore` updates (`.virtual_documents/`, `.repo2nb/`) now happen automatically at generation time and are logged to the terminal instead.
- Generation writes `.repo2nb/manifest.json` for sync and auto-adds it to `.gitignore`, along with the target platform's system directories (`.virtual_documents/` for Kaggle, `sample_data/` for Colab).
- Minimum Python version bumped to 3.10 (uses `sys.stdlib_module_names`).
- `click` dependency replaced by stdlib `argparse`; new required dependency: `pathspec`.

### Fixed
- Repeated generations no longer duplicate `.gitignore` entries.
