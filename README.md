# mini-git

Git's core, written from scratch in Python with no dependencies, and **compatible with the real
Git**:
- a repository made by mini-git passes `git fsck --strict`, shows up in `git log`, and
  `git status` reads its index as clean;
- mini-git can read, check out and continue repositories made by `git`.

```
$ python -m minigit init
$ python -m minigit add .
$ python -m minigit commit -m "first commit"
[main (root-commit) 7c5eb25] first commit
 2 files changed, 3 insertions(+), 0 deletions(-)
$ git log --oneline            # the real git reads it
7c5eb25 (HEAD -> main) first commit
```

## Commands

| Command | What it does |
| --- | --- |
| `init` | Create `.git/` (objects, refs, HEAD) |
| `add <paths>` / `rm [--cached]` | Stage files (directories recursively, deletions too) |
| `commit -m` | Write tree objects and a commit, move the branch |
| `status [-s]` | Staged, unstaged and untracked changes; respects `.gitignore` |
| `log [--oneline] [-n N] [rev]` | History, newest first, through merge commits |
| `diff [--cached] [rev [rev]]` | Unified diffs: working tree, staging area or commits |
| `show [rev]` | A commit and its changes |
| `branch [-d] [name]`, `checkout [-b] <branch or commit>` | Branches, detached HEAD, refuses to overwrite unsaved work |
| `merge <branch>` | Fast-forward, or a three-way merge with conflict markers and a two-parent commit |
| `cat-file -p/-t/-s`, `hash-object [-w]`, `ls-files`, `write-tree` | Git's "plumbing" commands |

Revisions can be `HEAD`, branch names, full or short SHAs, `HEAD~3`, or `main^`.

## How Git works (and how this implements it)

**Content-addressable storage (`objects.py`).** Every object is stored compressed under
`.git/objects/` with the SHA-1 of its content as its name. There are three kinds:
- **blob:** a file's bytes;
- **tree:** a directory listing of names, modes and SHAs;
- **commit:** a tree, its parents, the author, and the message.

Identical files are stored once, and history can't be changed silently: changing anything
changes its hash, and therefore every hash that points to it. Getting Git's exact byte format
right is the hard part. For example, trees sort directories as if their name ended in `/`, so
`a.txt` comes before the directory `a`.

**The index (`index.py`).** The staging area is a binary file:
- a header, then one entry per file;
- each entry holds its stat data (size, modified time, inode), its blob SHA, its path, and
  NUL padding to an 8-byte boundary;
- a SHA-1 checksum at the end.

mini-git reads and writes Git's real format (version 2), which is why `git status` agrees with
it. The stat data is Git's speed trick: if a file's size and modified time still match its
entry, the file is assumed unchanged and not re-hashed.

**Diff (`diff.py`).** Myers' algorithm finds the *shortest* edit script between two files. Picture
a grid with file A down one side and file B along the other:
- moving right deletes a line, moving down inserts one, and a diagonal step (equal lines) is free;
- for d = 0, 1, 2, ... it tracks the furthest point reachable on each diagonal with d edits;
- the first d that reaches the corner is the minimum.

That takes O((N+M)·D) time, fast when files are similar. The output is unified diff format,
with `\ No newline at end of file` where needed.

**Merge.** It works in two steps:
1. **Find the merge base.** That's the best common ancestor of the two commits. If it's one of
   them, the merge is a fast-forward and the branch pointer just moves.
2. **Three-way merge each file with diff3.** The three versions (base, ours, theirs) are
   aligned on the lines all three agree on. Between those anchors:
   - if only one side changed, take it;
   - if both made the same change, take it once;
   - otherwise write `<<<<<<<` / `=======` / `>>>>>>>` conflict markers.

A conflicted merge leaves `MERGE_HEAD` behind, so the commit that resolves it gets both parents.

**Safety.** `checkout` and `merge` refuse to run if they would overwrite uncommitted changes or
untracked files, the same rule Git follows.

## Tests: checked against the real Git

```
pip install pytest
python -m pytest -q
```

There are 17 tests. The `git` checks are skipped if git isn't installed.

- **Hashing.** `hash-object` gives the same SHA as `git hash-object` for text and random
  binary data.
- **Git reads mini-git.** A mini-git repository passes `git fsck --strict`. `git status` sees
  it as clean, and git reads the commits, file modes and nested trees correctly.
- **mini-git reads Git.** It reads commits made by `git`, checks them out, and leaves a tree
  that `git status` calls clean.
- **`status`.** Output matches `git status --porcelain` exactly over 5 random scenarios of
  modified, staged, deleted, removed and untracked files.
- **Diff.** Myers' edit script is proven minimal against a dynamic-programming LCS on 1,500
  random cases. 40 random diffs apply cleanly with `git apply` and reproduce the new file.
- **Merge.** On non-conflicting random edits, `merge3` gives exactly the same text as
  `git merge-file`.
- **Workflows.** Fast-forward, three-way merge, conflict resolution, refusing to overwrite
  work, and revision syntax.

## Limits

No packfiles: objects are stored "loose", one file each, so a repository that real `git` has
packed (after `git gc` or a clone) can't be read until it's unpacked. Also missing: remotes,
push/pull, rebase, stash, tags and rename detection.
