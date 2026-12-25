from repo2nb.cli import main
from repo2nb.doctor import doctor, inspect

import pytest

FAKE = "ghp_" + "a1B2" * 8


def test_secret_is_located_but_never_printed(tmp_path, capsys):
    (tmp_path / "t.py").write_text(f"x = 1\nTOKEN = '{FAKE}'\n")
    assert doctor(tmp_path) is False
    out = capsys.readouterr().out
    assert "t.py:2" in out and FAKE not in out


def test_placeholders_are_not_secrets(tmp_path):
    (tmp_path / "t.py").write_text("API_KEY = 'your-api-key-1234'\npad_token = '<|endoftext1|>'\n")
    assert inspect(tmp_path) == []


def test_missing_data_local_paths_and_input(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data/a.csv").write_text("x")
    (tmp_path / "t.py").write_text("open('data/a.csv')\nopen('/home/me/b.txt')\ninput()\n")
    findings = {f.where: f.message for f in inspect(tmp_path)}
    assert "left out of the notebook" in findings["t.py:1"]
    assert "only on your machine" in findings["t.py:2"]
    assert "input()" in findings["t.py:3"]
    assert "t.py:1" not in {f.where for f in inspect(tmp_path, include={".csv"})}


def test_syntax_error_fails_command(tmp_path, capsys):
    (tmp_path / "t.py").write_text("def broken(:\n")
    with pytest.raises(SystemExit):
        main(["doctor", str(tmp_path)])
    assert "syntax error" in capsys.readouterr().out


def test_convert_warns_about_secret(tmp_path, capsys):
    (tmp_path / "t.py").write_text(f"TOKEN = '{FAKE}'\n")
    main([str(tmp_path), "-o", str(tmp_path / "n.ipynb")])
    out = capsys.readouterr().out
    assert "t.py:1" in out and FAKE not in out


def test_kaggle_key_is_found_under_any_filename(tmp_path):
    (tmp_path / "account.json").write_text('{"username": "me", "key": "' + "0a1b" * 8 + '"}')
    assert [(f.level, f.where) for f in inspect(tmp_path)] == [("error", "account.json:1")]


def test_unquoted_credentials_are_found_only_in_config_files(tmp_path):
    (tmp_path / "config.yaml").write_text(
        "tokenizer: bert-base-uncased-2\napi_key: abcd1234efgh5678\npassword: ${DB_PASSWORD_1}\n")
    (tmp_path / "t.py").write_text("token = make_token_v2()\n")
    assert [(f.level, f.where) for f in inspect(tmp_path)] == [("warning", "config.yaml:2")]
