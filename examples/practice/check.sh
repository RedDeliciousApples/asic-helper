#!/usr/bin/env bash
# Simulates src/scorer.sv, or the file you give it, with Verilator from LibreLane's nix shell.
# Prints PASS or FAIL.
cd "$(dirname "$0")" || exit 1
rtl=${1:-src/scorer.sv}
mkdir -p build
command="verilator --binary --timing -Wno-fatal -Wno-WIDTH --top scorer_tb -Mdir build \
src/scorer_tb.sv '$rtl' > build/log 2>&1 || { grep -A3 '%Error' build/log; exit 1; }; \
build/Vscorer_tb | grep -E 'PASS|FAIL'"
if command -v verilator > /dev/null && verilator --version | grep -q 'Verilator 5'; then
    bash -c "$command"
else
    nix-shell "${LIBRELANE_ROOT:-$HOME/librelane}/shell.nix" --run "$command" 2> /dev/null
fi
