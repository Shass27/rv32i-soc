`timescale 1ns / 1ps

module reg_file_tb;

    reg clk;
    reg reset;
    reg RegWrite;
    reg [4:0] ReadReg1, ReadReg2, WriteReg;
    reg [31:0] WriteData;

    wire [31:0] ReadData1, ReadData2;

    // Instantiate DUT
    reg_file uut (
        .clk(clk),
        .reset(reset),
        .RegWrite(RegWrite),
        .ReadReg1(ReadReg1),
        .ReadReg2(ReadReg2),
        .WriteReg(WriteReg),
        .WriteData(WriteData),
        .ReadData1(ReadData1),
        .ReadData2(ReadData2)
    );

    // Clock generation
    always #5 clk = ~clk;

    integer errors = 0;

    // read both ports and compare
    task check(input [8*16-1:0] label, input [4:0] r1, input [4:0] r2, input [31:0] e1, input [31:0] e2);
        begin
            ReadReg1 = r1;
            ReadReg2 = r2;
            #1;
            if (ReadData1 !== e1 || ReadData2 !== e2) begin
                $display("FAIL: %0s got %h %h, expected %h %h", label, ReadData1, ReadData2, e1, e2);
                errors = errors + 1;
            end else
                $display("PASS: %0s", label);
        end
    endtask

    // drive one write cycle between negedges
    task write(input we, input [4:0] r, input [31:0] data);
        begin
            @(negedge clk);
            RegWrite = we;
            WriteReg = r;
            WriteData = data;
            @(negedge clk);
            RegWrite = 0;
        end
    endtask

    initial begin
        clk = 0;
        reset = 1;
        RegWrite = 0;
        ReadReg1 = 0;
        ReadReg2 = 0;
        WriteReg = 0;
        WriteData = 0;

        @(negedge clk);
        reset = 0;
        check("after reset", 5, 10, 32'h0, 32'h0);

        write(1, 5, 32'h12345678);
        check("write x5", 5, 0, 32'h12345678, 32'h0);

        write(1, 10, 32'hABCDEF01);
        check("dual read", 5, 10, 32'h12345678, 32'hABCDEF01);

        write(1, 0, 32'hFFFFFFFF);
        check("x0 stays 0", 0, 0, 32'h0, 32'h0);

        write(0, 5, 32'hDEADBEEF);
        check("RegWrite=0 holds", 5, 10, 32'h12345678, 32'hABCDEF01);

        reset = 1;
        @(negedge clk);
        reset = 0;
        check("reset clears", 5, 10, 32'h0, 32'h0);

        $display("FAIL: %0d", errors);
        $finish;
    end

endmodule
