"""Bộ tạo mã QR chuẩn ISO/IEC 18004 (100% Python thuần, không cần thư viện ngoài).

Hỗ trợ chế độ Byte (UTF-8), Version 1..10, mức sửa lỗi M và L, xuất ra SVG sắc nét.
"""

from __future__ import annotations

# Bảng tọa độ Alignment Pattern (ISO/IEC 18004) cho Version 1..10
ALIGNMENT_COORDS: dict[int, list[int]] = {
    1: [],
    2: [6, 18],
    3: [6, 22],
    4: [6, 26],
    5: [6, 30],
    6: [6, 34],
    7: [6, 22, 38],
    8: [6, 24, 42],
    9: [6, 26, 46],
    10: [6, 28, 50],
}

# Số remainder bit ở cuối chuỗi bit cho mỗi Version
REMAINDER_BITS: dict[int, int] = {
    1: 0, 2: 7, 3: 7, 4: 7, 5: 7, 6: 7, 7: 0, 8: 0, 9: 0, 10: 0,
}

# Cấu hình sửa lỗi: (tổng data bytes, số ECC bytes mỗi block, danh sách kích thước data mỗi block)
ECC_SPECS: dict[str, dict[int, tuple[int, int, list[int]]]] = {
    "M": {
        1: (16, 10, [16]),
        2: (28, 16, [28]),
        3: (44, 26, [44]),
        4: (64, 18, [32, 32]),
        5: (86, 24, [43, 43]),
        6: (108, 16, [27, 27, 27, 27]),
        7: (124, 18, [31, 31, 31, 31]),
        8: (154, 22, [38, 38, 39, 39]),
        9: (182, 22, [36, 36, 36, 37, 37]),
        10: (216, 26, [43, 43, 43, 43, 44]),
    },
    "L": {
        1: (19, 7, [19]),
        2: (34, 10, [34]),
        3: (55, 15, [55]),
        4: (80, 20, [80]),
        5: (108, 26, [108]),
        6: (136, 18, [68, 68]),
        7: (156, 20, [78, 78]),
        8: (194, 24, [97, 97]),
        9: (232, 30, [116, 116]),
        10: (274, 18, [68, 68, 69, 69]),
    },
}

ECC_FORMAT_BITS = {"L": 0b01, "M": 0b00, "Q": 0b11, "H": 0b10}

# Tiền tính toán bảng lũy thừa & logarit trong trường Galois GF(256), đa thức nguyên thủy 0x11D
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


def gf_mul(a: int, b: int) -> int:
    """Phép nhân hai phần tử trong GF(256)."""
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def rs_generator_poly(degree: int) -> list[int]:
    """Tạo đa thức sinh Reed-Solomon bậc `degree`."""
    poly = [1]
    for i in range(degree):
        factor = [1, _GF_EXP[i]]
        res = [0] * (len(poly) + 1)
        for j, p in enumerate(poly):
            for k, f in enumerate(factor):
                res[j + k] ^= gf_mul(p, f)
        poly = res
    return poly


def rs_compute_ecc(data: list[int], ecc_count: int) -> list[int]:
    """Tính chuỗi byte sửa lỗi Reed-Solomon cho 1 block dữ liệu."""
    gen = rs_generator_poly(ecc_count)
    buf = list(data) + [0] * ecc_count
    for i in range(len(data)):
        coef = buf[i]
        if coef != 0:
            for j in range(len(gen)):
                buf[i + j] ^= gf_mul(gen[j], coef)
    return buf[len(data):]


def _pick_version_and_ecc(payload_len: int) -> tuple[int, str]:
    """Chọn Version nhỏ nhất chứa vừa payload, ưu tiên mức sửa lỗi M trước rồi tới L."""
    for ecc in ("M", "L"):
        for ver in range(1, 11):
            total_data, _, _ = ECC_SPECS[ecc][ver]
            header_bits = 4 + (8 if ver <= 9 else 16)
            usable_bytes = (total_data * 8 - header_bits) // 8
            if payload_len <= usable_bytes:
                return ver, ecc
    raise ValueError("Nội dung QR quá dài (tối đa khoảng 271 bytes UTF-8).")


