# lsr-tools-rpi

F.A.S.T. Engine Control Unit Logging

Land speed racing tools for the Raspberry Pi: a data logger for a F.A.S.T.
engine control unit (ECU), built to run unattended on a Raspberry Pi 3b in the
car. It takes the place of a Windows laptop running C-Com WP for real-time
logging, and adds GPS position and speed to every row, so each run has engine
data and vehicle speed in one file.

## What it does

- **Polls the ECU ten times a second** over a USB serial adapter and records
  the engine values you choose (RPM, throttle, air/fuel ratio, battery voltage
  and so on).
- **Adds GPS data to each row**: UTC time, latitude, longitude and speed in
  mph, from a USB GPS receiver. The Pi has no clock battery, so GPS also sets
  the system clock.
- **Writes one CSV file per logging session**, grouped into a folder per day
  (`YYYY-MM-DD/log_HHMM.csv`). Rows are forced to disk every second, so a
  power cut loses very little.
- **Also writes each session as a C-Com WP log** (`log_HHMM.log`, no GPS),
  which opens in C-Com WP on Windows with C-Com's own conversions. After a
  power cut, `python3 parse_ecu_log.py FILE --repair` recovers the last second
  of records in that file.
- **Starts by itself at boot.** If the ECU is off, it retries every 60 seconds
  and begins logging when the ECU answers. If the ECU drops out mid-session,
  it closes the file and starts a new one when the ECU returns.
- **Takes its channel list from a template.** `CHANNEL_TEMPLATE.txt` holds the
  normal channels and their column order as editable text. It is the default.
  For a dynamic list, set `ECU_CHANNEL_TEMPLATE` to a log saved by C-Com WP:
  the logger then reads the channel names, addresses and scaling from that
  log's header at the start of each session.

## How it talks to the ECU

The ECU does not stream data. The logger writes a list of memory addresses
into the ECU (the "poll table"), then asks for the values at those addresses
every 100 ms. The protocol was worked out from a USB capture of a C-Com WP
session; see `PROTOCOL.md` for the commands and `spec.md` for the full design.

## Components

| File | Purpose |
|---|---|
| `collector.py` | The logger: ECU polling, GPS, sessions, CSV output, control socket |
| `server.py` | Web page on port 80: collector status, New session / Stop buttons, log downloads, plots, Pi shutdown |
| `ecuctl.py` | Command-line control: `STATUS`, `NEW_SESSION`, `STOP` |
| `mock_serial.py` | Simulated ECU and GPS, so everything runs without the car |
| `parse_ecu_log.py` | Reads C-Com WP `.log` files; writes a text channel template from one |
| `CHANNEL_TEMPLATE.txt` | The normal channel set and column order (from `C-ComWP-logs/world_finals_run_4.log`) |
| `C-ComWP-logs/` | Logs saved by C-Com WP: test data, and the source of the channel template |
| `tools/decode_capture.py` | Decodes a USB capture of a C-Com WP session |
| `tools/ecu_probe.py` | Run on the Pi to check the serial link to the ECU, step by step |
| `tools/make_check_logs.py` | Writes small C-Com WP logs for checking the `.log` writer in C-Com WP |
| `prolific_usb_capture_*.pcap` | USB captures of C-Com WP sessions, the evidence for `PROTOCOL.md` |
| `gemini-code/` | An earlier, separate draft of the collector and web server. Not used or installed; the current code is in the top directory |
| `deploy/` | systemd units, sudo rule, example settings file and `install.sh` for the Pi |
| `tests/` | Automated tests, run against the simulated ECU |

## Try it without hardware

    python3 collector.py --mock --mock-replay C-ComWP-logs/world_finals_run_4.log
    python3 ecuctl.py STATUS
    python3 server.py --mock          # then open http://localhost:8080/

Log files and plots appear in `mock_data/`. The web page needs Flask and
matplotlib (`pip install flask matplotlib`).

Run the tests with:

    python3 -m unittest discover tests

## Install on the Pi

On Raspberry Pi OS Lite (Debian 12 Bookworm or Debian 13 Trixie; not yet tested on either), from a copy of this repository:

    sudo sh deploy/install.sh

This installs the Python libraries, copies the program to `/opt/ecu_hub`,
creates the service accounts, and enables two services that start at boot:
`ecu-collector` (the logger) and `ecu-web` (the web page on port 80). Then
set `ECU_PORT` and `GPS_PORT` in `/etc/ecu_hub/collector.conf` and run
`sudo systemctl restart ecu-collector`. Logs are written to
`/var/log/ecu_hub/data/`.

## Status

Tested against the simulated ECU only. The first attempt on the car (December
2026) failed at the link level: the Pi received nothing from the ECU, not even the
echo of its first byte. A second USB capture of C-Com WP showed it sends nothing the
Pi leaves out, so the cause is below the protocol (port, cable, power, or another
program on the port); `tools/ecu_probe.py` is the next step. See `PROTOCOL.md`
sections 6 and 7. The install script and services have not yet been run on a Pi.

Some channels (temperatures, MAP, Scaled RPM, fuel flow) are written as
raw counts until their conversions are confirmed. `spec.md` section 3.D.7
lists the checks still to be done on the car.
