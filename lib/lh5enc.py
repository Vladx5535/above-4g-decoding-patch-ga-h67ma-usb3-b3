"""Minimal LH5 (LHA -lh5-) encoder. Bit-compatible with the classic lha decoder.

Format: blocks of {16-bit symbol count, T-table(NT=19,TBIT=5,special 3), C-table(NC=510,CBIT=9),
P-table(NP=14,PBIT=4,no special)}, then codes. Window 8 KiB, match len 3..256.
"""
import heapq

DICBIT = 13
DICSIZ = 1 << DICBIT
MAXMATCH = 256
THRESHOLD = 3
NC = 255 + MAXMATCH + 2 - THRESHOLD  # 510
NT, TBIT = 19, 5
NP, PBIT = DICBIT + 1, 4
CBIT = 9
MAXLEN = 16


class BitWriter:
    def __init__(self):
        self.out = bytearray(); self.acc = 0; self.n = 0

    def put(self, nbits, val):
        if nbits == 0:
            return
        val &= (1 << nbits) - 1
        self.acc = (self.acc << nbits) | val
        self.n += nbits
        while self.n >= 8:
            self.n -= 8
            self.out.append((self.acc >> self.n) & 0xFF)
        self.acc &= (1 << self.n) - 1

    def flush(self):
        if self.n:
            self.out.append((self.acc << (8 - self.n)) & 0xFF)
            self.acc = 0; self.n = 0
        return bytes(self.out)


def huff_lengths(freq, maxlen=MAXLEN):
    """Length-limited Huffman code lengths via package-merge. Returns list of lengths."""
    syms = [(f, i) for i, f in enumerate(freq) if f > 0]
    n = len(freq)
    lens = [0] * n
    if len(syms) == 0:
        return lens
    if len(syms) == 1:
        return lens  # caller handles the single-symbol case
    syms.sort()
    leaves = [(f, (i,)) for f, i in syms]
    packages = list(leaves)
    for _ in range(maxlen - 1):
        merged = []
        for k in range(0, len(packages) - 1, 2):
            a, b = packages[k], packages[k + 1]
            merged.append((a[0] + b[0], a[1] + b[1]))
        packages = sorted(leaves + merged, key=lambda x: x[0])
    for f, items in packages[:2 * len(syms) - 2]:
        for i in items:
            lens[i] += 1
    return lens


def canon_codes(lens):
    maxl = max(lens) if lens else 0
    count = [0] * (MAXLEN + 2)
    for l in lens:
        if l:
            count[l] += 1
    code = 0; nxt = [0] * (MAXLEN + 2)
    for l in range(1, MAXLEN + 1):
        nxt[l] = code
        code = (code + count[l]) << 1
    codes = [0] * len(lens)
    for i, l in enumerate(lens):
        if l:
            codes[i] = nxt[l]; nxt[l] += 1
    # completeness check (lha decoder rejects incomplete tables)
    kraft = sum(1 << (MAXLEN - l) for l in lens if l)
    assert kraft == 1 << MAXLEN, "incomplete Huffman table"
    return codes


def find_matches(data, lazy=True, max_chain=8192):
    """Lazy LZ77 parse -> list of ('L', byte) / ('M', length, distance)."""
    n = len(data)
    head = {}
    prev = [-1] * n
    out = []
    ins = [0]

    def ensure(upto):
        while ins[0] < upto:
            pos = ins[0]
            if pos + 2 < n:
                key = data[pos:pos + 3]
                prev[pos] = head.get(key, -1)
                head[key] = pos
            ins[0] += 1

    def longest(pos):
        ensure(pos)
        if pos + 2 >= n:
            return 0, 0
        cand = head.get(data[pos:pos + 3], -1)
        best_len, best_dist = 0, 0
        maxl = min(MAXMATCH, n - pos)
        chain = 0
        while cand >= 0 and pos - cand <= DICSIZ and chain < max_chain:
            if best_len < maxl and data[cand + best_len] == data[pos + best_len]:
                l = 0
                while l < maxl and data[cand + l] == data[pos + l]:
                    l += 1
                if l > best_len:
                    best_len, best_dist = l, pos - cand
                    if l == maxl:
                        break
            cand = prev[cand]; chain += 1
        return best_len, best_dist

    i = 0
    while i < n:
        l, d = longest(i)
        if l >= THRESHOLD:
            if lazy and l < MAXMATCH and i + 1 < n:
                l2, d2 = longest(i + 1)
                if l2 > l:
                    out.append(('L', data[i])); i += 1
                    continue
            out.append(('M', l, d)); i += l
        else:
            out.append(('L', data[i])); i += 1
    return out


