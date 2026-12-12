// One way to solve the exercise. See the README next to it.
//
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

    always_ff @(posedge clk) begin
        if (cfg_write) begin
            gains[cfg_profile]  <= cfg_gain;
            limits[cfg_profile] <= cfg_limit;
        end
    end

    // The start, a cycle later
    logic        start_q;
    logic [2:0]  profile_q;
    logic [31:0] length_q;

    // For the whole measurement
    logic [15:0] gain;
    logic [31:0] limit;
    logic [31:0] remaining;  // samples left, including the current one

    // Stage 1: the sample
    logic        valid;
    logic [15:0] sample;

    // Stage 2: its points
    logic        valid2;
    logic        last2;
    logic [31:0] points;

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            start_q   <= 1'b0;
            profile_q <= 3'd0;
            length_q  <= 32'd0;
            gain      <= 16'd0;
            limit     <= 32'd0;
            remaining <= 32'd0;
            valid     <= 1'b0;
            sample    <= 16'd0;
            valid2    <= 1'b0;
            last2     <= 1'b0;
            points    <= 32'd0;
            busy      <= 1'b0;
            done      <= 1'b0;
            total     <= 48'd0;
            alarms    <= 32'd0;
        end else begin
            done <= 1'b0;

            start_q   <= start && !busy && !start_q;
            profile_q <= start_profile;
            length_q  <= start_length;

            valid  <= in_valid && busy;
            sample <= in_sample;

            valid2 <= valid;
            last2  <= (remaining == 32'd1);
            points <= sample * gain;

            if (start_q) begin
                gain      <= gains[profile_q];
                limit     <= limits[profile_q];
                remaining <= length_q;
                busy      <= 1'b1;
                total     <= 48'd0;
                alarms    <= 32'd0;
            end else begin
                if (valid) remaining <= remaining - 32'd1;
                if (valid2) begin
                    total <= total + (last2 ? {15'd0, points, 1'b0} : {16'd0, points});
                    if (points > limit) alarms <= alarms + 32'd1;
                    if (last2) begin
                        busy <= 1'b0;
                        done <= 1'b1;
                    end
                end
            end
        end
    end

endmodule
