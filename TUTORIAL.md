# TUTORIAL.md — repo2nb in depth

Everything the [README](README.md) didn't bore you with: every flag, every subcommand, every convention.

## Table of contents

- [Your first project, start to finish](#your-first-project-start-to-finish)
- [Converting a repo (`convert`, the default command)](#converting-a-repo)
- [Dependency auto-detection](#dependency-auto-detection)
- [What is left out of the notebook](#what-is-left-out-of-the-notebook)
- [`.repo2nbignore`](#repo2nbignore)
- [Teaching notebooks (`--tour`)](#teaching-notebooks---tour)
- [Reverse mode (`reverse`) — nb2repo](#reverse-mode-reverse--nb2repo)
- [Incremental sync (`sync`)](#incremental-sync-sync)
- [Two-way merge (`merge`)](#two-way-merge-merge)
- [Kaggle local workflow](#kaggle-local-workflow)
- [Run a command on Kaggle (`run`, `collect`)](#run-a-command-on-kaggle)
- [Resume long training](#resume-long-training)
- [Compare settings (`sweep`)](#compare-settings-sweep)
- [Preflight check (`doctor`)](#preflight-check-doctor)
- [Translate errors (`trace`)](#translate-errors-trace)
- [Colab support](#colab-support)
- [Setup cells & collapsing](#setup-cells--collapsing)
- [Conventions & gotchas](#conventions--gotchas)
- [Troubleshooting](#troubleshooting)

---

## Your first project, start to finish

This example runs a small two-file project on Kaggle, breaks, and gets fixed. You need Python 3.11+ and a Kaggle account.

**1. Install and sign in.** You only do this once.

```bash
pip install repo2nb
kaggle auth login
```

**2. Create the project.** Make a folder named `my_project` containing these two files.

`config.py`:

```python
def load():
    return {"lr": 0.1}
```

`train.py`:

```python
from config import load

cfg = load()
print("epochs", cfg["epochs"])
with open("result.txt", "w") as f:
    f.write("done")
```

**3. Check it before using Kaggle time.**

```bash
repo2nb doctor ./my_project
```

```text
[repo2nb] Imports:
  config -> project (config.py)
[repo2nb] Would install from AST import scan (unpinned): nothing
[repo2nb] 0 error(s), 0 warning(s).
```

`doctor` recognizes `config` as your own file, so it will not try to install it. It reads your code without running it, so it cannot find every bug.

**4. Run it on Kaggle.** Everything after `--` is the command to run. Add `--gpu` before `--` when your code needs a GPU; that uses your Kaggle GPU quota.

```bash
repo2nb run ./my_project -- python train.py
```

This uploads your files to a private notebook, waits and prints the log. The program has a bug, so repo2nb shows where it is in your local files:

```text
[repo2nb] Failed at (your local files):
  train.py:4  print("epochs", cfg["epochs"])
  KeyError: 'epochs'
```

**5. Fix it locally and run again.** Change `config.py` to return `{"lr": 0.1, "epochs": 3}`, then repeat the command from step 4. When it succeeds, `result.txt` is in the folder printed after `Results saved in`.

**Where to go next**

- Attach data or choose hardware: [`run` options](#run-a-command-on-kaggle)
- Train for longer than one session: [resume](#resume-long-training)
- Work in a notebook yourself: [convert](#converting-a-repo), then [`sync`](#incremental-sync-sync) and [`merge`](#two-way-merge-merge)

## Converting a repo

```bash
python -m repo2nb ./my_project --output my_project_kaggle.ipynb
```

Then upload the resulting `.ipynb` to Kaggle (File → Import Notebook) or Colab.

### All options

| Option | What it does | Default |
|---|---|---|
| `--output`, `-o` | Output `.ipynb` path | `<folder_name>.ipynb` |
| `--target {kaggle,colab}` | Target platform | `kaggle` |
| `--omit-instructions` | Omits warning cells and instructional cheat sheets | off |
| `--ignore-extra ".ext ..."` | Extra file extensions to ignore completely (comma or space separated) | — |
| `--include ".ext ..."` | Force include extensions usually skipped as binary/data | — |
| `--no-deps` | Skip dependency auto-detection and the `%pip install` cell | off |
| `--tour` | Order files by their imports and introduce each with its docstring, for teaching | off |
| `--version` | Print version | — |

### What the generated notebook looks like

1. **Usage instruction** (unless `--omit-instructions`)
2. **🔧 repo2nb setup** — `%pip install` if dependencies were detected; Colab also includes Git auth when your repo has a `.git` directory
3. **📂 Phase 2: Repository Construction** — your file tree as `%%writefile` cells
4. **🚀 Phase 3: Your Workspace** — a cell for your run command on Kaggle; Git commands and a cheat sheet on Colab for Git repositories

Every file cell carries hidden metadata (`repo2nb.path`, `hash`) — that's what powers [`reverse`](#reverse-mode-reverse--nb2repo) and [`sync`](#incremental-sync-sync).

## Dependency auto-detection

By default, repo2nb figures out your project's dependencies **locally, at generation time**, and writes one plain `%pip install` cell into the notebook. Resolution order (first available wins):

1. `poetry.lock` (+ `[tool.poetry]` in `pyproject.toml`) → runs `poetry export` locally
2. `uv.lock` → runs `uv export` locally
3. `requirements.txt` → read directly (local/editable installs like `-e .` are stripped)
4. `pyproject.toml` → `[project].dependencies` (PEP 621), including an explicitly empty list
5. No declared dependency source → AST scan of your included `.py` files: third-party imports are collected and installed **unpinned**

Poetry and uv never need to exist on Kaggle/Colab — they only run on your machine, and only if the matching lockfile is present. If poetry/uv aren't installed locally, repo2nb falls through the chain automatically and tells you what it did.

Pass `--no-deps` to manage installs yourself.

Common import-name → pip-name mismatches (`cv2` → `opencv-python`, `sklearn` → `scikit-learn`, `yaml` → `pyyaml`, …) are handled in the AST path. Each import is sorted into one of these groups; `repo2nb doctor` prints the result:

- **Project:** a module found anywhere in your repository. Never installed. You get a warning if it is excluded from the notebook.
- **Package:** a well-known package, or one installed in your current environment or the project's `.venv`.
- **Not needed:** used only by tests or type checking, guarded by `except ImportError`, or supplied by Kaggle/Colab.
- **Uncertain:** anything else. Reported but **not installed**, because guessing could install an unrelated package. Add it to `requirements.txt` if it is real.

Static import scanning cannot establish that an arbitrary import name exists on PyPI, resolve shared namespace providers, or follow dynamic imports/custom runtime search paths; use declared dependencies for authoritative package names and versions.

## What is left out of the notebook

- **Data and binary files**, such as `.csv`, `.parquet`, `.pt`, `.pkl`, `.h5`, images, archives, databases, PDFs and other notebooks. The notebook lists each one as skipped. Attach large data as a Kaggle dataset, or use `--include` for small text files such as `.csv`.
- **Files that are not UTF-8 text.** These are listed as skipped too.
- **Credential files:** `.env` and `.env.*` (except `.env.example`, `.env.sample` and `.env.template`), `kaggle.json`, `credentials.json`, `.netrc`, `.pypirc`, `.git-credentials`, `id_rsa` and similar SSH keys, and `*.pem`.
- **Environments, caches and builds:** `.venv`, `venv`, `node_modules`, `__pycache__`, `dist`, `build`, `*.egg-info` and similar.
- **`pyproject.toml`, `uv.lock` and `.python-version`.** repo2nb reads your dependencies from them locally, but does not copy them. If your project reads `pyproject.toml` or installs itself with `pip install -e .`, add `!pyproject.toml` to `.repo2nbignore`.
- **Symbolic links**, with a warning.

Only the first two groups are listed inside the notebook. Use `.repo2nbignore` to exclude more, or to bring back a file from the last four groups except symbolic links.

## `.repo2nbignore`

Create an optional `.repo2nbignore` file at your repo root to exclude files from the generated notebook using gitignore syntax (globs and `!` negation, powered by [`pathspec`](https://github.com/cpburnz/python-pathspec)):

```
# .repo2nbignore
*.yaml
!config.yaml
data/experiment_42.csv
```

**Precedence** (later layers override earlier ones):

1. Built-in smart-filter defaults (`.venv`, lockfiles, heavy binaries, …)
2. `--ignore-extra` CLI flag
3. `.repo2nbignore`, in file order — so `!config.yaml` above can un-ignore a file caught by any earlier rule

Note the difference to the flags: `--ignore-extra` / `--include` work at the *extension* level across the whole repo, while `.repo2nbignore` patterns can target individual paths. Malformed lines are skipped with a terminal warning instead of failing the run.

> repo2nb deliberately does **not** read your real `.gitignore` — files get gitignored for reasons unrelated to what a training run needs at runtime (a local `.env`, machine-specific configs).

## Teaching notebooks (`--tour`)

```bash
repo2nb ./my_project --tour -o lesson.ipynb
```

Use this to explain a project rather than only run it. The notebook starts with a project map. Each Python file comes after the project files it imports, so readers meet the building blocks first. Before each file, repo2nb adds:

- its module docstring
- the project files it uses
- its top-level functions and classes, with the first line of each docstring

The explanations come only from your docstrings, so better docstrings make a better lesson. Other files, such as the README, come first. `sync` keeps the explanations up to date, but new files are added at the end.

## Reverse mode (`reverse`) — nb2repo

Made edits on Kaggle/Colab and want them back on your machine? Every file cell repo2nb generates is tagged with its repo path in cell metadata, so you can reconstruct the tree from any generated notebook:

```bash
python -m repo2nb reverse my_project_kaggle.ipynb --output restored_project
```

Behavior:

- Refuses to write into a non-empty directory unless you pass `--force`
- Paths in metadata are validated against directory traversal before anything is written (a hand-edited/corrupted notebook can't write outside `--output`)
- Cells you deleted on the platform are simply omitted from the reconstruction
- Works regardless of how deeply nested your repo is (depth is encoded in each cell's metadata path, not in markdown structure)
- Default output directory: `<notebook name>` without extension

This is a plain "extract to folder" step — review the result with `git diff` yourself afterwards. Notebooks heavily hand-edited outside repo2nb's own cells may not reconstruct perfectly.

## Incremental sync (`sync`)

Re-running full generation after every small change is wasteful. `sync` updates an existing notebook in place:

```bash
python -m repo2nb sync ./my_project            # uses the notebook recorded at last generation
python -m repo2nb sync ./my_project --dry-run  # preview changes without touching anything
python -m repo2nb sync ./my_project --notebook other.ipynb
```

How changes are applied:

- **Added** files get a new tagged cell appended after the last file cell (no import-order-smart placement — reorder manually if you care)
- **Modified** files are updated in place, keeping their position
- **Deleted** files have their cells removed entirely (a warning nobody reads is worse than removal)
- Cells you added manually are left untouched
- Dependency and directory setup generated by 0.3.0+ is refreshed; generation-time `--include`, `--ignore-extra`, and `--no-deps` settings are retained

> ⚠️ **Sync is strictly one-directional: local repo → notebook.** If a file was edited inside the notebook, sync stops without changing anything. Run [`merge`](#two-way-merge-merge) to keep those edits, or pass `--force` to discard them.

**Upgrading notebooks from before 0.3.0:** copy any manually added run cells somewhere safe, then regenerate the notebook and restore those cells. Older setup cells have no management tags, so sync preserves them rather than guessing which cells it can replace. Regeneration enables managed dependency refresh on both platforms and removes the old Git/token setup from Kaggle notebooks.

State lives in `.repo2nb/manifest.json` (auto-created at generation, auto-added to your `.gitignore`). Don't edit it; delete it if it gets corrupted, then re-run a full generation. The manifest is written atomically only after the notebook write succeeds, so a crash never leaves it half-updated.

## Two-way merge (`merge`)

```bash
repo2nb merge ./my_project                          # the notebook recorded at last generation
repo2nb merge ./my_project downloaded.ipynb         # a downloaded copy
repo2nb merge ./my_project --pull YOU/my-project    # download it from Kaggle first
repo2nb merge ./my_project --pull YOU/my-project-run # edits made in a notebook created by `run`
repo2nb merge ./my_project --dry-run
```

Files edited only in the notebook are updated locally. Files changed on both sides get a three-way merge, which needs `git` installed but not a Git repository. When both sides changed the same lines, `--on-conflict` decides what happens:

- `markers` (default): write Git-style conflict markers into the file
- `copy`: leave your file alone and save the notebook version as `<file>.notebook`
- `abort`: change nothing

Then run `sync` to update the notebook. Files deleted from or newly added to the notebook are not merged; added `%%writefile` cells are listed so you can copy them.

## Kaggle local workflow

repo2nb includes the official `kaggle` package, which supplies the `kaggle` terminal command. Requires Python 3.11+. Kaggle authentication stays on your machine; no GitHub personal access token is needed for this workflow. The [official CLI guide](https://github.com/Kaggle/kaggle-cli/blob/main/docs/README.md#authentication) documents OAuth and alternative Kaggle API credentials.

### Create and push

```bash
# Authenticate to your Kaggle account in your browser.
kaggle auth login

# Keep notebook artifacts outside the source repository.
mkdir kaggle-notebook
python -m repo2nb ./my_project -o kaggle-notebook/project.ipynb
kaggle kernels init -p kaggle-notebook
```

Edit `kaggle-notebook/kernel-metadata.json` before pushing. For example, replace its contents with the following and substitute your actual Kaggle username:

```json
{
  "id": "YOUR_USERNAME/my-project",
  "title": "My Project",
  "code_file": "project.ipynb",
  "language": "python",
  "kernel_type": "notebook",
  "is_private": true,
  "enable_gpu": false,
  "enable_internet": true,
  "dataset_sources": [],
  "competition_sources": [],
  "kernel_sources": [],
  "model_sources": []
}
```

`code_file` is relative to the metadata directory. Keep `is_private` true unless you intend to publish the embedded source. Internet access allows the generated pip cell to install dependencies; enable GPU or add data sources as your run needs. The title and slug should agree (`My Project` → `my-project`). See [Kaggle's metadata reference](https://github.com/Kaggle/kaggle-cli/blob/main/docs/kernels_metadata.md).

Open `project.ipynb` locally and put your entry point, such as `!python train.py`, in the final workspace cell. repo2nb reconstructs your source files; it does not guess which script to execute.

```bash
# Upload and run a new notebook, or a new version of the same notebook.
kaggle kernels push -p kaggle-notebook

# Upload without executing (Quick Save).
kaggle kernels push -p kaggle-notebook --no-run
```

### Edit locally and push again

```bash
# Edit source in ./my_project using your usual editor.
python -m repo2nb sync ./my_project --dry-run
python -m repo2nb sync ./my_project
kaggle kernels push -p kaggle-notebook

# Commit and push from your local repository using your normal Git workflow.
git -C my_project add .
git -C my_project commit -m "Update training code"
git -C my_project push
```

Keep the metadata ID unchanged to update the same Kaggle notebook. `sync` preserves your manually added run cells. For older notebooks, follow the upgrade note in the [sync section](#incremental-sync-sync).

### Pull a notebook

Download into a separate directory so existing local notebook edits stay intact:

```bash
kaggle kernels pull YOUR_USERNAME/my-project -p kaggle-download -m
```

`-m` also downloads `kernel-metadata.json`, so you can push that notebook again. Downloading a notebook does not merge source changes into your repository. If you edited tagged file cells on Kaggle, bring them back with [`merge`](#two-way-merge-merge):

```bash
python -m repo2nb merge ./my_project kaggle-download/my-project.ipynb
```

Kaggle may choose the downloaded notebook filename from its slug; use the actual filename shown by the CLI. `merge` reads the source stored in file cells, not files changed only during a running session. See the [official notebook command reference](https://github.com/Kaggle/kaggle-cli/blob/main/docs/kernels.md).

## Run a command on Kaggle

```bash
repo2nb run ./my_project --gpu --dataset owner/my-data -- python train.py --epochs 10
```

This runs the [preflight check](#preflight-check-doctor), uploads your code in a separate **private** notebook (`YOU/my-project-run`), waits, prints the log, and downloads the files the command produced to `.repo2nb/runs/<id>/output`. The exit code is 1 if the run failed. Your own notebook is not touched, and no earlier conversion is needed.

| Option | What it does |
|---|---|
| `--gpu` / `--no-gpu`, `--accelerator NAME` | Hardware |
| `--dataset OWNER/NAME`, `--competition NAME` | Attach data; repeatable |
| `--no-internet` | Turn internet off (the dependency install cell needs it) |
| `--kernel YOU/NAME` | Use a different notebook name |
| `--max-hours N` | Interrupt the command after N hours (default 11.5) |
| `--detach` | Do not wait; run `repo2nb collect ./my_project` later |
| `--skip-checks` | Run even if the preflight check fails |
| `--output DIR` | Where to save results |

Hardware, internet, data and notebook name are remembered in `.repo2nb/kaggle.json`. Pressing Ctrl+C stops waiting, not the run. To watch live output, use `kaggle kernels logs -f YOU/my-project-run`.

## Resume long training

After `--max-hours`, your program gets a Ctrl+C (`KeyboardInterrupt`) and up to five minutes to save, so the session ends normally and its files are kept. Then:

```bash
repo2nb run ./my_project --resume                       # same command as last time
repo2nb run ./my_project --resume -- python train.py --epochs 20
```

The new run starts with every file the last one produced, and your current code. **Your program must load its own checkpoint**, for example by checking whether `checkpoints/last.pt` exists; `REPO2NB_RESUMED` is `1` in resumed runs. Each continuation is a new notebook (`-r2`, `-r3`, ...). Kaggle does not share the files of a failed run, so resuming always continues from the last successful one. Sessions with a shorter limit, such as TPUs, need a lower `--max-hours`.

## Compare settings (`sweep`)

```bash
repo2nb sweep ./my_project --param lr=0.1,0.01 --param bs=16,32 --metric val_acc -- python train.py
```

Runs every combination, two at a time (`--parallel`), adding `--lr 0.1 --bs 16` to the command. Write `{lr}` in the command to place a value yourself. Results are printed and saved as CSV with each run's Git commit. Metrics come from numbers in a `metrics.json` your program writes, and from the last `val_acc: 0.93` style value in the log for each `--metric`.

Sweeps above `--max-runs` (default 10) are refused, since every run uses your Kaggle quota. Preview with `--dry-run`. The [`run` options](#run-a-command-on-kaggle) also work here, except `--resume` and `--detach`; `--output` sets the CSV path.

## Preflight check (`doctor`)

```bash
repo2nb doctor ./my_project
```

If you convert with `--include` or `--ignore-extra`, pass the same options here. `run` and `sweep` reuse the ones from your last conversion.

Finds hardcoded credentials, syntax errors, data files left out of the notebook, paths that exist only on your machine, `input()` calls, and import problems. Errors give exit code 1 and stop `run` and `sweep`; warnings do not.

## Translate errors (`trace`)

```bash
repo2nb trace ./my_project              # the latest downloaded run
repo2nb trace ./my_project kaggle.log   # a saved log
repo2nb trace ./my_project -            # paste an error, then Ctrl+D
```

Shows your local file, line and code for each step of the error. If you edited the file since, repo2nb follows the line to its new position or tells you the code changed.

## Colab support

Pass `--target colab` to generate a notebook for Google Colab instead of Kaggle:

```bash
python -m repo2nb ./my_project --target colab -o my_project_colab.ipynb
```

For Git repositories, the auth cell uses Colab's native secrets API (`google.colab.userdata.get`). To set up your GitHub token in Colab:

1. Click the **key icon (Secrets)** in the left sidebar
2. Click **+ Add new secret**
3. Name it exactly: `GITHUB_TOKEN`
4. Paste your GitHub fine-grained personal access token as the value
5. Toggle **Notebook access** on for this secret

Colab's auto-generated `sample_data/` directory is automatically added to your `.gitignore` (the same way `.virtual_documents/` is for Kaggle), so it never lands in a push from a Colab session.

Drive mounting is intentionally not included — it's not needed for the core convert/run/push loop.

## Setup cells & collapsing

repo2nb-injected setup cells (pip install, plus Git auth on Colab) sit under a clearly labeled `## 🔧 repo2nb setup (safe to collapse)` header and carry best-effort collapse metadata per platform. **Collapse behavior is a viewer feature — no `.ipynb` metadata can guarantee hiding everywhere.** Hidden cells always still run on "Run All".

| Platform | Collapse metadata respected? |
|---|---|
| JupyterLab / VS Code | yes (`jupyter.source_hidden`) |
| Kaggle editor | unverified — label is the fallback |
| Colab | form-style rendering via `cellView: form` |
| GitHub renderer / nbviewer | no — the visible label is the fallback |

Colab fetches GitHub credentials at runtime from its secrets manager; Kaggle notebooks contain no GitHub authentication setup. Collapse metadata is purely cosmetic. Included source files and notebook outputs can still contain secrets. See [SECURITY.md](SECURITY.md).

## Conventions & gotchas

**Run All only once:** when you first start your platform session, use **"Run All"** to bootstrap the directory structure and recreate the files. After the initial setup, run cells individually as needed — re-running everything may overwrite manual code changes made that session!

**Colab branch management:** the notebook's Git commands default to `main`. Swap `"main"` for your target branch name in the `git pull` / `git push` cells if you work on a different branch.

**CLI gotcha:** a local folder named like a command (`sync`, `reverse`, `merge`, `doctor`, `run`, `collect`, `sweep`, `trace`) will be parsed as the subcommand in `python -m repo2nb sync`. Use a path prefix (`python -m repo2nb ./sync`) to disambiguate.

**What lands in your `.gitignore`:** repo2nb auto-adds its state dir (`.repo2nb/`), plus the platform's system dirs (`.virtual_documents/` for Kaggle targets, `sample_data/` for Colab). Every change is logged to the terminal; nothing is ever appended twice.


## Troubleshooting

| Message or problem | What to do |
|---|---|
| `not signed in to Kaggle` | Run `kaggle auth login`. |
| `could not tell your Kaggle username` | Pass `--kernel YOUR_USERNAME/NOTEBOOK-NAME`. |
| `preflight check failed` | Fix the errors listed above it. Use `--skip-checks` only when you are sure they are wrong. |
| `not installing unrecognized imports` | If it is a real package, add its PyPI name to `requirements.txt`. |
| `ModuleNotFoundError` on Kaggle | Run `repo2nb doctor` to see how the import was classified. Check that internet is on, since packages cannot be installed without it. |
| `FileNotFoundError` for a data file | Data files are [left out](#what-is-left-out-of-the-notebook). Attach a dataset and read it from `/kaggle/input`, or use `--include`. |
| A credential or `.pem` file is missing | It is left out on purpose. If you really need it, add `!filename` to `.repo2nbignore`. |
| `No manifest found` | Convert the repository once before using `sync`. |
| `sync` stops because the notebook was edited | Run `merge` to keep those edits, or `sync --force` to discard them. |
| `the last run has not been collected` | Run `repo2nb collect ./my_project`, then resume. |
| `no successful run to resume from` | Kaggle does not share a failed run's files. Start again with a lower `--max-hours`. |
| You pressed Ctrl+C during `run` | The run continues on Kaggle. Use `repo2nb collect` to get the results. |

Still stuck? See [SUPPORT.md](SUPPORT.md).
