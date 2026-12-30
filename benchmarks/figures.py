"""Report figures and appendix tables from the result CSVs. Usage: python figures.py -> results/figures/*.pdf, *.png, tables.md"""
import csv, re, statistics
from collections import defaultdict
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

RES = Path(__file__).resolve().parent / "results"
FIG = RES / "figures"
INK, MUTED, GRID = "#191919", "#666666", "#e4e4e4"
CLEAR = dict(fc="white", ec="none", pad=1)      # keeps gridlines out of labels
BLUE, ORANGE, AQUA, YELLOW, MAGENTA = "#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"
VAR = ["cpu", "acc", "acc_unroll", "acc_dma"]
VNAME = {"cpu": "CPU only", "acc": "Accelerators, plain copy", "acc_unroll": "Accelerators, unrolled copy", "acc_dma": "Accelerators + DMA"}
SWNAME = {"rv32i": "RV32I, libgcc multiply", "fastmul": "RV32I, faster software multiply", "zmmul": "RV32I + multiply instructions"}
MACS = {"N4": 16, "N1": 4}                     # multiply-adds per unit of K
LLM_JOBS, PROMPT, DECODE_STEPS = 391, 14, 7    # the first of the 8 generated tokens comes out of the prefill
# extra runs on the CPU with multiply: name -> (label, jobs)
RUNS = {"llm": ('"The dog found a ball."', 391), "llm_prompt1": ('"Lily was sad."', 329), "llm_prompt2": ('"a car"', 391), "llm40": ('"The dog found a ball.", 40 tokens', 1575)}


def load():
    """(app, case, phase, software, variant) -> list of dicts, one per seed"""
    d = defaultdict(list)
    for name in ("results", "old_mac", "fastmul"):
        for r in csv.DictReader(open(RES / f"{name}.csv")):
            app = f"llm_prompt{r['seed']}" if r["app"] == "llm" and r["seed"] != "0" else r["app"]
            if app == "robot" and int(r["seed"]) > 4: app = "robot_more"   # only run with multiply, kept apart so medians compare the same states
            d[app, r["case"], r["phase"], "fastmul" if name == "fastmul" else r["isa"], r["variant"]].append(
                {k: int(r[k]) for k in ("cycles", "bus_stall", "dma", "mac_busy")})
    return d


D = load()


def med(app, case, phase, sw, v, f="cycles"):
    return statistics.median(r[f] for r in D[app, case, phase, sw, v])


def llm(sw, v, f="cycles", which="llm", jobs=LLM_JOBS, prompt=PROMPT):
    """Pipeline part -> summed cycles of its jobs (weight swaps between jobs are not part of any job)"""
    out, n = defaultdict(int), 0
    for (app, case, phase, s, var), rows in D.items():
        if (app, phase, s, var) != (which, "total", sw, v): continue
        stage, pos = re.match(r"(.+?)_L-?\d+_P(\d+)_", case).groups()
        part = stage if stage in ("retrieval", "head") else "prefill" if int(pos) < prompt else "decode"
        out[part] += rows[0][f]; out["stage " + re.sub(r"\d$", "", stage) if stage[:3] == "cls" else "stage " + stage] += rows[0][f]
        n += 1
    assert n == jobs, (sw, v, n)
    out["total"] = sum(out[p] for p in ("retrieval", "prefill", "decode", "head"))
    return out


L = {(s, v): llm(s, v) for s in SWNAME for v in VAR}


def prompt_tokens(which):
    """The last prompt group is the first step that computes logits"""
    c = [k[1] for k in D if k[0] == which]
    first = min(int(re.search(r"_P(\d+)_", x)[1]) for x in c if x.startswith("cls0"))
    return first + int(re.search(rf"embed_L-1_P{first}_n(\d)", " ".join(c))[1])


def decode_by_position(v):
    """Position -> (all cycles, attention cycles) of each generated token in the long run"""
    d, p0 = defaultdict(lambda: [0, 0]), prompt_tokens("llm40")
    for (app, case, phase, s, var), rows in D.items():
        if (app, phase, s, var) != ("llm40", "total", "zmmul", v) or case.startswith(("retrieval", "head")): continue
        stage, pos = re.match(r"(.+?)_L-?\d+_P(\d+)_", case).groups()
        if int(pos) >= p0:
            d[int(pos)][0] += rows[0]["cycles"]; d[int(pos)][1] += rows[0]["cycles"] * (stage == "att")
    return dict(sorted(d.items()))


