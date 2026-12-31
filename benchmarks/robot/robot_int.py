"""Pure-integer reference for one robot control tick (C must match bit for bit)."""
import os
import numpy as np

I64 = np.int64
I32_MAX = 2**31 - 1
HERE = os.path.dirname(os.path.abspath(__file__))

# quarter-wave sine, Q14, 4096 steps per turn
SIN_TAB = np.round(16384 * np.sin(np.arange(1025) * np.pi / 2048)).astype(I64)
# UR5-like DH: d, a in mm, alpha in degrees
DH_D = [89, 0, 0, 109, 95, 82]
DH_A = [0, -425, -392, 0, 0, 0]
DH_ALPHA = [90, 0, 0, 90, -90, 0]


def _link(d, a, alpha):
    # constant part Tz(d) Tx(a) Rx(alpha): rotation Q14, translation Q4 mm
    c, s = {0: (1, 0), 90: (0, 1), -90: (0, -1)}[alpha]
    one = 1 << 14
    return np.array([[one, 0, 0, a * 16], [0, c * one, -s * one, 0],
                     [0, s * one, c * one, d * 16], [0, 0, 0, one]], I64)


LINK = np.stack([_link(*p) for p in zip(DH_D, DH_A, DH_ALPHA)])


def mm(A, B):
    """Plain integer matrix product, K <= 256, accumulator must fit int32."""
    A, B = np.asarray(A, I64), np.asarray(B, I64)
    assert A.shape[-1] <= 256
    assert (np.abs(A) @ np.abs(B)).max() <= I32_MAX, "mm overflow"
    return A @ B


def sat16(x):
    return np.clip(x, -32768, 32767)


def requant(x, s):
    assert s >= 1
    y = x + (1 << (s - 1))
    assert np.abs(y).max() <= I32_MAX, "requant overflow"
    return sat16(y >> s)


def isin(a):
    """Sine (Q14) of a binary angle, 65536 = one turn."""
    i = ((np.asarray(a, I64) + 8) >> 4) & 4095
    r, quad = i & 1023, i >> 10
    v = SIN_TAB[np.where(quad & 1, 1024 - r, r)]
    return np.where(quad & 2, -v, v)


def fk(q):
    """q[...,6] binary angles -> (Rz·L per joint, chain products, position Q4 mm)."""
    q = np.asarray(q, I64)
    s, c = isin(q), isin(q + 16384)
    Rz = np.zeros(q.shape + (4, 4), I64)
    Rz[..., 0, 0] = Rz[..., 1, 1] = c
    Rz[..., 1, 0] = s
    Rz[..., 0, 1] = -s
    Rz[..., 2, 2] = Rz[..., 3, 3] = 1 << 14
    A = [requant(mm(Rz[..., j, :, :], LINK[j]), 14) for j in range(6)]
    T = [A[0]]
    for j in range(1, 6):
        T.append(requant(mm(T[-1], A[j]), 14))
    return A, T, T[-1][..., :3, 3]


def scan_stats(scan):
    """Unsigned ascending sort; median = s[32], 10th percentile = s[6]."""
    s = np.sort(np.asarray(scan, np.uint32), axis=-1).astype(I64)
    return s, s[..., 32], s[..., 6]


def features(q, qd, err, pos, med, p10):
    """23 inputs, int16 Q12, shifts only."""
    rng = np.stack([med, p10], axis=-1)
    return np.concatenate([q >> 1, qd >> 1, sat16(err << 1), pos >> 1, sat16(rng << 3)], axis=-1)


def policy(x, p):
    """x[23] or x[N,23] Q12 -> (layer outputs, command Q14)."""
    a = np.asarray(x, I64).T
    a = a[:, None] if a.ndim == 1 else a
    outs = []
    for i in range(3):
        acc = mm(p[f"w{i}"], a) + p[f"b{i}"].astype(I64)[:, None]
        a = requant(acc, int(p["shift"][i]))
        a = np.maximum(a, 0) if i < 2 else np.clip(a, -16384, 16384)
        outs.append(a.T[0] if np.ndim(x) == 1 else a.T)
    return outs, outs[-1]


def load_policy():
    with np.load(os.path.join(HERE, "policy.npz")) as z:
        return dict(z)


def search(table, key):
    """Accelerator semantics: exact-match index in a signed sorted table, else -1."""
    i = int(np.searchsorted(table, key))
    return i if i < len(table) and table[i] == key else -1


def tick(state, p=None):
    """state: scan[64] mm, t, q[6], qd[6], times[256], waypoints[256,6]."""
    p = p or load_policy()
    s, med, p10 = scan_stats(state["scan"])
    found = search(state["times"], state["t"])
    idx = found if found >= 0 else 255  # miss: hold the last waypoint
    target = np.asarray(state["waypoints"][idx], I64)
    q, qd = np.asarray(state["q"], I64), np.asarray(state["qd"], I64)
    err = target - q
    A, T, pos = fk(q)
    x = features(q, qd, err, pos, med, p10)
    outs, cmd = policy(x, p)
    return dict(sorted=s, median=med, p10=p10, found=found, index=idx, target=target, err=err,
                link_transforms=A, chain=T, pos=pos, x=x, layers=outs, cmd=cmd)
