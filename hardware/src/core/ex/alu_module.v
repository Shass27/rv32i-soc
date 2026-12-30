
module alu_module(input [31:0] A,input [31:0] B,input [3:0] ALUControl,input [31:0] pc,output reg [31:0] ALU_result);


localparam ADD = 4'b0000;
localparam SUB = 4'b0001;
localparam AND  = 4'b0010;
localparam OR   = 4'b0011;
localparam XOR  = 4'b0100;
localparam SLL  = 4'b0101;
localparam SRL  = 4'b0110;
localparam SRA  = 4'b0111;
localparam SLT  = 4'b1000;
localparam SLTU = 4'b1001;
 localparam AUIPC_OP = 4'b1010;
localparam MUL    = 4'b1011;
localparam MULH   = 4'b1100;
localparam MULHSU = 4'b1101;
localparam MULHU  = 4'b1110;
// One 33x33 signed multiplier; the extra bit selects signed or unsigned per operand
wire a_sign = A[31] & (ALUControl != MULHU);
wire b_sign = B[31] & (ALUControl == MULH);
wire signed [65:0] product = $signed({a_sign, A}) * $signed({b_sign, B});
always @(*)
begin
case(ALUControl)
       ADD:
        ALU_result=A+B;
    
       SUB:
          ALU_result=A-B;
    
        AND:
            ALU_result = A & B;

        OR:
            ALU_result = A | B;

        XOR:
            ALU_result = A ^ B;

        SLL:
            ALU_result = A << B[4:0];

        SRL:
            ALU_result = A >> B[4:0];

        SRA:
            ALU_result = $signed(A) >>> B[4:0];

        SLT:
            ALU_result = ($signed(A) < $signed(B)) ? 32'd1 : 32'd0;

        SLTU:
            ALU_result = (A < B) ? 32'd1 : 32'd0;
        AUIPC_OP:
            ALU_result = pc + B;
        MUL:
            ALU_result = product[31:0];
        MULH, MULHSU, MULHU:
            ALU_result = product[63:32];
 default:
    ALU_result=32'b0;
endcase
    
end
endmodule
