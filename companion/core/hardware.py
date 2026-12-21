"""Best-effort Local Inference inventory; missing counters are never zero-filled."""

import csv
import os
import re

try:
    import psutil
except ImportError:
    psutil = None
try:
    import pynvml as nvml
except ImportError:
    nvml = None

MIB = 1024 ** 2
ENGINE_NAMES = re.compile(r'^(llama-server|ninfer-serve|unsloth-studio|ollama|LM Studio)', re.I)


def _mib(value):
    try:
        n = int(value)
        return n if n >= 0 else None
    except (ValueError, TypeError):
        return None


def _gpus(command):
    gpus = []
    if nvml is not None:
        try:
            nvml.nvmlInit()
            try:
                for index in range(nvml.nvmlDeviceGetCount()):
                    gpu = dict(index=index, name='NVIDIA GPU', total_mib=None, used_mib=None,
                               free_mib=None, shared_used_mib=None)
                    try:
                        handle = nvml.nvmlDeviceGetHandleByIndex(index)
                        name = nvml.nvmlDeviceGetName(handle)
                        gpu['name'] = name.decode(errors='replace') if isinstance(name, bytes) else name
                        memory = nvml.nvmlDeviceGetMemoryInfo(handle)
                        gpu.update({f'{k}_mib': getattr(memory, k) // MIB for k in ('total', 'used', 'free')})
                    except nvml.NVMLError:
                        pass
                    gpus.append(gpu)
                if all(g[key] is not None for g in gpus for key in ('total_mib', 'used_mib', 'free_mib')):
                    return gpus, 'NVML'
            finally:
                nvml.nvmlShutdown()
        except nvml.NVMLError:
            pass
    rows = command(['nvidia-smi', '--query-gpu=index,name,memory.total,memory.used,memory.free',
                    '--format=csv,noheader,nounits'])
    fallback = [dict(index=int(i), name=name, total_mib=_mib(total), used_mib=_mib(used),
                 free_mib=_mib(free), shared_used_mib=None)
            for row in csv.reader(rows.splitlines(), skipinitialspace=True)
            if len(row) == 5 for i, name, total, used, free in [row] if i.isdecimal()]
    if fallback:
        by_index = {g['index']: g for g in gpus}
        for gpu in fallback:
            known = by_index.setdefault(gpu['index'], gpu)
            known.update({key: value for key, value in gpu.items() if known[key] is None or (key == 'name' and known[key] == 'NVIDIA GPU')})
        return sorted(by_index.values(), key=lambda g: g['index']), 'NVML + nvidia-smi' if gpus else 'nvidia-smi'
    return gpus, 'NVML' if gpus else None


def inventory(command, windows_ram, pid=None):
    gpus, source = _gpus(command)
    result = dict(gpus=gpus, gpu_source=source, ram=None, external=[],
                  cpu_threads=os.cpu_count(), cpu_physical_cores=None)
    if psutil is not None:
        try:
            ram = psutil.virtual_memory()
            result['ram'] = dict(total_mib=ram.total // MIB, free_mib=ram.available // MIB,
                                 process_mib=None)
            result['cpu_physical_cores'] = psutil.cpu_count(logical=False)
            try:
                result['cpu_threads'] = len(psutil.Process().cpu_affinity()) or result['cpu_threads']
            except (AttributeError, psutil.Error, OSError):
                pass
            for p in psutil.process_iter(['name']):
                if p.pid != pid and ENGINE_NAMES.match(p.info['name'] or ''):
                    result['external'].append(dict(Id=p.pid, ProcessName=p.info['name']))
            if pid:
                result['ram']['process_mib'] = psutil.Process(pid).memory_info().rss // MIB
            return result
        except (psutil.Error, OSError):
            if result['ram'] is not None:
                return result
    ram = windows_ram(pid)
    if ram:
        result['external'] = ram.pop('external', [])
        result['ram'] = ram
    return result
