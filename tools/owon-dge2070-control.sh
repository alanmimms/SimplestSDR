#!/bin/bash

DEV="/dev/owon_dge2070"

echo "*IDN?" > $DEV
echo Connected to: $( head -n 1 $DEV )

# Configure CH1: 1.1MHz Sine, 100mVpp, 50 Ohm load
echo "Usage (defaults in []): $0 MHz[1.1] Volts[0.1] Shape[SIN]"
FREQ="${1:-1100000}"
FREQ=$(awk "BEGIN {print $FREQ * 1.0e6}")
VOLT="${2:-0.1}"
SHAPE="${3:-SIN}"
echo "OUTP1:IMP 50" > $DEV
echo "SOUR1:FUNC:SHAP $SHAPE" > $DEV
echo "SOUR1:FREQ $FREQ" > $DEV
echo "SOUR1:VOLT $VOLT" > $DEV
echo "OUTP1:STAT ON" > $DEV

echo "Set up CH1 to $SHAPE $FREQ $VOLT"
