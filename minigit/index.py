"""The index (staging area) in Git's real binary format, so `git status` can read ours.

    "DIRC"  version (2)  number of entries
    per entry, sorted by path:
        ctime, mtime (seconds + nanoseconds), dev, inode, mode, uid, gid, size   (32-bit each)
        20-byte SHA-1 of the blob
        16-bit flags (the low 12 bits are the path length)
        path, then 1-8 NUL bytes so the entry's length is a multiple of 8
    SHA-1 of everything above

The stat fields are why Git is fast: if a file's size and modification time still match its
index entry, its content is assumed unchanged and it isn't re-hashed.
"""
import hashlib
import os
import struct
from dataclasses import dataclass

HEADER = struct.Struct(">4sII")
ENTRY = struct.Struct(">10I20sH")      # 10 32-bit stat fields, sha, flags


@dataclass
class IndexEntry:
    path: str
    sha: str
    mode: int = 0o100644
    size: int = 0
    mtime: int = 0
    mtime_ns: int = 0
    ctime: int = 0
    ctime_ns: int = 0
    dev: int = 0
    ino: int = 0
    uid: int = 0
    gid: int = 0

    @classmethod
    def from_file(cls, path, full_path, sha):
        st = os.stat(full_path)
        mode = 0o100755 if (os.name != "nt" and st.st_mode & 0o111) else 0o100644
        m = lambda x: x & 0xFFFFFFFF
        return cls(path, sha, mode, m(st.st_size), m(int(st.st_mtime)), st.st_mtime_ns % 1_000_000_000,
                   m(int(st.st_ctime)), st.st_ctime_ns % 1_000_000_000, m(st.st_dev), m(st.st_ino),
                   m(getattr(st, "st_uid", 0)), m(getattr(st, "st_gid", 0)))

    def stat_matches(self, full_path):
        try:
            st = os.stat(full_path)
        except FileNotFoundError:
            return False
        return st.st_size & 0xFFFFFFFF == self.size and int(st.st_mtime) & 0xFFFFFFFF == self.mtime \
            and st.st_mtime_ns % 1_000_000_000 == self.mtime_ns


def read_index(path):
    if not os.path.exists(path):
        return {}
    with open(path, "rb") as f:
        data = f.read()
    if hashlib.sha1(data[:-20]).digest() != data[-20:]:
        raise ValueError("index checksum mismatch")
    sig, version, n = HEADER.unpack_from(data, 0)
    if sig != b"DIRC" or version not in (2, 3):
        raise ValueError(f"unsupported index (signature {sig!r}, version {version})")
    entries, pos = {}, HEADER.size
    for _ in range(n):
        f = ENTRY.unpack_from(data, pos)
        ctime, ctime_ns, mtime, mtime_ns, dev, ino, mode, uid, gid, size, sha, flags = f
        start = pos + ENTRY.size
        if version == 3 and flags & 0x4000:
            start += 2
        end = data.index(b"\0", start)
        path = data[start:end].decode()
        entries[path] = IndexEntry(path, sha.hex(), mode, size, mtime, mtime_ns, ctime, ctime_ns, dev, ino, uid, gid)
        pos += ((end - pos) // 8 + 1) * 8
    return entries


def write_index(path, entries):
    out = [HEADER.pack(b"DIRC", 2, len(entries))]
    for p in sorted(entries, key=lambda s: s.encode()):
        e = entries[p]
        name = p.encode()
        out.append(ENTRY.pack(e.ctime, e.ctime_ns, e.mtime, e.mtime_ns, e.dev, e.ino, e.mode, e.uid, e.gid, e.size,
                              bytes.fromhex(e.sha), min(len(name), 0xFFF)))
        length = ENTRY.size + len(name)
        out.append(name + b"\0" * (8 - length % 8))
    body = b"".join(out)
    tmp = path + ".lock"
    with open(tmp, "wb") as f:
        f.write(body + hashlib.sha1(body).digest())
    os.replace(tmp, path)
