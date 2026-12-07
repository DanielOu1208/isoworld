"""The machine: GPU, RAM, disk, and the lock that keeps two GPU jobs from running at once."""
import fcntl, glob, os, platform, re, shutil, subprocess, time
from pathlib import Path
from . import pack

MIN_VRAM_MIB, MIN_RAM_GIB = 15500, 14.5        # a 16 GB card and 16 GB of RAM (which the system reports as about 15.5 GiB)
MIN_UNIFIED_GIB = 22                           # Apple Silicon: one 24 GB pool for the model and everything else (an M4 Pro with 24 GB has drawn the self-test)
MAC = platform.system() == 'Darwin'
# Free RAM before a draw may start. The sampler loads the text encoder (8.8 GB), drops it, then loads the transformer
# (6.8 GB), so it never holds more than about 11 GiB, most of it file pages the system can take back.
# macOS counts little memory as free and makes room by itself, so a Mac only needs a small margin to start.
START_RAM_GIB = float(os.environ.get('ISOWORLD_START_RAM_GIB', 4 if MAC else 10))
STOP_TEMP_C = 87


def stop_ram_gib():
    """A running draw is stopped when less than this much RAM is left for everything else: 5 GiB on a 32 GB
    machine, 1.5 GiB on a 16 GB one. macOS pages and compresses on its own, so there is no floor there."""
    if 'ISOWORLD_STOP_RAM_GIB' in os.environ: return float(os.environ['ISOWORLD_STOP_RAM_GIB'])
    return 0 if MAC else 5 if ram_gib('MemTotal') >= 30 else 1.5


def _out(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True).stdout.strip()


def ram_gib(key='MemAvailable'):
    """Total ('MemTotal') or currently available memory, in GiB."""
    if MAC:
        if key == 'MemTotal': return int(_out('sysctl', '-n', 'hw.memsize')) / 2**30
        vm = _out('vm_stat'); page = int(re.search(r'page size of (\d+)', vm)[1])
        return sum(int(re.search(rf'Pages {k}:\s+(\d+)', vm)[1]) for k in ('free', 'inactive', 'speculative')) * page / 2**30
    return int(re.search(rf'{key}:\s+(\d+)', Path('/proc/meminfo').read_text())[1]) / 1048576


def _cuda_device():
    """First device visible to CUDA (the one PyTorch maps to cuda:0): None when unset, empty string when hidden."""
    raw = os.environ.get('CUDA_VISIBLE_DEVICES')
    if raw is None: return None
    first = raw.split(',', 1)[0].strip()
    return '' if not first or first in ('-1', 'NoDevFiles') else first


def _smi_num(v):
    """A number nvidia-smi printed, as an int: WSL 2 prints decimals ('32.20'), some drivers '[N/A]' (None)."""
    try: return int(float(v))
    except ValueError: return None


def gpu():
    """{kind, name, vram_mib, used_mib, temp_c} of the device the model runs on (respecting CUDA_VISIBLE_DEVICES), or None.
    kind is nvidia (what the Vancouver map was drawn on), amd or apple. used_mib and temp_c are None where the system does not report them."""
    if shutil.which('nvidia-smi'):
        dev = _cuda_device()
        if dev != '':
            cmd = ['nvidia-smi', *(['-i', dev] if dev else []), '--query-gpu=index,name,memory.total,memory.used,temperature.gpu', '--format=csv,noheader,nounits']
            p = subprocess.run(cmd, capture_output=True, text=True)
            if not p.returncode and p.stdout.strip():
                idx, name, total, used, temp = [v.strip() for v in p.stdout.strip().splitlines()[0].split(',')]
                return dict(kind='nvidia', index=int(idx), name=name, vram_mib=int(float(total)), used_mib=_smi_num(used), temp_c=_smi_num(temp))
    if MAC and platform.machine() == 'arm64':                # the model shares the machine's one memory pool
        return dict(kind='apple', name=_out('sysctl', '-n', 'machdep.cpu.brand_string') or 'Apple Silicon', vram_mib=int(ram_gib('MemTotal') * 1024), used_mib=None, temp_c=None)
    for dev in sorted(glob.glob('/sys/class/drm/card[0-9]*/device')):                                      # AMD, through the kernel's amdgpu driver
        read = lambda n: Path(dev, n).read_text().strip() if Path(dev, n).is_file() else None
        if read('vendor') == '0x1002' and read('mem_info_vram_total'):
            return dict(kind='amd', name='AMD GPU', vram_mib=int(read('mem_info_vram_total')) >> 20, used_mib=int(read('mem_info_vram_used') or 0) >> 20, temp_c=None)
    return None


