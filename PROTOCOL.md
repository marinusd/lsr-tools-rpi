# F.A.S.T. ECU serial protocol, as seen in C-Com WP real-time logging

Sources: `prolific_usb_capture_20261113_101123.pcap` (USB capture of the PL2303 adapter)
and `C-ComWP-logs/capture_run.log` (the log C-Com saved in the same session), and a
second capture, `prolific_usb_capture_20261202_114929.pcap`, of a session with known
steps (section 7).
Reproduce with: `python3 tools/decode_capture.py prolific_usb_capture_20261113_101123.pcap C-ComWP-logs/capture_run.log`

Status words: **Verified** = checked against the capture/log. **Inferred** = fits the
evidence but untested. **Unknown** = needs a test on the car.

## 1. Main finding

The ECU never streams and never sends a header. It is a polled memory-access
protocol: the PC writes a list of one-byte RAM addresses into the ECU, then asks for the
values at those addresses about every 100 ms. The `.log` header, the channel table and
the millisecond timestamps are all produced by C-Com on the PC. (Verified: all 175 log
records equal the replies to the last 175 polls, and the log's ms values track the
capture clock within -20/+3 ms.)

## 2. Link

| Item | Value | Status |
|---|---|---|
| Adapter | Prolific PL2303 (067b:2303), Linux driver `pl2303`, `/dev/ttyUSB*` | Verified |
| Speed / framing | 9600 baud, 8 data bits, no parity, 1 stop bit | Verified in the second capture: C-Com sets `80 25 00 00 00 00 07` (9600, 7 bits), then at once `80 25 00 00 00 00 08` (9600, 8N1). |
| Control lines while talking | DTR asserted, RTS de-asserted | Verified. Whether the ECU/cable needs it: Unknown |
| Echo | Every byte sent comes back, and C-Com waits for it before sending the next byte | Verified: 1.9-5.8 ms after the byte is sent, over 508 bytes. Whether the ECU or the cable produces it: Unknown |

## 3. Commands

Addresses in commands are 16-bit, high byte first. Poll-table entries (below) are single bytes, so they can only name RAM 0x01-0xFF. Checksum = sum of the data bytes, mod 256.

| Sent | Reply (after the echo) | Meaning | Status |
|---|---|---|---|
| `FD sh sl eh el` | bytes at `start` .. `end-1`, then checksum | Read block | Verified (13 reads, all checksums good) |
| `FF ah al` | 1 byte, no checksum | Read one byte | Verified (2 uses) |
| `FE ah al vv` | nothing (echo only) | Write one byte | Verified (12 uses, all to 0x00B6-0x00C1) |
| `FC` | one byte per poll-table entry, then checksum | Read the poll table's values | Verified (228 polls, all checksums good) |

### Poll table
RAM 0x00B6 upward holds the list of addresses that `FC` returns, ended by `00`.
The address of a channel is the "Channel ID" field of the log header (spec C.3).
C-Com writes the entries in ascending order of the header's channel index (spec C.2),
not in log-column order:

```
FE 00 B6 46   RPM            FE 00 BC B5   Inj. DC
FE 00 B7 24   Coolant        FE 00 BD 4A   O2 Corr.
FE 00 B8 28   Air Temp       FE 00 BE 92   Target A/F
FE 00 B9 22   TPS            FE 00 BF 2A   MAP
FE 00 BA 26   Battery        FE 00 C0 96   Actual A/F
FE 00 BB 83   Spark          FE 00 C1 00   end of list
```
`FC` then returns 12 bytes: the 11 values in that order plus the checksum,
about 13 ms after the echo.

Unknown: the largest table the ECU accepts, whether the order matters, whether the
table survives an ECU power cycle (assume not).

## 4. What C-Com did, in order

