import json

from repo2nb.notebook import content_hash
from repo2nb.state import save_objects
from repo2nb.trace import decode_log, map_line, trace

LOG = ('Traceback (most recent call last):\n  File "/kaggle/working/t.py", line 2, in <module>\n    boom()\n'
       '  File "/usr/lib/x.py", line 9, in f\nValueError: bad\nTraceback (most recent call last):\n'
       '  File "/tmp/cell.py", line 1\nRuntimeError: command exited with code 1\n')


def test_kaggle_json_log_is_decoded():
    record = {"stream_name": "stdout", "time": 1, "data": "hi\n"}
    assert decode_log(json.dumps([record, record])) == "hi\nhi\n"
    assert decode_log("[" + json.dumps(record) + "\n," + json.dumps(record) + "\n]") == "hi\nhi\n"
    assert decode_log("plain") == "plain"


def test_line_follows_edits(tmp_path):
    ran = "x = 1\nboom()\n"
    files = {"t.py": content_hash(ran)}
    save_objects(tmp_path, [ran])
    (tmp_path / "t.py").write_text(ran)
    assert trace(LOG, tmp_path, files) == ["t.py:2  boom()", "ValueError: bad"]
    (tmp_path / "t.py").write_text("# new\n# new\n" + ran)
    assert trace(LOG, tmp_path, files)[0] == "t.py:4  boom()  (was line 2 when it ran)"
    (tmp_path / "t.py").write_text("x = 1\nfixed()\n")
    assert "you changed this code" in trace(LOG, tmp_path, files)[0]
    (tmp_path / "t.py").unlink()
    assert "no longer in your repository" in trace(LOG, tmp_path, files)[0]


def test_ipython_format_with_colors(tmp_path):
    (tmp_path / "t.py").write_text("a\nb\n")
    log = "Traceback (most recent call last)\n\x1b[0;32mFile /kaggle/working/t.py:2\x1b[0m, in f()\nKeyError: 'x'\n"
    assert trace(log, tmp_path, {}) == ["t.py:2  b", "KeyError: 'x'"]


def test_no_project_frames(tmp_path):
    assert trace("all good", tmp_path, {}) == []
    assert map_line("a\nb", "b", 1) is None
