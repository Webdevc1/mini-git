"""python -m minigit <command> ...   (run `python -m minigit help`)"""
import argparse
import datetime
import os
import sys

from .index import read_index
from .objects import decode_tree, hash_bytes
from .repo import GitError, Repo


def fmt_date(sig):
    parts = sig.rsplit(" ", 2)
    ts, tz = int(parts[1]), parts[2]
    sign = 1 if tz[0] == "+" else -1
    off = datetime.timedelta(hours=int(tz[1:3]), minutes=int(tz[3:5])) * sign
    d = datetime.datetime.fromtimestamp(ts, datetime.timezone(off))
    return d.strftime(f"%a %b {d.day} %H:%M:%S %Y ") + tz          # Git's date format


def color(code, text):
    return f"\033[{code}m{text}\033[0m" if sys.stdout.isatty() else text


def main(argv=None):
    p = argparse.ArgumentParser(prog="minigit", description="A Git implementation in Python")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").add_argument("path", nargs="?", default=".")
    s = sub.add_parser("add"); s.add_argument("paths", nargs="+")
    s = sub.add_parser("rm"); s.add_argument("paths", nargs="+"); s.add_argument("--cached", action="store_true")
    s = sub.add_parser("commit"); s.add_argument("-m", "--message", required=True)
    s = sub.add_parser("status"); s.add_argument("-s", "--short", action="store_true")
    s = sub.add_parser("log"); s.add_argument("rev", nargs="?", default="HEAD"); s.add_argument("--oneline", action="store_true")
    s.add_argument("-n", type=int, default=None)
    s = sub.add_parser("diff"); s.add_argument("revs", nargs="*"); s.add_argument("--cached", "--staged", action="store_true")
    s = sub.add_parser("show"); s.add_argument("rev", nargs="?", default="HEAD")
    s = sub.add_parser("branch"); s.add_argument("name", nargs="?"); s.add_argument("-d", "--delete", action="store_true")
    s = sub.add_parser("checkout"); s.add_argument("target"); s.add_argument("-b", action="store_true")
    s = sub.add_parser("merge"); s.add_argument("branch")
    s = sub.add_parser("cat-file")
    g = s.add_mutually_exclusive_group(required=True)
    for f in ("-p", "-t", "-s"):
        g.add_argument(f, dest="flag", action="store_const", const=f)
    s.add_argument("object")
    s = sub.add_parser("hash-object"); s.add_argument("file"); s.add_argument("-w", action="store_true")
    sub.add_parser("ls-files")
    sub.add_parser("write-tree")
    sub.add_parser("help")
    a = p.parse_args(argv)
    try:
        return run(a, p)
    except GitError as e:
        print(f"fatal: {e}", file=sys.stderr)
        return 1


