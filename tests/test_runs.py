"""Drives run/resume/sweep against a stand-in for Kaggle that executes the pushed notebook."""
import csv
import json
import pathlib
import shlex
import shutil
import subprocess
import sys

import nbformat
import pytest

from repo2nb import kaggle_cli, runs
from repo2nb.cli import main
from repo2nb.kaggle_cli import KaggleError


class FakeKaggle:
    def __init__(self, root):
        self.root, self.versions, self.metadata = root, {}, []
        self.inputs = root / "input"

    def __call__(self, *args):
        if args[:2] == ("config", "view"):
            return "Configuration values\n- username: tester\n"
        action, target = args[1], args[2]
        if action == "push":
            return self.push(pathlib.Path(args[3]))
        slug, version = target.split("/")[1:]
        work, state, log = self.versions[slug, int(version)]
        if action == "status":
            return f'{target} has status "KernelWorkerStatus.{state}"\n'
        folder = pathlib.Path(args[args.index("-p") + 1])
        shutil.copytree(work, folder, dirs_exist_ok=True)
        (folder / f"{slug}.log").write_text(json.dumps([{"stream_name": "stdout", "time": 0, "data": log}]))
        return ""

    def stream_log(self, ref):
        slug, version = ref.split("/")[1:]
        yield from self.versions[slug, int(version)][2].splitlines()

    def push(self, folder):
        meta = json.loads((folder / "kernel-metadata.json").read_text())
        self.metadata.append(meta)
        slug = meta["id"].split("/")[1]
        version = 1 + sum(s == slug for s, _ in self.versions)
        work = self.root / f"{slug}-{version}"
        work.mkdir(parents=True)
        shutil.rmtree(self.inputs, ignore_errors=True)
        for source in meta["kernel_sources"]:
            name = source.split("/")[1]
            latest = max(v for s, v in self.versions if s == name)
            assert self.versions[name, latest][1] == "COMPLETE"  # Kaggle refuses failed runs as inputs
            shutil.copytree(self.versions[name, latest][0], self.inputs / "notebooks" / source)
        state, log = "COMPLETE", ""
        nb = nbformat.read(str(folder / "run.ipynb"), as_version=4)
        if not nb.metadata.get("kernelspec", {}).get("name"):
            state, log = "ERROR", "ValueError: No kernel name found in notebook and no override provided."
            nb.cells = []
        for cell in nb.cells:
            if cell.cell_type != "code" or cell.source.startswith("%pip"):
                continue
            source = cell.source.replace("/kaggle/working", str(work)).replace("/kaggle/input", str(self.inputs))
            if source.startswith("%%writefile"):
                first, _, body = source.partition("\n")
                assert body, "UsageError: %%writefile is a cell magic, but the cell body is empty."
                pathlib.Path(shlex.split(first)[1]).write_text(body)
                continue
            done = subprocess.run([sys.executable, "-c", source], capture_output=True, text=True)
            log += (done.stdout + done.stderr).replace(str(work), "/kaggle/working")
            if done.returncode:
                state = "ERROR"
                break
        self.versions[slug, version] = (work, state, log)
        return f"Kernel version {version} successfully pushed.  Please check progress at https://www.kaggle.com/code/{meta['id']}\n"


@pytest.fixture
def kaggle(tmp_path, monkeypatch):
    fake = FakeKaggle(tmp_path / "kaggle")
    # Kaggle does not set this; a developer's shell might, which would hide leftover __pycache__.
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    monkeypatch.setattr(kaggle_cli, "call", fake)
    monkeypatch.setattr(kaggle_cli, "stream_log", fake.stream_log)
    monkeypatch.setattr(runs, "POLL_SECONDS", 0)
    return fake


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "My_Repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg/__init__.py").write_text("")
    (repo / "train.py").write_text(
        "import json, os, sys\nimport pkg\n"
        "step = int(open('ckpt/step').read()) if os.path.exists('ckpt/step') else 0\n"
        "os.makedirs('ckpt', exist_ok=True)\nopen('ckpt/step', 'w').write(str(step + 1))\n"
        "lr = float(sys.argv[sys.argv.index('--lr') + 1]) if '--lr' in sys.argv else 1\n"
        "json.dump({'loss': lr * 2}, open('metrics.json', 'w'))\n"
        "print('step', step, 'acc=0.1'); print('acc=' + str(lr)); print('resumed', os.environ['REPO2NB_RESUMED'])\n"
    )
    return repo


