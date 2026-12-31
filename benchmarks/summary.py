"""Median cycles per case and phase, one column per ISA and variant, with speedup over the RV32I CPU."""
import csv, statistics, sys
from collections import defaultdict
from pathlib import Path

rows = csv.DictReader(open(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "results/results.csv"))
d = defaultdict(list)
for r in rows:
    d[r["app"], r["case"], r["phase"], r["isa"], r["variant"]].append(int(r["cycles"]))
cols = [("rv32i", v) for v in ("cpu", "acc", "acc_unroll", "acc_dma")] + [("zmmul", v) for v in ("cpu", "acc", "acc_dma")]
print(f"{'app/case/phase':34}" + "".join(f"{i[:2]}:{v:>12}" for i, v in cols) + f"{'acc x':>8}{'dma x':>8}{'zm acc x':>9}")
for k in dict.fromkeys(k[:3] for k in d):
    m = [statistics.median(d[k + c]) if d.get(k + c) else 0 for c in cols]
    x = lambda a, b: f"{a / b:.2f}" if b else "-"
    print(f"{'/'.join(k):34}" + "".join(f"{v:15.0f}" for v in m) + f"{x(m[0], m[1]):>8}{x(m[0], m[3]):>8}{x(m[4], m[5]):>9}")
