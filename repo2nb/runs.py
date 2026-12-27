"""Run a local command on Kaggle: submit, follow, collect results, resume and sweep."""
import csv
import itertools
import json
import pathlib
import re
import secrets
import subprocess
import time
from datetime import datetime, timezone

from . import kaggle_cli
from .converter import build_notebook
from .doctor import inspect
from .kaggle_cli import KaggleError
from .notebook import content_hash, make_code_cell, make_markdown_cell, write_notebook
from .state import STATE_DIR, load_manifest, save_objects
from .targets.kaggle import WORKDIR_PREFIX
from .trace import decode_log, trace

MARKER = "repo2nb_run.json"
POLL_SECONDS = 20
_MAX_POLL_FAILURES = 10

_RUN_CELL = '''\
import json, os, signal, subprocess, threading
workdir = {workdir!r}
command = {command!r}
with open(os.path.join(workdir, {marker!r}), "w") as f:
    json.dump({info!r}, f)
process = subprocess.Popen(
    command, cwd=workdir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    errors="replace", start_new_session=True,
    # No __pycache__ folders: the whole working directory is returned as results.
    env={{**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1",
         "REPO2NB_RESUMED": {resumed!r}}},
)
print("{started}")
timed_out = threading.Event()
def stop():
    # Ctrl+C first, so the program can save a checkpoint before the platform ends the session.
    timed_out.set()
    try:
        os.killpg(process.pid, signal.SIGINT)
        process.wait({grace})
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
timer = threading.Timer({limit}, stop)
timer.daemon = True
timer.start()
for line in process.stdout:
    print(line, end="")
code = process.wait()
timer.cancel()
print("{ended}")
if timed_out.is_set():
    print("{stopped}")
elif code:
    raise RuntimeError(f"command exited with code {{code}}")
'''
_STARTED = "[repo2nb] Command output:"
_ENDED = "[repo2nb] Command finished."
_STOPPED = "[repo2nb] Time limit reached; outputs saved."

_RESTORE_CELL = '''\
import glob, json, os, shutil
workdir, inputs, wanted = {workdir!r}, {inputs!r}, {run_id!r}
previous = None
for depth in range(1, 7):
    for marker in glob.glob(os.path.join(inputs, *["*"] * depth, {marker!r})):
        with open(marker) as f:
            info = json.load(f)
        if info["id"] == wanted:
            previous = os.path.dirname(marker)
            sources = set(info["sources"])
if previous is None:
    raise RuntimeError("The previous run's output is not attached to this notebook.")
restored = 0
for folder, _, names in os.walk(previous):
    for name in names:
        path = os.path.join(folder, name)
        rel = os.path.relpath(path, previous)
        # Code comes from this run, not the old one; only results are carried over.
        if rel in sources or rel == {marker!r} or rel.startswith("__"):
            continue
        os.makedirs(os.path.dirname(os.path.join(workdir, rel)), exist_ok=True)
        shutil.copyfile(path, os.path.join(workdir, rel))
        restored += 1
print(f"[repo2nb] Restored {{restored}} file(s) from the previous run.")
'''


def run_cell(command, info, hours, resumed=False, workdir=WORKDIR_PREFIX, grace=300) -> str:
    return _RUN_CELL.format(workdir=workdir, command=command, info=info, marker=MARKER, grace=grace,
                            limit=hours * 3600, resumed="1" if resumed else "0", stopped=_STOPPED,
                            started=_STARTED, ended=_ENDED)


def restore_cell(run_id, workdir=WORKDIR_PREFIX, inputs="/kaggle/input") -> str:
    return _RESTORE_CELL.format(workdir=workdir, inputs=inputs, run_id=run_id, marker=MARKER)


