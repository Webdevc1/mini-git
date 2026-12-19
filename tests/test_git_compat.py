"""mini-git and the real git must be able to read each other's repositories."""
import os
import random

import pytest

from minigit.objects import hash_bytes
from minigit.repo import Repo
from conftest import git, mg, needs_git, write

pytestmark = needs_git


def test_object_hashes_match_git(tmp_path):
    rng = random.Random(0)
    for i in range(20):
        data = bytes(rng.randrange(256) for _ in range(rng.randint(0, 3000))) if i % 2 else b"hello\n" * i
        f = tmp_path / f"f{i}"
        f.write_bytes(data)
        assert hash_bytes("blob", data) == git("hash-object", str(f)).strip()


def test_git_reads_minigit_repositories(repo_dir):
    mg("init")
    write("README.md", "# demo\n")
    write("src/app.py", "print('hi')\n")
    write("src/util/helpers.py", "def f():\n    return 1\n")
    write("a.txt", "a\n")
    write("a/b.txt", "tricky tree ordering\n")                   # Git sorts 'a.txt' before 'a/'
    os.chmod("src/app.py", 0o755)
    mg("add", ".")
    mg("commit", "-m", "first commit")
    assert git("status", "--porcelain") == ""                    # git understands our index
    git("fsck", "--strict")                                       # and every object is valid
    assert git("log", "--format=%s|%an <%ae>") == "first commit|Asha <asha@example.com>\n"
    assert "100755 blob" in git("ls-tree", "-r", "HEAD", "src/app.py")
    write("src/app.py", "print('changed')\n")
    mg("add", "src/app.py")
    mg("commit", "-m", "second")
    assert git("diff", "--stat", "HEAD~1", "HEAD").strip().startswith("src/app.py | 2")


def test_minigit_reads_git_repositories(repo_dir):
    git("init", "-q", "-b", "main")
    write("notes.txt", "one\n")
    git("add", ".")
    git("commit", "-q", "-m", "made by real git")
    write("notes.txt", "one\ntwo\n")
    git("commit", "-q", "-am", "second by git")
    out = mg("log", "--oneline")
    assert "second by git" in out and "made by real git" in out
    assert mg("cat-file", "-p", "HEAD~1").startswith("tree ")
    assert mg("status").endswith("nothing to commit, working tree clean\n")
    mg("checkout", "HEAD~1")
    assert open("notes.txt").read() == "one\n"
    assert git("status", "--porcelain") == ""                    # git agrees the checkout is clean


@pytest.mark.parametrize("seed", range(5))
def test_status_matches_git(repo_dir, seed):
    rng = random.Random(seed)
    mg("init")
    files = [f"d{rng.randrange(3)}/f{i}.txt" for i in range(12)]
    for f in files:
        write(f, f"{f}\n")
    mg("add", ".")
    mg("commit", "-m", "base")
    for f in files:
        r = rng.random()
        if r < 0.2:
            write(f, "modified\n")
        elif r < 0.3:
            write(f, "staged\n")
            mg("add", f)
        elif r < 0.4:
            os.remove(f)
        elif r < 0.5:
            mg("rm", f)
    write("brand_new.txt", "?\n")
    expected = sorted(git("status", "--porcelain", "--untracked-files=all").splitlines())
    assert sorted(mg("status", "-s").splitlines()) == expected


def test_gitignore(repo_dir):
    mg("init")
    write(".gitignore", "*.log\nbuild/\n")
    write("app.py", "x\n")
    write("debug.log", "noise\n")
    write("build/out.bin", "bin\n")
    assert mg("status", "-s").split() == ["??", ".gitignore", "??", "app.py"]