def free_gib(path): return shutil.disk_usage(path).free / 2**30


def wrap(cmd):
    """ISOWORLD_WRAP may name a low-priority wrapper for every heavy child process (for a shared desktop)."""
    return os.environ.get('ISOWORLD_WRAP', '').split() + [str(c) for c in cmd]


class Busy(Exception):
    """Exit code 2."""


def ram_turn():
    """On a machine shared with other heavy jobs, ISOWORLD_RAM_LOCK names a lock file they all take in FIFO order
    before using a lot of memory. Returns the held lock (close it when done), or None when the variable is unset.
    The ticket queue in `<lock>.turns` is the protocol the Vancouver pipeline uses, so both wait in one line."""
    name = os.environ.get('ISOWORLD_RAM_LOCK')
    if not name: return None
    ram = open(name, 'rb'); turns = Path(name + '.turns'); turns.mkdir(mode=0o700, exist_ok=True)
    def queue():
        g = open(turns / 'queue.lock', 'a'); fcntl.flock(g, fcntl.LOCK_EX); return g
    with queue():
        last = max((int(q.stem) for q in turns.glob('*.ticket')), default=0)
        path = turns / f'{last + 1:020d}.ticket'; ticket = open(path, 'x'); fcntl.flock(ticket, fcntl.LOCK_EX)
    try:
        while True:
            with queue():
                head = min(turns.glob('*.ticket'))
                if head == path: break
                prev = open(head, 'rb')
                try: fcntl.flock(prev, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError: pass
                else: prev.close(); head.unlink(); continue          # a dead owner leaves a file but loses its lock
            with prev: fcntl.flock(prev, fcntl.LOCK_SH)              # sleep until the job ahead is done
        fcntl.flock(ram, fcntl.LOCK_EX)
    finally:
        with queue(): path.unlink(); ticket.close()
    return ram


def _gpu_lock_path():
    if os.environ.get('ISOWORLD_GPU_LOCK'): return Path(os.environ['ISOWORLD_GPU_LOCK'])
    g = gpu()
    return pack.home() / (f'gpu-{g["index"]}.lock' if g and g.get('index') else 'gpu.lock')


def gpu_lock(need_ram=START_RAM_GIB, max_used_mib=4000, wait_s=6 * 3600, block=True):
    """Hold the GPU lock (ISOWORLD_GPU_LOCK, default in the work folder) and wait until the card and RAM are really free.
    With block=False a lock held by another job raises BlockingIOError at once."""
    path = _gpu_lock_path(); path.touch(exist_ok=True)
    lock = open(path)
    try: fcntl.flock(lock, fcntl.LOCK_EX | (0 if block else fcntl.LOCK_NB))
    except BlockingIOError: lock.close(); raise
    t0 = time.monotonic()
    while True:
        g = gpu()
        if g and (g['used_mib'] is None or g['used_mib'] < max_used_mib) and ram_gib() >= need_ram: return lock
        if time.monotonic() - t0 > wait_s: lock.close(); raise Busy(f'GPU or RAM stayed busy: {g}, RAM {ram_gib():.1f} GiB free')
        time.sleep(15)


def draw_turn():
    """The RAM turn and the GPU lock for one draw: both, or neither. Holding one while waiting for the other could
    deadlock with a job on the same machine that takes them in the other order. Returns (ram or None, gpu lock)."""
    while True:
        ram = ram_turn()
        if not ram: return None, gpu_lock()
        try: return ram, gpu_lock(block=False)
        except BlockingIOError: ram.close(); time.sleep(20)


def guard(proc, what):
    """Watch a running child; stop it before the machine runs out of memory or the card overheats."""
    floor = stop_ram_gib()
    while proc.poll() is None:
        g = gpu()
        if (g and g['temp_c'] is not None and g['temp_c'] >= STOP_TEMP_C) or ram_gib() < floor:
            proc.kill(); raise Busy(f'stopped {what}: GPU {g and g["temp_c"]} C, RAM {ram_gib():.2f} GiB free')
        try: proc.wait(timeout=5)
        except subprocess.TimeoutExpired: pass
    return proc.returncode