def _read_json(path: pathlib.Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError as error:
        raise KaggleError(f"{path} is corrupted ({error}); delete it and try again") from error


def _write_json(path: pathlib.Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _runs_dir(repo_path) -> pathlib.Path:
    return repo_path / STATE_DIR / "runs"


def records(repo_path) -> list[dict]:
    """Every recorded run, oldest first."""
    found = [_read_json(path) for path in _runs_dir(repo_path).glob("*/record.json")]
    return sorted(found, key=lambda r: r["id"])


def _save(repo_path, record):
    _write_json(_runs_dir(repo_path) / record["id"] / "record.json", record)


def output_dir(repo_path, record) -> pathlib.Path:
    return pathlib.Path(record.get("output") or _runs_dir(repo_path) / record["id"] / "output")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def configure(repo_path, **changes) -> dict:
    """Load the remembered Kaggle settings, apply this command's flags and remember the result."""
    path = repo_path / STATE_DIR / "kaggle.json"
    settings = {"kernel": None, "gpu": False, "accelerator": None, "internet": True,
                "datasets": [], "competitions": []} | _read_json(path)
    settings |= {key: value for key, value in changes.items() if value is not None}
    if not settings["kernel"]:
        name = _slug(repo_path.resolve().name)[:36].strip("-") or "project"
        settings["kernel"] = f"{kaggle_cli.username()}/{name}-run"
    if not re.fullmatch(r"[\w-]+/[a-z0-9-]{5,50}", settings["kernel"]):
        raise KaggleError(f"'{settings['kernel']}' is not USERNAME/NOTEBOOK-NAME "
                          "(lowercase letters, digits and dashes, 5 to 50 characters)")
    _write_json(path, settings)
    return settings


def _commit(repo_path) -> str | None:
    def git(*args):
        result = subprocess.run(["git", "-C", str(repo_path), *args],
                                capture_output=True, text=True, check=False)
        return result.stdout.strip() if result.returncode == 0 else ""
    try:
        head = git("rev-parse", "--short", "HEAD")
        return head + ("-dirty" if head and git("status", "--porcelain") else "") or None
    except FileNotFoundError:
        return None


def _options(repo_path) -> dict:
    try:
        manifest = load_manifest(repo_path)
    except FileNotFoundError:
        return {}
    return {"ignore_extra": set(manifest.get("ignore_extra") or []),
            "include": set(manifest.get("include") or []), "deps": manifest.get("deps", True)}


def check(repo_path):
    options = _options(repo_path)
    findings = inspect(repo_path, options.get("ignore_extra"), options.get("include"))
    for finding in findings:
        print(f"  {finding.level.upper()}: {finding.where}: {finding.message}")
    if any(f.level == "error" for f in findings):
        raise KaggleError("preflight check failed; fix the errors above or pass --skip-checks")


def submit(repo_path, command: list, settings: dict, hours: float, kernel: str = None,
           previous: dict = None, params: dict = None, output: pathlib.Path = None) -> dict:
    """Build a private one-off notebook that runs the command, and start it on Kaggle."""
    kernel = kernel or settings["kernel"]
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f-") + secrets.token_hex(2)
    commit = _commit(repo_path)
    nb, contents = build_notebook(repo_path, omit_instructions=True, target_name="kaggle",
                                  **_options(repo_path))
    if nb.cells[-1].cell_type == "code" and not nb.cells[-1].source:
        nb.cells.pop()
    nb.cells.append(make_markdown_cell(f"Run `{run_id}` from commit `{commit or 'none'}`"))
    if previous:
        nb.cells.append(make_code_cell(restore_cell(previous["id"])))
    info = {"id": run_id, "commit": commit, "command": command, "sources": sorted(contents)}
    nb.cells.append(make_code_cell(run_cell(command, info, hours, resumed=bool(previous))))

    folder = _runs_dir(repo_path) / run_id / "push"
    folder.mkdir(parents=True)
    write_notebook(nb, folder / "run.ipynb")
    _write_json(folder / "kernel-metadata.json", {
        "id": kernel,
        "title": kernel.split("/")[1].replace("-", " "),
        "code_file": "run.ipynb",
        "language": "python",
        "kernel_type": "notebook",
        "is_private": True,
        "enable_gpu": settings["gpu"],
        "enable_internet": settings["internet"],
        "dataset_sources": settings["datasets"],
        "competition_sources": settings["competitions"],
        "kernel_sources": ["/".join(previous["ref"].split("/")[:2])] if previous else [],
        "model_sources": [],
    })
    save_objects(repo_path, contents.values())
    ref = kaggle_cli.push(folder, kernel, settings["accelerator"], needs_sources=bool(previous))
    record = {
        "id": run_id, "ref": ref, "command": command, "commit": commit, "params": params or {},
        "status": "SUBMITTED", "hours": hours, "output": str(output.resolve()) if output else None,
        "files": {rel: content_hash(text) for rel, text in contents.items()},
    }
    _save(repo_path, record)
    owner, slug, version = ref.split("/")
    print(f"[repo2nb] Started {ref}: https://www.kaggle.com/code/{owner}/{slug}")
    return record


def _states(ref: str):
    """Yield the run's state each time it is asked for, and print every change."""
    last, failures = None, 0
    while True:
        try:
            state = kaggle_cli.status(ref)
            failures = 0
        except KaggleError as error:
            failures += 1
            if failures >= _MAX_POLL_FAILURES:
                raise KaggleError(f"lost contact with {ref}: {error}") from error
            state = last
        if state != last:
            print(f"[repo2nb] {ref}: {state.lower()}")
            last = state
        yield state


def _wait(ref: str) -> str:
    for state in _states(ref):
        if state in kaggle_cli.FINISHED:
            return state
        time.sleep(POLL_SECONDS)


def follow(ref: str) -> tuple[str, bool, bool]:
    """Print the run's log as Kaggle produces it, until the run ends.

    Returns the final state, whether any log was printed and whether all of it was read.
    """
    states = _states(ref)
    state = next(states)
    seen, ended, warned = 0, False, False
    while True:
        finished, complete = state in kaggle_cli.FINISHED, True
        try:
            # Every connection replays the log from the start, so skip what was already printed.
            for number, line in enumerate(kaggle_cli.stream_log(ref)):
                if number < seen:
                    continue
                seen = number + 1
                # What follows the command is Kaggle converting the notebook.
                if not ended or line == _STOPPED:
                    print(line, flush=True)
                    ended = ended or line == _ENDED
        except KaggleError as error:
            complete = False
            # A queued run has no log yet, so only speak up once it should have one.
            if finished or (state == "RUNNING" and not warned):
                print(f"[repo2nb] WARNING: could not read the live log: {error}")
                warned = True
        # Only a read that started after the run ended is sure to have the whole log.
        if finished:
            return state, seen > 0, complete
        state = next(states)
        if state not in kaggle_cli.FINISHED:
            time.sleep(POLL_SECONDS)


def show_logs(target: str) -> bool:
    """Follow the latest run of a repository, or any OWNER/NOTEBOOK[/VERSION]."""
    repo_path = pathlib.Path(target)
    if repo_path.is_dir():
        found = records(repo_path)
        if not found:
            raise KaggleError(f"no runs recorded in {repo_path}; start one with "
                              "'repo2nb run', or pass OWNER/NOTEBOOK")
        ref = found[-1]["ref"]
    elif re.fullmatch(r"[\w-]+/[\w-]+(/\d+)?", target):
        ref = target
    else:
        raise KaggleError(f"'{target}' is not a directory or OWNER/NOTEBOOK")
    kaggle_cli.status(ref)  # Fail at once on a wrong name or a missing sign-in, without retries.
    state, _, complete = follow(ref)
    return state == "COMPLETE" and complete


def _drop_sources(folder: pathlib.Path, files: dict):
    """Kaggle returns the whole working directory; keep only what the run produced."""
    for rel, digest in files.items():
        path = folder / rel
        if path.is_file() and not path.is_symlink():
            try:
                text = path.read_bytes().decode("utf-8")
                # Empty files are written as a single blank line.
                unchanged = content_hash("" if text == "\n" else text) == digest or content_hash(text) == digest
            except UnicodeDecodeError:
                continue
            if unchanged:
                path.unlink()
                for parent in path.parents:
                    if parent == folder or any(parent.iterdir()):
                        break
                    parent.rmdir()


def _log_text(repo_path, record) -> str:
    slug = record["ref"].split("/")[1]
    path = output_dir(repo_path, record) / f"{slug}.log"
    return decode_log(path.read_text(encoding="utf-8", errors="replace")) if path.is_file() else ""


def _command_output(log: str) -> str:
    """The program's own output, without the platform's setup and conversion messages."""
    lines = log.splitlines()
    if _STARTED not in lines:
        return log
    lines = lines[lines.index(_STARTED) + 1:]
    return "\n".join(lines[:lines.index(_ENDED)] if _ENDED in lines else lines)


def _error_lines(log: str) -> list[str]:
    """The messages worth reading when the failure happened outside the project's files."""
    lines = log.rstrip().splitlines()
    errors = [line.strip()[:300] for line in lines
              if re.match(r"\s*(?:ERROR: |(?:\w+\.)*\w*(?:Error|Exception): )", line)]
    return list(dict.fromkeys(e for e in errors if not e.startswith("papermill.")))[-5:] or lines[-15:]


def collect(repo_path, record: dict, show_log: bool = True) -> bool:
    """Wait for a run, download its results and explain any failure. True if it succeeded.

    With show_log, the log is printed while the run produces it.
    """
    shown, complete = False, True
    if show_log:
        state, shown, complete = follow(record["ref"])
    else:
        state = _wait(record["ref"])
    folder = output_dir(repo_path, record)
    kaggle_cli.download_output(record["ref"], folder)
    _drop_sources(folder, record["files"])
    record["status"] = state
    log = _log_text(repo_path, record)
    record["stopped"] = _STOPPED in log.splitlines()
    _save(repo_path, record)

    if show_log and log and not shown:
        print(_command_output(log).rstrip())
    elif not complete:
        print(f"[repo2nb] The live log above may be cut short; the full one is in {folder}")
    if state != "COMPLETE":
        report = trace(log, repo_path, record["files"])
        if report:
            print("[repo2nb] Failed at (your local files):")
            print("\n".join(f"  {line}" for line in report))
        elif log:
            print("[repo2nb] The failure was outside your files:")
            print("\n".join(f"  {line}" for line in _error_lines(log)))
    print(f"[repo2nb] Results saved in {folder}")
    if record["stopped"]:
        print("[repo2nb] The time limit was reached. Continue with: repo2nb run "
              f"{repo_path} --resume")
    return state == "COMPLETE"


def run(repo_path, command: list, hours: float, resume: bool = False, detach: bool = False,
        skip_checks: bool = False, output: pathlib.Path = None, **settings) -> bool:
    settings = configure(repo_path, **settings)
    previous, kernel = None, None
    if resume:
        done = [r for r in records(repo_path) if not r["params"]]
        if not done:
            raise KaggleError("nothing to resume; start with 'repo2nb run' first")
        if done[-1]["status"] == "SUBMITTED":
            raise KaggleError("the last run has not been collected; run 'repo2nb collect' first")
        # Kaggle only lets a notebook read the output of runs that finished successfully.
        previous = next((r for r in reversed(done) if r["status"] == "COMPLETE"), None)
        if previous is None:
            raise KaggleError("no successful run to resume from; Kaggle does not share a failed run's files")
        if previous is not done[-1]:
            print(f"[repo2nb] The last run failed, so this continues from {previous['ref']}.")
        command = command or previous["command"]
        # Each continuation gets its own notebook, which reads the previous one's saved output.
        owner, slug, _ = previous["ref"].split("/")
        base, _, count = slug.rpartition("-r")
        base, count = (base, int(count)) if base and count.isdigit() else (slug, 1)
        kernel = f"{owner}/{base[:44].strip('-')}-r{count + 1}"
    if not command:
        raise KaggleError("say what to run after '--', for example: repo2nb run . -- python train.py")
    if not skip_checks:
        check(repo_path)
    record = submit(repo_path, command, settings, hours, kernel, previous, output=output)
    if detach:
        print(f"[repo2nb] Not waiting. Watch the log with: repo2nb logs {repo_path}\n"
              f"[repo2nb] Get the results later with: repo2nb collect {repo_path}")
        return True
    return collect(repo_path, record)


def collect_pending(repo_path) -> bool:
    pending = [r for r in records(repo_path) if r["status"] == "SUBMITTED"]
    if not pending:
        print("[repo2nb] No runs are waiting to be collected.")
    return all([collect(repo_path, record) for record in pending])


def trace_latest(repo_path) -> tuple[str, dict]:
    for record in reversed(records(repo_path)):
        if log := _log_text(repo_path, record):
            return log, record["files"]
    raise KaggleError("no downloaded run logs; pass a log file")


def expand_grid(params: list[str]) -> list[dict]:
    axes = {}
    for item in params:
        name, separator, values = item.partition("=")
        choices = [v.strip() for v in values.split(",") if v.strip()]
        if not separator or not name.strip() or not choices:
            raise KaggleError(f"'{item}' should look like lr=0.1,0.01")
        axes[name.strip()] = choices
    return [dict(zip(axes, combo)) for combo in itertools.product(*axes.values())]


def apply_params(command: list, params: dict) -> list:
    """Fill {name} placeholders; parameters without one are appended as --name value."""
    result, used = [], set()
    for part in command:
        for name, value in params.items():
            if "{" + name + "}" in part:
                part = part.replace("{" + name + "}", value)
                used.add(name)
        result.append(part)
    for name, value in params.items():
        if name not in used:
            result += [f"--{name}", value]
    return result


def read_metrics(folder: pathlib.Path, log: str, names: list) -> dict:
    """Numbers from metrics.json, plus the last logged value of each requested name."""
    metrics = {}
    path = next(iter(sorted(folder.rglob("metrics.json"))), None)
    if path:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            data = None
            print(f"[repo2nb] WARNING: {path} is not valid JSON.")
        if isinstance(data, dict):
            metrics = {k: v for k, v in data.items()
                       if isinstance(v, (int, float)) and not isinstance(v, bool)}
    for name in names:
        found = re.findall(rf"(?<!\w){re.escape(name)}[\"']?\s*[:=]\s*(-?\d*\.?\d+(?:[eE][-+]?\d+)?)", log)
        if found:
            metrics[name] = float(found[-1])
    return metrics


def _print_table(rows: list[dict], columns: list[str]):
    table = [columns, *([str(row.get(c, "")) for c in columns] for row in rows)]
    widths = [max(len(line[i]) for line in table) for i in range(len(columns))]
    for line in table:
        print("  " + "  ".join(cell.ljust(width) for cell, width in zip(line, widths)).rstrip())


def sweep(repo_path, command: list, params: list, metrics: list, hours: float, max_runs: int = 10,
          parallel: int = 2, dry_run: bool = False, skip_checks: bool = False,
          output: pathlib.Path = None, **settings) -> bool:
    if not command:
        raise KaggleError("say what to run after '--', for example: -- python train.py")
    grid = expand_grid(params)
    if len(grid) > max_runs:
        raise KaggleError(f"{len(grid)} combinations exceed the limit of {max_runs}; raise --max-runs "
                          "if your Kaggle quota allows it")
    if parallel < 1:
        raise KaggleError("--parallel must be at least 1")
    print(f"[repo2nb] {len(grid)} run(s), {parallel} at a time:")
    for combo in grid:
        print("  " + " ".join(apply_params(command, combo)))
    if dry_run:
        return True
    if not skip_checks:
        check(repo_path)
    settings = configure(repo_path, **settings)
    owner, slug = settings["kernel"].split("/")

    rows = [dict(combo, status="NOT RUN") for combo in grid]
    active = []

    def finish(row, record):
        try:
            collect(repo_path, record, show_log=False)
        except KaggleError as error:
            print(f"[repo2nb] WARNING: {error}")
        row["status"] = record["status"]
        row |= read_metrics(output_dir(repo_path, record), _log_text(repo_path, record), metrics)

    try:
        for number, (combo, row) in enumerate(zip(grid, rows), 1):
            if len(active) >= parallel:
                finish(*active.pop(0))
            try:
                record = submit(repo_path, apply_params(command, combo), settings, hours,
                                kernel=f"{owner}/{slug[:44].strip('-')}-s{number}", params=combo)
            except KaggleError as error:
                print(f"[repo2nb] WARNING: could not start {combo}: {error}")
                row["status"] = "NOT STARTED"
                continue
            row |= {"commit": record["commit"], "run": record["ref"], "status": "SUBMITTED"}
            active.append((row, record))
        while active:
            finish(*active.pop(0))
    finally:
        names = list(dict.fromkeys(key for row in rows for key in row))
        fixed = [*grid[0], "status"]
        columns = [*fixed, *(n for n in names if n not in [*fixed, "commit", "run"]), "commit", "run"]
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        path = output or repo_path / STATE_DIR / "sweeps" / f"{stamp}.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, columns)
            writer.writeheader()
            writer.writerows(rows)
        print("[repo2nb] Sweep results:")
        _print_table(rows, columns)
        print(f"[repo2nb] Saved to {path}")
    return all(row["status"] == "COMPLETE" for row in rows)
