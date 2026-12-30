`timescale 1ns / 1ps
module tb_inst_mem;
    integer errors = 0;
    reg  [31:0] i_addr;
    wire [31:0] o_inst;

    inst_mem uut (
        .i_addr (i_addr),
        .o_inst (o_inst)
    );

    initial begin
        i_addr = 32'h00; #10;
        if (o_inst !== 32'h00a00093) begin $display("FAIL addr00: got %h", o_inst); errors = errors + 1; end

        i_addr = 32'h04; #10;
        if (o_inst !== 32'h00300113) begin $display("FAIL addr04: got %h", o_inst); errors = errors + 1; end

        i_addr = 32'h08; #10;
        if (o_inst !== 32'h002081B3) begin $display("FAIL addr08: got %h", o_inst); errors = errors + 1; end

        i_addr = 32'h0C; #10;
        if (o_inst !== 32'h40208233) begin $display("FAIL addr0C: got %h", o_inst); errors = errors + 1; end

        i_addr = 32'h10; #10;
        if (o_inst !== 32'h0020F2B3) begin $display("FAIL addr10: got %h", o_inst); errors = errors + 1; end

        i_addr = 32'h14; #10;
        if (o_inst !== 32'h0020E333) begin $display("FAIL addr14: got %h", o_inst); errors = errors + 1; end

        i_addr = 32'h18; #10;
        if (o_inst !== 32'h0020C3B3) begin $display("FAIL addr18: got %h", o_inst); errors = errors + 1; end

        i_addr = 32'h1C; #10;
        if (o_inst !== 32'h00211433) begin $display("FAIL addr1C: got %h", o_inst); errors = errors + 1; end

        if (errors == 0) $display("PASS: all checks passed");
        $finish;
    end
endmodule