PY = [sys.executable, "train.py"]


def test_run_returns_only_results_and_is_private(kaggle, repo, capsys):
    main(["run", str(repo), "--gpu", "--dataset", "a/data", "--", *PY])
    record = runs.records(repo)[0]
    output = runs.output_dir(repo, record)
    assert record["status"] == "COMPLETE"
    assert (output / "ckpt/step").read_text() == "1"
    assert not (output / "train.py").exists() and not (output / "pkg").exists()
    assert kaggle.metadata[0]["is_private"] is True
    assert kaggle.metadata[0]["id"] == "tester/my-repo-run"
    assert "step 0" in capsys.readouterr().out

    main(["run", str(repo), "--", *PY])
    assert kaggle.metadata[1]["enable_gpu"] is True and kaggle.metadata[1]["dataset_sources"] == ["a/data"]


def test_resume_restores_results_but_uses_current_code(kaggle, repo, capsys):
    main(["run", str(repo), "--", *PY])
    (repo / "train.py").write_text((repo / "train.py").read_text() + "print('new code')\n")
    main(["run", str(repo), "--resume"])
    main(["run", str(repo), "--resume"])
    assert [m["id"] for m in kaggle.metadata] == [
        "tester/my-repo-run", "tester/my-repo-run-r2", "tester/my-repo-run-r3"]
    assert kaggle.metadata[2]["kernel_sources"] == ["tester/my-repo-run-r2"]
    out = capsys.readouterr().out
    assert "step 2" in out and "resumed 1" in out and out.count("new code") == 2


def test_failure_points_at_local_line_and_exits_1(kaggle, repo, capsys):
    (repo / "train.py").write_text("import pkg\n\nraise ValueError('nope')\n")
    with pytest.raises(SystemExit) as stop:
        main(["run", str(repo), "--", *PY])
    assert stop.value.code == 1
    out = capsys.readouterr().out
    assert "  train.py:3  raise ValueError('nope')\n  ValueError: nope" in out
    main(["trace", str(repo)])
    assert "train.py:3" in capsys.readouterr().out


def test_setup_failure_is_summarized_without_false_time_limit():
    log = f'x\nUsageError: bad cell\n  print("{runs._STOPPED}")\npapermill.exceptions.PapermillExecutionError: \n'
    assert runs._error_lines(log) == ["UsageError: bad cell"]
    assert runs._STOPPED not in log.splitlines()
    assert runs._command_output(f"pip noise\n{runs._STARTED}\nhello\n{runs._ENDED}\nNbConvert") == "hello"


def test_resume_skips_failed_runs(kaggle, repo, capsys):
    main(["run", str(repo), "--", *PY])
    main(["run", str(repo), "--resume"])
    good = (repo / "train.py").read_text()
    (repo / "train.py").write_text("raise ValueError\n")
    with pytest.raises(SystemExit):
        main(["run", str(repo), "--resume"])
    (repo / "train.py").write_text(good)
    main(["run", str(repo), "--resume"])
    assert kaggle.metadata[-1]["kernel_sources"] == ["tester/my-repo-run-r2"]
    assert "step 2" in capsys.readouterr().out


def test_time_limit_interrupts_and_keeps_output(tmp_path):
    script = ("import time\nprint('ready')\ntry:\n    time.sleep(60)\n"
              "except KeyboardInterrupt:\n    open('saved', 'w').write('x')\n")
    code = runs.run_cell([sys.executable, "-c", script], {"id": "x"}, 1.5 / 3600, workdir=f"{tmp_path}/")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "saved").exists() and runs._STOPPED in done.stdout


