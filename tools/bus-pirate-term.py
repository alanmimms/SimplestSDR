#!/usr/bin/env python3
from fractions import Fraction
import os
import select
import sys
import termios
import time
import tty

# Easily modifiable serial, pacing, and Si5351 configuration parameters
baudRate = 115200
charDelayMs = 2.0        # Delay per byte sent to Bus Pirate (no flow control)
lineDelayMs = 20.0       # Short settle delay after each line/command
xtalHz = 25000000.0
pllTargetHz = 880000000.0
si5351Addr7Bit = 0x60
si5351ClkIndex = 1       # 0 -> CLK0, 1 -> CLK1 (Adafruit single-SMA board)
autoEnterI2cOnFreq = True
enablePowerSupplies = True
enablePullups = True
i2cMenuChoice = "4"      # Bus Pirate v3.6 mode menu index for I2C
i2cSpeedChoice = "3"     # Bus Pirate v3.6 I2C speed menu choice (400kHz)

ctrlA = 0x01
millisPerSec = 1000.0
charDelaySec = charDelayMs / millisPerSec
lineDelaySec = lineDelayMs / millisPerSec
bpLineEnding = b"\r"
i2cWriteAddr = (si5351Addr7Bit << 1) & 0xFE
msMaxDenom = 0xFFFFF     # 20-bit max denominator per Si5351 datasheet
msRegBlockLen = 8
msBaseRegClk0 = 42
msStridePerClk = 8
clkCtrlBaseReg = 16
outEnableReg = 3
pllResetReg = 177
pllResetMask = 0xA0
clkCtrlVal = 0x4F        # PLLA source, 8 mA drive strength
promptToken = b">"
promptTimeoutSec = 3.0


def baudToTermios(baud):
  baudMap = {
    9600: termios.B9600,
    19200: termios.B19200,
    38400: termios.B38400,
    57600: termios.B57600,
    115200: termios.B115200,
    230400: termios.B230400,
  }
  if baud not in baudMap:
    raise ValueError(f"Unsupported baudRate: {baud}")
  return baudMap[baud]


def configureSerialPort(fd, baud):
  speedFlag = baudToTermios(baud)
  attrs = termios.tcgetattr(fd)
  attrs[0] = 0
  attrs[1] = 0
  attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
  attrs[3] = 0
  attrs[4] = speedFlag
  attrs[5] = speedFlag
  attrs[6][termios.VMIN] = 1
  attrs[6][termios.VTIME] = 0
  termios.tcsetattr(fd, termios.TCSANOW, attrs)


def drainSerialOutput(serialFd, stdoutFd, maxWaitSec=0.02):
  deadline = time.monotonic() + maxWaitSec
  while time.monotonic() < deadline:
    remaining = max(0.001, deadline - time.monotonic())
    rlist, _, _ = select.select([serialFd], [], [], remaining)
    if serialFd not in rlist:
      break
    chunk = os.read(serialFd, 256)
    if not chunk:
      break
    os.write(stdoutFd, chunk)


def writePacedBytes(serialFd, stdoutFd, payload):
  for byteVal in payload:
    os.write(serialFd, bytes([byteVal]))
    if charDelaySec > 0.0:
      time.sleep(charDelaySec)
    drainSerialOutput(serialFd, stdoutFd, maxWaitSec=0.002)


def waitForPrompt(serialFd, stdoutFd, tokenBytes=promptToken, timeoutSec=promptTimeoutSec):
  deadline = time.monotonic() + timeoutSec
  buf = bytearray()
  while time.monotonic() < deadline:
    remaining = max(0.01, deadline - time.monotonic())
    rlist, _, _ = select.select([serialFd], [], [], remaining)
    if serialFd in rlist:
      chunk = os.read(serialFd, 256)
      if chunk:
        os.write(stdoutFd, chunk)
        buf.extend(chunk)
        if tokenBytes in buf:
          return True
  return False


