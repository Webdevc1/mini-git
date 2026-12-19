import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

IDENTITY = {"GIT_AUTHOR_NAME": "Asha", "GIT_AUTHOR_EMAIL": "asha@example.com",
            "GIT_COMMITTER_NAME": "Asha", "GIT_COMMITTER_EMAIL": "asha@example.com"}
needs_git = pytest.mark.skipif(not shutil.which("git"), reason="needs the real git to compare against")


@pytest.fixture
def repo_dir(tmp_path, monkeypatch):
    d = tmp_path / "repo"
    d.mkdir()
    monkeypatch.chdir(d)
    for k, v in IDENTITY.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "nogitconfig"))
    return d


def mg(*args):
    """Run mini-git's CLI in-process; returns stdout."""
    from minigit.cli import main
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = main(list(args))
    assert code == 0, f"minigit {' '.join(args)} failed"
    return buf.getvalue()


def git(*args, check=True):
    env = {**os.environ, **IDENTITY}
    return subprocess.run(["git", *args], capture_output=True, text=True, env=env, check=check).stdout


def write(path, text):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
