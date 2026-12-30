"""Size sweeps for MAC, SORT and SEARCH."""
import numpy as np
from run import job


def jobs(smoke=False):
    seeds = [0] if smoke else range(5)
    out = []
    for s in seeds:
        for N in (4, 1):                       # 4 columns fill the array, 1 column is a matrix-vector product
            for K in ([4] if smoke else [4, 8, 16, 32, 64, 128, 256]):
                r = np.random.default_rng([s, K, N])
                A = r.integers(-128, 128, (4, K), dtype=np.int32)
                B = r.integers(-32768, 32768, (K, N), dtype=np.int32)
                C = A.astype(np.int64) @ B
                assert abs(C).max() < 2**31
                out.append(job("mac", f"K{K}_N{N}", s, "apps/mac.c", dict(M=4, K=K, N=N), dict(A=A, B=B),
                               dict(C=C.astype(np.int32)), [("total", 1, 2)]))
        for n in ([8] if smoke else [8, 16, 32, 64, 128, 256, 512, 1024]):
            x = np.random.default_rng([s, n]).integers(0, 2**32, n, dtype=np.uint32)
            out.append(job("sort", f"N{n}", s, "apps/sort.c", dict(LEN=n), dict(src=x), dict(dst=np.sort(x)), [("total", 1, 2)]))
        for n in ([8] if smoke else [8, 16, 64, 256, 1024, 4096]):
            r = np.random.default_rng([s, n, 7])
            tab = np.sort(r.choice(np.arange(-10**6, 10**6, 2), n, replace=False)).astype(np.int32)
            at = r.integers(0, n, 32)
            miss = r.random(32) < 0.25         # odd keys are never in the table
            keys = (tab[at] + miss).astype(np.int32)
            idx = np.where(miss, -1, at).astype(np.int32)
            out.append(job("search", f"N{n}", s, "apps/search.c", dict(LEN=n, Q=32), dict(tab=tab, keys=keys),
                           dict(idx=idx), [("load", 1, 2), ("find32", 2, 3)]))
    return out