def _encode_data_codewords(payload: bytes, version: int, ecc_level: str) -> list[int]:
    """Mã hóa payload thành chuỗi data codewords theo chuẩn Byte mode."""
    total_data, _, _ = ECC_SPECS[ecc_level][version]
    bits: list[int] = []

    def push_bits(val: int, length: int) -> None:
        for shift in range(length - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push_bits(0b0100, 4)  # Byte mode
    push_bits(len(payload), 8 if version <= 9 else 16)
    for byte in payload:
        push_bits(byte, 8)

    max_bits = total_data * 8
    terminator_len = min(4, max_bits - len(bits))
    push_bits(0, terminator_len)
    while len(bits) % 8 != 0:
        bits.append(0)

    codewords = [
        int("".join(str(b) for b in bits[i : i + 8]), 2)
        for i in range(0, len(bits), 8)
    ]
    pad_cycle = (0xEC, 0x11)
    idx = 0
    while len(codewords) < total_data:
        codewords.append(pad_cycle[idx % 2])
        idx += 1
    return codewords


def _interleave_blocks(data: list[int], version: int, ecc_level: str) -> list[int]:
    """Chia block, tính ECC và trộn xen kẽ theo chuẩn QR."""
    _, ecc_per_block, block_sizes = ECC_SPECS[ecc_level][version]
    data_blocks: list[list[int]] = []
    ecc_blocks: list[list[int]] = []
    offset = 0
    for size in block_sizes:
        blk = data[offset : offset + size]
        data_blocks.append(blk)
        ecc_blocks.append(rs_compute_ecc(blk, ecc_per_block))
        offset += size

    out: list[int] = []
    max_len = max(block_sizes)
    for col in range(max_len):
        for blk in data_blocks:
            if col < len(blk):
                out.append(blk[col])
    for col in range(ecc_per_block):
        for ecc_blk in ecc_blocks:
            out.append(ecc_blk[col])
    return out


def compute_format_bits(ecc_level: str, mask_id: int) -> int:
    """Tính 15 bit Format Information bằng mã BCH(15, 5)."""
    data = (ECC_FORMAT_BITS[ecc_level] << 3) | mask_id
    rem = data << 10
    for shift in range(14, 9, -1):
        if (rem >> shift) & 1:
            rem ^= 0x537 << (shift - 10)
    return ((data << 10) | rem) ^ 0x5412


def compute_version_bits(version: int) -> int:
    """Tính 18 bit Version Information cho Version >= 7 bằng mã BCH(18, 6)."""
    rem = version << 12
    for shift in range(17, 11, -1):
        if (rem >> shift) & 1:
            rem ^= 0x1F25 << (shift - 12)
    return (version << 12) | rem


def _build_base_matrix(version: int) -> tuple[list[list[int]], list[list[bool]]]:
    """Khởi tạo ma trận với finder, separator, alignment, timing và vùng dự trữ."""
    n = 17 + 4 * version
    grid = [[0] * n for _ in range(n)]
    reserved = [[False] * n for _ in range(n)]

    def set_mod(r: int, c: int, val: int) -> None:
        grid[r][c] = val
        reserved[r][c] = True

    def place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if 0 <= r < n and 0 <= c < n:
                    is_border = dr in (-1, 7) or dc in (-1, 7)
                    if is_border:
                        set_mod(r, c, 0)
                    else:
                        in_outer = dr in (0, 6) or dc in (0, 6)
                        in_inner = 2 <= dr <= 4 and 2 <= dc <= 4
                        set_mod(r, c, 1 if (in_outer or in_inner) else 0)

    place_finder(0, 0)
    place_finder(0, n - 7)
    place_finder(n - 7, 0)

    # Alignment patterns
    coords = ALIGNMENT_COORDS[version]
    for ar in coords:
        for ac in coords:
            if (ar < 9 and ac < 9) or (ar < 9 and ac >= n - 9) or (ar >= n - 9 and ac < 9):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = 1 if (abs(dr) == 2 or abs(dc) == 2 or (dr == 0 and dc == 0)) else 0
                    set_mod(ar + dr, ac + dc, val)

    # Timing patterns
    for i in range(8, n - 8):
        bit = 1 if i % 2 == 0 else 0
        if not reserved[6][i]:
            set_mod(6, i, bit)
        if not reserved[i][6]:
            set_mod(i, 6, bit)

    # Dark module
    set_mod(n - 8, 8, 1)

    # Reserve Format info zones
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(n - 8, n):
        reserved[8][i] = True
    for i in range(n - 7, n):
        reserved[i][8] = True

    # Version info (>= 7)
    if version >= 7:
        vbits = compute_version_bits(version)
        for k in range(18):
            bit = (vbits >> k) & 1
            a, b = k // 3, n - 11 + (k % 3)
            set_mod(a, b, bit)
            set_mod(b, a, bit)

    return grid, reserved


def _apply_format_bits(grid: list[list[int]], ecc_level: str, mask_id: int) -> None:
    """Ghi 15 bit Format Information vào 2 vị trí chuẩn trên ma trận."""
    n = len(grid)
    fmt = compute_format_bits(ecc_level, mask_id)
    coords_tl = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    coords_br = [
        (n - 1, 8), (n - 2, 8), (n - 3, 8), (n - 4, 8), (n - 5, 8), (n - 6, 8), (n - 7, 8),
        (8, n - 8), (8, n - 7), (8, n - 6), (8, n - 5), (8, n - 4), (8, n - 3), (8, n - 2), (8, n - 1),
    ]
    for idx in range(15):
        bit = (fmt >> (14 - idx)) & 1
        r1, c1 = coords_tl[idx]
        r2, c2 = coords_br[idx]
        grid[r1][c1] = bit
        grid[r2][c2] = bit


def _mask_condition(mask_id: int, r: int, c: int) -> bool:
    """Kiểm tra điều kiện đảo bit của 8 mẫu mask chuẩn ISO-18004."""
    if mask_id == 0:
        return (r + c) % 2 == 0
    if mask_id == 1:
        return r % 2 == 0
    if mask_id == 2:
        return c % 3 == 0
    if mask_id == 3:
        return (r + c) % 3 == 0
    if mask_id == 4:
        return (r // 2 + c // 3) % 2 == 0
    if mask_id == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask_id == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _penalty_score(grid: list[list[int]]) -> int:
    """Tính điểm phạt N1..N4 để chọn mask dễ quét nhất."""
    n = len(grid)
    score = 0

    # N1: 5+ ô liên tiếp cùng màu theo hàng/cột
    for r in range(n):
        run = 1
        for c in range(1, n):
            if grid[r][c] == grid[r][c - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    for c in range(n):
        run = 1
        for r in range(1, n):
            if grid[r][c] == grid[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)

    # N2: Khối 2x2 cùng màu
    for r in range(n - 1):
        for c in range(n - 1):
            v = grid[r][c]
            if v == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                score += 3

    # N3: Mẫu giống finder 1:1:3:1:1 kèm 4 ô trắng
    p1 = [1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0]
    p2 = [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1]
    for r in range(n):
        for c in range(n - 10):
            seg = grid[r][c : c + 11]
            if seg == p1 or seg == p2:
                score += 40
    for c in range(n):
        for r in range(n - 10):
            seg = [grid[r + k][c] for k in range(11)]
            if seg == p1 or seg == p2:
                score += 40

    # N4: Tỷ lệ ô đen lệch khỏi 50%
    dark = sum(sum(row) for row in grid)
    pct = (dark * 100) / (n * n)
    prev_m = int(pct // 5) * 5
    next_m = prev_m + 5
    score += min(abs(prev_m - 50) // 5, abs(next_m - 50) // 5) * 10
    return score


def generate_qr_matrix(text: str) -> tuple[list[list[int]], int, str]:
    """Tạo ma trận QR hoàn chỉnh (0=trắng, 1=đen) từ chuỗi UTF-8."""
    payload = text.encode("utf-8")
    version, ecc_level = _pick_version_and_ecc(len(payload))
    data_cw = _encode_data_codewords(payload, version, ecc_level)
    all_cw = _interleave_blocks(data_cw, version, ecc_level)

    bitstream: list[int] = []
    for cw in all_cw:
        for shift in range(7, -1, -1):
            bitstream.append((cw >> shift) & 1)
    bitstream.extend([0] * REMAINDER_BITS[version])

    base_grid, reserved = _build_base_matrix(version)
    n = len(base_grid)

    # Điền bit dữ liệu theo đường zigzag từ phải sang trái
    bit_idx = 0
    upward = True
    col = n - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(n - 1, -1, -1) if upward else range(n)
        for r in rows:
            for c in (col, col - 1):
                if not reserved[r][c]:
                    base_grid[r][c] = bitstream[bit_idx] if bit_idx < len(bitstream) else 0
                    bit_idx += 1
        upward = not upward
        col -= 2

    best_grid: list[list[int]] | None = None
    best_score = 10**9
    for mask_id in range(8):
        cand = [
            [
                (base_grid[r][c] ^ 1) if (not reserved[r][c] and _mask_condition(mask_id, r, c)) else base_grid[r][c]
                for c in range(n)
            ]
            for r in range(n)
        ]
        _apply_format_bits(cand, ecc_level, mask_id)
        sc = _penalty_score(cand)
        if sc < best_score:
            best_score = sc
            best_grid = cand

    assert best_grid is not None
    return best_grid, version, ecc_level


def generate_qr_svg(text: str, module_size: int = 8, border: int = 4, dark_color: str = "#1e1b18") -> str:
    """Sinh ảnh SVG mã QR sắc nét, nền trắng, sẵn sàng hiển thị hoặc in ấn."""
    grid, _, _ = generate_qr_matrix(text)
    n = len(grid)
    total = (n + border * 2) * module_size
    rects: list[str] = []
    for r in range(n):
        c = 0
        while c < n:
            if grid[r][c]:
                start = c
                while c < n and grid[r][c]:
                    c += 1
                x = (start + border) * module_size
                y = (r + border) * module_size
                w = (c - start) * module_size
                rects.append(f'<rect x="{x}" y="{y}" width="{w}" height="{module_size}"/>')
            else:
                c += 1
    body = "".join(rects)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'width="{total}" height="{total}" shape-rendering="crispEdges">'
        f'<rect width="100%" height="100%" fill="#ffffff"/>'
        f'<g fill="{dark_color}">{body}</g>'
        f"</svg>"
    )
