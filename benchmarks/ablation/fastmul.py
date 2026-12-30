"""Ablation: RV32I software multiply. Reruns every workload that multiplies with a sign-aware routine instead of libgcc's.
Usage, from benchmarks/: python ablation/fastmul.py [--workers 8] [--smoke]"""
import argparse, csv, importlib, sys, tempfile, time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import run

OUT = run.HERE / "results/fastmul.csv"

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--modules", nargs="+", default=run.MODULES)
    a = ap.parse_args()
    jobs = [dict(j, src="ablation/fastmul.c", defs=dict(j["defs"], SRC=f'"../{j["src"]}"', SRC_HASH=f"0x{run.src_hash(j)}"))
            for m in a.modules for j in importlib.import_module(m).jobs(a.smoke) if j["app"] not in ("sort", "search")]
    done = {} if a.smoke or not OUT.exists() else {
        (r["app"], r["case"], r["seed"], r["isa"], r["variant"]): r["src_hash"] for r in csv.DictReader(OUT.open())}
    todo = [(j, v) for j in jobs for v in run.VARIANTS if done.get(run.key(j, "rv32i", v)) != run.src_hash(j)]
    print(f"{len(todo)} runs to do", flush=True)
    sim = Path(tempfile.mkdtemp(prefix="fastmul_")) / "sim"
    run.build_sim("rv32i", sim)
    out = OUT.with_name("smoke.csv") if a.smoke else OUT
    fresh = a.smoke or not out.exists()
    bad, t0 = 0, time.time()
    with out.open("w" if fresh else "a", newline="") as f, ProcessPoolExecutor(a.workers) as ex:
        w = csv.DictWriter(f, run.FIELDS)
        if fresh: w.writeheader()
        fut = {ex.submit(run.run_one, j, "rv32i", v, sim, 10**8): (j, v) for j, v in todo}
        for n, x in enumerate(as_completed(fut), 1):
            j, v = fut[x]; rows, err = x.result()
            if err:
                bad += 1; print("FAIL", j["app"], j["case"], j["seed"], v, err, flush=True)
            else:
                w.writerows(dict(zip(run.FIELDS[:5], run.key(j, "rv32i", v)), **r, ok=1, src_hash=run.src_hash(j)) for r in rows)
                f.flush()
            if n % 100 == 0: print(f"{n}/{len(todo)} done, {bad} failed, {time.time()-t0:.0f}s", flush=True)
    print("ALL OUTPUTS MATCH" if not bad else f"FAIL: {bad} runs", f"({len(todo)} runs)")
    sys.exit(bool(bad))
