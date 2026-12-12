// Adds up a score for a stream of samples.
//
// There are 8 profiles, each with a gain and a limit. A measurement uses one profile, and takes a given
// number of samples. Each sample scores sample * gain points. The last one counts double. A sample that
// scores more than the limit is also counted as an alarm.
module scorer (
    input  logic        clk,
    input  logic        reset_n,

    // Set up a profile. Only while not busy.
    input  logic        cfg_write,
    input  logic [2:0]  cfg_profile,
    input  logic [15:0] cfg_gain,
    input  logic [31:0] cfg_limit,

    // Start a measurement of 1 or more samples. Only while not busy.
    input  logic        start,
    input  logic [2:0]  start_profile,
    input  logic [31:0] start_length,

    // Samples can come every cycle while busy, or with gaps.
    input  logic        in_valid,
    input  logic [15:0] in_sample,

    output logic        busy,
    output logic        done,      // high for one cycle, when total and alarms are final
    output logic [47:0] total,     // these keep their value until the next start
    output logic [31:0] alarms
);

    logic [15:0] gains  [8];
    logic [31:0] limits [8];

    logic [2:0]  profile;
    logic [31:0] length;
    logic [31:0] count;

    logic        valid;
    logic [15:0] sample;

    always_ff @(posedge clk) begin
        if (cfg_write) begin
            gains[cfg_profile]  <= cfg_gain;
            limits[cfg_profile] <= cfg_limit;
        end
    end

    logic [31:0] points;
    logic        is_last;
    logic        is_alarm;

    assign points   = sample * gains[profile];
    assign is_last  = (count == length - 32'd1);
    assign is_alarm = (points > limits[profile]);

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            profile <= 3'd0;
            length  <= 32'd0;
            count   <= 32'd0;
            valid   <= 1'b0;
            sample  <= 16'd0;
            busy    <= 1'b0;
            done    <= 1'b0;
            total   <= 48'd0;
            alarms  <= 32'd0;
        end else begin
            done   <= 1'b0;
            valid  <= in_valid && busy;
            sample <= in_sample;

            if (start && !busy) begin
                profile <= start_profile;
                length  <= start_length;
                count   <= 32'd0;
                busy    <= 1'b1;
                total   <= 48'd0;
                alarms  <= 32'd0;
            end else if (valid) begin
                count <= count + 32'd1;
                total <= total + (is_last ? {15'd0, points, 1'b0} : {16'd0, points});
                if (is_alarm) alarms <= alarms + 32'd1;
                if (is_last) begin
                    busy <= 1'b0;
                    done <= 1'b1;
                end
            end
        end
    end

endmodule
