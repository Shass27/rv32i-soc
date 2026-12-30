"""Random RV32I + Zmmul programs, SoC against Spike: every register and the whole data region must match at the end.
Usage, from benchmarks/: python fuzz/cpu.py --minutes 1 [--workers 8] [--seed 0]"""
import argparse, os, random, re, shutil, subprocess, sys, tempfile, time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import run

N = 1500                                       # random instructions per program
BASE, WORDS, REGS = 0xA000, 1024, 0xB000       # data region centre, its size, final register dump
R3 = "add sub sll slt sltu xor srl sra or and mul mulh mulhsu mulhu".split()
I3 = "addi slti sltiu xori ori andi".split()
LD = """OUTPUT_ARCH(riscv) ENTRY(_start) SECTIONS { . = 0x2000; .text : { *(.text) } . = 0x9800; .data : { *(.data) } }"""


def program(seed):
    r = random.Random(seed)
    reg = lambda: f"x{r.randrange(31)}"        # x31 holds the data base and is never overwritten
    val = lambda: r.choice([0, 1, -1, 2**31 - 1, -2**31, r.randrange(-2048, 2048), r.randrange(-2**31, 2**31)])
    L = [".option norvc", ".option norelax", ".globl _start", "_start:", f"li x31, {BASE}"] + [f"li x{i}, {val()}" for i in range(1, 31)]
    for i in range(N):
        L.append(f"L{i}:")
        k, t = r.random(), f"L{min(N, i + r.randrange(1, 6))}"
        if k < .40: L.append(f"{r.choice(R3)} {reg()}, {reg()}, {reg()}")
        elif k < .58: L.append(f"{r.choice(I3)} {reg()}, {reg()}, {r.randrange(-2048, 2048)}")
        elif k < .66: L.append(f"{r.choice(['slli', 'srli', 'srai'])} {reg()}, {reg()}, {r.randrange(32)}")
        elif k < .70: L.append(f"{r.choice(['lui', 'auipc'])} {reg()}, {r.randrange(2**20)}")
        elif k < .86:
            op, size = r.choice([("lb", 1), ("lbu", 1), ("lh", 2), ("lhu", 2), ("lw", 4), ("sb", 1), ("sh", 2), ("sw", 4)])
            L.append(f"{op} {reg()}, {r.randrange(-2048 // size, 2048 // size) * size}(x31)")
        elif k < .96: L.append(f"{r.choice(['beq', 'bne', 'blt', 'bge', 'bltu', 'bgeu'])} {reg()}, {reg()}, {t}")
        elif k < .98: L.append(f"jal {reg()}, {t}")
        else:
            a = f"x{r.randrange(1, 31)}"       # odd offset now and then: jalr must clear bit 0
            L += [f"la {a}, {t}", f"jalr {reg()}, {r.randrange(2)}({a})"]
    L += [f"L{N}:", f"li x31, {REGS}"] + [f"sw x{i}, {4 * i}(x31)" for i in range(31)]
    L += ["li x31, 0xFFF0", "li x1, 0xFFFF", "sw x1, 0(x31)", "end: j end", ".data"]
    return "\n".join(L + [".word " + ", ".join(str(r.randrange(2**32)) for _ in range(WORDS))]) + "\n"


def one(seed, sim):
    os.environ["PATH"] = "/opt/homebrew/bin:" + os.environ["PATH"]
    d = Path(tempfile.mkdtemp(prefix="fuzz_"))
    try:
        (d / "a.S").write_text(program(seed)); (d / "l.ld").write_text(LD)
        subprocess.run([run.GCC + "gcc", "-march=rv32i_zmmul", "-mabi=ilp32", "-nostdlib", "-static", "-T", d / "l.ld", d / "a.S", "-o", d / "a.elf"],
                       check=True, capture_output=True)
        run.hexfile(d / "a.elf", [".text"], d / "c.hex", 0x2000 // 4)
        (d / "c.hex").write_text("@0\n0000206f\n" + (d / "c.hex").read_text())           # jal x0, 0x2000
        run.hexfile(d / "a.elf", [".data"], d / "d.hex", 0x9800 // 4)
        lo, hi = 0x9800 // 4, (REGS + 124) // 4 - 1
        p = subprocess.run(["vvp", "-n", sim, f"+c={d}/c.hex", f"+d={d}/d.hex", f"+o={d}/o.hex", f"+os={lo}", f"+oe={hi}", "+max=100000"],
                           capture_output=True, text=True, cwd=run.REPO)
        if "M 65535 " not in p.stdout: return seed, 0, "SoC did not finish: " + p.stdout[-200:]
        got = [w for w in (d / "o.hex").read_text().split() if re.fullmatch(r"[0-9a-fxX]{8}", w)]
        subprocess.run(["spike", "--isa=rv32i_zmmul", "-m0x2000:0xe000", "--instructions=4000", "--log-commits", "-l", f"--log={d}/log", d / "a.elf"],
                       capture_output=True, timeout=60)
        raw = (d / "d.bin").read_bytes()
        mem, n, ended = bytearray(raw + b"\0" * (4 * (hi - lo + 1) - len(raw))), 0, False
        for l in open(d / "log"):
            m = re.match(r"core +0: 3 0x\w+ \(0x\w+\)(.*)", l)
            if not m: continue
            n += 1
            s = re.search(r"mem 0x(\w+) 0x(\w+)", m[1])
            if s:
                a, v = int(s[1], 16), bytes.fromhex(s[2])[::-1]
                if a == 0xFFF0: ended = True; break
                mem[a - 0x9800:a - 0x9800 + len(v)] = v
        if not ended: return seed, n, "Spike did not finish"
        want = [f"{int.from_bytes(mem[i:i + 4], 'little'):08x}" for i in range(0, len(mem), 4)]
        # words between the data and the register dump are never written
        bad = [i for i in range(len(want)) if (i < WORDS or i >= (REGS - 0x9800) // 4) and got[i] != want[i]]
        return seed, n, None if not bad else f"{len(bad)} words differ, first at 0x{0x9800 + 4 * bad[0]:x}: SoC {got[bad[0]]} Spike {want[bad[0]]}"
    finally:
        shutil.rmtree(d, ignore_errors=True)


def loop(fn, sim, a, what):
    """Runs fn(seed, sim) on fresh seeds until the time is up; stops early after 20 failures"""
    end, seed, runs, units, bad = time.time() + 60 * a.minutes, a.seed, 0, 0, 0
    with ProcessPoolExecutor(a.workers) as ex:
        while time.time() < end and bad < 20:
            for s, n, err in ex.map(fn, range(seed, seed + 25 * a.workers), [sim] * 25 * a.workers):
                runs += 1; units += n
                if err: bad += 1; print("FAIL seed", s, err, flush=True)
            seed += 25 * a.workers
    print(f"{'PASS' if not bad else 'FAIL: ' + str(bad)}: {runs} random programs, {units} {what}, seeds {a.seed} to {seed - 1}")
    sys.exit(bool(bad))


def args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=1); ap.add_argument("--workers", type=int, default=8); ap.add_argument("--seed", type=int, default=0)
    return ap.parse_args()


if __name__ == "__main__":
    sim = Path(tempfile.mkdtemp(prefix="fuzz_sim_")) / "sim"
    run.build_sim(sim)
    loop(one, sim, args(), "instructions")