def test_detach_then_collect(kaggle, repo, capsys):
    main(["run", str(repo), "--detach", "--", *PY])
    assert runs.records(repo)[0]["status"] == "SUBMITTED"
    with pytest.raises(SystemExit, match="collect"):
        main(["run", str(repo), "--resume"])
    main(["collect", str(repo)])
    assert runs.records(repo)[0]["status"] == "COMPLETE"
    main(["collect", str(repo)])
    assert "No runs are waiting" in capsys.readouterr().out


def test_sweep_collects_metrics(kaggle, repo, tmp_path):
    table = tmp_path / "r.csv"
    main(["sweep", str(repo), "--param", "lr=0.1,0.5,3", "--metric", "acc", "-o", str(table), "--", *PY])
    rows = list(csv.DictReader(table.open()))
    assert [(r["lr"], r["loss"], r["acc"], r["status"]) for r in rows] == [
        ("0.1", "0.2", "0.1", "COMPLETE"), ("0.5", "1.0", "0.5", "COMPLETE"), ("3", "6.0", "3.0", "COMPLETE")]


def test_sweep_limits_and_dry_run(kaggle, repo):
    with pytest.raises(SystemExit, match="exceed"):
        main(["sweep", str(repo), "--param", "lr=1,2,3", "--max-runs", "2", "--", *PY])
    main(["sweep", str(repo), "--param", "lr=1,2", "--dry-run", "--", *PY])
    assert kaggle.metadata == []
    assert runs.apply_params(["x", "lr={lr}"], {"lr": "1", "bs": "2"}) == ["x", "lr=1", "--bs", "2"]


def test_saved_log_is_printed_when_the_live_log_fails(kaggle, repo, monkeypatch, capsys):
    def broken(ref):
        raise KaggleError("no stream")
        yield

    monkeypatch.setattr(kaggle_cli, "stream_log", broken)
    main(["run", str(repo), "--", *PY])
    out = capsys.readouterr().out
    assert "could not read the live log: no stream" in out and "step 0" in out


def test_preflight_blocks_upload(kaggle, repo):
    (repo / "bad.py").write_text("KEY = 'hf_" + "a1" * 15 + "'\n")
    with pytest.raises(SystemExit, match="preflight"):
        main(["run", str(repo), "--", *PY])
    assert kaggle.metadata == []


def test_rejected_push_is_an_error_despite_exit_code_zero(repo, monkeypatch):
    monkeypatch.setattr(kaggle_cli, "call", lambda *a: "Kernel push error: quota exceeded")
    with pytest.raises(KaggleError, match="quota"):
        kaggle_cli.push(repo, "a/b")


def test_brief_connection_loss_is_tolerated(monkeypatch):
    replies = iter([KaggleError("net"), "RUNNING", KaggleError("net"), "COMPLETE"])

    def status(ref):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(kaggle_cli, "status", status)
    monkeypatch.setattr(runs, "POLL_SECONDS", 0)
    assert runs._wait("a/b/1") == "COMPLETE"


def test_edit_in_run_notebook_merges_without_conversion(kaggle, repo):
    main(["run", str(repo), "--", *PY])
    path = next(repo.glob(".repo2nb/runs/*/push/run.ipynb"))
    nb = nbformat.read(str(path), as_version=4)
    cell = next(c for c in nb.cells if c.metadata.get("repo2nb", {}).get("path") == "train.py")
    cell.source = cell.source.replace("'step', step", "'STEP', step")
    nbformat.write(nb, str(path))
    (repo / "train.py").write_text("# local\n" + (repo / "train.py").read_text())
    for _ in range(2):
        main(["merge", str(repo), str(path)])
        text = (repo / "train.py").read_text()
        assert text.startswith("# local\n") and text.count("'STEP', step") == 1
    with pytest.raises(SystemExit, match="full generation"):
        main(["merge", str(repo)])
