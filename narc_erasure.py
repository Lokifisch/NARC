"""Reed-Solomon erasure coding over GF(256) (Cauchy matrix construction).

Given k data shards, produces m parity shards such that ANY k of the
resulting (k + m) shards are sufficient to reconstruct all k original
data shards. With k == m this means up to 50% of shards can be lost or
corrupted with zero data loss.
"""

_POLY = 0x11D  # primitive polynomial for GF(2^8)

GF_EXP = [0] * 512
GF_LOG = [0] * 256


def _init_tables():
    x = 1
    for i in range(255):
        GF_EXP[i] = x
        GF_LOG[x] = i
        x <<= 1
        if x & 0x100:
            x ^= _POLY
    for i in range(255, 512):
        GF_EXP[i] = GF_EXP[i - 255]


_init_tables()


def gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return GF_EXP[GF_LOG[a] + GF_LOG[b]]


def gf_inverse(a: int) -> int:
    return GF_EXP[255 - GF_LOG[a]]


_MUL_TABLES = [bytes(gf_mul(c, v) for v in range(256)) for c in range(256)]


def scalar_mul(data: bytes, coeff: int) -> bytes:
    if coeff == 0:
        return bytes(len(data))
    if coeff == 1:
        return data
    return data.translate(_MUL_TABLES[coeff])


def xor_bytes(a: bytes, b: bytes) -> bytes:
    n = len(a)
    return (int.from_bytes(a, "big") ^ int.from_bytes(b, "big")).to_bytes(n, "big")


def build_matrix(k: int, m: int):
    """(k+m) x k systematic encoding matrix: identity on top, Cauchy below.

    A Cauchy matrix built from disjoint element sets is guaranteed to have
    every square submatrix invertible, which is what lets decode() succeed
    no matter which k of the k+m shards actually survive.
    """
    if k + m > 256:
        raise ValueError("k + m cannot exceed 256 for GF(256)")
    matrix = [[0] * k for _ in range(k + m)]
    for i in range(k):
        matrix[i][i] = 1
    y_vals = list(range(k))
    x_vals = list(range(k, k + m))
    for i, xi in enumerate(x_vals):
        for j, yj in enumerate(y_vals):
            matrix[k + i][j] = gf_inverse(xi ^ yj)
    return matrix


def _invert_matrix(matrix, k: int):
    aug = [row[:] + [1 if i == j else 0 for j in range(k)] for i, row in enumerate(matrix)]
    for col in range(k):
        pivot_row = next((r for r in range(col, k) if aug[r][col] != 0), None)
        if pivot_row is None:
            raise ValueError("singular matrix: chosen surviving shards cannot be combined")
        aug[col], aug[pivot_row] = aug[pivot_row], aug[col]
        inv_pivot = gf_inverse(aug[col][col])
        aug[col] = [gf_mul(v, inv_pivot) for v in aug[col]]
        for r in range(k):
            if r != col and aug[r][col] != 0:
                factor = aug[r][col]
                aug[r] = [aug[r][c] ^ gf_mul(factor, aug[col][c]) for c in range(2 * k)]
    return [row[k:] for row in aug]


def encode(data_shards, k: int, m: int):
    """Return the full list of k+m shards: the k data shards followed by m parity shards."""
    matrix = build_matrix(k, m)
    shard_size = len(data_shards[0])
    parity = []
    for i in range(m):
        acc = bytes(shard_size)
        for j in range(k):
            coeff = matrix[k + i][j]
            if coeff:
                acc = xor_bytes(acc, scalar_mul(data_shards[j], coeff))
        parity.append(acc)
    return list(data_shards) + parity


def decode(surviving: dict, k: int, m: int):
    """surviving: {shard_index: shard_bytes} with at least k entries. Returns the k data shards."""
    if len(surviving) < k:
        raise ValueError(f"need at least {k} surviving shards, only {len(surviving)} available")
    matrix = build_matrix(k, m)
    rows = sorted(surviving.keys())[:k]
    sub_matrix = [matrix[r] for r in rows]
    inv = _invert_matrix(sub_matrix, k)
    shard_vec = [surviving[r] for r in rows]
    shard_size = len(shard_vec[0])
    recovered = []
    for j in range(k):
        acc = bytes(shard_size)
        for i in range(k):
            coeff = inv[j][i]
            if coeff:
                acc = xor_bytes(acc, scalar_mul(shard_vec[i], coeff))
        recovered.append(acc)
    return recovered
