#!/usr/bin/env bash

DEV="${DEV:-/dev/owon_dge2070}"
CARRIER_FREQ="${1:-2.5e6}"        # Default: 2.5MHz carrier
CARRIER_VPP="${2:-0.001}"       # Default: 0.001Vpp
MOD_FREQ="${3:-1234}"           # Default: 1234Hz modulating tone
MOD_DEPTH="${4:-95}"            # Default: 95% modulation depth
CH=1

send_scpi() {
    echo "$1" > "$DEV"
    echo "$1"
}

# 1. Configure the carrier waveform
send_scpi "OUTP${CH}:IMP 50"
send_scpi "SOUR${CH}:FUNC:SHAP SIN"
send_scpi "SOUR${CH}:FREQ ${CARRIER_FREQ}"
send_scpi "SOUR${CH}:VOLT ${CARRIER_VPP}"
send_scpi "SOUR${CH}:VOLT:OFFS 0"

# 2. Configure Amplitude Modulation
send_scpi "SOUR${CH}:AM:SOUR INT"
send_scpi "SOUR${CH}:AM:INT:FUNC SIN"
send_scpi "SOUR${CH}:AM:INT:FREQ ${MOD_FREQ}"
send_scpi "SOUR${CH}:AM:DEPT ${MOD_DEPTH}"

# 3. Enable AM and turn on channel output
send_scpi "SOUR${CH}:AM:STAT ON"
send_scpi "OUTP${CH}:STAT ON"

echo "Parameters are: carrierFREQ(Hz) carrierVpp modFreq(Hz) modDepth(percent)"
