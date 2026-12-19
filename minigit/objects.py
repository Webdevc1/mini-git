"""Git's object database.

Everything Git stores is an object: a header "<type> <size>\\0" plus content, compressed with
zlib, saved under .git/objects/ab/cdef... where abcdef... is the SHA-1 of the uncompressed
bytes. The name IS the content's fingerprint ("content-addressable storage"): identical files
are stored once, and nothing can change without its name changing.

    blob    a file's bytes
    tree    a directory: lines of  "<mode> <name>\\0<20-byte sha>", sorted Git's way
    commit  "tree <sha>", "parent <sha>"..., author, committer, blank line, message
"""
import hashlib
import os
import zlib
from dataclasses import dataclass, field


def hash_bytes(kind: str, data: bytes) -> str:
    return hashlib.sha1(f"{kind} {len(data)}\0".encode() + data).hexdigest()


class ObjectStore:
    def __init__(self, git_dir):
        self.dir = os.path.join(git_dir, "objects")

    def path(self, sha):
        return os.path.join(self.dir, sha[:2], sha[2:])

    def write(self, kind: str, data: bytes) -> str:
        full = f"{kind} {len(data)}\0".encode() + data
        sha = hashlib.sha1(full).hexdigest()
        p = self.path(sha)
        if not os.path.exists(p):                     # same content, same name: store once
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".tmp"
            with open(tmp, "wb") as f:
                f.write(zlib.compress(full))
            os.replace(tmp, p)
            try:
                os.chmod(p, 0o444)
            except OSError:
                pass
        return sha

    def read(self, sha):
        """-> (kind, data)"""
        with open(self.path(sha), "rb") as f:
            raw = zlib.decompress(f.read())
        header, _, data = raw.partition(b"\0")
        kind, size = header.decode().split()
        if int(size) != len(data):
            raise ValueError(f"object {sha} is corrupt")
        return kind, data

    def exists(self, sha):
        return os.path.exists(self.path(sha))

    def resolve_prefix(self, prefix):
        if len(prefix) < 4 or not all(c in "0123456789abcdef" for c in prefix):
            return None
        d = os.path.join(self.dir, prefix[:2])
        if not os.path.isdir(d):
            return None
        found = [prefix[:2] + n for n in os.listdir(d) if (prefix[:2] + n).startswith(prefix) and not n.endswith(".tmp")]
        if len(found) > 1:
            raise ValueError(f"short SHA {prefix} is ambiguous")
        return found[0] if found else None


# ---- trees -------------------------------------------------------------------------------------
@dataclass
class TreeEntry:
    mode: str          # "100644", "100755", "120000" or "40000" (directory)
    name: str
    sha: str

    @property
    def is_tree(self):
        return self.mode == "40000"


def _tree_sort_key(e: TreeEntry):
    # Git sorts directories as if their name ended in "/": "a.txt" < "a/" < "a0"
    return e.name.encode() + (b"/" if e.is_tree else b"")


def encode_tree(entries):
    out = b""
    for e in sorted(entries, key=_tree_sort_key):
        out += f"{e.mode} {e.name}".encode() + b"\0" + bytes.fromhex(e.sha)
    return out


def decode_tree(data):
    entries, i = [], 0
    while i < len(data):
        sp = data.index(b" ", i)
        nul = data.index(b"\0", sp)
        mode, name = data[i:sp].decode(), data[sp + 1:nul].decode()
        entries.append(TreeEntry(mode, name, data[nul + 1:nul + 21].hex()))
        i = nul + 21
    return entries


# ---- commits -----------------------------------------------------------------------------------
@dataclass
class Commit:
    tree: str
    parents: list = field(default_factory=list)
    author: str = ""
    committer: str = ""
    message: str = ""

    def encode(self):
        lines = [f"tree {self.tree}"] + [f"parent {p}" for p in self.parents]
        lines += [f"author {self.author}", f"committer {self.committer}", "", self.message]
        return "\n".join(lines).encode()

    @classmethod
    def decode(cls, data):
        head, _, message = data.decode().partition("\n\n")
        c = cls(tree="", message=message)
        for line in head.splitlines():
            key, _, val = line.partition(" ")
            if key == "tree":
                c.tree = val
            elif key == "parent":
                c.parents.append(val)
            elif key == "author":
                c.author = val
            elif key == "committer":
                c.committer = val
        return c

    @property
    def timestamp(self):
        parts = self.committer.rsplit(" ", 2)
        return int(parts[1]) if len(parts) == 3 else 0
