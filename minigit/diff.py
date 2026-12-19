"""Line diffs (Myers' algorithm) and three-way merges (diff3).

Myers (1986) finds the SHORTEST edit script: the fewest lines added + removed that turn file A
into file B. Picture a grid, A down one side and B along the other; moving right deletes a
line, moving down inserts one, and a diagonal step (free) means the lines are equal. For each
number of edits d = 0, 1, 2, ... it records the furthest point reachable on every diagonal k
with exactly d edits, sliding down "snakes" of equal lines for free. The first d that reaches
the corner is the minimum. Time O((N+M)·D): fast when the files are similar, which is the
common case. Git's default diff is the same algorithm.
"""


def myers(a, b):
    """-> list of ops: ("=", i, j) keep, ("-", i, None) delete a[i], ("+", None, j) insert b[j]."""
    n, m = len(a), len(b)
    # strip a common prefix/suffix first: cheap, and shrinks the expensive part
    pre = 0
    while pre < n and pre < m and a[pre] == b[pre]:
        pre += 1
    suf = 0
    while suf < n - pre and suf < m - pre and a[n - 1 - suf] == b[m - 1 - suf]:
        suf += 1
    A, B = a[pre:n - suf], b[pre:m - suf]
    N, M = len(A), len(B)
    ops = [("=", i, i) for i in range(pre)]
    ops += _myers_core(A, B, pre)
    ops += [("=", n - suf + i, m - suf + i) for i in range(suf)]
    return ops


def _myers_core(A, B, off):
    N, M = len(A), len(B)
    if N == 0:
        return [("+", None, off + j) for j in range(M)]
    if M == 0:
        return [("-", off + i, None) for i in range(N)]
    maxd = N + M
    v = {1: 0}
    trace = []
    for d in range(maxd + 1):
        trace.append(dict(v))
        for k in range(-d, d + 1, 2):
            if k == -d or (k != d and v.get(k - 1, -1) < v.get(k + 1, -1)):
                x = v[k + 1]                    # step down: insert
            else:
                x = v[k - 1] + 1                # step right: delete
            y = x - k
            while x < N and y < M and A[x] == B[y]:
                x, y = x + 1, y + 1              # follow the snake of equal lines
            v[k] = x
            if x >= N and y >= M:
                return _backtrack(trace, A, B, off, d)
    raise AssertionError("unreachable")


def _backtrack(trace, A, B, off, dmax):
    x, y = len(A), len(B)
    ops = []
    for d in range(dmax, -1, -1):
        v = trace[d]
        k = x - y
        if k == -d or (k != d and v.get(k - 1, -1) < v.get(k + 1, -1)):
            pk = k + 1
        else:
            pk = k - 1
        px = v.get(pk, 0)
        py = px - pk
        while x > px and y > py:
            ops.append(("=", off + x - 1, off + y - 1))
            x, y = x - 1, y - 1
        if d > 0:
            if x == px:
                ops.append(("+", None, off + y - 1))
            else:
                ops.append(("-", off + x - 1, None))
        x, y = px, py
    ops.reverse()
    return ops


def unified(a_lines, b_lines, a_name="a", b_name="b", context=3):
    """Unified diff text (the format of `git diff`), or "" if equal. Lines keep their '\\n'."""
    ops = myers(a_lines, b_lines)
    if all(o[0] == "=" for o in ops):
        return ""
    out = [f"--- {a_name}\n", f"+++ {b_name}\n"]
    changes = [i for i, o in enumerate(ops) if o[0] != "="]
    groups, start = [], changes[0]
    prev = changes[0]
    for c in changes[1:]:
        if c - prev > 2 * context:
            groups.append((start, prev))
            start = c
        prev = c
    groups.append((start, prev))
    for g0, g1 in groups:
        lo, hi = max(0, g0 - context), min(len(ops), g1 + context + 1)
        chunk = ops[lo:hi]
        a_start = next((o[1] for o in chunk if o[1] is not None), None)
        b_start = next((o[2] for o in chunk if o[2] is not None), None)
        a_len = sum(o[0] != "+" for o in chunk)
        b_len = sum(o[0] != "-" for o in chunk)
        if a_start is None:                      # pure insertion: Git counts from the line before
            a_start = sum(1 for o in ops[:lo] if o[0] != "+") - 1
        if b_start is None:
            b_start = sum(1 for o in ops[:lo] if o[0] != "-") - 1
        out.append(f"@@ -{_rng(a_start, a_len)} +{_rng(b_start, b_len)} @@\n")
        for kind, i, j in chunk:
            line = a_lines[i] if kind != "+" else b_lines[j]
            out.append({"=": " ", "-": "-", "+": "+"}[kind] + line)
            if not line.endswith("\n"):
                out.append("\n\\ No newline at end of file\n")
    return "".join(out)


def _rng(start, length):
    first = start + 1 if length else start
    return f"{first}" if length == 1 else f"{first},{length}"


def stats(a_lines, b_lines):
    ops = myers(a_lines, b_lines)
    return sum(o[0] == "+" for o in ops), sum(o[0] == "-" for o in ops)


# ---- three-way merge ----------------------------------------------------------------------------
def merge3(base, ours, theirs, ours_label="HEAD", theirs_label="theirs"):
    """diff3: walk the three versions, aligned on lines all three agree on.
    Between those anchors: if only one side changed, take that side; if both changed the same
    way, take it once; otherwise it's a conflict. -> (merged lines, number of conflicts)."""
    ma = {i: j for kind, i, j in myers(base, ours) if kind == "="}
    mb = {i: j for kind, i, j in myers(base, theirs) if kind == "="}
    out, conflicts = [], 0
    i = j = k = 0
    while True:
        nxt = next((x for x in range(i, len(base)) if x in ma and x in mb and ma[x] >= j and mb[x] >= k), None)
        if nxt is not None and nxt == i and ma[i] == j and mb[i] == k:
            out.append(base[i])                  # all three agree here
            i, j, k = i + 1, j + 1, k + 1
            continue
        if nxt is None:
            b_chunk, a_chunk, t_chunk = base[i:], ours[j:], theirs[k:]
        else:
            b_chunk, a_chunk, t_chunk = base[i:nxt], ours[j:ma[nxt]], theirs[k:mb[nxt]]
        if a_chunk == t_chunk or t_chunk == b_chunk:
            out += a_chunk
        elif a_chunk == b_chunk:
            out += t_chunk
        else:
            conflicts += 1
            nl = lambda chunk: chunk if not chunk or chunk[-1].endswith("\n") else chunk[:-1] + [chunk[-1] + "\n"]
            out += [f"<<<<<<< {ours_label}\n"] + nl(a_chunk) + ["=======\n"] + nl(t_chunk) + [f">>>>>>> {theirs_label}\n"]
        if nxt is None:
            return out, conflicts
        i, j, k = nxt, ma[nxt], mb[nxt]
