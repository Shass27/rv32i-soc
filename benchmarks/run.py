"""Build, simulate and check benchmark jobs. Usage: run.py [--smoke] [--only TEXT] [--isa rv32i zmmul] [--workers 8]"""
import argparse, csv, hashlib, importlib, os, re, resource, shutil, subprocess, sys, tempfile, time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
HW = {"rv32i": REPO, "zmmul": Path(os.environ.get("ZMMUL_REPO", REPO.parent / "zmmul"))}
MARCH = {"rv32i": "rv32i", "zmmul": "rv32i_zmmul"}
VARIANTS = ["cpu", "acc", "acc_unroll", "acc_dma"]
MODULES = ["sweeps", "robot.jobs", "llm.jobs"]
CTYPE = {"int8": "int8_t", "int16": "int16_t", "int32": "int32_t", "uint32": "uint32_t"}
FIELDS = ["app", "case", "seed", "isa", "variant", "phase", "cycles", "bus_stall", "dma", "mac_busy", "sort_busy",
          "search_busy", "ok", "src_hash"]
GCC = "riscv64-unknown-elf-"


def job(app, case, seed, src, defs, arrays, expect, phases, smoke=False):
    """arrays: inputs, expect: output name -> golden values, phases: list of (name, first marker, last marker)"""
    return dict(app=app, case=case, seed=seed, src=src, defs=defs, arrays=arrays, expect=expect, phases=phases, smoke=smoke)


def key(j, isa, variant):
    return (j["app"], str(j["case"]), str(j["seed"]), isa, variant)


def src_hash(j):
    h = hashlib.sha256()
    for p in [HERE / "sw/soc.h", HERE / "sw/crt0.S", HERE / "sw/link.ld", HERE / j["src"]]:
        h.update(p.read_bytes())
    h.update(repr(sorted(j["defs"].items())).encode())
    for d in (j["arrays"], j["expect"]):
        for k, v in d.items():
            h.update(k.encode()); h.update(np.asarray(v).tobytes())
    return h.hexdigest()[:12]


def build_sim(isa, out):
    hw = HW[isa] / "hardware/src"
    srcs = [str(p) for p in sorted(hw.rglob("*.v")) if p.name != "wb_ram.v"]
    subprocess.run(["iverilog", "-I", str(hw / "bus"), "-s", "tb_bench", "-o", str(out), *srcs, str(HERE / "tb_bench.v")],
                   check=True, stderr=subprocess.DEVNULL)


def header(j):
    L = [f"#define {k} {v}" for k, v in j["defs"].items()]
    for k, v in j["arrays"].items():
        v = np.asarray(v)
        L.append(f"{CTYPE[v.dtype.name]} {k}[{v.size}] = {{{','.join(map(str, v.ravel().tolist()))}}};")
    for k, v in j["expect"].items():
        v = np.asarray(v)
        assert v.dtype.name in ("int32", "uint32"), (k, v.dtype)
        L.append(f"{CTYPE[v.dtype.name]} OUT {k}[{v.size}];")
    return "\n".join(L) + "\n"


def hexfile(elf, sections, path, base_word):
    b = path.with_suffix(".bin")
    subprocess.run([GCC + "objcopy", "-O", "binary", *sum((["-j", s] for s in sections), []), elf, b], check=True)
    raw = b.read_bytes(); raw += b"\0" * (-len(raw) % 4)
    path.write_text(f"@{base_word:x}\n" + "\n".join(f"{w:08x}" for w in np.frombuffer(raw, "<u4")) + "\n")
    return len(raw)


