// UART transmitter: 8 data bits, no parity, 1 stop bit, least significant bit first.
// A byte is accepted on any clock edge where valid and ready are both high.
module uart_tx #(
    parameter int CLKS_PER_BIT = 434  // 50 MHz / 115200 baud
) (
    input  logic       clk,
    input  logic       reset_n,
    input  logic       valid,
    input  logic [7:0] data,
    output logic       ready,
    output logic       tx
);

    localparam int TIMER_WIDTH = $clog2(CLKS_PER_BIT);
    localparam logic [TIMER_WIDTH-1:0] LAST_TICK = TIMER_WIDTH'(CLKS_PER_BIT - 1);

    typedef enum logic [1:0] {IDLE, START, DATA, STOP} state_t;

    state_t                 state;
    logic [TIMER_WIDTH-1:0] timer;
    logic [2:0]             bit_index;
    logic [7:0]             shift;
    logic                   bit_done;

    assign ready    = (state == IDLE);
    assign bit_done = (timer == LAST_TICK);

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state     <= IDLE;
            timer     <= '0;
            bit_index <= 3'd0;
            shift     <= 8'd0;
            tx        <= 1'b1;
        end else begin
            timer <= (state == IDLE || bit_done) ? '0 : timer + 1'b1;

            case (state)
                IDLE: if (valid) begin
                    shift <= data;
                    tx    <= 1'b0;
                    state <= START;
                end
                START: if (bit_done) begin
                    tx        <= shift[0];
                    bit_index <= 3'd0;
                    state     <= DATA;
                end
                DATA: if (bit_done) begin
                    if (bit_index == 3'd7) begin
                        tx    <= 1'b1;
                        state <= STOP;
                    end else begin
                        tx        <= shift[1];
                        shift     <= shift >> 1;
                        bit_index <= bit_index + 3'd1;
                    end
                end
                STOP: if (bit_done) state <= IDLE;
            endcase
        end
    end

endmodule
