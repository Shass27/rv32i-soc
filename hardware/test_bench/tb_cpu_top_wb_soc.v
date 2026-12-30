`timescale 1ns/1ps
`include "wb_defs.vh"

// Full-SoC bench: the CPU drives MAC, SORT, SEARCH and DMA from assembled programs, alone and together.
module tb_cpu_top_wb_soc;

    reg clk = 1'b0, reset = 1'b1;
    always #5 clk = ~clk;

    cpu_top_wb u_dut (.clk(clk), .reset(reset), .debug_pc());

    `include "rv32i_asm.vh"

    // local buffers (byte addresses), clear of TOHOST at 0x1c0
    localparam [31:0] BUF_A = 32'h0400, BUF_B = 32'h0800, BUF_C = 32'h0C00, BUF_D = 32'h1000;
    localparam [31:0] UNMAPPED = 32'h6000_0000;
    localparam [31:0] MAT_B = `WB_MAT_BASE + 32'h1000;   // B region: 4*K_MAX words in

    integer checks = 0, errors = 0;
    integer asm_pc, done_pc, i, r, c, k, t, seed;
    integer dma_cycles, sort_starts;
    reg [31:0] gold [0:255];
    reg [31:0] tmp;
    reg signed [63:0] acc;

    // cycles the DMA holds the CPU, and cycles the sorter sees START
    always @(posedge clk) if (!reset) begin
        if (u_dut.dma_busy)     dma_cycles  = dma_cycles + 1;
        if (u_dut.u_sort.start) sort_starts = sort_starts + 1;
    end

    task check (input [8*40-1:0] label, input [31:0] got, input [31:0] exp);
        begin
            checks = checks + 1;
            if (got !== exp) begin
                errors = errors + 1;
                $display("FAIL: %0s got=%08h exp=%08h", label, got, exp);
            end
        end
    endtask

    function [31:0] ram (input [31:0] addr); ram = u_dut.u_mem.memory[addr >> 2]; endfunction
    function [31:0] xreg (input [4:0] n);    xreg = u_dut.u_regfile.registers[n]; endfunction

    // ---- tiny assembler layer (x1, x2, x3, x4 are scratch) ----
    task emit (input [31:0] word);
        begin u_dut.u_imem.mem[asm_pc >> 2] = word; asm_pc = asm_pc + 4; end
    endtask

    task li (input [4:0] rd, input [31:0] v);
        reg [31:0] hi;
        begin
            hi = v + 32'h800;                    // round up when the low 12 bits are negative
            emit(LUI(rd, hi[31:12]));
            emit(ADDI(rd, rd, v[11:0]));
        end
    endtask

    task store (input [31:0] addr, input [31:0] v); begin li(x1, addr); li(x2, v); emit(SW(x1, x2, 0)); end endtask
    task load  (input [4:0] rd, input [31:0] addr); begin li(x1, addr); emit(LW(rd, x1, 0)); end endtask

    task poll (input [31:0] addr, input [11:0] mask);
        begin
            li(x1, addr);
            emit(LW(x3, x1, 0));
            emit(ANDI(x4, x3, mask));
            emit(BEQ(x4, x0, -8));
        end
    endtask

    task dma (input [31:0] src, input [31:0] dst, input [31:0] len);
        begin
            store(`WB_DMA_SRC, src); store(`WB_DMA_DST, dst);
            store(`WB_DMA_LEN, len); store(`WB_DMA_CTRL, 1);
        end
    endtask

    task prog;                                   // hold reset and start assembling at 0
        begin @(negedge clk); reset = 1'b1; asm_pc = 0; dma_cycles = 0; sort_starts = 0; end
    endtask

    task run (input [8*40-1:0] name, input integer max);
        begin
            done_pc = asm_pc;
            emit(JAL(x0, 0));                    // park
            repeat (2) @(negedge clk);
            reset = 1'b0;
            for (t = 0; t < max && u_dut.pc !== done_pc; t = t + 1) @(negedge clk);
            repeat (2) @(negedge clk);
            check(name, u_dut.pc, done_pc);      // timeout or runaway shows up here
        end
    endtask

    // ---- MAC: C = A(4xK) * B(Kx4), window filled by the CPU or by the DMA ----
    task test_mac (input use_dma, input integer kk);
        begin
            prog;
            for (i = 0; i < 4*kk; i = i + 1) begin
                u_dut.u_mem.memory[(BUF_A >> 2) + i] = $random(seed);
                u_dut.u_mem.memory[(BUF_B >> 2) + i] = $random(seed);
            end
            for (r = 0; r < 4; r = r + 1)        // A row pitch is K_MAX = 256 words
                if (use_dma) dma(BUF_A + 4*kk*r, `WB_MAT_BASE + 1024*r, kk);
                else for (k = 0; k < kk; k = k + 1) begin
                    load(x5, BUF_A + 4*(kk*r + k));
                    li(x6, `WB_MAT_BASE + 1024*r + 4*k); emit(SW(x6, x5, 0));
                end
            if (use_dma) dma(BUF_B, MAT_B, 4*kk);
            else for (k = 0; k < 4*kk; k = k + 1) begin
                load(x5, BUF_B + 4*k);
                li(x6, MAT_B + 4*k); emit(SW(x6, x5, 0));
            end
            store(`WB_MAC_DATA_BASE, `WB_MAT_BASE);
            store(`WB_MAC_K, kk);
            store(`WB_MAC_CTRL, 1);
            poll(`WB_MAC_STATUS, 2);
            dma(`WB_MAC_BASE, BUF_C, 32);
            load(x20, `WB_DMA_STATUS);
            run("mac: parked", 20000);
            check("mac: dma status", xreg(20), 32'h2);
            // 2 cycles/word into the window, 4 cycles/word for the 32 result words
            check("mac: dma cycles", dma_cycles, use_dma ? 2*8*kk + 4*32 : 4*32);
            for (r = 0; r < 4; r = r + 1)
                for (c = 0; c < 4; c = c + 1) begin
                    acc = 0;
                    for (k = 0; k < kk; k = k + 1)
                        acc = acc + $signed(ram(BUF_A + 4*(kk*r + k))) * $signed(ram(BUF_B + 4*(4*k + c)));
                    check("mac: C lo", ram(BUF_C + 8*(4*r + c)),     acc[31:0]);
                    check("mac: C hi", ram(BUF_C + 8*(4*r + c) + 4), acc[63:32]);
                end
        end
    endtask

    // ---- SORT: mode 0 CPU polls, 1 CPU stores throughout, 2 DMA copies meanwhile ----
    task test_sort (input integer n, input integer mode);
        begin
            prog;
            for (i = 0; i < n; i = i + 1) begin
                gold[i] = (i % 5 == 4) ? gold[i-1] : $random(seed);   // include duplicates
                u_dut.u_mem.memory[(BUF_A >> 2) + i] = gold[i];
                u_dut.u_mem.memory[(BUF_B >> 2) + i] = 32'hDEAD_BEEF;
                u_dut.u_mem.memory[(BUF_C >> 2) + i] = ~i;
            end
            for (i = 0; i < 64; i = i + 1) u_dut.u_mem.memory[(BUF_D >> 2) + i] = 0;
            for (i = 1; i < n; i = i + 1)        // insertion sort, unsigned
                for (k = i; k > 0 && gold[k-1] > gold[k]; k = k - 1) begin
                    tmp = gold[k]; gold[k] = gold[k-1]; gold[k-1] = tmp;
                end
            store(`WB_SORT_SRC, BUF_A); store(`WB_SORT_DST, BUF_B);
            store(`WB_SORT_LEN, n);     store(`WB_SORT_CTRL, 1);
            if (mode == 1) begin                 // 64 back-to-back stores, then store-and-poll until DONE
                li(x7, BUF_D);
                for (i = 0; i < 64; i = i + 1) emit(SW(x7, x7, 4*i));
                li(x1, `WB_SORT_STATUS);
                for (i = 0; i < 8; i = i + 1) emit(SW(x7, x7, 4*i));
                emit(LW(x3, x1, 0));
                emit(ANDI(x4, x3, 2));
                emit(BEQ(x4, x0, -40));
            end else begin
                if (mode == 2) dma(BUF_C, BUF_D, n);
                poll(`WB_SORT_STATUS, 2);
            end
            run("sort: parked", 60000);
            for (i = 0; i < n; i = i + 1) check("sort: dst", ram(BUF_B + 4*i), gold[i]);
            check("sort: one start pulse", sort_starts, 1);
            if (mode == 1) for (i = 0; i < 64; i = i + 1) check("sort: cpu store kept", ram(BUF_D + 4*i), BUF_D);
            if (mode == 2) for (i = 0; i < n; i = i + 1)  check("sort: dma copy kept", ram(BUF_D + 4*i), ~i);
        end
    endtask

    // ---- SEARCH over [-8 -3 2 7 12 19 25], loaded by the CPU or by the DMA ----
    task test_search (input use_dma, input [31:0] len, input [31:0] key, input [31:0] exp_res, input [31:0] exp_st);
        begin
            prog;
            gold[0] = -8; gold[1] = -3; gold[2] = 2; gold[3] = 7; gold[4] = 12; gold[5] = 19; gold[6] = 25;
            for (i = 0; i < 7; i = i + 1) u_dut.u_mem.memory[(BUF_A >> 2) + i] = gold[i];
            if (use_dma) dma(BUF_A, `WB_SEARCH_BASE, 7);
            else for (i = 0; i < 7; i = i + 1) store(`WB_SEARCH_BASE + 4*i, gold[i]);
            store(`WB_SEARCH_LEN, len);
            store(`WB_SEARCH_KEY, key);
            store(`WB_SEARCH_CTRL, 1);
            poll(`WB_SEARCH_STATUS, 2);
            load(x20, `WB_SEARCH_STATUS);
            load(x21, `WB_SEARCH_RESULT);
            load(x22, `WB_SEARCH_COMPS);
            run("search: parked", 4000);
            check("search: status", xreg(20), exp_st);
            check("search: result", xreg(21), exp_res);
            check("search: compares", xreg(22) != 0, len != 0 && len <= 8192);
            if (use_dma) check("search: dma cycles", dma_cycles, 4*7);
        end
    endtask

    // ---- one DMA copy: status, words left, cycles held ----
    task test_dma (input [31:0] src, input [31:0] dst, input integer n, input [31:0] exp_st, input [31:0] exp_left, input integer exp_cyc);
        begin
            prog;
            for (i = 0; i < n; i = i + 1) begin
                u_dut.u_mem.memory[(BUF_A >> 2) + i] = 32'hA500_0000 + i;
                u_dut.u_search.array_mem[i]          = 32'h5A00_0000 + i;
            end
            dma(src, dst, n);
            load(x20, `WB_DMA_STATUS);
            load(x21, `WB_DMA_LEN);
            run("dma: parked", 4000);
            check("dma: status", xreg(20), exp_st);
            check("dma: words left", xreg(21), exp_left);
            check("dma: cycles", dma_cycles, exp_cyc);
        end
    endtask

    initial begin
        $dumpfile("cpu_top_wb_soc.vcd");
        $dumpvars(0, clk, reset,
                  u_dut.debug_pc,
                  u_dut.instr, u_dut.stall, u_dut.io_sel, u_dut.mat_sel,
                  u_dut.m_cyc, u_dut.m_stb, u_dut.m_we, u_dut.m_adr, u_dut.m_dat,
                  u_dut.ic_dat, u_dut.ic_ack, u_dut.ic_err,
                  u_dut.dma_busy, u_dut.b_we, u_dut.b_addr, u_dut.b_wdat, u_dut.b_rdat,
                  u_dut.u_mac.busy, u_dut.u_sort.busy, u_dut.u_search.busy_reg);
        #1 seed = 32'd2026;

        test_mac(0, 4);  test_mac(0, 9);
        test_mac(1, 4);  test_mac(1, 33);  test_mac(1, 64);

        for (r = 0; r < 3; r = r + 1) begin
            test_sort(1, r); test_sort(8, r); test_sort(13, r); test_sort(64, r);
        end

        test_search(0, 7,    12, 4, 32'h6);
        test_search(1, 7,    12, 4, 32'h6);
        test_search(1, 7,    -8, 0, 32'h6);
        test_search(1, 7,    25, 6, 32'h6);
        test_search(1, 7,    13, 32'hFFFF_FFFF, 32'h2);
        test_search(1, 0,    12, 32'hFFFF_FFFF, 32'h2);
        test_search(1, 8193, 12, 32'hFFFF_FFFF, 32'hA);

        test_dma(BUF_A, BUF_B, 16, 32'h2, 0, 32);                                     // local -> local
        for (i = 0; i < 16; i = i + 1) check("dma: l2l data", ram(BUF_B + 4*i), 32'hA500_0000 + i);
        test_dma(BUF_A, `WB_SEARCH_BASE + 32'h100, 16, 32'h2, 0, 64);                 // local -> bus
        for (i = 0; i < 16; i = i + 1) check("dma: l2b data", u_dut.u_search.array_mem[64+i], 32'hA500_0000 + i);
        test_dma(`WB_SEARCH_BASE, BUF_B, 16, 32'h2, 0, 64);                           // bus -> local
        for (i = 0; i < 16; i = i + 1) check("dma: b2l data", ram(BUF_B + 4*i), 32'h5A00_0000 + i);
        test_dma(`WB_SEARCH_BASE, `WB_SEARCH_BASE + 32'h200, 16, 32'h2, 0, 96);       // bus -> bus
        for (i = 0; i < 16; i = i + 1) check("dma: b2b data", u_dut.u_search.array_mem[128+i], 32'h5A00_0000 + i);
        test_dma(BUF_A, UNMAPPED, 4, 32'h6, 4, 4);                                    // unmapped destination
        test_dma(BUF_A, `WB_MAT_BASE + 32'h2000, 4, 32'h6, 4, 4);                     // first byte past the window
        test_dma(`WB_MAT_BASE, BUF_B, 4, 32'h6, 4, 3);                                // window is write-only

        // unmapped CPU access terminates instead of hanging
        prog; store(UNMAPPED, 1); load(x20, UNMAPPED); run("cpu: unmapped access", 200);
        check("cpu: unmapped reads 0", xreg(20), 0);

        // JALR drops bit 0 of the target
        prog; emit(ADDI(x1, x0, 17)); emit(JALR(x5, x1, 0));
        for (i = 0; i < 2; i = i + 1) emit(JAL(x0, 0));
        run("cpu: jalr odd target", 50);
        check("cpu: jalr link", xreg(5), 8);

        if (errors == 0) $display("PASS: all checks passed (%0d)", checks);
        else             $display("FAIL: %0d of %0d check(s) failed", errors, checks);
        $finish;
    end

    initial begin #20_000_000; $display("FAIL: bench timed out"); $finish; end

endmodule
