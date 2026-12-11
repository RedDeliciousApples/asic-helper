`timescale 1ns / 1ps
// Holds one burst between its read and its write. It's always emptied before the next burst
// and a burst never exceeds its depth, so the pointers never wrap, and it doesn't need the
// full and empty flags of a normal FIFO. The memory has no reset, because a word is only
// ever read after being written.

module dma_fifo #(
    parameter int DEPTH = 16
) (
    input  logic        clk,
    input  logic        reset_n,
    input  logic        clear,

    input  logic        push,
    input  logic [31:0] push_data,

    input  logic        pop,
    output logic [31:0] pop_data
);

    logic [31:0] memory [0:DEPTH-1];
    logic [3:0]  write_index;
    logic [3:0]  read_index;

    assign pop_data = memory[read_index];

    always_ff @(posedge clk) begin
        if (push) begin
            memory[write_index] <= push_data;
        end
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            write_index <= 4'd0;
            read_index  <= 4'd0;
        end else if (clear) begin
            write_index <= 4'd0;
            read_index  <= 4'd0;
        end else begin
            if (push) write_index <= write_index + 4'd1;
            if (pop)  read_index  <= read_index + 4'd1;
        end
    end

endmodule
