import random
import subprocess

import pytest

from minigit.diff import merge3, myers, unified
from conftest import needs_git


def lcs(a, b):
    n, m = len(a), len(b)
    L = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            L[i][j] = L[i + 1][j + 1] + 1 if a[i] == b[j] else max(L[i + 1][j], L[i][j + 1])
    return L[0][0]


def test_myers_is_a_correct_and_minimal_edit_script():
    rng = random.Random(1)
    for _ in range(1500):
        a = [rng.choice("abcd") for _ in range(rng.randint(0, 20))]
        b = [rng.choice("abcd") for _ in range(rng.randint(0, 20))]
        ops = myers(a, b)
        assert [a[i] for k, i, _ in ops if k != "+"] == a
        assert [b[j] for k, _, j in ops if k != "-"] == b
        assert all(a[i] == b[j] for k, i, j in ops if k == "=")
        assert sum(k == "=" for k, _, _ in ops) == lcs(a, b)          # fewest possible edits


def random_text(rng, n):
    words = ["alpha", "beta", "gamma", "delta", "return x", "if y:", "    pass", "}", ""]
    return [rng.choice(words) + "\n" for _ in range(n)]


def mutate(rng, lines):
    out = list(lines)
    for _ in range(rng.randint(1, 6)):
        op = rng.random()
        i = rng.randrange(len(out) + 1)
        if op < 0.4 and out:
            del out[min(i, len(out) - 1)]
        elif op < 0.8:
            out.insert(i, f"new line {rng.random():.4f}\n")
        elif out:
            out[min(i, len(out) - 1)] = "changed\n"
    return out


@needs_git
def test_our_patches_apply_with_real_git(tmp_path):
    rng = random.Random(2)
    for t in range(40):
        old = random_text(rng, rng.randint(0, 60))
        new = mutate(rng, old)
        if rng.random() < 0.2 and new:
            new[-1] = new[-1].rstrip("\n")                   # no newline at end of file
        (tmp_path / "f.txt").write_text("".join(old))
        patch = "diff --git a/f.txt b/f.txt\n" + unified(old, new, "a/f.txt", "b/f.txt")
        if old == new:
            continue
        (tmp_path / "p.diff").write_text(patch)
        subprocess.run(["git", "apply", "--unsafe-paths", "p.diff"], cwd=tmp_path, check=True, capture_output=True)
        assert (tmp_path / "f.txt").read_text() == "".join(new), patch


@needs_git
def test_merge3_agrees_with_git_merge_file(tmp_path):
    rng = random.Random(3)
    agreed = 0
    for t in range(60):
        base = random_text(rng, 40)
        ours, theirs = list(base), list(base)
        # edit far-apart regions so the merge is clean
        cut = rng.randrange(10, 30)
        ours[:cut] = mutate(rng, base[:cut])
        theirs[cut + 5:] = mutate(rng, base[cut + 5:])
        merged, conflicts = merge3(base, ours, theirs)
        for name, lines in (("base", base), ("ours", ours), ("theirs", theirs)):
            (tmp_path / name).write_text("".join(lines))
        r = subprocess.run(["git", "merge-file", "-p", "ours", "base", "theirs"], cwd=tmp_path, capture_output=True, text=True)
        if r.returncode == 0:
            assert conflicts == 0 and "".join(merged) == r.stdout
            agreed += 1
    assert agreed >= 50


def test_conflicts_are_marked():
    merged, n = merge3(["a\n", "b\n", "c\n"], ["a\n", "B1\n", "c\n"], ["a\n", "B2\n", "c\n"], "HEAD", "feature")
    assert n == 1 and "".join(merged) == "a\n<<<<<<< HEAD\nB1\n=======\nB2\n>>>>>>> feature\nc\n"
    merged, n = merge3(["x\n"], ["x\n", "ours\n"], ["x\n", "ours\n"])        # same change on both sides
    assert n == 0 and merged == ["x\n", "ours\n"]
