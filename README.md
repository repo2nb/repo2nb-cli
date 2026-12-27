# repo2nb CLI

![repo2nb](https://raw.githubusercontent.com/repo2nb/repo2nb-cli/master/Logo.png)

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://opensource.org/licenses/MIT)
[![Release](https://img.shields.io/github/v/release/repo2nb/repo2nb-cli?color=brightgreen)](https://github.com/repo2nb/repo2nb-cli/releases)
[![Made with Python](https://img.shields.io/badge/Made%20with-Python-ffd43b?logo=python&logoColor=306998&labelColor=646464)](https://www.python.org/)
[![PyPI downloads](https://img.shields.io/pypi/dm/repo2nb.svg?color=f1632d)](https://pypi.org/project/repo2nb/)


**Run your local Python repo on Kaggle's free GPUs, and bring the results, errors and edits back.**

repo2nb is an open-source command-line tool that turns a local code repository into a self-contained Jupyter notebook (`.ipynb`) for Kaggle or Google Colab. It can also run a command on Kaggle for you, download what it produced, and point errors at your local files:

```text
$ repo2nb run ./my_project --gpu -- python train.py
...
[repo2nb] Failed at (your local files):
  train.py:4  print("epochs", cfg["epochs"])
  KeyError: 'epochs'
```

Don't want to install anything? The [repo2nb web app](https://github.com/repo2nb/repo2nb) creates notebooks from your browser.

## Video Tutorial
### [repo2nb Quick Start Guide](https://youtu.be/alpcOEds54c)

This video shows the earlier notebook-side Git workflow. Follow the local Kaggle workflow below for 0.3.0+.

## Motivation
*This is a tool I made for personal use first, then I wanted to publish it.*

My motivation was that I wanted to securely run a training repo on Kaggle, but it was scattered across directories and Python files. It is extremely frustrating copying all of this into a notebook and debugging why it's giving an error. 

I used to do workarounds like uploading the repo as a dataset and starting from there. It was exhausting and wasted a couple of minutes just to realize I missed an indented line! Attempting the same flow manually using git for authenticating myself, pushing, and pulling for simple microscopic changes, which was equally painful. `repo2nb` automates all of this seamlessly.

> [!NOTE]
> This project is intended for personal and academic projects. It is specifically designed for students and hobbyists like myself who want to quickly leverage free GPU compute without friction, rather than managing massive corporate repositories with hundreds of nested files!

## Installation

Requires **Python 3.11+**. Installation also includes the official [`kaggle` CLI](https://github.com/Kaggle/kaggle-cli).

```bash
pip install repo2nb
```

## Usage

```bash
# Convert your local project into a Kaggle-ready notebook
python -m repo2nb ./my_project --output my_project_kaggle.ipynb
```

Import the resulting `.ipynb` on Kaggle (**File > Import Notebook**), or skip the notebook handling: `repo2nb run` uploads and runs your code from your machine. See the [complete local workflow](https://github.com/repo2nb/repo2nb-cli/blob/master/TUTORIAL.md#kaggle-local-workflow).

Run a command on Kaggle and watch its log in your terminal:

```bash
kaggle auth login                                        # once
repo2nb run ./my_project --gpu -- python train.py        # upload, run, live log, download results
repo2nb logs ./my_project                                # watch the latest run again
repo2nb run ./my_project --resume                        # continue from the last run's outputs
```

`kaggle auth login` is the only Kaggle command you need. Edit your repository locally and run it again. Keep Git commits and pushes local; Kaggle runs your code without GitHub credentials. Colab retains its in-notebook Git workflow.

## What you get

- **Instant Rebuild**: Automatically translates your local file tree into correctly ordered `%%writefile` blocks. 
- **Local Kaggle Workflow**: Uploads, downloads, runs and logs go through repo2nb, which uses the official Kaggle CLI underneath; no GitHub token or Git cells in Kaggle notebooks. Colab keeps its Git integration.
- **Smart Filtering**: Automatically skips cached data, virtual environments (`.venv`), `uv.lock`, common credential files (`.env`, `kaggle.json`, private keys), heavy binaries (`.pt`, `.pkl`, `.jpg`), and dataset files (`.csv`, `.parquet`) so your final notebook remains incredibly lightweight.
- **Dependency Auto-Detection**: Resolves dependencies from poetry, uv, requirements.txt, pyproject.toml, or your external imports, telling your own modules apart from real packages — and emits one plain `pip install` cell.
- **Run on Kaggle** (`run`, `collect`): Run a local command on Kaggle and get back only the files it produced.
- **Live Logs** (`logs`): Follow a run's Kaggle log in your terminal, during `run` or any time later.
- **Resume Long Training** (`run --resume`): Stop cleanly before the session limit, then continue with the saved files.
- **Sweeps** (`sweep`): Try several settings and compare the results in one table.
- **Two-Way Merge** (`merge`): Bring notebook edits back with a three-way merge. `sync` never silently overwrites them.
- **Local Tracebacks** (`trace`): See the local file and line behind a notebook error.
- **Preflight Check** (`doctor`): Catch hardcoded secrets, missing data and dependency problems before using GPU time.
- **Teaching Notebooks** (`--tour`): Files in reading order, introduced by their docstrings.
- **Reverse Mode**: Reconstruct your local repo from a generated notebook (`repo2nb reverse`), closing the loop on Kaggle-side edits.
- **Incremental Sync**: Update an existing notebook in place after local changes (`repo2nb sync`) instead of regenerating from scratch.
- **Multi-Target**: Generate for Kaggle (default) or Google Colab (`--target colab`).
- **Visual Segregation**: Creates unmissable structural phases isolating where the automatic repo build ends and where your actual coding workspace begins.
- **Colab Git Cheat Sheet**: Gives Colab users interactive Git commands in the notebook.

## Learn more

| Doc | Contents |
|---|---|
| [TUTORIAL.md](https://github.com/repo2nb/repo2nb-cli/blob/master/TUTORIAL.md) | A first project from start to finish, every command and flag, dependency detection, `.repo2nbignore`, reverse & sync workflows, Colab setup, troubleshooting |
| [SECURITY.md](https://github.com/repo2nb/repo2nb-cli/blob/master/SECURITY.md) | How secrets are handled and what the tool writes to your machine |
| [SUPPORT.md](https://github.com/repo2nb/repo2nb-cli/blob/master/SUPPORT.md) | Getting help and reporting bugs |
| [CONTRIBUTING.md](https://github.com/repo2nb/repo2nb-cli/blob/master/CONTRIBUTING.md) | Development setup, project layout, PR guidelines |
| [CODE_OF_CONDUCT.md](https://github.com/repo2nb/repo2nb-cli/blob/master/CODE_OF_CONDUCT.md) | What we expect from everyone taking part |
| [CHANGELOG.md](https://github.com/repo2nb/repo2nb-cli/blob/master/CHANGELOG.md) | What changed in each version |

## Reporting Issues

Found a bug or have a feature request? Head over to [SUPPORT.md](https://github.com/repo2nb/repo2nb-cli/blob/master/SUPPORT.md) for how to report it well.
