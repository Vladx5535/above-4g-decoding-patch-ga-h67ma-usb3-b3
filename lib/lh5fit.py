"""Produce a valid LH5 stream of an EXACT byte length and EXACT 8-bit byte sum (no padding).

1. optimal parse (lh5enc) -> shortest token list
2. grow to the exact slot length by turning matches into literals (each step re-encodes with fresh,
   optimal Huffman tables, so every intermediate stream is a normal LH5 stream)
3. fix the byte sum without changing the length: for matches that have an alternative source at another
   distance with the same position-code class, swapping the distance changes only the raw extra bits
   (Huffman tables and all bit positions stay identical). A DP over those choices hits the target sum.
"""
from lh5enc import (BitWriter, encode_block, find_matches, all_matches, optimal_parse, _lens_from_tokens,
                    pcode, DICSIZ, THRESHOLD)


class TrackingWriter(BitWriter):
    def __init__(self):
        super().__init__(); self.bitpos = 0; self.marks = []

    def put(self, nbits, val):
        self.bitpos += nbits
        super().put(nbits, val)


class _Marker:
    """Writer proxy for encode_block that logs (bit offset, width) of every put(). After the tables,
    encode_block emits exactly one put per literal and 2 (code, pcode) or 3 (+extra bits) per match,
    so the tail of the log maps 1:1 onto the tokens."""
    def __init__(self, bw, blk, base, marks):
        self.bw = bw; self.blk = blk; self.base = base; self.marks = marks
        self.calls = []

    def put(self, nbits, val):
        self.calls.append((self.bw.bitpos, nbits))
        self.bw.put(nbits, val)



def extra_bit_offsets(toks, bs):
    """Return stream bytes and a dict token_index -> (bit_offset, nbits) for match extra bits.
    Works by encoding each block and walking the put() call log backwards from the end, where the
    token codes are (tables come first)."""
    import lh5enc
    bw = TrackingWriter(); marks = {}
    for s in range(0, len(toks), bs):
        blk = toks[s:s + bs]
        m = _Marker(bw, blk, s, marks)
        lh5enc.encode_block(m, blk)
        # number of put() calls used by tokens (zero-length puts still logged)
        per_tok = []
        for t in blk:
            if t[0] == 'L':
                per_tok.append(1)
            else:
                pc = pcode(t[2] - 1)
                per_tok.append(3 if pc > 1 else 2)
        ntok_calls = sum(per_tok)
        calls = m.calls[len(m.calls) - ntok_calls:]
        k = 0
        for j, t in enumerate(blk):
            n = per_tok[j]
            if n == 3:
                bitoff, nb = calls[k + 2]
                marks[s + j] = (bitoff, nb)
            k += n
    return bw.flush(), marks


def alt_distances(data, pos, L, d, limit=64):
    pc = pcode(d - 1)
    if pc <= 1:
        return []
    lo, hi = 1 << (pc - 1), (1 << pc) - 1          # p = d-1 range for this class
    out = []
    for p in range(lo, hi + 1):
        d2 = p + 1
        if d2 == d or d2 > DICSIZ or pos - d2 < 0:
            continue
        src = pos - d2
        if all(data[src + k] == data[pos + k] for k in range(L)):
            out.append(d2)
            if len(out) >= limit:
                break
    return out


def fit(data, slot_len, target_sum, block_sizes=(65535, 32768, 16384, 8192, 6144, 4096), log=print):
    matches = all_matches(data)
    toks = find_matches(data, lazy=True)
    for _ in range(3):
        c_len, p_len = _lens_from_tokens(toks)
        toks = optimal_parse(data, matches, c_len, p_len)
    positions = []
    p = 0
    for t in toks:
        positions.append(p); p += 1 if t[0] == 'L' else t[1]

    def expand(tk, idx):
        t = tk[idx]
        pos = positions_of(tk)[idx]
        return tk[:idx] + [('L', data[pos + k]) for k in range(t[1])] + tk[idx + 1:]

    def positions_of(tk):
        out = []; p = 0
        for t in tk:
            out.append(p); p += 1 if t[0] == 'L' else t[1]
        return out

    for bs in block_sizes:
        tk = list(toks)
        stream, _ = extra_bit_offsets(tk, bs)
        if len(stream) > slot_len:
            continue
        # coarse growth: literalize longest matches while far below
        guard = 0
        while len(stream) < slot_len and guard < 20000:
            guard += 1
            gap = slot_len - len(stream)
            ms = [(t[1], i) for i, t in enumerate(tk) if t[0] == 'M']
            if not ms:
                break
            ms.sort()
            # choose match length roughly proportional to the remaining gap
            want = max(THRESHOLD, min(256, gap // 2))
            cand = [i for L, i in ms if L <= want]
            i = cand[-1] if cand else ms[0][1]
            trial = expand(tk, i)
            s2, _ = extra_bit_offsets(trial, bs)
            if len(s2) <= slot_len:
                tk, stream = trial, s2
            else:
                # try the shortest matches for a fine step
                done = False
                for L, j in ms[:200]:
                    trial = expand(tk, j)
                    s2, _ = extra_bit_offsets(trial, bs)
                    if len(s2) <= slot_len and len(s2) > len(stream):
                        tk, stream = trial, s2; done = True; break
                if not done:
                    break
        if len(stream) != slot_len:
            log('  block size %d: could not hit exact length (%#x vs %#x)' % (bs, len(stream), slot_len))
            continue
        # sum correction
        stream, marks = extra_bit_offsets(tk, bs)
        pos = positions_of(tk)
        need = (target_sum - sum(stream)) & 0xFF
        options = []   # list of (token_index, [ (delta, d2), ...])
        for idx, (bitoff, nb) in marks.items():
            t = tk[idx]
            alts = alt_distances(data, pos[idx], t[1], t[2])
            if not alts:
                continue
            old = (t[2] - 1) & ((1 << nb) - 1)
            ch = []
            for d2 in alts:
                new = (d2 - 1) & ((1 << nb) - 1)
                delta = 0
                for b in range(nb):
                    ob = (old >> (nb - 1 - b)) & 1; nbv = (new >> (nb - 1 - b)) & 1
                    if ob != nbv:
                        P = bitoff + b
                        delta += (nbv - ob) * (1 << (7 - (P % 8)))
                ch.append((delta & 0xFF, d2))
            options.append((idx, ch))
        reach = {0: []}
        for idx, ch in options:
            nr = dict(reach)
            for s_, path in reach.items():
                for delta, d2 in ch:
                    k = (s_ + delta) & 0xFF
                    if k not in nr:
                        nr[k] = path + [(idx, d2)]
            reach = nr
            if need in reach:
                break
        if need not in reach:
            log('  block size %d: sum not reachable with %d options' % (bs, len(options)))
            continue
        for idx, d2 in reach[need]:
            t = tk[idx]; tk[idx] = ('M', t[1], d2)
        final, _ = extra_bit_offsets(tk, bs)
        assert len(final) == slot_len and sum(final) & 0xFF == target_sum, 'fit invariant'
        log('  block size %d: exact length %#x, sum %#04x via %d distance swaps' %
            (bs, slot_len, target_sum, len(reach[need])))
        return final
    raise SystemExit('could not fit stream into slot')