def workload(name, sw, v, f="cycles"):
    if name == "llm": return llm(sw, v, f)["total"]
    return med(*{"mac": ("mac", "K256_N4", "total"), "robot": ("robot", "tick", "tick")}[name], sw, v, f)


def style(ax, grid):
    ax.spines[["top", "right"]].set_visible(False)
    for s in ("left", "bottom"): ax.spines[s].set_color(GRID)
    ax.tick_params(colors=MUTED, length=0); ax.grid(axis=grid, color=GRID, lw=.7); ax.set_axisbelow(True)


def save(fig, name):
    for e in ("pdf", "png"): fig.savefig(FIG / f"{name}.{e}", dpi=200, bbox_inches="tight")
    plt.close(fig)


def fig_speedup():
    """How much of the speedup survives a better baseline: one row per workload, one dot per CPU software"""
    fig, ax = plt.subplots(figsize=(6.3, 2.3))
    rows = [("mac", "Matrix multiply\n4x256 by 256x4"), ("robot", "Robot control tick"), ("llm", "RAG + LLM + decision")]
    for y, (w, _) in enumerate(rows):
        x = {s: workload(w, s, "cpu") / workload(w, s, "acc_dma") for s in SWNAME}
        ax.plot([min(x.values()), max(x.values())], [y, y], color=GRID, lw=2, zorder=1)
        for (s, val), c in zip(x.items(), (BLUE, ORANGE, AQUA)):
            ax.scatter(val, y, s=60, color=c, edgecolor="white", lw=1.5, zorder=3, label=SWNAME[s] if y == 0 else None)
            ax.annotate(f"{val:.1f}x" if val < 100 else f"{val:.0f}x", (val, y), (0, 8), textcoords="offset points", ha="center", color=INK, fontsize=8)
    ax.set_xscale("log"); ax.set_xticks([1, 2, 5, 10, 20, 50, 100, 200], ["1x", "2x", "5x", "10x", "20x", "50x", "100x", "200x"]); ax.minorticks_off()
    ax.set_xlim(1, 220); ax.set_ylim(2.5, -.6); ax.set_yticks(range(3), [r[1] for r in rows]); style(ax, "x")
    ax.tick_params(axis="y", labelcolor=INK)
    ax.set_xlabel("Speedup of accelerators + DMA over the CPU alone (log scale)", color=MUTED)
    ax.legend(loc="lower center", bbox_to_anchor=(.4, 1), ncol=3, frameon=False, fontsize=8, handletextpad=.2, columnspacing=1)
    save(fig, "speedup")


def fig_breakdown():
    """Where the cycles go once the accelerators are used"""
    fig, axes = plt.subplots(3, 1, figsize=(6.3, 3.9), gridspec_kw=dict(hspace=.75))
    for ax, (w, title) in zip(axes, (("mac", "Matrix multiply, 4x256 by 256x4"), ("robot", "Robot control tick"), ("llm", "RAG + LLM + decision"))):
        top = workload(w, "zmmul", "acc")
        for y, v in enumerate(VAR[1:]):
            t, b, m = (workload(w, "zmmul", v, f) for f in ("cycles", "bus_stall", "dma")); left = 0
            for part, c, lab in ((t - b - m, BLUE, "CPU instructions, copy loops included"), (b, ORANGE, "Waiting on the bus"), (m, AQUA, "DMA copying, CPU frozen")):
                ax.barh(y, part / top * 100, left=left, height=.62, color=c, edgecolor="white", lw=1.5, label=lab if y == 0 else None); left += part / top * 100
            busy = workload(w, "zmmul", v, "mac_busy")
            ax.text(left + 1, y, f"{t:,.0f} cycles, matrix unit busy {busy / t:.0%}", va="center", color=INK, fontsize=7.5, bbox=CLEAR)
        ax.set_yticks(range(3), ["Plain copy", "Unrolled copy", "DMA"]); ax.invert_yaxis(); ax.set_xlim(0, 150); ax.set_xticks([0, 25, 50, 75, 100])
        style(ax, "x"); ax.tick_params(axis="y", labelcolor=INK); ax.set_title(title, loc="left", fontsize=9, color=INK)
    axes[-1].set_xlabel("Cycles relative to plain copy (%), CPU with multiply instructions", color=MUTED)
    axes[0].legend(loc="lower left", bbox_to_anchor=(-.02, 1.25), ncol=3, frameon=False, fontsize=8, handlelength=1, columnspacing=1)
    save(fig, "breakdown")


