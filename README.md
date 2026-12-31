# RV32I SoC

A single-cycle RISC-V processor in Verilog, built into a small system on chip with accelerators for matrix multiplication, sorting and searching, a DMA controller and a Wishbone bus. It runs in simulation with [Icarus Verilog](https://steveicarus.github.io/iverilog/), and we measured it on two complete workloads: the control loop of a robot arm and a small language model.

- [Project report (PDF)](latex/report.pdf): how it works, what we measured and what limits it
- [Hardware reference](documentation/HARDWARE.md): address map, registers and timing, for writing software
- [Signal reference](documentation/RV32I_Processor_Control_Signals.md): every signal, for reading the Verilog and the waveforms

![Block diagram of the SoC: processor, data memory, DMA, matrix memory, matrix unit, sorter, searcher and bus](documentation/soc.png)

The data memory holds about 16 KB by default (`MEM_SIZE`), and 64 KB in our measurements as shown here.

## Results

Cycles for each workload. The CPU column already uses the multiply instructions, and the other three differ only in how data is copied to the accelerators.

| Workload | CPU only | Accelerators, plain copy loop | Accelerators, unrolled loop | Accelerators + DMA | Speedup with DMA |
|---|--:|--:|--:|--:|--:|
| Robot control loop | 51,782 | 40,158 | 30,309 | 26,017 | **2.0x** |
| LLM pipeline, 14 prompt + 8 new tokens | 39.3M | 19.4M | 11.4M | 11.0M | **3.6x** |

- Moving the data matters about as much as the accelerators. Even with the DMA, the matrix unit is computing for only 6 to 7% of the cycles.
- Reading the prompt becomes 5.4x faster but generating text only 2.2x, as one token at a time fills one of the four array columns. With 40 new tokens the whole run is 2.5x faster.
- Against a CPU without multiply instructions the speedups are 13.7x and 45.8x, or 6.8x and 15.0x with a faster software multiply.
- These are cycle counts from simulation, and nothing has been synthesised yet. The language model does not fit in 64 KB, so its weights are swapped in between jobs and this time is not counted.

All the numbers are in [`tables.md`](benchmarks/results/figures/tables.md).

## What is inside

| Unit | What it does | Address | Cost |
|---|---|---|---|
| Processor | RV32I with the Zmmul multiply instructions | - | 1 cycle per instruction, 3 for a bus access (4 to the sorter) |
| Matrix unit | 4xK by Kx4 product on a 4x4 systolic array, K up to 256 | `0x1000_0000` | K + 7 cycles |
| Matrix memory | Holds the operands, 256 bits read per cycle | `0x4000_0000` | 1 cycle per store |
| DMA | Copies words between any two addresses while the processor waits | `0x2000_0000` | 2 to 6 cycles per word |
| Sorter | Merge sort inside the data memory, unsigned | `0x3000_0000` | about 5.4 N log2 N cycles |
| Searcher | Binary search in its own table of 8,192 signed words | `0x5000_0000` | about log2 N + 2 cycles |

The processor supports all of RV32I except `FENCE`, `ECALL` and `EBREAK`, along with `MUL`, `MULH`, `MULHSU` and `MULHU`. The top module is [`cpu_top_wb`](hardware/src/core/cpu_top_wb.v).

## Quick start

Install Icarus Verilog (`brew install icarus-verilog`, `sudo apt install iverilog` or `sudo pacman -S iverilog`), then run every test bench from the repository root:

```bash
make all
```

It stops at the first failure, and ends with `All stage testbenches passed.` if everything is fine. The `$readmemh` warnings about "Not enough words" are expected.

| Command | What it runs |
|---|---|
| `make run` | A demo program and one matrix product on the full SoC |
| `make soc` | All accelerators and the DMA on the full SoC, alone and together |
| `make bus` | The bus, the DMA and each accelerator on their own |
| `make stage` | Each part of the processor on its own |
| `make clean` | Removes the build files and waveforms |

`make run` writes its waveform to `cpu_top_wb.vcd`, which opens in [GTKWave](https://gtkwave.github.io/gtkwave/) or [Surfer](https://surfer-project.org/):

```bash
surfer cpu_top_wb.vcd
```

To run your own program, build it with `-march=rv32i_zmmul -mabi=ilp32`, convert it to a hex file and pass it to `inst_mem` through its `PROG_FILE` parameter.

## Benchmarks

These need `riscv64-unknown-elf-gcc` and Python 3.11 with NumPy, along with Matplotlib for the figures and [Spike](https://github.com/riscv-software-src/riscv-isa-sim) for the random programs. Every output is compared bit for bit with a Python model before its cycles are kept.

```bash
cd benchmarks
python llm/fetch.py            # downloads the stories260K weights
python run.py --smoke          # smallest size of everything
python run.py                  # full run, skips whatever is already in results/
python ablation/old_mac.py     # first matrix unit vs the current one
python ablation/fastmul.py     # faster software multiply
python fuzz/cpu.py             # random programs against Spike
python fuzz/soc.py             # random accelerator jobs
python figures.py              # figures and tables, also those of the report
```

The number formats of the two workloads are described in [`robot/FORMATS.md`](benchmarks/robot/FORMATS.md) and [`llm/FORMATS.md`](benchmarks/llm/FORMATS.md).

## Verification

- All 37 official RISC-V tests for the supported RV32I instructions pass. See the [results](documentation/riscv-tests/VERIFICATION.md) and [how to repeat them](documentation/riscv-tests/REPRODUCING.md).
- 104,200 random programs (146 million instructions) match Spike.
- 23,200 random accelerator programs (23 million result words) match Python.

## Repository layout

```
hardware/src/core/      processor, memories and the top module
hardware/src/bus/       Wishbone bus, accelerators and DMA
hardware/test_bench/    test benches: full SoC, bus/ and stage/
benchmarks/             workloads, measurements and random tests
documentation/          hardware and signal references, official test results
latex/                  the report and its sources
```

## Known issues

- **Data memory is smaller than its address range.** Everything below `0x0001_0000` goes to the data memory, but by default it holds only 4,097 words. Stores above that are dropped and loads read `x` in simulation, so raise `MEM_SIZE` if you need more.
- **`0x1c0` is reserved.** A store there does not reach the memory, and any nonzero value ends the simulation, as the official tests report their result this way.
- **No traps.** Unsupported instructions, including `DIV` and `REM`, are not detected and run as something else. Bus errors do not stop the program either.

## License

[MIT](LICENSE)
