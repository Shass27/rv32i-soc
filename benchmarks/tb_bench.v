`timescale 1ns/1ps
// Generic benchmark bench: +c code hex, +d data hex, +o output dump, +os/+oe word range, +max cycle limit
module tb_bench;
    reg clk = 1'b0, reset = 1'b1;
    always #5 clk = ~clk;

    cpu_top_wb u_dut (.clk(clk), .reset(reset), .debug_pc());
    defparam u_dut.u_mem.MEM_SIZE = 16384;     // full 64 KB local range

    reg [8*256-1:0] fc, fd, fo;
    integer os, oe, max, i;
    integer cyc = 0, bus = 0, dma = 0, mac = 0, srt = 0, sch = 0;

    initial begin
        if (!$value$plusargs("c=%s", fc) || !$value$plusargs("d=%s", fd) || !$value$plusargs("o=%s", fo) ||
            !$value$plusargs("os=%d", os) || !$value$plusargs("oe=%d", oe) || !$value$plusargs("max=%d", max)) begin
            $display("ERROR missing plusarg"); $finish;
        end
        #1;                                    // after the memories' own $readmemh
        for (i = 0; i < 4097; i = i + 1) u_dut.u_imem.mem[i] = 32'h0000006f;
        $readmemh(fc, u_dut.u_imem.mem);
        $readmemh(fd, u_dut.u_mem.memory);
        repeat (3) @(negedge clk);
        reset = 1'b0;
    end

    // cycle, bus-stall, DMA and accelerator-busy counts are printed at each marker store to 0xFFF0
    always @(posedge clk) if (!reset) begin
        cyc <= cyc + 1;
        if (u_dut.dma_busy)                 dma <= dma + 1;
        else if (u_dut.stall)               bus <= bus + 1;
        if (u_dut.u_mac.busy)               mac <= mac + 1;
        if (u_dut.u_sort.busy)              srt <= srt + 1;
        if (u_dut.u_search.busy_reg)        sch <= sch + 1;
        if (u_dut.MemWrite && !u_dut.stall && u_dut.ALU_result == 32'hFFF0) begin
            $display("M %0d %0d %0d %0d %0d %0d %0d", u_dut.rs2_data, cyc, bus, dma, mac, srt, sch);
            if (u_dut.rs2_data == 32'hFFFF) begin
                $writememh(fo, u_dut.u_mem.memory, os, oe);
                $finish;
            end
        end
        if (^u_dut.instr === 1'bx) begin $display("ERROR x instruction at pc=%h", u_dut.pc); $finish; end
        if (cyc > max) begin $display("ERROR cycle limit at pc=%h", u_dut.pc); $finish; end
    end
endmodule