def sendBusPirateLine(serialFd, stdoutFd, cmdText, requirePrompt=True):
  lineBytes = cmdText.encode("ascii") + bpLineEnding
  writePacedBytes(serialFd, stdoutFd, lineBytes)
  if lineDelaySec > 0.0:
    time.sleep(lineDelaySec)
  if requirePrompt:
    waitForPrompt(serialFd, stdoutFd, promptToken)


def enterI2cMode(serialFd, stdoutFd):
  writePacedBytes(serialFd, stdoutFd, bpLineEnding)
  waitForPrompt(serialFd, stdoutFd, promptToken)
  sendBusPirateLine(serialFd, stdoutFd, "m", requirePrompt=True)
  sendBusPirateLine(serialFd, stdoutFd, i2cMenuChoice, requirePrompt=True)
  sendBusPirateLine(serialFd, stdoutFd, i2cSpeedChoice, requirePrompt=True)
  if enablePowerSupplies:
    sendBusPirateLine(serialFd, stdoutFd, "W", requirePrompt=True)
  if enablePullups:
    sendBusPirateLine(serialFd, stdoutFd, "P", requirePrompt=True)


def computeMultisynthParams(vcoHz, outHz):
  ratio = vcoHz / outHz
  divInt = int(ratio)
  fracPart = Fraction(ratio - divInt).limit_denominator(msMaxDenom)
  fracNum = fracPart.numerator
  fracDenom = fracPart.denominator
  if fracNum == 0:
    fracDenom = 1
  elif fracNum >= fracDenom:
    divInt += 1
    fracNum = 0
    fracDenom = 1

  # Si5351 multisynth register formulas:
  # P1 = 128 * a + floor(128 * b / c) - 512
  # P2 = 128 * b - c * floor(128 * b / c), P3 = c
  p1 = 128 * divInt + (128 * fracNum) // fracDenom - 512
  p2 = 128 * fracNum - fracDenom * ((128 * fracNum) // fracDenom)
  p3 = fracDenom
  return p1, p2, p3


def packMultisynthRegs(p1, p2, p3):
  assert msRegBlockLen == 8
  return [
    (p3 >> 8) & 0xFF,
    p3 & 0xFF,
    (p1 >> 16) & 0x03,
    (p1 >> 8) & 0xFF,
    p1 & 0xFF,
    (((p2 >> 16) & 0x0F) << 4) | ((p3 >> 16) & 0x0F),
    (p2 >> 8) & 0xFF,
    p2 & 0xFF,
  ]


def programSi5351FreqMhz(serialFd, stdoutFd, freqMhz, clkIdx):
  if clkIdx not in (0, 1):
    raise ValueError(f"Unsupported si5351ClkIndex: {clkIdx}")
  targetHz = freqMhz * 1000000.0
  if targetHz <= 0.0:
    raise ValueError("Frequency must be positive")

  if autoEnterI2cOnFreq:
    enterI2cMode(serialFd, stdoutFd)

  pllP1, pllP2, pllP3 = computeMultisynthParams(pllTargetHz, xtalHz)
  pllBytes = packMultisynthRegs(pllP1, pllP2, pllP3)

  msP1, msP2, msP3 = computeMultisynthParams(pllTargetHz, targetHz)
  msBytes = packMultisynthRegs(msP1, msP2, msP3)

  clkBitMask = 1 << clkIdx
  # In Si5351 reg 3, bit=1 disables output and bit=0 enables output
  disableMask = clkBitMask & 0xFF
  enableMask = (~clkBitMask) & 0xFF
  clkCtrlReg = clkCtrlBaseReg + clkIdx
  msBaseReg = msBaseRegClk0 + clkIdx * msStridePerClk

  sendBusPirateLine(serialFd, stdoutFd, f"[ 0x{i2cWriteAddr:02X} {outEnableReg} 0x{disableMask:02X} ]")
  pllHex = " ".join(f"0x{b:02X}" for b in pllBytes)
  sendBusPirateLine(serialFd, stdoutFd, f"[ 0x{i2cWriteAddr:02X} 26 {pllHex} ]")
  msHex = " ".join(f"0x{b:02X}" for b in msBytes)
  sendBusPirateLine(serialFd, stdoutFd, f"[ 0x{i2cWriteAddr:02X} {msBaseReg} {msHex} ]")
  sendBusPirateLine(serialFd, stdoutFd, f"[ 0x{i2cWriteAddr:02X} {clkCtrlReg} 0x{clkCtrlVal:02X} ]")
  sendBusPirateLine(serialFd, stdoutFd, f"[ 0x{i2cWriteAddr:02X} {pllResetReg} 0x{pllResetMask:02X} ]")
  sendBusPirateLine(serialFd, stdoutFd, f"[ 0x{i2cWriteAddr:02X} {outEnableReg} 0x{enableMask:02X} ]")


def promptAndSetFreq(stdinFd, stdoutFd, serialFd, savedStdinAttrs):
  termios.tcsetattr(stdinFd, termios.TCSANOW, savedStdinAttrs)
  try:
    os.write(stdoutFd, f"\r\n[Si5351 CLK{si5351ClkIndex}] Frequency (MHz): ".encode("ascii"))
    line = sys.stdin.readline()
    if line:
      freqMhz = float(line.strip())
      programSi5351FreqMhz(serialFd, stdoutFd, freqMhz, si5351ClkIndex)
      os.write(stdoutFd, f"\r\nSent Si5351 I2C commands for {freqMhz} MHz.\r\n".encode("ascii"))
  except ValueError as err:
    os.write(stdoutFd, f"\r\nInvalid frequency: {err}\r\n".encode("ascii"))
  finally:
    tty.setraw(stdinFd)


def runTerminal(ttyPath):
  stdinFd = sys.stdin.fileno()
  stdoutFd = sys.stdout.fileno()
  serialFd = os.open(ttyPath, os.O_RDWR | os.O_NOCTTY)
  configureSerialPort(serialFd, baudRate)

  savedStdinAttrs = termios.tcgetattr(stdinFd)
  tty.setraw(stdinFd)
  sawCtrlA = False

  try:
    os.write(
      stdoutFd,
      f"Connected to {ttyPath} @ {baudRate} baud (^A-i: I2C mode, ^A-f: set Si5351 MHz, ^A-q: quit)\r\n".encode("ascii"),
    )
    while True:
      rlist, _, _ = select.select([stdinFd, serialFd], [], [])
      if serialFd in rlist:
        data = os.read(serialFd, 1024)
        if not data:
          break
        os.write(stdoutFd, data)

      if stdinFd in rlist:
        chunk = os.read(stdinFd, 256)
        if not chunk:
          break
        forwardBuf = bytearray()
        for ch in chunk:
          if sawCtrlA:
            sawCtrlA = False
            if ch in (ord("q"), ord("Q")):
              if forwardBuf:
                writePacedBytes(serialFd, stdoutFd, bytes(forwardBuf))
              return
            if ch in (ord("f"), ord("F")):
              if forwardBuf:
                writePacedBytes(serialFd, stdoutFd, bytes(forwardBuf))
                forwardBuf.clear()
              promptAndSetFreq(stdinFd, stdoutFd, serialFd, savedStdinAttrs)
            elif ch in (ord("i"), ord("I")):
              if forwardBuf:
                writePacedBytes(serialFd, stdoutFd, bytes(forwardBuf))
                forwardBuf.clear()
              enterI2cMode(serialFd, stdoutFd)
            else:
              forwardBuf.extend((ctrlA, ch))
          elif ch == ctrlA:
            sawCtrlA = True
          else:
            forwardBuf.append(ch)
        if forwardBuf:
          writePacedBytes(serialFd, stdoutFd, bytes(forwardBuf))
  finally:
    termios.tcsetattr(stdinFd, termios.TCSANOW, savedStdinAttrs)
    writePacedBytes(serialFd, stdoutFd, bpLineEnding)
    os.close(serialFd)


def main():
  if len(sys.argv) != 2:
    sys.stderr.write(f"Usage: {sys.argv[0]} /dev/ttyUSBx\n")
    sys.exit(1)
  runTerminal(sys.argv[1])


if __name__ == "__main__":
  main()