def pcode(p):
    return p.bit_length()


def encode_block(bw, toks):
    c_freq = [0] * NC; p_freq = [0] * NP
    for t in toks:
        if t[0] == 'L':
            c_freq[t[1]] += 1
        else:
            c_freq[t[1] - THRESHOLD + 256] += 1
            p_freq[pcode(t[2] - 1)] += 1
    bw.put(16, len(toks))
    used_c = [i for i, f in enumerate(c_freq) if f]
    if len(used_c) >= 2:
        c_len = huff_lengths(c_freq)
        c_code = canon_codes(c_len)
        # T table over c_len encoding
        t_freq = [0] * NT
        n = NC
        while n > 0 and c_len[n - 1] == 0:
            n -= 1
        i = 0
        while i < n:
            k = c_len[i]; i += 1
            if k == 0:
                cnt = 1
                while i < n and c_len[i] == 0:
                    i += 1; cnt += 1
                if cnt <= 2: t_freq[0] += cnt
                elif cnt <= 18: t_freq[1] += 1
                elif cnt == 19: t_freq[0] += 1; t_freq[1] += 1
                else: t_freq[2] += 1
            else:
                t_freq[k + 2] += 1
        used_t = [i for i, f in enumerate(t_freq) if f]
        if len(used_t) >= 2:
            t_len = huff_lengths(t_freq)
            t_code = canon_codes(t_len)
            write_pt_len(bw, t_len, NT, TBIT, 3)
        else:
            t_len = [0] * NT; t_code = [0] * NT
            bw.put(TBIT, 0); bw.put(TBIT, used_t[0])
        # write c_len
        bw.put(CBIT, n)
        i = 0
        def tput(sym):
            bw.put(t_len[sym], t_code[sym])
        while i < n:
            k = c_len[i]; i += 1
            if k == 0:
                cnt = 1
                while i < n and c_len[i] == 0:
                    i += 1; cnt += 1
                if cnt <= 2:
                    for _ in range(cnt): tput(0)
                elif cnt <= 18:
                    tput(1); bw.put(4, cnt - 3)
                elif cnt == 19:
                    tput(0); tput(1); bw.put(4, 15)
                else:
                    tput(2); bw.put(CBIT, cnt - 20)
            else:
                tput(k + 2)
    else:
        c_len = [0] * NC; c_code = [0] * NC
        bw.put(TBIT, 0); bw.put(TBIT, 0); bw.put(CBIT, 0); bw.put(CBIT, used_c[0])
    used_p = [i for i, f in enumerate(p_freq) if f]
    if len(used_p) >= 2:
        p_len = huff_lengths(p_freq)
        p_code = canon_codes(p_len)
        write_pt_len(bw, p_len, NP, PBIT, -1)
    else:
        p_len = [0] * NP; p_code = [0] * NP
        bw.put(PBIT, 0); bw.put(PBIT, used_p[0] if used_p else 0)
    for t in toks:
        if t[0] == 'L':
            bw.put(c_len[t[1]], c_code[t[1]])
        else:
            c = t[1] - THRESHOLD + 256
            bw.put(c_len[c], c_code[c])
            p = t[2] - 1; pc = pcode(p)
            bw.put(p_len[pc], p_code[pc])
            if pc > 1:
                bw.put(pc - 1, p)


def write_pt_len(bw, lens, n, nbit, i_special):
    k = n
    while k > 0 and lens[k - 1] == 0:
        k -= 1
    bw.put(nbit, k)
    i = 0
    while i < k:
        c = lens[i]; i += 1
        if c <= 6:
            bw.put(3, c)
        else:
            bw.put(c - 3, 0xFFFE)
        if i == i_special:
            while i < 6 and lens[i] == 0:
                i += 1
            bw.put(2, i - 3)