| Time (s) | Traffic | Needed for logging on the Pi? |
|---|---|---|
| 0-8.5 | DTR/RTS toggling, no data (Windows/C-Com port probing) | No |
| 8.52 | `FD E0 00 E0 07` -> `"SEFI8LO"` | Optional: a good "is the ECU there" check |
| 8.55-10.9 | 11 block reads covering 0x7800-0x7FFF (the 2 KB calibration) | No (Inferred) |
| 10.93-10.96 | `FF 00 54` -> 84, `FF 7F FF` -> 62, `FD 7F FD 7F FF` -> 12 B3 | No (Inferred) |
| 36.66 | 12 x `FE` (poll table), then the first `FC` | **Yes** |
| 36.66-59.63 | `FC` every ~100 ms (84-125 ms) | **Yes** |
| 42.23 | no change on the wire: C-Com starts keeping the replies (log record 0) | PC-side only |
| 59.63 | polling stops; nothing is sent to end it | - |
| 80.28 | port closed (DTR dropped) | - |

So "ARM" and "TRIGGER" are not ECU commands. On the wire there is only "write the
poll table and start polling" (36.66 s) and, 5.6 s later, a purely PC-side decision to
start saving records. Which C-Com button caused each is not visible in the capture.

## 5. Minimum sequence for the Pi

1. Open the port: 9600 8N1, no flow control, DTR on, RTS off.
2. (Optional) send `FD E0 00 E0 07`, expect `53 45 46 49 38 4C 4F FA`.
3. For each channel i (0..N-1): send `FE 00 (B6+i) id`. Then `FE 00 (B6+N) 00`.
4. Every 100 ms: send `FC`, read N+1 bytes, check the checksum, timestamp the row
   with the Pi's own clock.
5. To stop: stop sending.

For every byte sent: read the echo back and compare before sending the next byte.

Safety: `FE` writes ECU memory. The Pi code should never write an address it has not
seen C-Com write. So far that is 0x00B6-0x00C1 (11 channels and the end marker), and
the Pi refuses any write outside it. The limit is raised only after a capture shows C-Com
writing a longer table (section 6, item 5); `spec.md` 3.D.2 makes it the setting
`ECU_POLL_TABLE_MAX_CHANNELS`.

## 6. Tests still needed on the car

1. Skip steps 0-10.96 s of section 4 and confirm polling still works from a cold ECU.
   (First attempt on the car, 2026-12: the Pi received nothing at all, not even the echo
   of its first byte. See section 7.)
2. ECU powered off: does a sent byte still echo? (Tells cable echo from ECU echo.)
   `tools/ecu_probe.py` answers this.
3. Send without waiting for each echo: does the ECU still accept the command?
4. A capture with the engine running, so RPM, MAP and temperatures change.
5. A capture with the 13-channel dashboard, to confirm the table grows to 0x00C3.

## 7. Second capture: a session with known steps (2026-12-02)

`prolific_usb_capture_20261202_114929.pcap`. The operator did, in order: CONNECT, SET UP
LOGGING, ARM LOGGING, ARM LOGGING, TRIGGER LOGGING, STOP LOGGING, DISCONNECT.
Times are seconds from the start of the capture. Every byte the PC sent was echoed back
first, 1.9-5.8 ms later; the "Received" columns show only what came after the echo.
Reproduce the serial part with
`python3 tools/decode_capture.py prolific_usb_capture_20261202_114929.pcap`.

### 7.1 Overview

| # | Time (s) | Section | Operator step | Who is talking |
|---|---|---|---|---|
| 1 | 0.00-0.31 | USB enumeration and adapter set-up | (cable plugged in) | Windows and the Prolific adapter |
| 2 | 0.30-4.83 | Windows probes the new port | (cable plugged in) | Windows only; no data reaches the ECU |
| 3 | 7.63-7.71 | C-Com opens the port | CONNECT | Windows driver and the adapter |
| 4 | 7.72 | Identity read | CONNECT | C-Com and the ECU |
| 5 | 7.74-10.07 | Calibration read (2 KB) | CONNECT | C-Com and the ECU |
| 6 | 10.10-10.12 | Three small reads | CONNECT | C-Com and the ECU |
| 7 | 10.1-39.6 | Silence | SET UP LOGGING | Nothing on the wire |
| 8 | 39.60 | Poll table written, first poll | first ARM | C-Com and the ECU |
| 9 | 39.6-78.68 | Polling every ~100 ms | ARM, ARM, TRIGGER | C-Com and the ECU |
| 10 | 78.68 | Polling stops | STOP | Nothing sent |
| 11 | 94.84 | Port closed | DISCONNECT | DTR dropped |