def fig_mac():
    """Cycles per multiply-add against matrix size, old and new MAC"""
    fig, axes = plt.subplots(1, 2, figsize=(6.3, 2.7), sharey=True); K = [4, 8, 16, 32, 64, 128, 256]
    S = [("mac", "zmmul", "cpu", BLUE, "CPU with multiply"), ("mac_old", "rv32i", "acc_dma", ORANGE, "Old MAC + DMA"),
         ("mac", "rv32i", "acc", AQUA, "Current MAC, plain copy"), ("mac", "rv32i", "acc_dma", YELLOW, "Current MAC + DMA")]
    for ax, N, title in zip(axes, ("N4", "N1"), ("4 columns (array full)", "1 column (matrix x vector)")):
        for app, sw, v, c, lab in S:
            ax.plot(K, [med(app, f"K{k}_{N}", "total", sw, v) / (MACS[N] * k) for k in K], color=c, lw=2, marker="o", ms=4.5, mec="white", mew=.8, label=lab)
        ax.set_xscale("log", base=2); ax.set_yscale("log"); ax.set_xticks(K, K); ax.set_yticks([1, 2, 5, 10], ["1", "2", "5", "10"]); ax.minorticks_off()
        style(ax, "y"); ax.set_title(title, loc="left", fontsize=9, color=INK); ax.set_xlabel("Inner size K", color=MUTED)
    axes[0].set_ylabel("Cycles per multiply-add (log)", color=MUTED)
    fig.legend(*axes[0].get_legend_handles_labels(), loc="lower center", bbox_to_anchor=(.5, .98), ncol=4, frameon=False, fontsize=8, columnspacing=1, handlelength=1.4)
    save(fig, "mac_sweep")


def fig_llm():
    """Prefill fills four columns of the array, decode only one"""
    fig, axes = plt.subplots(1, 2, figsize=(6.3, 2.5), sharey=True)
    for ax, part, n, title in zip(axes, ("prefill", "decode"), (PROMPT, DECODE_STEPS), ("Prefill, per prompt token", "Decode, per generated token")):
        y = [L["zmmul", v][part] / n / 1000 for v in VAR]
        ax.bar(range(4), y, width=.55, color=BLUE)
        for x, val in enumerate(y): ax.text(x, val + 25, f"{val:,.0f}k\n{y[0] / val:.1f}x", ha="center", va="bottom", fontsize=8, color=INK, bbox=CLEAR)
        ax.set_xticks(range(4), ["CPU\nonly", "Plain\ncopy", "Unrolled\ncopy", "DMA"]); ax.margins(y=.22); style(ax, "y"); ax.set_title(title, loc="left", fontsize=9, color=INK)
    axes[0].set_ylabel("Thousand cycles per token", color=MUTED)
    save(fig, "llm_prefill_decode")


def fig_context():
    """Decode cost as the context grows"""
    fig, axes = plt.subplots(1, 2, figsize=(6.3, 2.5)); lines = (("cpu", BLUE), ("acc", ORANGE), ("acc_unroll", AQUA), ("acc_dma", YELLOW))
    P = {v: decode_by_position(v) for v in VAR}
    for v, c in lines:
        axes[0].plot(P[v].keys(), [t / 1e6 for t, _ in P[v].values()], color=c, lw=2, label=VNAME[v])
        axes[1].plot(P[v].keys(), [a / t * 100 for t, a in P[v].values()], color=c, lw=2)
    for ax, t in zip(axes, ("Million cycles per generated token", "Share spent in attention (%)")):
        style(ax, "y"); ax.set_ylim(0); ax.set_title(t, loc="left", fontsize=9, color=INK); ax.set_xlabel("Tokens already in context", color=MUTED)
    fig.legend(*axes[0].get_legend_handles_labels(), loc="lower center", bbox_to_anchor=(.5, .98), ncol=4, frameon=False, fontsize=8, columnspacing=1, handlelength=1.4)
    save(fig, "context")