def compress(data, block_syms=16384, lazy=True):
    toks = find_matches(data, lazy=lazy)
    bw = BitWriter()
    for s in range(0, len(toks), block_syms):
        encode_block(bw, toks[s:s + block_syms])
    return bw.flush()


def best_compress(data, sizes=(4096, 6144, 8192, 12288, 16384, 24576, 32768, 65535)):
    toks = find_matches(data, lazy=True)
    best = None
    for bs in sizes:
        bw = BitWriter()
        for s in range(0, len(toks), bs):
            encode_block(bw, toks[s:s + bs])
        out = bw.flush()
        if best is None or len(out) < len(best[1]):
            best = (bs, out)
    return best


# ---------------- optimal parsing ----------------
def all_matches(data, max_chain=8192):
    """For each pos: list of (length, distance) with the smallest distance for each achievable length."""
    n = len(data); head = {}; prev = [-1] * n; res = [None] * n
    for pos in range(n):
        cand_list = []
        if pos + 2 < n:
            key = data[pos:pos + 3]
            cand = head.get(key, -1)
            maxl = min(MAXMATCH, n - pos)
            best = 2; chain = 0
            while cand >= 0 and pos - cand <= DICSIZ and chain < max_chain:
                if data[cand + best] == data[pos + best] if best < maxl else False:
                    l = 0
                    while l < maxl and data[cand + l] == data[pos + l]:
                        l += 1
                    if l > best:
                        cand_list.append((l, pos - cand)); best = l
                        if l == maxl:
                            break
                cand = prev[cand]; chain += 1
            prev[pos] = head.get(key, -1); head[key] = pos
        res[pos] = cand_list
    return res


def _lens_from_tokens(toks):
    c_freq = [0] * NC; p_freq = [0] * NP
    for t in toks:
        if t[0] == 'L': c_freq[t[1]] += 1
        else:
            c_freq[t[1] - THRESHOLD + 256] += 1; p_freq[pcode(t[2] - 1)] += 1
    def fill(freq):
        l = huff_lengths(freq)
        # unseen symbols get a pessimistic length so the parser can still consider them
        return [x if x else 18 for x in l]
    return fill(c_freq), fill(p_freq)


def optimal_parse(data, matches, c_len, p_len):
    n = len(data); INF = float('inf')
    cost = [INF] * (n + 1); cost[0] = 0; choice = [None] * (n + 1)
    pbits = [0] * (DICSIZ + 1)
    for dist in range(1, DICSIZ + 1):
        pc = pcode(dist - 1); pbits[dist] = p_len[pc] + (pc - 1 if pc > 1 else 0)
    for i in range(n):
        ci = cost[i]
        if ci == INF: continue
        lc = ci + c_len[data[i]]
        if lc < cost[i + 1]: cost[i + 1] = lc; choice[i + 1] = ('L', data[i])
        prev_l = THRESHOLD - 1
        for (l, d) in matches[i]:
            pb = pbits[d]
            for ll in range(prev_l + 1, l + 1):
                c = ci + c_len[ll - THRESHOLD + 256] + pb
                if c < cost[i + ll]: cost[i + ll] = c; choice[i + ll] = ('M', ll, d)
            prev_l = l
    toks = []; i = n
    while i > 0:
        t = choice[i]; toks.append(t); i -= 1 if t[0] == 'L' else t[1]
    toks.reverse(); return toks


def encode_tokens(toks, bs):
    bw = BitWriter()
    for s in range(0, len(toks), bs):
        encode_block(bw, toks[s:s + bs])
    return bw.flush()


def best_compress_opt(data, iters=4, sizes=(2048, 3072, 4096, 6144, 8192, 12288, 16384, 24576, 32768, 65535)):
    matches = all_matches(data)
    toks = find_matches(data, lazy=True)
    best = None
    for _ in range(iters):
        c_len, p_len = _lens_from_tokens(toks)
        toks = optimal_parse(data, matches, c_len, p_len)
        for bs in sizes:
            out = encode_tokens(toks, bs)
            if best is None or len(out) < len(best[1]):
                best = (bs, out)
    return best