### 7.2 Sections 1-3: USB and port set-up (no serial data)

USB control requests between Windows and the adapter chip. The ECU never sees them.

| Time (s) | Traffic | Purpose |
|---|---|---|
| 0.00-0.27 | Descriptor reads: 067B:2303, device release 4.00, "Prolific Technology Inc.", "USB-Serial Controller D". Then SET_CONFIGURATION 1 | Windows identifies the adapter |
| 0.27-0.31 | Vendor reads and writes to chip registers 0x8484, 0x0404, 0x8383, then registers 0, 1, 2 (written 01, 00, 44) | Prolific driver's standard chip initialisation. Linux's `pl2303` driver does its own equivalent |
| 0.34-0.82 | Line coding `b0 04 00 00 00 02 07` (1200 baud, 7 bits, even parity), with DTR and RTS toggled about 30 times until 4.83 | Windows checking whether a serial mouse or plug-and-play device is attached (Inferred). Not C-Com |
| 7.63-7.67 | The 0x8484/0x0404/0x8383 register sequence again, then registers 0, 1, 2 | Driver re-initialises the chip as C-Com opens the port |
| 7.68 | DTR on, then DTR and RTS on | Port opening |
| 7.69 | Vendor writes: register 0x0B0B = 2, 0x0909 = 0, 0x0808 = 0 | Driver reset of the chip's data buffers (0x08/0x09 Inferred, matching what Linux does); 0x0B Unknown |
| 7.697 | Line coding `80 25 00 00 00 00 07` (9600, 1 stop, no parity, 7 bits) | First settings from C-Com |
| 7.708-7.709 | DTR on and RTS off, then both off; line coding `80 25 00 00 00 00 08` | Final settings: **9600 8N1** |
| 7.710 | Vendor write 0x0505 = 0x1311 | Sets the XON/XOFF characters (0x11, 0x13). Flow control itself stays off |
| 7.713 | DTR on, RTS off | **State while talking to the ECU** |

### 7.3 Sections 4-6: CONNECT

| Time (s) | Sent | Received | Purpose |
|---|---|---|---|
| 7.718 | `FD E0 00 E0 07` | `53 45 46 49 38 4C 4F` + `FA` | Block read of 0xE000-0xE006: the ECU's identity text, "SEFI8LO". `FA` is the checksum |
| 7.743 | `FD 78 00 78 CC` | 204 bytes (`42 28 14 00 B2 86 ...`) + `74` | Calibration read, 0x7800-0x78CB |
| 7.976 | `FD 78 CC 79 98` | 204 bytes + `3F` | 0x78CC-0x7997 |
| 8.208 | `FD 79 98 7A 64` | 204 bytes + `B7` | 0x7998-0x7A63 |
| 8.442 | `FD 7A 64 7B 30` | 204 bytes + `0C` | 0x7A64-0x7B2F |
| 8.674 | `FD 7B 30 7B FC` | 204 bytes + `19` | 0x7B30-0x7BFB |
| 8.907 | `FD 7B FC 7C C8` | 204 bytes + `7B` | 0x7BFC-0x7CC7 |
| 9.140 | `FD 7C C8 7D 94` | 204 bytes + `4E` | 0x7CC8-0x7D93 |
| 9.374 | `FD 7D 94 7E 60` | 204 bytes + `B4` | 0x7D94-0x7E5F |
| 9.606 | `FD 7E 60 7F 2C` | 204 bytes + `B4` | 0x7E60-0x7F2B |
| 9.839 | `FD 7F 2C 7F F8` | 204 bytes + `FE` | 0x7F2C-0x7FF7 |
| 10.071 | `FD 7F F8 80 00` | `36 03 FF 00 00 12 B3 62` + `5F` | Last 8 bytes, 0x7FF8-0x7FFF. Together the 11 reads are the 2 KB calibration (fuel and spark tables, Inferred) that C-Com shows and edits |
| 10.100 | `FF 00 54` | `04` | Single-byte read of RAM 0x0054. It was `84` in the first capture; meaning Unknown |
| 10.112 | `FF 7F FF` | `62` | Re-reads 0x7FFF, the last calibration byte |
| 10.123 | `FD 7F FD 7F FF` | `12 B3` + `C5` | Re-reads 0x7FFD-0x7FFE; likely a calibration version or checksum (Inferred) |

