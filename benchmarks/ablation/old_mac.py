"""Ablation: old MAC (1 multiplier, buffers on the bus) against the current one, on the same data as the MAC sweep.
Usage, from benchmarks/: python ablation/old_mac.py [--workers 1] [--smoke]"""
import argparse, csv, statistics, subprocess, sys, tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import run, sweeps

VARIANTS = ["acc", "acc_unroll", "acc_dma"]
OUT = run.HERE / "results/old_mac.csv"


def build(out):
    hw = run.REPO / "hardware/src"
    srcs = [str(p) for p in sorted(hw.rglob("*.v")) if p.name not in ("wb_ram.v", "wb_mac_accel.v")]
    subprocess.run(["iverilog", "-I", str(hw / "bus"), "-s", "tb_bench", "-o", str(out), *srcs,
                    str(run.HERE / "ablation/wb_mac_accel_old.v"), str(run.HERE / "tb_bench.v")],
                   check=True, stderr=subprocess.DEVNULL)


def old_job(j):
    a = j["arrays"]
    return dict(j, app="mac_old", src="ablation/old_mac.c", arrays=dict(A=a["A"], Bt=a["B"].T.copy()))


def summary():
    med = lambda path, app, isa, case, v, f: statistics.median(
        int(r[f]) for r in csv.DictReader(open(path)) if (r["app"], r["isa"], r["case"], r["variant"]) == (app, isa, case, v))
    new = run.HERE / "results/results.csv"
    print(f"{'case':9}{'cpu+mul':>9}" + "".join(f"{'old ' + v:>15}{'new ' + v:>15}" for v in VARIANTS) +
          f"{'old/new dma':>12}{'old busy':>9}{'new busy':>9}")
    for case in dict.fromkeys(r["case"] for r in csv.DictReader(open(OUT))):
        o = {v: med(OUT, "mac_old", "rv32i", case, v, "cycles") for v in VARIANTS}
        n = {v: med(new, "mac", "rv32i", case, v, "cycles") for v in VARIANTS}
        print(f"{case:9}{med(new, 'mac', 'zmmul', case, 'cpu', 'cycles'):9.0f}" +
              "".join(f"{o[v]:15.0f}{n[v]:15.0f}" for v in VARIANTS) + f"{o['acc_dma'] / n['acc_dma']:12.2f}" +
              f"{med(OUT, 'mac_old', 'rv32i', case, 'acc_dma', 'mac_busy'):9.0f}{med(new, 'mac', 'rv32i', case, 'acc_dma', 'mac_busy'):9.0f}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--smoke", action="store_true")
    a = ap.parse_args()
    todo = [(old_job(j), v) for j in sweeps.jobs(a.smoke) if j["app"] == "mac" for v in VARIANTS]
    sim = Path(tempfile.mkdtemp(prefix="old_mac_")) / "sim"
    build(sim)
    rows, bad = [], 0
    with ProcessPoolExecutor(a.workers) as ex:
        for (j, v), f in [(t, ex.submit(run.run_one, t[0], "rv32i", t[1], sim, 10**8)) for t in todo]:
            res, err = f.result()
            if err:
                bad += 1; print("FAIL", j["case"], j["seed"], v, err)
            else:
                rows += [dict(zip(run.FIELDS[:5], run.key(j, "rv32i", v)), **r, ok=1, src_hash=run.src_hash(j)) for r in res]
    print("ALL OUTPUTS MATCH" if not bad else f"FAIL: {bad} runs", f"({len(todo)} runs)")
    if a.smoke:
        for r in rows: print(r["case"], r["variant"], r["cycles"])
    elif not bad:
        with OUT.open("w", newline="") as f:
            w = csv.DictWriter(f, run.FIELDS); w.writeheader(); w.writerows(rows)
        summary()
    sys.exit(bool(bad))
