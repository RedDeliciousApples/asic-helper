// Checks scorer against a simple model. It allows up to 16 extra cycles before busy and done.
`timescale 1ns / 1ps
module scorer_tb;
    logic clk = 0, reset_n = 0;
    always #5 clk = ~clk;

    logic        cfg_write = 0, start = 0, in_valid = 0, busy, done;
    logic [2:0]  cfg_profile = 0, start_profile = 0;
    logic [15:0] cfg_gain = 0, in_sample = 0;
    logic [31:0] cfg_limit = 0, start_length = 0, alarms;
    logic [47:0] total;

    scorer dut (.*);

    logic [15:0] gains  [8];
    logic [31:0] limits [8];
    int          done_count = 0;
    always @(posedge clk) if (reset_n && done) done_count++;

    task automatic fail(input string what);
        $display("FAIL: %s", what);
        $fatal(1);
    endtask

    task automatic configure(input int profile, input logic [15:0] gain, input logic [31:0] limit);
        gains[profile] = gain;
        limits[profile] = limit;
        cfg_write = 1; cfg_profile = 3'(profile); cfg_gain = gain; cfg_limit = limit;
        @(negedge clk);
        cfg_write = 0; cfg_gain = 16'($urandom); cfg_limit = $urandom;
    endtask

    task automatic measure(input int profile, input int length, input bit gaps, input bit all_ones);
        logic [47:0] want_total = 0;
        logic [31:0] want_alarms = 0, points;
        int waited = 0, done_before = done_count;

        start = 1; start_profile = 3'(profile); start_length = length;
        @(negedge clk);
        start = 0; start_profile = 3'($urandom); start_length = $urandom;
        while (!busy) begin
            @(negedge clk);
            if (++waited > 16) fail("busy didn't go high after start");
        end

        for (int i = 0; i < length; i++) begin
            while (gaps && $urandom_range(2) == 0) begin
                in_valid = 0; in_sample = 16'($urandom);
                @(negedge clk);
            end
            in_valid = 1; in_sample = all_ones ? 16'hFFFF : 16'($urandom);
            points = 32'(in_sample) * 32'(gains[profile]);
            want_total += (i == length - 1) ? 48'(points) * 2 : 48'(points);
            if (points > limits[profile]) want_alarms++;
            if (done_count != done_before) fail("done came before the last sample");
            @(negedge clk);
        end
        in_valid = 0; in_sample = 16'($urandom);

        waited = 0;
        while (!done) begin
            @(negedge clk);
            if (++waited > 16) fail("done didn't go high after the last sample");
        end
        if (total !== want_total) fail($sformatf("total is %0d instead of %0d", total, want_total));
        if (alarms !== want_alarms) fail($sformatf("alarms is %0d instead of %0d", alarms, want_alarms));
        waited = 0;
        while (busy) begin
            @(negedge clk);
            if (++waited > 16) fail("busy stayed high after done");
        end
        repeat ($urandom_range(4, 1)) @(negedge clk);
        if (done_count != done_before + 1) fail("done was high for more than one cycle");
        if (total !== want_total || alarms !== want_alarms) fail("the result didn't stay");
    endtask

    initial begin
        repeat (3) @(negedge clk);
        reset_n = 1;
        @(negedge clk);
        for (int p = 0; p < 8; p++) configure(p, 16'($urandom), $urandom);
        configure(0, 16'hFFFF, 32'hFFFE_0000);
        configure(1, 16'd0, 32'd0);
        measure(0, 1, 0, 1);
        measure(0, 300, 0, 1);
        measure(1, 5, 1, 0);
        for (int i = 0; i < 400; i++) begin
            if ($urandom_range(3) == 0) configure($urandom_range(7), 16'($urandom), $urandom);
            measure($urandom_range(7), $urandom_range(40, 1), $urandom_range(1) == 1, 0);
        end
        $display("PASS");
        $finish;
    end
endmodule