None of these are needed for logging: the Pi sends only the identity read, as a presence check.

### 7.4 Sections 7-11: SET UP, ARM, TRIGGER, STOP, DISCONNECT

| Time (s) | Sent | Received | Purpose |
|---|---|---|---|
| 10.1-39.6 | nothing | nothing | SET UP LOGGING happens inside C-Com only |
| 39.60 | `FE 00 B6 46` | - | Poll table slot 0 = 0x46, RPM |
| | `FE 00 B7 24` | - | Slot 1 = 0x24, Coolant |
| | `FE 00 B8 28` | - | Slot 2 = 0x28, Air Temp |
| | `FE 00 B9 22` | - | Slot 3 = 0x22, TPS |
| | `FE 00 BA 26` | - | Slot 4 = 0x26, Battery |
| | `FE 00 BB 83` | - | Slot 5 = 0x83, Spark |
| | `FE 00 BC B5` | - | Slot 6 = 0xB5, Inj. DC |
| | `FE 00 BD 4A` | - | Slot 7 = 0x4A, O2 Corr. |
| | `FE 00 BE 92` | - | Slot 8 = 0x92, Target A/F |
| | `FE 00 BF 2A` | - | Slot 9 = 0x2A, MAP |
| | `FE 00 C0 96` | - | Slot 10 = 0x96, Actual A/F |
| | `FE 00 C1 00` | - | End of table |
| 39.60 | `FC` | `00 BB B9 1C 71 50 00 80 00 F5 FF` + `C5` | First poll: one byte per slot, then the checksum |
| 39.6-78.68 | `FC` x 389, every 100.7 ms on average | the same 12 bytes every time | Live values. The second ARM and TRIGGER send nothing: TRIGGER only makes C-Com start keeping the replies |
| 78.68 | nothing | - | STOP: C-Com stops polling; there is no stop command |
| 94.84 | DTR off | - | DISCONNECT: port closed |

The poll reply decodes as an engine that is off: RPM 0, TPS 11 %, battery 12.2 V,
spark 20.0 deg, injector duty 0 %, O2 correction 0 %, target A/F 0, actual A/F 15.94.
Coolant (187), air temperature (185) and MAP (245) are raw counts with no confirmed
conversion yet; MAP 245 matches the engine-off reading at sea level in `dyno_run_2.log`.

### 7.5 Findings

* **The protocol is the same as in the first capture, and the same as what the Pi sends.**
  ARM starts polling. The second ARM, TRIGGER and STOP send nothing to the ECU: TRIGGER
  only makes C-Com start keeping the replies, and STOP only stops the polling.
* **No hidden start-up step.** Between opening the port and the identity read, C-Com
  sends no data. The only other USB traffic is the Prolific driver's own chip set-up
  (section 7.2), which the Linux `pl2303` driver does in its own way.
* **Only sections 4 and 8 matter to the Pi**, and it sends the same bytes.
* **So a Pi that gets no echo at all is not missing a command.** The cause is below the
  protocol: the wrong `/dev/tty` device, another program holding the port, an unpowered
  ECU, or the cable. Some interface cables take their power from DTR or RTS, and Linux
  and Windows may set those lines in a different order when the port opens (Inferred;
  worth checking with the cable's documentation or a meter). `tools/ecu_probe.py` checks these on the Pi.