def run(a, parser):
    if a.cmd == "help":
        parser.print_help()
        return 0
    if a.cmd == "init":
        r = Repo.init(a.path)
        print(f"Initialized empty Git repository in {r.git}")
        return 0
    if a.cmd == "hash-object" and not a.w:
        with open(a.file, "rb") as f:
            print(hash_bytes("blob", f.read()))
        return 0
    r = Repo.find()
    if a.cmd == "hash-object":
        with open(a.file, "rb") as f:
            print(r.objects.write("blob", f.read()))
    elif a.cmd == "add":
        r.add(a.paths)
    elif a.cmd == "rm":
        r.rm(a.paths, a.cached)
    elif a.cmd == "commit":
        parent = r.head_commit()
        sha = r.commit_index(a.message)
        branch = r.current_branch() or "detached HEAD"
        files = r.diffstat(sha)
        ins, dels = sum(f[1] for f in files), sum(f[2] for f in files)
        root = "" if parent else " (root-commit)"
        print(f"[{branch}{root} {sha[:7]}] {a.message.splitlines()[0]}")
        print(f" {len(files)} file{'s' if len(files) != 1 else ''} changed, {ins} insertion{'s' if ins != 1 else ''}(+), {dels} deletion{'s' if dels != 1 else ''}(-)")
    elif a.cmd == "status":
        s = r.status()
        if a.short:
            codes = {"new file": "A", "modified": "M", "deleted": "D"}
            st = {p: codes[c] for c, p in s["staged"]}
            un = {p: codes[c] for c, p in s["unstaged"]}
            for path in sorted(set(st) | set(un)):
                print(f"{st.get(path, ' ')}{un.get(path, ' ')} {path}")
            for path in s["untracked"]:
                print(f"?? {path}")
            return 0
        b = r.current_branch()
        print(f"On branch {b}" if b else f"HEAD detached at {r.head_commit()[:7]}")
        if os.path.exists(os.path.join(r.git, "MERGE_HEAD")):
            print("You are in the middle of a merge: fix conflicts, add, then commit.")
        if s["staged"]:
            print("\nChanges to be committed:")
            for c, path in s["staged"]:
                print(color("32", f"\t{c + ':':<12}{path}"))
        if s["unstaged"]:
            print("\nChanges not staged for commit:")
            for c, path in s["unstaged"]:
                print(color("31", f"\t{c + ':':<12}{path}"))
        if s["untracked"]:
            print("\nUntracked files:")
            for path in s["untracked"]:
                print(color("31", f"\t{path}"))
        if not any(s.values()):
            print("nothing to commit, working tree clean")
    elif a.cmd == "log":
        names = {}
        for name, sha in r.branches().items():
            names.setdefault(sha, []).append(name)
        head_branch = r.current_branch()
        for sha, c in r.log(a.rev, a.n):
            labels = []
            if sha == r.head_commit():
                labels.append(f"HEAD -> {head_branch}" if head_branch else "HEAD")
            labels += [n for n in names.get(sha, []) if n != head_branch]
            deco = f" ({', '.join(labels)})" if labels else ""
            if a.oneline:
                print(color("33", sha[:7]) + deco + " " + c.message.splitlines()[0] if c.message else "")
                continue
            print(color("33", f"commit {sha}") + deco)
            if len(c.parents) > 1:
                print("Merge: " + " ".join(x[:7] for x in c.parents))
            print(f"Author: {c.author.rsplit(' ', 2)[0]}")
            print(f"Date:   {fmt_date(c.author)}\n")
            for line in c.message.rstrip("\n").splitlines():
                print("    " + line)
            print()
    elif a.cmd == "diff":
        sys.stdout.write(colorize(r.diff(a.cached, a.revs)))
    elif a.cmd == "show":
        sha = r.resolve(a.rev)
        c = r.commit(sha)
        print(color("33", f"commit {sha}"))
        print(f"Author: {c.author.rsplit(' ', 2)[0]}\nDate:   {fmt_date(c.author)}\n")
        for line in c.message.rstrip("\n").splitlines():
            print("    " + line)
        print()
        parent = c.parents[0] if c.parents else None
        old = r._from_tree(r.commit_files(parent)) if parent else {}
        sys.stdout.write(colorize(r.diff_maps(old, r._from_tree(r.tree_files(c.tree)))))
    elif a.cmd == "branch":
        if a.name and a.delete:
            r.delete_branch(a.name)
            print(f"Deleted branch {a.name}")
        elif a.name:
            r.create_branch(a.name)
        else:
            cur = r.current_branch()
            for name in sorted(r.branches()):
                print(("* " + color("32", name)) if name == cur else "  " + name)
    elif a.cmd == "checkout":
        print(r.checkout(a.target, create=a.b))
    elif a.cmd == "merge":
        print(r.merge(a.branch))
    elif a.cmd == "cat-file":
        sha = r.resolve(a.object) if len(a.object) < 40 else a.object
        kind, data = r.objects.read(sha)
        if a.flag == "-t":
            print(kind)
        elif a.flag == "-s":
            print(len(data))
        elif kind == "tree":
            for e in decode_tree(data):
                print(f"{e.mode.rjust(6, '0')} {'tree' if e.is_tree else 'blob'} {e.sha}\t{e.name}")
        elif hasattr(sys.stdout, "buffer"):
            sys.stdout.flush()
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
        else:
            sys.stdout.write(data.decode(errors="replace"))
    elif a.cmd == "ls-files":
        for path in sorted(read_index(r.index_path)):
            print(path)
    elif a.cmd == "write-tree":
        print(r.write_tree(read_index(r.index_path)))
    return 0


def colorize(text):
    if not sys.stdout.isatty():
        return text
    out = []
    for line in text.splitlines(keepends=True):
        if line.startswith(("+++", "---", "diff --git")):
            out.append(f"\033[1m{line.rstrip(chr(10))}\033[0m\n")
        elif line.startswith("+"):
            out.append(f"\033[32m{line.rstrip(chr(10))}\033[0m\n")
        elif line.startswith("-"):
            out.append(f"\033[31m{line.rstrip(chr(10))}\033[0m\n")
        elif line.startswith("@@"):
            out.append(f"\033[36m{line.rstrip(chr(10))}\033[0m\n")
        else:
            out.append(line)
    return "".join(out)
