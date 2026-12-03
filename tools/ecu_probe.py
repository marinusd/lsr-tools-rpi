#!/usr/bin/env python3
"""Check the serial link to the F.A.S.T. ECU from the Raspberry Pi.

Run it on the Pi with the ECU powered (ignition on) and the collector stopped,
because only one program can use the port at a time:

    sudo systemctl stop ecu-collector
    python3 tools/ecu_probe.py                    the port in /etc/ecu_hub/collector.conf
    python3 tools/ecu_probe.py /dev/ttyUSB1       another port
    sudo systemctl start ecu-collector

It lists the serial ports, opens the ECU port exactly as the collector does,
and sends the identity read (FD E0 00 E0 07) one byte at a time, printing
every byte that comes back and how long it took. If nothing comes back, it
tries the other DTR/RTS settings. It writes nothing to ECU memory.
"""
import glob
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

IDENT_READ = bytes([0xFD, 0xE0, 0x00, 0xE0, 0x07])
IDENT_REPLY = b'SEFI8LO\xfa'
PROLIFIC = (0x067B, 0x2303)


def collect(port, seconds):
    """Every byte received within `seconds`, as a list of (ms since start, byte)."""
    got, start = [], time.monotonic()
    while time.monotonic() - start < seconds:
        port.timeout = 0.02
        for b in port.read(64):
            got.append(((time.monotonic() - start) * 1000, b))
    return got


def show(got):
    if not got:
        return 'nothing'
    return ' '.join(f'{b:02X}@{ms:.0f}ms' for ms, b in got[:24]) + (' ...' if len(got) > 24 else '')


def looks_like_nmea(data):
    return b'$GP' in data or b'$GN' in data or b'$GL' in data


def probe(port, say=print):
    """Talk to an open port. Returns one of: ok, no_echo, no_reply, bad_reply, nmea."""
    port.reset_input_buffer()
    idle = collect(port, 1.0)
    say(f'  Bytes arriving without being asked for, over 1 s: {show(idle)}')
    if looks_like_nmea(bytes(b for _, b in idle)):
        say('  -> This is GPS data (NMEA). This port is the GPS, not the ECU.')
        return 'nmea'
    port.reset_input_buffer()
    reply = b''
    for i, byte in enumerate(IDENT_READ):
        port.write(bytes([byte]))
        got = collect(port, 0.5 if i == 0 else 0.1)
        say(f'  Sent {byte:02X}: received {show(got)}')
        if not got:
            return 'no_echo' if i == 0 else 'no_reply'
        if got[0][1] != byte:
            say(f'  -> The first byte back is {got[0][1]:02X}, not the echo {byte:02X}.')
            return 'bad_reply'
        reply += bytes(b for _, b in got[1:])
    reply += bytes(b for _, b in collect(port, 0.3))
    say(f'  Identity reply: {reply.hex(" ") or "nothing"}  {reply[:7]!r}')
    if reply == IDENT_REPLY:
        return 'ok'
    return 'no_reply' if not reply else 'bad_reply'


def list_ports(say=print):
    try:
        from serial.tools import list_ports
    except ImportError:
        say('pyserial is not installed (sudo apt install python3-serial)')
        return []
    ports = sorted(list_ports.comports(), key=lambda p: p.device)
    say('Serial ports on this computer:')
    for p in ports:
        mark = '   <- Prolific PL2303 (the ECU cable)' if (p.vid, p.pid) == PROLIFIC else ''
        ids = f'{p.vid:04x}:{p.pid:04x}' if p.vid is not None else 'no USB id'
        say(f'  {p.device:14} {ids}  {p.description}{mark}')
    if not ports:
        say('  none')
    for link in sorted(glob.glob('/dev/serial/by-id/*')):
        say(f'  {link} -> {os.path.realpath(link)}')
    return ports


def users_of(device):
    """Other processes that have the device open (complete only when run as root)."""
    real, found = os.path.realpath(device), []
    for fd in glob.glob('/proc/[0-9]*/fd/*'):
        try:
            if os.path.realpath(fd) == real:
                pid = fd.split('/')[2]
                if int(pid) != os.getpid():
                    with open(f'/proc/{pid}/comm') as f:
                        found.append(f'{f.read().strip()} (pid {pid})')
        except (OSError, ValueError):
            continue
    return sorted(set(found))


def open_port(device, dtr, rts):
    import serial
    port = serial.Serial()
    port.port = device
    port.baudrate = 9600
    port.bytesize, port.parity, port.stopbits = 8, 'N', 1
    port.xonxoff = port.rtscts = port.dsrdtr = False
    port.dtr, port.rts = dtr, rts
    port.timeout = 0.1
    port.open()
    time.sleep(0.2)
    return port


def configured_port():
    try:
        import collector
        return collector.load_config([])[1]['ECU_PORT']
    except (SystemExit, Exception):
        return '/dev/ttyUSB0'


ADVICE = {
    'ok': 'The ECU answered. The link works with these settings.',
    'nmea': 'This port is the GPS. Set ECU_PORT in /etc/ecu_hub/collector.conf to the Prolific '
            'port listed above (the /dev/serial/by-id/ name is best).',
    'bad_reply': 'Bytes come back, but not the expected echo and reply. Check that this is the '
                 'ECU cable and that nothing else is using the port.',
    'no_reply': 'Each byte is echoed, but the ECU does not answer. The echo may be made by the '
                'cable rather than the ECU: check that the ECU is powered (ignition on).',
    'no_echo': 'Nothing at all comes back. Check, in this order: that this is the Prolific port '
               'listed above; that the ECU is powered (ignition on); that the cable is plugged '
               'in at both ends. Then run this again with the ECU switched off: if bytes are '
               'echoed with the ECU off, the cable makes the echo and the ECU is not answering.',
}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    device = argv[0] if argv else configured_port()
    ports = list_ports()
    print()
    if subprocess.run(['systemctl', 'is-active', '--quiet', 'ecu-collector'],
                      capture_output=True).returncode == 0:
        print('The collector service is running and is using the port.')
        print('Stop it first:  sudo systemctl stop ecu-collector')
        return 2
    if not os.path.exists(device):
        print(f'{device} does not exist.')
        return 2
    others = users_of(device)
    if others:
        print(f'Warning: {device} is also open in: {", ".join(others)}')
    if ports and not any(p.device == os.path.realpath(device) and (p.vid, p.pid) == PROLIFIC
                         for p in ports):
        print(f'Warning: {device} is not the Prolific PL2303 adapter.')

    result = None
    for dtr, rts in ((True, False), (True, True), (False, False), (False, True)):
        print(f'{device} at 9600 8N1, DTR {"on" if dtr else "off"}, RTS {"on" if rts else "off"}'
              + ('  (the collector\'s settings)' if (dtr, rts) == (True, False) else ''))
        try:
            port = open_port(device, dtr, rts)
        except Exception as e:                      # serial.SerialException is an OSError
            print(f'  Cannot open the port: {e}')
            return 1
        try:
            result = probe(port)
        finally:
            port.close()
        if result != 'no_echo':
            break
    print()
    print(ADVICE[result])
    if result == 'ok' and (dtr, rts) != (True, False):
        print(f'Note: it worked only with DTR {"on" if dtr else "off"} and RTS '
              f'{"on" if rts else "off"}, not with the collector\'s settings. Please report this.')
    return 0 if result == 'ok' else 1


if __name__ == '__main__':
    sys.exit(main())
