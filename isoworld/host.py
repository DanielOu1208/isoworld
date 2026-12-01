"""The machine: GPU, RAM, disk, and the lock that keeps two GPU jobs from running at once."""
import fcntl, os, re, shutil, subprocess, time
from pathlib import Path
from . import pack

MIN_VRAM_MIB, MIN_RAM_GIB = 15500, 30          # a 16 GB card and 32 GB of RAM
START_RAM_GIB = float(os.environ.get('ISOWORLD_START_RAM_GIB', 18))   # free RAM before a draw may start (the sampler peaks near 13 GiB)
STOP_RAM_GIB, STOP_TEMP_C = 5, 87


def ram_gib(key='MemAvailable'):
    return int(re.search(rf'{key}:\s+(\d+)', Path('/proc/meminfo').read_text())[1]) / 1048576


def gpu():
    """{name, vram_mib, used_mib, temp_c} of the first NVIDIA GPU, or None."""
    if not shutil.which('nvidia-smi'): return None
    p = subprocess.run(['nvidia-smi', '--query-gpu=name,memory.total,memory.used,temperature.gpu', '--format=csv,noheader,nounits'], capture_output=True, text=True)
    if p.returncode or not p.stdout.strip(): return None
    name, total, used, temp = [v.strip() for v in p.stdout.strip().splitlines()[0].split(',')]
    return dict(name=name, vram_mib=int(total), used_mib=int(used), temp_c=int(temp))


def free_gib(path): return shutil.disk_usage(path).free / 2**30


def wrap(cmd):
    """ISOWORLD_WRAP may name a low-priority wrapper for every heavy child process (for a shared desktop)."""
    return os.environ.get('ISOWORLD_WRAP', '').split() + [str(c) for c in cmd]


class Busy(Exception):
    """Exit code 2."""


def gpu_lock(need_ram=START_RAM_GIB, max_used_mib=4000, wait_s=6 * 3600):
    """Hold the GPU lock (ISOWORLD_GPU_LOCK, default in the work folder) and wait until the card and RAM are really free."""
    path = Path(os.environ.get('ISOWORLD_GPU_LOCK', pack.home() / 'gpu.lock')); path.touch(exist_ok=True)
    lock = open(path); fcntl.flock(lock, fcntl.LOCK_EX); t0 = time.monotonic()
    while True:
        g = gpu()
        if g and g['used_mib'] < max_used_mib and ram_gib() >= need_ram: return lock
        if time.monotonic() - t0 > wait_s: lock.close(); raise Busy(f'GPU or RAM stayed busy: {g}, RAM {ram_gib():.1f} GiB free')
        time.sleep(15)


def guard(proc, what):
    """Watch a running child; stop it before the machine runs out of memory or the card overheats."""
    while proc.poll() is None:
        g = gpu()
        if (g and g['temp_c'] >= STOP_TEMP_C) or ram_gib() < STOP_RAM_GIB:
            proc.kill(); raise Busy(f'stopped {what}: GPU {g and g["temp_c"]} C, RAM {ram_gib():.2f} GiB free')
        try: proc.wait(timeout=5)
        except subprocess.TimeoutExpired: pass
    return proc.returncode
