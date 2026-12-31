# Hardware Reference

How to use each unit from software: addresses, registers, sequence and timing. For the signals and state machines behind them see the [signal reference](RV32I_Processor_Control_Signals.md), and for measured cycles [`tables.md`](../benchmarks/results/figures/tables.md).

Timing is given from the RTL unless it says *simulated*.

## Address map

| Range | Unit | Processor access |
|---|---|---|
| `0x0000_0000`-`0x0000_FFFF` | Data memory (`data_memory`), 4,097 words by default | 1 cycle |
| `0x1000_0000`-`0x1000_FFFF` | [Matrix unit](#matrix-unit) (`wb_mac_accel`) | 3 cycles |
| `0x2000_0000`-`0x2000_FFFF` | [DMA](#dma) (`wb_dma`) | 3 cycles |
| `0x3000_0000`-`0x3000_FFFF` | [Sorter](#sorter) (`wb_sort`) | 4 cycles, as its `ACK` is registered |
| `0x4000_0000`-`0x4000_1FFF` | [Matrix memory](#matrix-memory) (`matrix_mem`), 8 KB, write-only | 1 cycle |
| `0x5000_0000`-`0x5000_FFFF` | [Searcher](#searcher) (`wb_search_accel`) | 3 cycles |
| everything else | Error slave (`wb_err`), always answers `ERR` and reads 0 | 3 cycles |

- The data memory and the matrix memory are connected directly to the processor. Everything else goes over the bus, and the processor waits until the access is complete.
- The bus is Wishbone Classic, non-pipelined and 32 bits wide. There is no `SEL`, so `SB` and `SH` to a bus address write a full word.
- Bus errors are not trapped. `wb_err_flag` can only be observed in the waveform.
- `wb_interconnect` also has a slot for a 1 KB `wb_ram` at address 0. It is unused in the SoC, as the data memory covers this range.

**Sharing.** The DMA is a slave for its registers and also a second bus master. While it copies, it owns the bus and port B of the data memory, and the processor is frozen. The sorter uses port B as well, so it pauses during a DMA copy and for one cycle on each processor store to the data memory. No write is lost in either case.

## Matrix memory

Holds the operands of the matrix unit, laid out like C arrays:

| Array | Address |
|---|---|
| `int32_t A[4][256]` | `0x4000_0000` |
| `int32_t B[256][4]` | `0x4000_1000` |

Only the first `K` columns of A and `K` rows of B are used. Fill it with `SW` or with the DMA. It is write-only: loads read 0, `SB` and `SH` are ignored, and using it as a DMA source gives a bus error. Do not write to it while the matrix unit is busy.

## Matrix unit

[`wb_mac_accel.v`](../hardware/src/bus/wb_mac_accel.v) computes `C = A(4xK) * B(Kx4)` on a 4x4 output-stationary systolic array, with signed 32-bit inputs and signed 64-bit results. Larger matrices have to be split into blocks in software.

| Address | Name | Access | Description |
|---|---|---|---|
| `0x1000_0000`-`0x1000_007C` | `C[r][c]` | R | Word `2*(4r+c)` is the low half, the next word the high half |
| `0x1000_8000` | `DATA_BASE` | R/W | Address of the operands, set to `0x4000_0000`. The low 5 bits are forced to 0 |
| `0x1000_8004` | `K` | R/W | Inner size, 1 to 256. Larger values become 256 |
| `0x1000_8008` | `CTRL` | W | bit 0 `START` (ignored if `K` is 0), bit 1 `CLEAR_RESULTS` (zeroes `C`, clears `DONE`). Reads 0 |
| `0x1000_800C` | `STATUS` | R/W1C | bit 0 `BUSY`, bit 1 `DONE` (write 1 to clear, also while busy) |

**Sequence:** fill A and B → `DATA_BASE` → `K` → `CTRL = 1` → poll `DONE` → read `C` → `STATUS = 2`.

- Writes to `DATA_BASE`, `K` and `CTRL` are ignored while busy. Other offsets read 0.
- `C` is cleared at every `START`, so results do not add up over several runs.
- The processor keeps running in the meantime.

**Timing:** one cycle to clear the array and `K + 6` to run, so `K + 7` in total. `tb_wb_mac_accel` checks this count. `MEM_LAT = 1` (registered memory read) and `MULT_PIPE = 1` (registered product) add one cycle each and are off by default.

## Sorter

[`wb_sort.v`](../hardware/src/bus/wb_sort.v) sorts words in the data memory into ascending order with a bottom-up merge sort. The comparison is **unsigned**.

| Address | Name | Access | Description |
|---|---|---|---|
| `0x3000_0000` | `SRC` | R/W | Address of the data, **overwritten** during the sort |
| `0x3000_0004` | `DST` | R/W | Address of a second buffer, which always receives the result |
| `0x3000_0008` | `LEN` | R/W | Number of words. 0 finishes at once, 1 only copies |
| `0x3000_000C` | `CTRL` | W | bit 0 `START`, lost if the sorter is busy |
| `0x3000_0010` | `STATUS` | R | bit 0 `BUSY`, bit 1 `DONE` |

**Sequence:** `SRC` → `DST` → `LEN` → `CTRL = 1` → poll `DONE` → read the result from `DST`.

- Both buffers must be below `0x0001_0000`, inside the data memory and must not overlap.
- `DONE` cannot be cleared by writing to it. It stays set until the next `START`.
- The registers are not protected while busy, so do not change them during a sort.
- The processor keeps running, and may store anywhere in the data memory except the two buffers.
- The registers repeat every 64 bytes.

**Timing:** N words need `p = ceil(log2 N)` passes. A word takes 5 cycles per pass while both runs have data and 4 once one of them is empty, i.e. about `5.4 * N * p` cycles for random data. If `p` is even, the result has to be copied to `DST` for another `3N`.

*Simulated*, from `START` to `DONE` without the bus accesses of a program:

| N | Passes | Random data | Reversed data |
|---|---|--:|--:|
| 8 | 3 | 128 | 125 |
| 16 | 4 | 378 | 363 |
| 64 | 6 | 2,114 | 1,999 |
| 256 | 8 | 10,967 | 10,259 |

## Searcher

[`wb_search_accel.v`](../hardware/src/bus/wb_search_accel.v) looks for a key in a sorted table with a binary search. The table is inside the unit and holds up to 8,192 **signed** words.

| Address | Name | Access | Description |
|---|---|---|---|
| `0x5000_0000`-`0x5000_7FFC` | `ARRAY` | R/W | The table. Writes are dropped while busy |
| `0x5000_8000` | `CTRL` | W | bit 0 `START` (wins over bit 1), bit 1 `CLEAR` (clears `DONE` and `ERROR`). Reads 0 |
| `0x5000_8004` | `STATUS` | R | bit 0 `BUSY`, bit 1 `DONE`, bit 2 `FOUND`, bit 3 `ERROR` |
| `0x5000_8008` | `LEN` | R/W | Number of entries, 0 to 8,192 |
| `0x5000_800C` | `KEY` | R/W | Value to look for |
| `0x5000_8010` | `RESULT` | R | Index of the key, or `0xFFFF_FFFF` if it was not found |
| `0x5000_8014` | `COMPS` | R | Number of comparisons made |

**Sequence:** fill `ARRAY` → `LEN` → `KEY` → `CTRL = 1` → poll `DONE` → check `FOUND` → read `RESULT`. For the next key start again from `KEY`.

- The table must be in ascending signed order, which is not checked. If the key appears more than once, the first index is returned.
- `LEN` above 8,192 finishes at once with `DONE` and `ERROR` set.
- `DONE` cannot be cleared by writing to `STATUS`. Use `CLEAR`, or the next `START`.
- All register writes are ignored while busy. The processor keeps running.

**Timing:** one comparison per cycle, so about `floor(log2 N) + 2` cycles, e.g. 10 for 256 entries and 15 for 8,192. Most of a lookup goes into the bus accesses around it, so the unit pays off when a table is loaded once and searched many times.

## DMA

[`wb_dma.v`](../hardware/src/bus/wb_dma.v) copies words from any address to any address.

| Address | Name | Access | Description |
|---|---|---|---|
| `0x2000_0000` | `SRC` | R/W | Source address, goes up by 4 with each word |
| `0x2000_0004` | `DST` | R/W | Destination address, goes up by 4 with each word |
| `0x2000_0008` | `LEN` | R/W | Words left, 0 after a full copy |
| `0x2000_000C` | `CTRL` | W | bit 0 `START`, ignored if `LEN` is 0. Reads 0 |
| `0x2000_0010` | `STATUS` | R/W1C | bit 0 `BUSY`, bit 1 `DONE`, bit 2 `ERR` (write 1 to clear the last two) |

**Sequence:** `SRC` → `DST` → `LEN` → `CTRL = 1`. The processor is frozen until the copy ends, so there is nothing to poll and the store to `CTRL` behaves like a `memcpy`.

- A bus error stops the copy and sets `DONE` and `ERR`. `SRC`, `DST` and `LEN` then show the word at which it happened.
- The two lowest address bits are ignored. The registers repeat every 32 bytes.

**Timing**, in cycles per word:

| From | To | Cycles |
|---|---|--:|
| data memory | matrix memory | 2 |
| data memory | data memory | 2 |
| data memory | bus | 4 |
| bus | data memory | 4 |
| bus | bus | 6 |
