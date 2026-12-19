"""A repository: refs, the index, the working tree, and the commands built on them."""
import configparser
import fnmatch
import heapq
import os
import time

from .diff import merge3, stats, unified
from .index import IndexEntry, read_index, write_index
from .objects import Commit, ObjectStore, TreeEntry, decode_tree, encode_tree, hash_bytes


class GitError(Exception):
    pass


class Repo:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.git = os.path.join(self.root, ".git")
        self.objects = ObjectStore(self.git)
        self.index_path = os.path.join(self.git, "index")

    # ---- creating and finding -------------------------------------------------------------------
    @classmethod
    def init(cls, path=".", branch="main"):
        repo = cls(path)
        if os.path.exists(repo.git):
            raise GitError(f"{repo.git} already exists")
        for d in ("objects/info", "objects/pack", "refs/heads", "refs/tags"):
            os.makedirs(os.path.join(repo.git, d))
        with open(os.path.join(repo.git, "HEAD"), "w") as f:
            f.write(f"ref: refs/heads/{branch}\n")
        with open(os.path.join(repo.git, "config"), "w") as f:
            f.write("[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = false\n")
        return repo

    @classmethod
    def find(cls, start="."):
        d = os.path.abspath(start)
        while True:
            if os.path.isdir(os.path.join(d, ".git")):
                return cls(d)
            parent = os.path.dirname(d)
            if parent == d:
                raise GitError("not a git repository (or any of the parent directories): .git")
            d = parent

    # ---- refs ------------------------------------------------------------------------------------
    def _read(self, rel):
        p = os.path.join(self.git, rel)
        if not os.path.exists(p):
            return None
        with open(p) as f:
            return f.read().strip()

    def _write(self, rel, text):
        p = os.path.join(self.git, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".lock"
        with open(tmp, "w") as f:
            f.write(text + "\n")
        os.replace(tmp, p)

    def head(self):
        """-> ("ref", "refs/heads/main") or ("detached", sha)"""
        h = self._read("HEAD")
        return ("ref", h[5:]) if h.startswith("ref: ") else ("detached", h)

    def current_branch(self):
        kind, val = self.head()
        return val[len("refs/heads/"):] if kind == "ref" else None

    def ref(self, name):
        sha = self._read(name)
        if sha:
            return sha
        packed = self._read("packed-refs") or ""
        for line in packed.splitlines():
            if line and line[0] not in "#^" and line.split()[1] == name:
                return line.split()[0]
        return None

    def head_commit(self):
        kind, val = self.head()
        return self.ref(val) if kind == "ref" else val

    def set_head_commit(self, sha):
        kind, val = self.head()
        self._write(val if kind == "ref" else "HEAD", sha)

    def branches(self):
        out = {}
        base = os.path.join(self.git, "refs", "heads")
        for dirpath, _, files in os.walk(base):
            for f in files:
                if not f.endswith(".lock"):
                    name = os.path.relpath(os.path.join(dirpath, f), base).replace(os.sep, "/")
                    out[name] = self.ref(f"refs/heads/{name}")
        for line in (self._read("packed-refs") or "").splitlines():
            if line and line[0] not in "#^" and line.split()[1].startswith("refs/heads/"):
                out.setdefault(line.split()[1][len("refs/heads/"):], line.split()[0])
        return out

    def resolve(self, rev):
        """HEAD, a branch, a tag, a (short) SHA, then any number of ~n / ^ suffixes."""
        base, suffix = rev, ""
        for i, c in enumerate(rev):
            if c in "~^":
                base, suffix = rev[:i], rev[i:]
                break
        if base == "HEAD":
            sha = self.head_commit()
        else:
            sha = (self.ref(f"refs/heads/{base}") or self.ref(f"refs/tags/{base}")
                   or (base if len(base) == 40 and self.objects.exists(base) else self.objects.resolve_prefix(base)))
        if not sha:
            raise GitError(f"unknown revision '{rev}'")
        i = 0
        while i < len(suffix):
            c, i = suffix[i], i + 1
            j = i
            while j < len(suffix) and suffix[j].isdigit():
                j += 1
            n = int(suffix[i:j]) if j > i else 1
            i = j
            for _ in range(n if c == "~" else 1):
                parents = self.commit(sha).parents
                idx = 0 if c == "~" else n - 1
                if idx >= len(parents):
                    raise GitError(f"{rev}: no such ancestor")
                sha = parents[idx]
        return sha

    # ---- objects -------------------------------------------------------------------------------------
    def commit(self, sha) -> Commit:
        kind, data = self.objects.read(sha)
        if kind != "commit":
            raise GitError(f"{sha} is a {kind}, not a commit")
        return Commit.decode(data)

    def tree_files(self, tree_sha, prefix=""):
        """Flatten a tree: {path: (mode, sha)}."""
        out = {}
        if not tree_sha:
            return out
        for e in decode_tree(self.objects.read(tree_sha)[1]):
            path = prefix + e.name
            if e.is_tree:
                out.update(self.tree_files(e.sha, path + "/"))
            else:
                out[path] = (e.mode, e.sha)
        return out

    def commit_files(self, sha):
        return self.tree_files(self.commit(sha).tree) if sha else {}

    def write_tree(self, index):
        """Index entries -> nested tree objects. Returns the root tree's SHA."""
        root = {}
        for path, e in index.items():
            node = root
            parts = path.split("/")
            for d in parts[:-1]:
                node = node.setdefault(d, {})
            node[parts[-1]] = e

        def build(node):
            entries = []
            for name, child in node.items():
                if isinstance(child, dict):
                    entries.append(TreeEntry("40000", name, build(child)))
                else:
                    entries.append(TreeEntry(f"{child.mode:o}", name, child.sha))
            return self.objects.write("tree", encode_tree(entries))
        return build(root)

    # ---- working tree --------------------------------------------------------------------------------
    def _ignore_patterns(self):
        pats = [".git"]
        p = os.path.join(self.root, ".gitignore")
        if os.path.exists(p):
            with open(p) as f:
                pats += [l.strip() for l in f if l.strip() and not l.startswith("#")]
        return pats

    def ignored(self, rel, is_dir=False, patterns=None):
        patterns = patterns if patterns is not None else self._ignore_patterns()
        name = rel.rsplit("/", 1)[-1]
        for pat in patterns:
            dir_only = pat.endswith("/")
            pat = pat.rstrip("/")
            if dir_only and not is_dir:
                continue
            if pat.startswith("/") or "/" in pat:
                if fnmatch.fnmatchcase(rel, pat.lstrip("/")):
                    return True
            elif fnmatch.fnmatchcase(name, pat):
                return True
        return False

    def working_files(self, under=""):
        pats = self._ignore_patterns()
        out = []
        start = os.path.join(self.root, under)
        if os.path.isfile(start):
            return [under.replace(os.sep, "/")]
        for dirpath, dirnames, files in os.walk(start):
            rel_dir = os.path.relpath(dirpath, self.root).replace(os.sep, "/")
            rel_dir = "" if rel_dir == "." else rel_dir + "/"
            dirnames[:] = sorted(d for d in dirnames if not self.ignored(rel_dir + d, True, pats))
            for f in sorted(files):
                rel = rel_dir + f
                if not self.ignored(rel, False, pats) and not os.path.islink(os.path.join(dirpath, f)):
                    out.append(rel)
        return out

    def full(self, rel):
        return os.path.join(self.root, *rel.split("/"))

    def hash_file(self, rel, write=False):
        with open(self.full(rel), "rb") as f:
            data = f.read()
        return self.objects.write("blob", data) if write else hash_bytes("blob", data)

    def rel(self, path):
        """A path the user typed (relative to the cwd) -> repository-relative with '/'."""
        r = os.path.relpath(os.path.abspath(path), self.root).replace(os.sep, "/")
        if r.startswith(".."):
            raise GitError(f"'{path}' is outside repository")
        return "" if r == "." else r

    # ---- commands -------------------------------------------------------------------------------------
    def add(self, paths):
        index = read_index(self.index_path)
        for p in paths:
            rel = self.rel(p)
            files = self.working_files(rel) if os.path.exists(self.full(rel) if rel else self.root) else []
            if not files:
                tracked = [k for k in index if k == rel or k.startswith(rel + "/") or rel == ""]
                if not tracked and not os.path.exists(self.full(rel)):
                    raise GitError(f"pathspec '{p}' did not match any files")
            for f in files:
                old = index.get(f)
                if old and old.stat_matches(self.full(f)):
                    continue                              # unchanged since last add: skip hashing
                sha = self.hash_file(f, write=True)
                index[f] = IndexEntry.from_file(f, self.full(f), sha)
            for k in list(index):                         # files deleted from disk: stage the deletion
                if (rel == "" or k == rel or k.startswith(rel + "/")) and not os.path.exists(self.full(k)):
                    del index[k]
        write_index(self.index_path, index)

    def rm(self, paths, cached=False):
        index = read_index(self.index_path)
        for p in paths:
            rel = self.rel(p)
            if rel not in index:
                raise GitError(f"pathspec '{p}' did not match any files")
            del index[rel]
            if not cached and os.path.exists(self.full(rel)):
                os.remove(self.full(rel))
        write_index(self.index_path, index)

    def identity(self):
        name, email = os.environ.get("GIT_AUTHOR_NAME"), os.environ.get("GIT_AUTHOR_EMAIL")
        for cfg in (os.path.join(self.git, "config"), os.path.expanduser("~/.gitconfig")):
            if (name and email) or not os.path.exists(cfg):
                continue
            cp = configparser.ConfigParser(strict=False, interpolation=None)
            try:
                with open(cfg) as f:
                    cp.read_string("\n".join(l.strip() for l in f))
                name = name or cp.get("user", "name", fallback=None)
                email = email or cp.get("user", "email", fallback=None)
            except configparser.Error:
                pass
        return name or "mini-git user", email or "user@example.com"

    def _signature(self):
        name, email = self.identity()
        ts = int(os.environ.get("GIT_AUTHOR_DATE_EPOCH", time.time()))
        off = time.localtime(ts).tm_gmtoff // 60
        tz = f"{'+' if off >= 0 else '-'}{abs(off) // 60:02d}{abs(off) % 60:02d}"
        return f"{name} <{email}> {ts} {tz}"

    def commit_index(self, message):
        index = read_index(self.index_path)
        parent = self.head_commit()
        tree = self.write_tree(index)
        merge_head = self._read("MERGE_HEAD")
        if parent and not merge_head and self.commit(parent).tree == tree:
            raise GitError("nothing to commit, working tree clean")
        if merge_head:
            bad = [p for p in index if self._has_markers(p)]
            if bad:
                raise GitError("fix the conflicts first: " + ", ".join(bad))
        sig = self._signature()
        c = Commit(tree, [p for p in (parent, merge_head) if p], sig, sig, message if message.endswith("\n") else message + "\n")
        sha = self.objects.write("commit", c.encode())
        self.set_head_commit(sha)
        for f in ("MERGE_HEAD", "MERGE_MSG"):
            p = os.path.join(self.git, f)
            if os.path.exists(p):
                os.remove(p)
        return sha

    def _has_markers(self, rel):
        try:
            with open(self.full(rel), "rb") as f:
                data = f.read()
        except OSError:
            return False
        return b"<<<<<<< " in data and b"\n=======\n" in data and b">>>>>>> " in data

    def status(self):
        """-> {"staged": [(change, path)], "unstaged": [(change, path)], "untracked": [path]}"""
        head = self.commit_files(self.head_commit())
        index = read_index(self.index_path)
        staged = []
        for p in sorted(set(head) | set(index)):
            if p not in head:
                staged.append(("new file", p))
            elif p not in index:
                staged.append(("deleted", p))
            elif head[p][1] != index[p].sha:
                staged.append(("modified", p))
        unstaged, untracked = [], []
        files = set(self.working_files())
        for p in sorted(index):
            if p not in files:
                unstaged.append(("deleted", p))
            elif not index[p].stat_matches(self.full(p)) and self.hash_file(p) != index[p].sha:
                unstaged.append(("modified", p))
        untracked = sorted(files - set(index))
        return {"staged": staged, "unstaged": unstaged, "untracked": untracked}

    def log(self, rev="HEAD", limit=None):
        """Newest first, following every parent (a commit appears after all its children)."""
        start = self.resolve(rev) if rev != "HEAD" or self.head_commit() else None
        if not start:
            return []
        seen, heap, out = {start}, [], []
        heapq.heappush(heap, (-self.commit(start).timestamp, 0, start))
        n = 1
        while heap and (limit is None or len(out) < limit):
            _, _, sha = heapq.heappop(heap)
            c = self.commit(sha)
            out.append((sha, c))
            for p in c.parents:
                if p not in seen:
                    seen.add(p)
                    n += 1
                    heapq.heappush(heap, (-self.commit(p).timestamp, n, p))
        return out

    # ---- diffs ----------------------------------------------------------------------------------------
    def _blob(self, sha):
        return self.objects.read(sha)[1] if sha else b""

    def diff_maps(self, old, new):
        """old/new: {path: (mode, sha_or_None, bytes_or_None)} -> diff text."""
        out = []
        for p in sorted(set(old) | set(new)):
            o, n = old.get(p), new.get(p)
            if o and n and o[1] == n[1] and o[0] == n[0]:
                continue
            a = o[2] if o and o[2] is not None else self._blob(o[1]) if o else b""
            b = n[2] if n and n[2] is not None else self._blob(n[1]) if n else b""
            if o and n and a == b and o[0] == n[0]:
                continue
            out.append(f"diff --git a/{p} b/{p}\n")
            if not o:
                out.append(f"new file mode {n[0]}\n")
            elif not n:
                out.append(f"deleted file mode {o[0]}\n")
            elif o[0] != n[0]:
                out.append(f"old mode {o[0]}\nnew mode {n[0]}\n")
            if b"\0" in a[:8000] or b"\0" in b[:8000]:
                out.append(f"Binary files {'a/' + p if o else '/dev/null'} and {'b/' + p if n else '/dev/null'} differ\n")
                continue
            al = a.decode(errors="replace").splitlines(keepends=True)
            bl = b.decode(errors="replace").splitlines(keepends=True)
            out.append(unified(al, bl, f"a/{p}" if o else "/dev/null", f"b/{p}" if n else "/dev/null"))
        return "".join(out)

    def _from_tree(self, files):
        return {p: (m, s, None) for p, (m, s) in files.items()}

    def _from_index(self, index):
        return {p: (f"{e.mode:o}", e.sha, None) for p, e in index.items()}

    def _from_worktree(self, paths):
        out = {}
        for p in paths:
            if os.path.exists(self.full(p)):
                with open(self.full(p), "rb") as f:
                    data = f.read()
                mode = "100755" if os.name != "nt" and os.stat(self.full(p)).st_mode & 0o111 else "100644"
                out[p] = (mode, hash_bytes("blob", data), data)
        return out

    def diff(self, cached=False, revs=()):
        index = read_index(self.index_path)
        if len(revs) == 2:
            return self.diff_maps(self._from_tree(self.commit_files(self.resolve(revs[0]))),
                                  self._from_tree(self.commit_files(self.resolve(revs[1]))))
        if len(revs) == 1:
            return self.diff_maps(self._from_tree(self.commit_files(self.resolve(revs[0]))), self._from_worktree(index))
        if cached:
            return self.diff_maps(self._from_tree(self.commit_files(self.head_commit())), self._from_index(index))
        return self.diff_maps(self._from_index(index), self._from_worktree(index))

    # ---- branches, checkout, merge -----------------------------------------------------------------------
    def create_branch(self, name, start="HEAD"):
        if self.ref(f"refs/heads/{name}"):
            raise GitError(f"a branch named '{name}' already exists")
        sha = self.resolve(start)
        self._write(f"refs/heads/{name}", sha)

    def delete_branch(self, name):
        if name == self.current_branch():
            raise GitError(f"cannot delete branch '{name}' checked out")
        p = os.path.join(self.git, "refs", "heads", *name.split("/"))
        if not os.path.exists(p):
            raise GitError(f"branch '{name}' not found")
        os.remove(p)

    def _local_changes(self):
        s = self.status()
        return {p for _, p in s["staged"]} | {p for _, p in s["unstaged"]}

    def _switch_tree(self, target_files):
        """Make the working tree and index match target_files, refusing to destroy work."""
        current = self.commit_files(self.head_commit())
        changing = {p for p in set(current) | set(target_files) if current.get(p) != target_files.get(p)}
        dirty = self._local_changes() & changing
        if dirty:
            raise GitError("your local changes would be overwritten:\n\t" + "\n\t".join(sorted(dirty)) +
                           "\nPlease commit your changes before you switch.")
        index = read_index(self.index_path)
        untracked_hit = [p for p in changing if p not in index and p in target_files and os.path.exists(self.full(p))]
        if untracked_hit:
            raise GitError("untracked working tree files would be overwritten:\n\t" + "\n\t".join(sorted(untracked_hit)))
        for p in changing:
            full = self.full(p)
            if p in target_files:
                os.makedirs(os.path.dirname(full) or ".", exist_ok=True)
                mode, sha = target_files[p]
                with open(full, "wb") as f:
                    f.write(self._blob(sha))
                if os.name != "nt":
                    os.chmod(full, 0o755 if mode == "100755" else 0o644)
                index[p] = IndexEntry.from_file(p, full, sha)
            else:
                if os.path.exists(full):
                    os.remove(full)
                index.pop(p, None)
                d = os.path.dirname(full)
                while d != self.root and os.path.isdir(d) and not os.listdir(d):
                    os.rmdir(d)
                    d = os.path.dirname(d)
        write_index(self.index_path, index)

    def checkout(self, target, create=False):
        if create:
            self.create_branch(target)
        if self.ref(f"refs/heads/{target}"):
            sha = self.ref(f"refs/heads/{target}")
            self._switch_tree(self.commit_files(sha))
            self._write("HEAD", f"ref: refs/heads/{target}")
            return f"Switched to branch '{target}'"
        sha = self.resolve(target)
        self._switch_tree(self.commit_files(sha))
        self._write("HEAD", sha)
        return f"HEAD is now at {sha[:7]} (detached)"

    def ancestors(self, sha):
        seen, stack = set(), [sha]
        while stack:
            s = stack.pop()
            if s in seen:
                continue
            seen.add(s)
            stack.extend(self.commit(s).parents)
        return seen

    def merge_base(self, a, b):
        """The best common ancestor: a common ancestor that isn't an ancestor of another one."""
        common = self.ancestors(a) & self.ancestors(b)
        if not common:
            return None
        best = [c for c in common if not any(c != o and c in self.ancestors(o) for o in common)]
        return max(best, key=lambda s: self.commit(s).timestamp)

    def merge(self, branch):
        ours, theirs = self.head_commit(), self.resolve(branch)
        if self._local_changes():
            raise GitError("commit or stash your changes before merging")
        base = self.merge_base(ours, theirs)
        if base == theirs:
            return "Already up to date."
        if base == ours:                                       # fast-forward: just move the branch
            self._switch_tree(self.commit_files(theirs))
            self.set_head_commit(theirs)
            return f"Fast-forward to {theirs[:7]}"
        b, o, t = self.commit_files(base), self.commit_files(ours), self.commit_files(theirs)
        index, conflicts = read_index(self.index_path), []
        for p in sorted(set(b) | set(o) | set(t)):
            bv, ov, tv = b.get(p), o.get(p), t.get(p)
            if ov == tv or tv == bv:
                continue                                       # nothing new from their side
            if ov == bv:                                       # only they changed it: take theirs
                if tv is None:
                    os.remove(self.full(p))
                    index.pop(p, None)
                else:
                    self._write_blob(p, tv, index)
                continue
            if ov is None or tv is None:                       # changed on one side, deleted on the other
                conflicts.append(p)
                if tv:
                    self._write_blob(p, tv, index)
                continue
            lines = lambda v: self._blob(v[1]).decode(errors="replace").splitlines(keepends=True) if v else []
            merged, n = merge3(lines(bv), lines(ov), lines(tv), "HEAD", branch)
            data = "".join(merged).encode()
            with open(self.full(p), "wb") as f:
                f.write(data)
            if n:
                conflicts.append(p)
            else:
                index[p] = IndexEntry.from_file(p, self.full(p), self.objects.write("blob", data))
        write_index(self.index_path, index)
        msg = f"Merge branch '{branch}'"
        if conflicts:
            self._write("MERGE_HEAD", theirs)
            self._write("MERGE_MSG", msg)
            return "CONFLICT in " + ", ".join(conflicts) + "\nFix them, `add` the files, then `commit`."
        self._write("MERGE_HEAD", theirs)
        sha = self.commit_index(msg)
        return f"Merge made: {sha[:7]}"

    def _write_blob(self, p, v, index):
        full = self.full(p)
        os.makedirs(os.path.dirname(full) or ".", exist_ok=True)
        with open(full, "wb") as f:
            f.write(self._blob(v[1]))
        index[p] = IndexEntry.from_file(p, full, v[1])

    def diffstat(self, sha):
        c = self.commit(sha)
        old = self.commit_files(c.parents[0]) if c.parents else {}
        new = self.tree_files(c.tree)
        out = []
        for p in sorted(set(old) | set(new)):
            if old.get(p) != new.get(p):
                a = self._blob(old[p][1]).decode(errors="replace").splitlines() if p in old else []
                b = self._blob(new[p][1]).decode(errors="replace").splitlines() if p in new else []
                out.append((p, *stats(a, b)))
        return out
