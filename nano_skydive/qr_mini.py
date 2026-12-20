"""Minimal zero-dependency ISO/IEC 18004 QR Code encoder (Versions 1-6, ECC Level L, Byte mode).

Generates scannable QR matrices and crisp SVG strings offline on LAN for instant Android pairing.
"""

from __future__ import annotations

# (version: (size, total_data_codewords, ec_codewords_per_block, alignment_centers))
# All versions 1..5 at Level L use a single Reed-Solomon block!
_QR_SPECS_L: dict[int, tuple[int, int, int, tuple[int, ...]]] = {
    1: (21, 19, 7, ()),
    2: (25, 34, 10, (6, 18)),
    3: (29, 55, 15, (6, 22)),
    4: (33, 80, 20, (6, 26)),
    5: (37, 108, 26, (6, 30)),
}

# Pre-computed BCH format info bits for ECC Level L (01) across masks 0..7 (masked with 0x5412)
_FORMAT_BITS_L: tuple[int, ...] = (
    0x77C4, 0x72F3, 0x7DAA, 0x789D, 0x662F, 0x6318, 0x6C41, 0x6976
)

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_encode(data: list[int], ec_len: int) -> list[int]:
    gen = [1]
    for i in range(ec_len):
        nxt = [0] * (len(gen) + 1)
        factor = _GF_EXP[i]
        for j, g in enumerate(gen):
            nxt[j] ^= g
            nxt[j + 1] ^= _gf_mul(g, factor)
        gen = nxt
    rem = [0] * ec_len
    for byte in data:
        lead = byte ^ rem[0]
        rem = rem[1:] + [0]
        if lead != 0:
            for j in range(ec_len):
                rem[j] ^= _gf_mul(gen[j + 1], lead)
    return rem


def encode_qr_matrix(text: str) -> list[list[bool]]:
    """Encode a UTF-8 URL/token string (up to 106 bytes) into a scannable boolean QR matrix."""
    payload = text.encode("utf-8")
    ver = 0
    for v, (_, data_cw, _, _) in _QR_SPECS_L.items():
        if len(payload) + 2 <= data_cw:
            ver = v
            break
    if ver == 0:
        raise ValueError(f"QR payload too long ({len(payload)} bytes; max 106 bytes for V5-L)")

    size, data_cw, ec_cw, align_pts = _QR_SPECS_L[ver]
    bits: list[int] = [0, 1, 0, 0]  # Byte mode indicator (0100)
    for shift in range(7, -1, -1):
        bits.append((len(payload) >> shift) & 1)
    for b in payload:
        for shift in range(7, -1, -1):
            bits.append((b >> shift) & 1)

    cap_bits = data_cw * 8
    for _ in range(min(4, cap_bits - len(bits))):
        bits.append(0)
    while len(bits) % 8 != 0:
        bits.append(0)

    codewords = [
        sum(bits[i + k] << (7 - k) for k in range(8))
        for i in range(0, len(bits), 8)
    ]
    pad_seq = (0xEC, 0x11)
    p_idx = 0
    while len(codewords) < data_cw:
        codewords.append(pad_seq[p_idx % 2])
        p_idx += 1

    full_cw = codewords + _rs_encode(codewords, ec_cw)
    stream_bits: list[int] = []
    for cw in full_cw:
        for shift in range(7, -1, -1):
            stream_bits.append((cw >> shift) & 1)

    grid: list[list[bool]] = [[False] * size for _ in range(size)]
    reserved: list[list[bool]] = [[False] * size for _ in range(size)]

    def _set_mod(r: int, c: int, dark: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            grid[r][c] = dark
            reserved[r][c] = True

    def _place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6 and (dr in (0, 6) or dc in (0, 6))
                    in_inner = 2 <= dr <= 4 and 2 <= dc <= 4
                    _set_mod(r, c, in_outer or in_inner)

    _place_finder(0, 0)
    _place_finder(0, size - 7)
    _place_finder(size - 7, 0)

    for i in range(8, size - 8):
        _set_mod(6, i, i % 2 == 0)
        _set_mod(i, 6, i % 2 == 0)

    for ar in align_pts:
        for ac in align_pts:
            if reserved[ar][ac]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) in (0, 2)
                    _set_mod(ar + dr, ac + dc, dark)

    _set_mod(size - 8, 8, True)  # Dark module

    # Reserve format information areas
    for i in range(9):
        if not reserved[8][i]:
            reserved[8][i] = True
        if not reserved[i][8]:
            reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = True
        reserved[size - 1 - i][8] = True

    # Zig-zag upward/downward 2-column data placement
    bit_idx = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not reserved[r][c]:
                    dark = bool(stream_bits[bit_idx]) if bit_idx < len(stream_bits) else False
                    bit_idx += 1
                    # Apply Mask 0: (r + c) % 2 == 0
                    if (r + c) % 2 == 0:
                        dark = not dark
                    grid[r][c] = dark
        upward = not upward
        col -= 2

    # Write Format Information for Level L + Mask 0
    fmt = _FORMAT_BITS_L[0]
    fmt_coords_1 = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    fmt_coords_2 = [
        (size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8),
        (size - 5, 8), (size - 6, 8), (size - 7, 8),
        (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5),
        (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1),
    ]
    for i in range(15):
        bit = bool((fmt >> (14 - i)) & 1)
        r1, c1 = fmt_coords_1[i]
        r2, c2 = fmt_coords_2[i]
        grid[r1][c1] = bit
        grid[r2][c2] = bit

    return grid


def encode_qr_svg(text: str, module_px: int = 6, quiet_zone: int = 2) -> str:
    """Render a crisp standalone SVG QR Code string."""
    mat = encode_qr_matrix(text)
    n = len(mat)
    total = (n + quiet_zone * 2) * module_px
    rects: list[str] = []
    for r, row in enumerate(mat):
        y = (r + quiet_zone) * module_px
        for c, dark in enumerate(row):
            if dark:
                x = (c + quiet_zone) * module_px
                rects.append(f'<rect x="{x}" y="{y}" width="{module_px}" height="{module_px}"/>')
    body = "".join(rects)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'width="{total}" height="{total}" shape-rendering="crispEdges">'
        f'<rect width="100%" height="100%" fill="#ffffff" rx="8"/>'
        f'<g fill="#0f172a">{body}</g></svg>'
    )
