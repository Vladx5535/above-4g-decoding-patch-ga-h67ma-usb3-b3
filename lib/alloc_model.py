"""Page-unit model of the Award PRE-class path, transcribed from awardext bytes:
 window size  : aw 0x265F  (eax=G; while dem>eax: eax+=G; if CF or eax>cap: eax=cap)
 placement    : aw 0x2A6D  (cand = cur - size ; base = cand & -G ; cur = base)   [32-bit wrap]
 alignment G  : windows -> child bus +48 (aw 0x2B3E/0x2E20); BARs -> own size (aw 0x2B4D)
 ordering     : ascending size (aw 0x2D78/0x2E03)
 bridge regs  : aw 0x2CB9 (24h/28h/2Ch), child cursor = base+size (aw 0x2CC1)
"""
M32 = 0xFFFFFFFF
GiB = 0x40000  # pages
MiB = 0x100


def window(dem, G, cap):
    if dem == 0:
        return 0
    eax = G
    while dem > eax:
        eax += G
        if eax > M32 or eax > cap:
            return cap
    return eax


def place(cur, items):
    """items: list of (name, size_pages, align_pages); returns placements and new cursor."""
    out = []
    for name, size, G in sorted(items, key=lambda x: x[1]):
        cand = (cur - size) & M32
        base = cand & (-G & M32) if G else 0
        out.append((name, base, size))
        cur = base
    return out, cur


def scenario(title, root_cur, cap, peg_bars, other_root_windows):
    print('==', title, ' root PRE cursor=%#x cap=%#x' % (root_cur, cap))
    G = max(s for _, s in peg_bars)
    dem = sum(s for _, s in peg_bars)
    W = window(dem, G, cap)
    items = [('PEG-window', W, G)] + other_root_windows
    pl, _ = place(root_cur, items)
    ok = True
    for name, base, size in pl:
        print('   root  %-12s [%#013x, %#013x)  (%.3f GiB .. %.3f GiB)' % (name, base << 12, (base + size) << 12,
              base / GiB, (base + size) / GiB))
    peg = [p for p in pl if p[0] == 'PEG-window'][0]
    wb, ws = peg[1], peg[2]
    if (wb + ws) > 0x1000000:
        print('   !! window above 2^36'); ok = False
    child, _ = place((wb + ws) & M32, [(n, s, s) for n, s in peg_bars])
    for name, base, size in child:
        inside = wb <= base and base + size <= wb + ws
        ok &= inside
        print('   child %-12s [%#013x, %#013x)  %s' % (name, base << 12, (base + size) << 12, 'inside' if inside else 'OUTSIDE WINDOW'))
    lo = min(b for _, b, _ in pl + child)
    print('   lowest PRE address = %.3f GiB -> DRAM must end below this;' % (lo / GiB), 'OK' if ok else 'BROKEN')
    return ok


V100 = [('BAR1 16G', 16 * GiB), ('BAR3 32M', 32 * MiB)]
GTX = [('BAR1 256M', 256 * MiB), ('BAR3 32M', 32 * MiB)]
LAN = [('RP-LAN 1M', 1 * MiB, 1 * MiB)]

if __name__ == '__main__':
    scenario('STOCK F8 + V100', 0, 0xD0000, V100, LAN)
    scenario('cursor 64G only', 0x1000000, 0xD0000, V100, LAN)
    scenario('cursor 64G + cap 64G', 0x1000000, 0x1000000, V100, LAN)
    scenario('cursor 64G + cap 24G (PATCH)', 0x1000000, 0x600000, V100, LAN)
    scenario('PATCH, V100, no other PRE windows', 0x1000000, 0x600000, V100, [])
    scenario('PATCH, V100, 3 extra 64-bit windows', 0x1000000, 0x600000, V100, LAN * 3)
    scenario('PATCH, ordinary GPU', 0x1000000, 0x600000, GTX, LAN)


def scenario_p6(title, cards, other=()):
    """P6: BAR3 (32M) leaves the PRE class, so each V100 bridge window = BAR1 = 16G exactly."""
    print('==', title)
    W = window(16 * GiB, 16 * GiB, 0x600000)
    items = [('V100#%d window' % (i + 1), W, 16 * GiB) for i in range(cards)] + list(other)
    pl, _ = place(0x1000000, items)
    for name, base, size in pl:
        print('   %-15s [%6.3f GiB, %6.3f GiB)' % (name, base / GiB, (base + size) / GiB))
    lo = min(b for _, b, _ in pl)
    print('   lowest 64-bit address %.3f GiB -> RAM must end below it:' % (lo / GiB), 'OK' if lo >= 32 * GiB else 'BROKEN')


if __name__ == '__main__':
    print('\n#### P6 (BAR3 -> 32-bit MEM) ####')
    scenario_p6('P6, one V100', 1)
    scenario_p6('P6, two V100', 2)
    scenario_p6('P6, two V100 + ordinary GPU 256M behind a third 64-bit port', 2, [('GPU 256M', 256 * MiB, 256 * MiB)])
