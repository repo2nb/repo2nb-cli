"""Thin adapter over the official `kaggle` command. It owns authentication; we only read its output."""
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile


class KaggleError(Exception):
    pass


FINISHED = {"COMPLETE", "ERROR", "CANCEL_ACKNOWLEDGED"}


def _executable() -> str:
    beside = shutil.which("kaggle", path=os.path.dirname(sys.executable))
    found = beside or shutil.which("kaggle")
    if not found:
        raise KaggleError("the 'kaggle' command was not found; reinstall repo2nb")
    return found


def _failure(output: str, returncode: int) -> KaggleError:
    detail = output.strip().splitlines()
    message = detail[-1] if detail else f"exit code {returncode}"
    if any("Authentication required" in line for line in detail):
        message = "not signed in to Kaggle; run 'kaggle auth login' first"
    return KaggleError(message)


def call(*args: str) -> str:
    result = subprocess.run([_executable(), *args], capture_output=True, text=True,
                            encoding="utf-8", errors="replace", check=False)
    if result.returncode != 0:
        raise _failure(result.stderr.strip() or result.stdout, result.returncode)
    return result.stdout


def username() -> str:
    match = re.search(r"^- username: (\S+)", call("config", "view"), re.MULTILINE)
    if not match or match[1] == "None":
        raise KaggleError("could not tell your Kaggle username; pass --kernel USERNAME/NOTEBOOK-NAME")
    return match[1]


def push(folder: pathlib.Path, kernel: str, accelerator: str = None, needs_sources: bool = False) -> str:
    """Upload and start a notebook. Returns 'owner/slug/version', pinned to this exact version."""
    output = call("kernels", "push", "-p", str(folder),
                  *(["--accelerator", accelerator] if accelerator else []))
    # The CLI exits 0 even when Kaggle rejects the notebook, so success must be read from its text.
    match = re.search(r"Kernel version (\d+) successfully pushed", output)
    if not match:
        raise KaggleError(output.strip() or "Kaggle did not confirm the upload")
    for line in output.splitlines():
        if line.startswith("The following are not valid"):
            if needs_sources and "kernel sources" in line:
                raise KaggleError("Kaggle could not attach the previous run's files, so the run it just "
                                  f"started will fail. {line}")
            print(f"[repo2nb] WARNING: {line}")
    # Kaggle derives the real address from the title, so prefer the one it reports.
    url = re.search(r"kaggle\.com/(?:code/)?([\w-]+/[\w-]+)", output)
    return f"{url[1] if url else kernel}/{match[1]}"


def status(ref: str) -> str:
    output = call("kernels", "status", ref)
    match = re.search(r'has status "(?:\w+\.)?(\w+)"', output)
    if not match:
        raise KaggleError(f"unexpected status reply: {output.strip()}")
    return match[1].upper()


def stream_log(ref: str):
    """Yield the lines of a run's log as `kaggle kernels logs --follow` prints them."""
    # A file for stderr, so an unread pipe can never block the log.
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(
            [_executable(), "kernels", "logs", ref, "--follow"], stdout=subprocess.PIPE, stderr=errors,
            text=True, encoding="utf-8", errors="replace",
            # Windows would otherwise pipe in a legacy code page and fail on characters outside it.
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        try:
            for line in process.stdout:
                yield line.rstrip("\n")
            if process.wait():
                errors.seek(0)
                raise _failure(errors.read().decode("utf-8", errors="replace"), process.returncode)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdout.close()


def download_output(ref: str, folder: pathlib.Path):
    folder.mkdir(parents=True, exist_ok=True)
    call("kernels", "output", ref, "-p", str(folder), "-o", "-q")


def pull_notebook(ref: str, folder: str) -> pathlib.Path:
    folder = pathlib.Path(folder)
    call("kernels", "pull", ref, "-p", str(folder))
    notebook = next(folder.glob("*.ipynb"), None)
    if notebook is None:
        raise KaggleError(f"'{ref}' did not download as a notebook")
    return notebook