def table(title, note, first, rows):
    """rows: (label, function of (software, variant) -> cycles)"""
    cols = [("rv32i", v) for v in VAR] + [("fastmul", "cpu"), ("fastmul", "acc_dma")] + [("zmmul", v) for v in VAR]
    head = [f"{ {'rv32i': 'RV32I', 'fastmul': 'Fast mul', 'zmmul': 'Zmmul'}[s]} {v.replace('acc_', '')}" for s, v in cols]
    out = [f"## {title}", "", note, "", f"| {first} | " + " | ".join(head) + " |", "|---|" + "--:|" * len(cols)]
    for lab, f in rows:
        out.append(f"| {lab} | " + " | ".join("-" if (x := f(*c)) is None else f"{x:,.0f}" for c in cols) + " |")
    return out + [""]


def tables():
    get = lambda app, case, phase: lambda s, v: med(app, case, phase, s, v) if D.get((app, case, phase, s, v)) else None
    cases = lambda app: list(dict.fromkeys((k[1], k[2]) for k in D if k[0] == app))
    t = ["# Measured cycles", "", "Generated by `figures.py`. `acc` = plain copy loop, `unroll` = unrolled copy, `dma` = DMA copy. "
         "Fast mul = RV32I with a sign-aware software multiply. Zmmul = built with multiply instructions.", ""]
    t += table("Matrix multiply, 4xK by KxN", "Median of 5 data sets.", "Size", [(c, get("mac", c, p)) for c, p in cases("mac")])
    t += ["## Old MAC (PR #31)", "", "Median of 5 data sets, same matrices as above.", "", "| Size | plain copy | unrolled | DMA |", "|---|--:|--:|--:|"]
    t += [f"| {c} | " + " | ".join(f"{med('mac_old', c, p, 'rv32i', v):,.0f}" for v in VAR[1:]) + " |" for c, p in cases("mac_old")] + [""]
    t += table("Sort", "Median of 5 data sets. The sorter works in local memory, so the copy method does not apply.", "Size", [(c, get("sort", c, p)) for c, p in cases("sort")])
    t += table("Search", "Median of 5 data sets. `load` fills the table once, `find32` is 32 lookups.", "Size, phase", [(f"{c}, {p}", get("search", c, p)) for c, p in cases("search")])
    t += table("Robot control tick", "Median of 5 arm states. `tick` is the sum from scan to policy, `setup` runs once at boot.", "Phase", [(p, get("robot", c, p)) for c, p in cases("robot")])
    parts = ["retrieval", "prefill", "decode", "head", "total"]
    t += table("RAG + LLM + decision, by part", f"One run, {PROMPT} prompt tokens and 8 generated. Weight swaps between jobs are not counted.", "Part", [(p, lambda s, v, p=p: L[s, v][p]) for p in parts])
    stages = [k for k in L["rv32i", "cpu"] if k.startswith("stage ")]
    t += table("RAG + LLM + decision, by stage", "Same run, summed over layers and steps.", "Stage", [(p[6:], lambda s, v, p=p: L[s, v][p]) for p in stages])
    t += ["## All LLM runs, CPU with multiply instructions", "", "Speedup is over the CPU only column.", "",
          "| Query | Prompt tokens | Part | CPU | plain copy | unrolled | DMA | DMA speedup |", "|---|--:|---|--:|--:|--:|--:|--:|"]
    for name, (label, jobs) in RUNS.items():
        n = prompt_tokens(name); x = {v: llm("zmmul", v, which=name, jobs=jobs, prompt=n) for v in VAR}
        t += [f"| {label} | {n} | {p} | " + " | ".join(f"{x[v][p]:,}" for v in VAR) + f" | {x['cpu'][p] / x['acc_dma'][p]:.2f}x |" for p in ("prefill", "decode", "total")]
    t += ["", "## Robot control tick, 20 arm states, CPU with multiply instructions", "", "| Variant | min | median | max |", "|---|--:|--:|--:|"]
    for v in VAR:
        c = [r["cycles"] for a in ("robot", "robot_more") for r in D[a, "tick", "tick", "zmmul", v]]; assert len(c) == 20
        t.append(f"| {VNAME[v]} | {min(c):,} | {statistics.median(c):,.0f} | {max(c):,} |")
    (FIG / "tables.md").write_text("\n".join(t) + "\n")


if __name__ == "__main__":
    FIG.mkdir(exist_ok=True)
    plt.rcParams.update({"font.family": "sans-serif", "font.sans-serif": ["Helvetica", "Arial", "DejaVu Sans"], "font.size": 8.5, "pdf.fonttype": 42})
    fig_speedup(); fig_breakdown(); fig_mac(); fig_llm(); fig_context(); tables()
    print("wrote", *sorted(p.name for p in FIG.iterdir()))
