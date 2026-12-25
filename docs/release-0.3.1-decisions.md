# 0.3.1 release decisions

- **Wrap Kaggle commands.** This reverses the 0.3.0 decision. A wrapper earns its place only where repo2nb adds something: it pins the pushed version, drops source files from the results, maps errors to local lines, and reads push failures the CLI reports with exit code 0. `kaggle_cli.py` calls the official command and never handles credentials.
- **`run` uses its own notebook.** Pushing over a notebook that may have been edited on Kaggle would hide those edits.
- **Resuming creates a new notebook.** The previous one is attached as an input, which avoids relying on a notebook being its own input.
- **Uncertain imports are not installed.** A missing package fails with a clear error; a wrong guess can install someone else's code.
- **Merge conflicts default to Git-style markers.** They keep both versions and are familiar. The preflight check stops a run while markers remain in Python files.
- **Original contents are stored locally by hash.** Git alone is not enough: people convert and sync before committing.

Live check (private notebooks, CPU): run, failure mapping, time limit, resume, sweep and merging a browser edit work on Kaggle. It exposed missing kernel metadata and empty `%%writefile` cells, which the local stand-in now rejects too.
