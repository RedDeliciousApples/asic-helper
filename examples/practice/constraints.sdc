# 50 MHz constraints, used for both place and route and signoff.
create_clock -name clk -period 20.000 [get_ports {clk}]
set_clock_uncertainty 0.250 [get_clocks {clk}]
set_clock_transition 0.150 [get_clocks {clk}]

set inputs  [get_ports {cfg_write cfg_profile[*] cfg_gain[*] cfg_limit[*] start start_profile[*]
                        start_length[*] in_valid in_sample[*]}]
set outputs [get_ports {busy done total[*] alarms[*]}]

# The surrounding logic gets 4 ns on each side of the block.
set_input_transition 0.150 $inputs
set_input_delay -clock clk -max 4.000 $inputs
set_input_delay -clock clk -min 0.000 $inputs
set_output_delay -clock clk -max 4.000 $outputs
set_output_delay -clock clk -min 0.000 $outputs
set_load 0.033442 $outputs

# Async reset, assumed to be synchronized outside this block.
set_input_transition 0.150 [get_ports {reset_n}]
set_false_path -from [get_ports {reset_n}]

# 5% early/late margin
set_timing_derate -early 0.95
set_timing_derate -late 1.05
