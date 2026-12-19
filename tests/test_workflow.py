import os

import pytest

from minigit.repo import GitError, Repo
from conftest import git, mg, needs_git, write


def test_branch_checkout_and_fast_forward(repo_dir):
    mg("init")
    write("app.py", "v1\n")
    mg("add", ".")
    mg("commit", "-m", "v1")
    mg("checkout", "-b", "feature")
    write("app.py", "v2\n")
    write("new.py", "new\n")
    mg("add", ".")
    mg("commit", "-m", "v2 on feature")
    mg("checkout", "main")
    assert open("app.py").read() == "v1\n" and not os.path.exists("new.py")
    assert "Fast-forward" in mg("merge", "feature")
    assert open("app.py").read() == "v2\n" and os.path.exists("new.py")
    assert mg("branch") == "  feature\n* main\n"


def test_three_way_merge_and_conflict_resolution(repo_dir):
    mg("init")
    write("story.txt", "line 1\nline 2\nline 3\nline 4\nline 5\n")
    write("other.txt", "untouched\n")
    mg("add", ".")
    mg("commit", "-m", "base")
    mg("checkout", "-b", "feature")
    write("story.txt", "LINE 1 (feature)\nline 2\nline 3\nline 4\nline 5\n")
    write("feature_only.txt", "f\n")
    mg("add", ".")
    mg("commit", "-m", "feature edits line 1")
    mg("checkout", "main")
    write("story.txt", "line 1\nline 2\nline 3\nline 4\nLINE 5 (main)\n")
    mg("add", ".")
    mg("commit", "-m", "main edits line 5")
    assert "Merge made" in mg("merge", "feature")                 # different lines: clean
    assert open("story.txt").read() == "LINE 1 (feature)\nline 2\nline 3\nline 4\nLINE 5 (main)\n"
    repo = Repo(".")
    assert len(repo.commit(repo.head_commit()).parents) == 2
    # now both sides change the same line
    mg("checkout", "feature")
    write("story.txt", "LINE 1 (feature again)\nline 2\nline 3\nline 4\nline 5\n")
    mg("add", ".")
    mg("commit", "-m", "feature again")
    mg("checkout", "main")
    write("story.txt", "LINE 1 (main)\nline 2\nline 3\nline 4\nLINE 5 (main)\n")
    mg("add", ".")
    mg("commit", "-m", "main line 1")
    out = mg("merge", "feature")
    assert "CONFLICT in story.txt" in out
    text = open("story.txt").read()
    assert "<<<<<<< HEAD\nLINE 1 (main)\n=======\nLINE 1 (feature again)\n>>>>>>> feature\n" in text
    with pytest.raises(GitError, match="fix the conflicts"):
        repo.commit_index("too early")
    write("story.txt", "LINE 1 (resolved)\nline 2\nline 3\nline 4\nLINE 5 (main)\n")
    mg("add", "story.txt")
    mg("commit", "-m", "resolve")
    assert len(repo.commit(repo.head_commit()).parents) == 2


def test_checkout_refuses_to_destroy_local_changes(repo_dir):
    mg("init")
    write("a.txt", "1\n")
    mg("add", ".")
    mg("commit", "-m", "one")
    mg("branch", "other")
    write("a.txt", "2\n")
    mg("add", ".")
    mg("commit", "-m", "two")
    write("a.txt", "unsaved work\n")
    with pytest.raises(GitError, match="local changes would be overwritten"):
        Repo(".").checkout("other")
    assert open("a.txt").read() == "unsaved work\n"


def test_revisions_and_diff(repo_dir):
    mg("init")
    for i in range(4):
        write("n.txt", f"{i}\n")
        mg("add", ".")
        mg("commit", "-m", f"c{i}")
    r = Repo(".")
    assert r.commit(r.resolve("HEAD~3")).message == "c0\n" and r.resolve("HEAD^^") == r.resolve("HEAD~2")
    short = r.resolve("HEAD")[:7]
    assert r.resolve(short) == r.resolve("HEAD")
    assert mg("diff", "HEAD~1", "HEAD").endswith("-2\n+3\n")
    write("n.txt", "4\n")
    assert "+4" in mg("diff") and mg("diff", "--cached") == ""
    mg("add", "n.txt")
    assert "+4" in mg("diff", "--cached")
    assert [l.split()[1] for l in mg("log", "--oneline").splitlines()] == ["(HEAD", "c2", "c1", "c0"]
