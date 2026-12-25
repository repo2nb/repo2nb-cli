# Security Policy

repo2nb does not embed authentication credentials itself. Review the source files and outputs you include before sharing a notebook.

## How repo2nb handles secrets

- Kaggle notebooks contain no GitHub authentication cells. The bundled Kaggle CLI authenticates locally using its own OAuth or Kaggle API credentials; keep those credentials outside your source repository.
- Colab notebooks fetch `GITHUB_TOKEN` at runtime with `google.colab.userdata.get`. The generated source contains the secret name, not its value. The running session stores the token in the Git remote URL; do not publish that runtime Git configuration or credential-bearing output.
- Setup cells carry best-effort *collapse* metadata, but this is cosmetic only — hiding is never part of the security model.

## What repo2nb writes to your machine

- `.gitignore` entries: its own state dir (`.repo2nb/`) and the target platform's system dirs (`.virtual_documents/`, `sample_data/`). Every write is logged to the terminal; nothing is duplicated.
- `.repo2nb/manifest.json`: file paths + SHA-256 content hashes used by `sync`. Contains no file contents.
- `.repo2nb/objects/` and `.repo2nb/runs/`: copies of the source files put into notebooks, the notebooks submitted by `run`, and downloaded results. They stay on your machine and are excluded from Git and from generated notebooks, but contain whatever your sources contain.
- `.repo2nb/kaggle.json`: remembered `run` settings, such as the notebook name and datasets. Despite its name, it holds no credentials.
- `.repo2nb/sweeps/`: result tables from `sweep`.
- Files in your repository, when you run `merge`. Use `--dry-run` to preview.
- Generated notebooks: your source files (that's the point) plus per-cell metadata (`path`, content hash, generator version). Nothing else.

`doctor`, `run` and `sweep` look for likely credentials and stop on known key formats; conversion and sync only warn. Reports give the file and line, never the value. This is pattern matching and cannot find every secret.

`run` and `sweep` always create **private** notebooks. They upload every included source file to your Kaggle account.

### Files that are left out

These credential files are never put in a notebook unless you ask for them in `.repo2nbignore`: `.env` and `.env.*` (except `.env.example`, `.env.sample` and `.env.template`), `kaggle.json`, `credentials.json`, `.netrc`, `.pypirc`, `.git-credentials`, `id_rsa`, `id_dsa`, `id_ecdsa`, `id_ed25519` and `*.pem`.

Secrets in any other file are embedded like the rest of its text. Exclude those files with `.repo2nbignore`. repo2nb deliberately does not read your real `.gitignore`, so **a file ignored by Git can still end up in the notebook**.

### If a secret was already embedded

Version 0.3.1 and earlier left out `.env` but not the other files above. If one of them was in your repository:

1. **Revoke the key and create a new one.** Deleting the notebook is not enough if anyone could have seen it.
2. Delete the notebook, including any copy uploaded to Kaggle or Colab. Older Kaggle versions may still contain it.
3. Delete `.repo2nb/objects/` and `.repo2nb/runs/`, which keep local copies. This also deletes downloaded results and run history, so save what you need first.
4. Upgrade repo2nb and generate the notebook again.

## Path safety

`reverse` treats notebook cell metadata as untrusted input: every extracted path is validated to stay inside the output directory before anything is written, so a corrupted or hand-edited notebook cannot traverse outside `--output`. `merge` applies the same check to your repository, also refuses `.git` and `.repo2nb`, and only writes files that repo2nb generated from it.

## Supported versions

| Version | Supported |
|---|---|
| 0.3.x | yes |
| 0.2.x | yes |
| < 0.2 | no |

## Reporting a vulnerability

Please do **not** put vulnerability details in a public issue. Open the repository's [Security page](https://github.com/repo2nb/repo2nb-cli/security) and choose **Report a vulnerability**. If that button is not available, open an [issue](https://github.com/repo2nb/repo2nb-cli/issues) that says only that you need a private way to report a security problem. The maintainer will arrange one.

Include a description, reproduction steps, and the affected version (`python -m repo2nb --version`). You'll get an acknowledgment as soon as the report is triaged.
