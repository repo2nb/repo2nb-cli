"""Live log following, against scripted stand-ins for Kaggle."""
import sys

import pytest

from repo2nb import kaggle_cli, runs
from repo2nb.cli import main
from repo2nb.kaggle_cli import KaggleError


@pytest.fixture
def kaggle(monkeypatch):
    """Script what each status check and each log connection returns."""
    def script(states, reads):
        states, reads, asked = iter(states), iter(reads), []

        def stream(ref):
            asked.append(ref)
            for item in next(reads):
                if isinstance(item, BaseException):
                    raise item
                yield item

        monkeypatch.setattr(kaggle_cli, "status", lambda ref: next(states))
        monkeypatch.setattr(kaggle_cli, "stream_log", stream)
        return asked

    monkeypatch.setattr(runs, "POLL_SECONDS", 0)
    return script


def printed(capsys):
    return [line for line in capsys.readouterr().out.splitlines() if not line.startswith("[repo2nb] me/")]


def test_reconnects_do_not_repeat_lines(kaggle, capsys):
    kaggle(["RUNNING", "RUNNING", "COMPLETE"], [["a", "b"], ["a", "b", "c"], ["a", "b", "c", "d"]])
    assert runs.follow("me/nb/1") == ("COMPLETE", True, True)
    assert printed(capsys) == ["a", "b", "c", "d"]


def test_queued_run_is_waited_for_quietly(kaggle, capsys):
    kaggle(["QUEUED", "QUEUED", "RUNNING", "COMPLETE"],
           [[KaggleError("404")], [], ["a"], ["a"]])
    assert runs.follow("me/nb/1") == ("COMPLETE", True, True)
    assert printed(capsys) == ["a"]


def test_platform_noise_after_the_command_is_hidden(kaggle, capsys):
    kaggle(["COMPLETE"], [["setup", runs._ENDED, runs._STOPPED, "[NbConvertApp] converting"]])
    runs.follow("me/nb/1")
    assert printed(capsys) == ["setup", runs._ENDED, runs._STOPPED]


def test_unreadable_log_of_ended_run_is_reported(kaggle, capsys):
    kaggle(["ERROR"], [[KaggleError("gone")]])
    assert runs.follow("me/nb/1") == ("ERROR", False, False)
    assert "could not read the live log: gone" in capsys.readouterr().out


def test_logs_follows_a_notebook_by_name(kaggle, capsys):
    asked = kaggle(["COMPLETE", "COMPLETE"], [["hello"]])
    main(["logs", "me/nb/3"])
    assert asked == ["me/nb/3"]
    assert printed(capsys) == ["hello"]


def test_logs_of_a_failed_run_exits_1(kaggle):
    kaggle(["ERROR", "ERROR"], [["boom"]])
    with pytest.raises(SystemExit) as stop:
        main(["logs", "me/nb"])
    assert stop.value.code == 1


def test_ctrl_c_stops_following_and_says_the_run_continues(kaggle):
    kaggle(["RUNNING", "RUNNING"], [["a", KeyboardInterrupt()]])
    with pytest.raises(SystemExit, match="continue on Kaggle"):
        main(["logs", "me/nb"])


def test_logs_needs_a_recorded_run(tmp_path):
    with pytest.raises(SystemExit, match="no runs recorded"):
        main(["logs", str(tmp_path)])
    with pytest.raises(SystemExit, match="not a directory or OWNER/NOTEBOOK"):
        main(["logs", "nonsense"])


def test_stream_log_reads_the_kaggle_command_line_by_line(tmp_path, monkeypatch):
    fake = tmp_path / "kaggle"
    fake.write_text(f"#!{sys.executable}\n"
                    "import sys, time\n"
                    "print(' '.join(sys.argv[1:]), flush=True)\n"
                    "if sys.argv[3] == 'me/bad':\n"
                    "    sys.exit('Cannot stream logs')\n"
                    "print('caf\\u00e9 \\U0001F680', flush=True)\n"
                    "if sys.argv[3] == 'me/slow':\n"
                    "    time.sleep(60)\n")
    fake.chmod(0o755)
    monkeypatch.setattr(kaggle_cli, "_executable", lambda: str(fake))

    assert list(kaggle_cli.stream_log("me/nb/2")) == ["kernels logs me/nb/2 --follow", "caf\u00e9 \U0001F680"]
    with pytest.raises(KaggleError, match="Cannot stream logs"):
        list(kaggle_cli.stream_log("me/bad"))
    # Lines arrive while the command is still running, and closing early ends it.
    lines = kaggle_cli.stream_log("me/slow")
    assert next(lines) == "kernels logs me/slow --follow"
    lines.close()
