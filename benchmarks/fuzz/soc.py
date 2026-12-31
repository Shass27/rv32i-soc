"""Random accelerator jobs with full-range data, SoC against Python, including SORT, CPU stores and DMA at the same time.
Usage, from benchmarks/: python fuzz/soc.py --minutes 1 [--workers 8] [--seed 0]"""
import sys, tempfile
from pathlib import Path
import numpy as np

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]
import run
from cpu import args, loop


def wrap(x, bits): return (x + (1 << bits - 1)) % (1 << bits) - (1 << bits - 1)


def one(seed, sim):
    r = np.random.default_rng([seed, 99])
    full = lambda *s: r.integers(-2**31, 2**31, s) if r.random() < .8 else r.choice([-2**31, 2**31 - 1, -1, 0, 1], s)
    M, N, K, K2 = (int(r.integers(1, h)) for h in (9, 9, 257, 257))
    LEN, NS, NP, NQ = (int(r.integers(1, h)) for h in (1025, 1025, 400, 400))
    A, B, A2, B2 = full(M, K), full(K, N), full(4, K2), full(K2, 4)
    prod = lambda a, b: a.astype(object) @ b.astype(object)
    big = [int(x) % 2**64 for x in prod(A2, B2).ravel()]
    tab = np.sort(r.choice(2**32, LEN, replace=False) - 2**31)
    keys = np.where(r.random(24) < .6, r.choice(tab, 24), r.integers(-2**31, 2**31, 24))
    at = np.searchsorted(tab, keys); hit = tab[np.minimum(at, LEN - 1)] == keys
    src = r.integers(0, 2**32 if r.random() < .7 else 8, NS).astype(np.uint32)
    frm = full(NQ)
    i32 = lambda x: np.asarray(x).astype(np.int64).astype(np.int32)
    j = run.job("fuzz", "soc", seed, "fuzz/soc.c", dict(M=M, K=K, N=N, K2=K2, LEN=LEN, Q=24, NS=NS, NP=NP, NQ=NQ, AT=int(r.integers(NP))),
                {"A": i32(A), "B": i32(B), "A2": i32(A2), "B2": i32(B2), "tab": i32(tab), "keys": i32(keys), "src": src, "from": i32(frm)},
                dict(C=i32(wrap(prod(A, B), 32)), tile=np.array([w for x in big for w in (x % 2**32, x >> 32)], np.uint32),
                     idx=i32(np.where(hit, at, -1)), dst=np.sort(src), p=i32(np.arange(NP) * 3 - 7), moved=i32(frm)), [("total", 1, 2)])
    _, err = run.run_one(j, "zmmul", ["acc", "acc_unroll", "acc_dma"][seed % 3], sim, 10**7)
    return seed, sum(np.size(v) for v in j["expect"].values()), err


if __name__ == "__main__":
    sim = Path(tempfile.mkdtemp(prefix="fuzz_sim_")) / "sim"
    run.build_sim(sim)
    loop(one, sim, args(), "output words")
