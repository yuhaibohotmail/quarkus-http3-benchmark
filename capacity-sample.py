import json
import os
from pathlib import Path
import subprocess
import sys
import time


def read_cpu():
    rows = {}
    with Path('/proc/stat').open() as handle:
        for line in handle:
            name, *fields = line.split()
            if not name.startswith('cpu'):
                break
            rows[name] = [int(value) for value in fields[:8]]
    return rows


def read_process(pid):
    try:
        fields = Path(f'/proc/{pid}/stat').read_text().rsplit(') ', 1)[1].split()
    except FileNotFoundError:
        return None
    return [int(fields[11]), int(fields[12]), int(fields[19])]


interface = Path('/sys/class/net', sys.argv[1], 'statistics')
processes = Path(sys.argv[2]).read_text().splitlines() if len(sys.argv) > 2 else []
ports = dict(line.split() for line in processes)
tick_rate = os.sysconf('SC_CLK_TCK')
check_at = 0
ci = False
while True:
    epoch = time.time()
    if epoch >= check_at:
        ci = subprocess.call(['pgrep', '-x', 'Runner.Worker'], stdout=subprocess.DEVNULL) == 0
        check_at = epoch + 0.9
    print(json.dumps({
        'epoch': epoch, 'ticks': tick_rate, 'cpu': read_cpu(),
        'process': {port: read_process(pid) for pid, port in ports.items()},
        'nic': [int((interface / field).read_text()) for field in ('rx_bytes', 'tx_bytes', 'rx_packets', 'tx_packets')],
        'ci': ci,
    }, separators=(',', ':')), flush=True)
    time.sleep(0.25)