def run_one(j, isa, variant, sim, max_cycles):
    os.environ["PATH"] = "/opt/homebrew/bin:" + os.environ["PATH"]
    d = Path(tempfile.mkdtemp(prefix="bench_"))
    try:
        (d / "main.c").write_text(f'#include "soc.h"\n{header(j)}#include "{HERE / j["src"]}"\n')
        elf = str(d / "a.elf")
        cc = [GCC + "gcc", f"-march={MARCH[isa]}", "-mabi=ilp32", "-O2", "-ffreestanding", "-nostartfiles", "-static",
              f"-DVARIANT={VARIANTS.index(variant)}", "-Wall", "-Wno-unused-function", "-Werror=implicit-function-declaration",
              "-I", str(HERE / "sw"), "-T", str(HERE / "sw/link.ld"), str(HERE / "sw/crt0.S"), str(d / "main.c"),
              "-o", elf, "-nostdlib", "-lgcc", "-Wl,--no-check-sections"]  # Harvard: text and data share address numbers
        r = subprocess.run(cc, capture_output=True, text=True)
        if r.returncode:
            return None, "build: " + r.stderr[-300:]
        hexfile(elf, [".text"], d / "c.hex", 0)
        hexfile(elf, [".data"], d / "d.hex", 0x200 // 4)
        sym = {p[2]: int(p[0], 16) for p in (l.split() for l in subprocess.run(
            [GCC + "nm", elf], capture_output=True, text=True, check=True).stdout.splitlines()) if len(p) == 3}
        lo, hi = sym["__out_start"] // 4, sym["__out_end"] // 4 - 1
        r = subprocess.run(["vvp", "-n", str(sim), f"+c={d}/c.hex", f"+d={d}/d.hex", f"+o={d}/o.hex", f"+os={lo}", f"+oe={hi}",
                            f"+max={max_cycles}"], capture_output=True, text=True, cwd=REPO)  # inst_mem loads its default image by relative path
        err = re.search(r"^ERROR.*", r.stdout, re.M)
        if err or "M 65535 " not in r.stdout:
            return None, "sim: " + (err.group(0) if err else r.stdout[-300:])
        words = [w for w in (d / "o.hex").read_text().split() if not w.startswith(("//", "@", "0x"))]
        words = [w for w in words if re.fullmatch(r"[0-9a-fxX]{8}", w)]
        for k, v in j["expect"].items():
            v = np.asarray(v).ravel()
            o = sym[k] // 4 - lo
            got = words[o:o + v.size]
            want = [f"{int(x) & 0xffffffff:08x}" for x in v]
            if got != want:
                i = next((i for i, (a, b) in enumerate(zip(got, want)) if a != b), len(got))
                return None, f"MISMATCH {k}[{i}] got={got[i:i+1]} want={want[i]}"
        marks = {}
        for l in r.stdout.splitlines():
            if l.startswith("M "):
                m, *v = map(int, l.split()[1:]); marks[m] = v
        rows = [dict(zip(FIELDS[5:12], [name] + [b - a for a, b in zip(marks[s], marks[e])])) for name, s, e in j["phases"]]
        return rows, None
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--isa", nargs="+", default=["rv32i", "zmmul"], choices=list(HW))
    ap.add_argument("--variants", nargs="+", default=VARIANTS, choices=VARIANTS)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--max-cycles", type=int, default=400_000_000)
    ap.add_argument("--modules", nargs="+", default=MODULES)
    a = ap.parse_args()
    out = HERE / "results" / ("smoke.csv" if a.smoke else "results.csv")
    out.parent.mkdir(exist_ok=True)
    done = {}
    if out.exists() and not a.smoke:
        for r in csv.DictReader(out.open()):
            done[(r["app"], r["case"], r["seed"], r["isa"], r["variant"])] = r["src_hash"]
    jobs = [j for m in a.modules for j in importlib.import_module(m).jobs(smoke=a.smoke)]
    jobs = [j for j in jobs if a.only in f"{j['app']}/{j['case']}"]
    todo = [(j, i, v) for j in jobs for i in a.isa for v in a.variants if done.get(key(j, i, v)) != src_hash(j)]
    print(f"{len(jobs)} jobs, {len(todo)} runs to do, {a.workers} workers", flush=True)
    simdir = Path(tempfile.mkdtemp(prefix="bench_sim_"))
    for i in a.isa:
        build_sim(i, simdir / i)
    bad = 0; t0 = time.time()
    fresh = a.smoke or not out.exists()
    with out.open("w" if fresh else "a", newline="") as f, ProcessPoolExecutor(a.workers) as ex:
        w = csv.DictWriter(f, FIELDS)
        if fresh: w.writeheader()
        fut = {ex.submit(run_one, j, i, v, simdir / i, a.max_cycles): (j, i, v) for j, i, v in todo}
        for n, x in enumerate(as_completed(fut), 1):
            j, i, v = fut[x]; rows, err = x.result()
            if err:
                bad += 1; print("FAIL", *key(j, i, v), err, flush=True)
            else:
                h = src_hash(j)
                for r in rows:
                    w.writerow(dict(zip(FIELDS[:5], key(j, i, v)), **r, ok=1, src_hash=h))
                f.flush()
            if n % 50 == 0 or n == len(todo):
                rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1e6
                print(f"{n}/{len(todo)} done, {bad} failed, {time.time()-t0:.0f}s, peak child {rss:.0f} MB", flush=True)
    shutil.rmtree(simdir, ignore_errors=True)
    print("ALL OUTPUTS MATCH" if not bad else f"FAIL: {bad} runs")
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
