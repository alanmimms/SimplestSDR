#!/bin/bash

DEV="/dev/owon_dge2070"

echo "*IDN?" > $DEV
echo Connected to: $( head -n 1 $DEV )

# Configure CH1: 1.1MHz Sine, 100mVpp, 50 Ohm load
SHAPE=SIN
FREQ=1100000
VOLT=0.1
echo "OUTP1:IMP 50" > $DEV
echo "SOUR1:FUNC:SHAP $SHAPE" > $DEV
echo "SOUR1:FREQ $FREQ" > $DEV
echo "SOUR1:VOLT $VOLT" > $DEV
echo "OUTP1:STAT ON" > $DEV

echo "Set up CH1 to $SHAPE $FREQ $VOLT"
