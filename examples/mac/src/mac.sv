// Signed 16x16 multiply-accumulate with a 40-bit accumulator. The product is registered, so a
// result shows up in acc two clock edges after its operands are accepted.
// clear travels with the operands: it starts a new sum from that product.
module mac (
    input  logic               clk,
    input  logic               reset_n,
    input  logic               valid,
    input  logic               clear,
    input  logic signed [15:0] a,
    input  logic signed [15:0] b,
    output logic signed [39:0] acc
);

    logic signed [31:0] product;
    logic               product_valid;
    logic               product_clear;

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            product       <= '0;
            product_valid <= 1'b0;
            product_clear <= 1'b0;
            acc           <= '0;
        end else begin
            product_valid <= valid;
            if (valid) begin
                product       <= a * b;
                product_clear <= clear;
            end
            if (product_valid) acc <= (product_clear ? 40'sd0 : acc) + 40'(product);
        end
    end

endmodule
