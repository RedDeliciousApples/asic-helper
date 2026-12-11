// 8-bit up counter with enable and synchronous clear.
module counter (
    input  logic       clk,
    input  logic       reset_n,
    input  logic       clear,
    input  logic       enable,
    output logic [7:0] count
);

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n)    count <= 8'd0;
        else if (clear)  count <= 8'd0;
        else if (enable) count <= count + 8'd1;
    end

endmodule
