"""Own one local inference child; never adopt an external process."""

import json
import os
from pathlib import Path
import re
import socket
import subprocess as sp
from companion.core.hardware import inventory
from companion.core.settings import atomic_write_text
from threading import Event, RLock, Thread
import time
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, Field


Percent = Annotated[int, Field(ge=5, le=50, strict=True)]


class MemoryProtection(BaseModel):
    ram_percent: Percent = 25
    vram_percent: Percent = 15
    gpu_percent: dict[Annotated[int, Field(ge=0)], Percent] = Field(default_factory=dict)


class Options(BaseModel):
    model: str
    devices: list[int] = Field(default_factory=list, max_length=16)
    split: str = Field('', pattern=r'^(\d{1,4}(,\d{1,4}){0,15})?$', max_length=80)
    layers: int = Field(-1, ge=-1, le=10000)
    experts: Literal['default', 'device', 'host', 'disk'] = 'default'
    expert_layers: int = Field(0, ge=0, le=10000)
    expert_host: int | None = Field(None, ge=0)
    expert_cache: int | None = Field(None, ge=0)
    context: int = Field(4096, ge=512, le=1048576)
    kv: Literal['default', 'f16', 'q8_0', 'q4_0', 'bf16', 'int8', 'fp8'] = 'default'
    kv_cpu: bool = False
    flash: Literal['auto', 'on', 'off'] = 'auto'
    batch: int = Field(0, ge=0, le=8192)
    threads: int = Field(0, ge=0, le=512)
    parallel: int = Field(1, ge=1, le=64)
    tensor: bool = False
    mtp: bool = False
    vision: bool = False


class NInfer:
    suffix = '.ninfer'
    plan = '--memory-plan'

    @staticmethod
    def args(path, o, port, reserve):
        if o.kv not in ('default', 'bf16', 'int8', 'fp8'):
            raise ValueError('Unsupported NInfer KV type')
        if o.batch and o.batch % 128:
            raise ValueError('NInfer prefill chunk must be a multiple of 128')
        args = [str(path), '--host', '127.0.0.1', '--port', str(port), '--model-id', path.stem,
                '--max-context', str(o.context), '--max-concurrency', str(o.parallel),
                '--kv-capacity', 'auto', '--spec', 'mtp' if o.mtp else 'none',
                '--no-cuda-graph', '--host-cache-mib', '0', '--embedding-residency', 'device']
        args += ['--kv-headroom-mib', str(reserve)]
        if len(o.devices) == 1:
            args += ['--device', str(o.devices[0])]
        elif o.devices:
            args += ['--devices', ','.join(map(str, o.devices))]
            if o.tensor:
                args += ['--tensor-parallel']
        if o.experts != 'default':
            args += ['--expert-residency', o.experts]
        if o.experts == 'host':
            args += ['--expert-locked-mib', '0']
            if o.expert_host is not None:
                args += ['--expert-host-mib', str(o.expert_host)]
            if o.expert_cache is not None:
                args += ['--expert-cache-mib', str(o.expert_cache)]
        if o.kv != 'default':
            args += ['--kv-dtype', o.kv]
        if o.batch:
            args += ['--prefill-chunk', str(o.batch)]
        if o.threads:
            if o.threads > 256:
                raise ValueError('NInfer supports at most 256 expert CPU threads')
            args += ['--expert-cpu-threads', str(o.threads)]
        if o.vision:
            args += ['--vision', '--vision-residency', 'overlay']
        return args


def projector(path):
    candidates = list(path.parent.glob('mmproj*.gguf'))
    if len(candidates) != 1:
        raise ValueError('Vision requires exactly one mmproj*.gguf beside the model')
    return candidates[0]


class Llama:
    suffix = '.gguf'
    plan = None  # llama-server does not expose a portable standalone memory planner.

    @staticmethod
    def args(path, o, port):
        if o.kv not in ('default', 'f16', 'q8_0', 'q4_0'):
            raise ValueError('Unsupported llama.cpp KV type')
        if o.split and (len(o.split.split(',')) != len(o.devices) or not any(map(int, o.split.split(',')))):
            raise ValueError('Enter one GPU split weight per selected device, with at least one nonzero weight')
        args = ['--model', str(path), '--host', '127.0.0.1', '--port', str(port), '--alias', path.stem,
                '--ctx-size', str(o.context), '--parallel', str(o.parallel), '--flash-attn', o.flash]
        if o.layers >= 0:
            args += ['--n-gpu-layers', str(o.layers)]
        if o.split:
            args += ['--tensor-split', o.split]
        if o.experts == 'host':
            args += ['--cpu-moe']
        elif o.expert_layers:
            args += ['--n-cpu-moe', str(o.expert_layers)]
        if o.kv_cpu:
            args += ['--no-kv-offload']
        if o.kv != 'default':
            args += ['--cache-type-k', o.kv, '--cache-type-v', o.kv]
        if o.batch:
            args += ['--batch-size', str(o.batch)]
        if o.threads:
            args += ['--threads', str(o.threads)]
        if o.mtp:
            args += ['--spec-type', 'draft-mtp']
        if o.vision:
            args += ['--mmproj', str(projector(path))]
        else:
            args += ['--no-mmproj-auto']
        return args


ENGINES = {'ninfer': NInfer, 'llama': Llama}


def command(args, timeout=4):
    try:
        return sp.check_output(args, stderr=sp.DEVNULL, text=True, timeout=timeout,
                               creationflags=getattr(sp, 'CREATE_NO_WINDOW', 0)).strip()
    except (OSError, sp.SubprocessError):
        return ''


def _windows_ram(pid):
    if os.name == 'nt':
        # Arguments are internal constants or the PID of a child we own.
        script = ('$o=Get-CimInstance Win32_OperatingSystem; '
                  '$p=Get-Process -Id ' + str(pid or 0) + ' -ErrorAction SilentlyContinue; '
                  '$x=@(Get-Process | Where-Object { $_.Id -ne ' + str(pid or 0) +
                  " -and $_.ProcessName -match '^(llama-server|ninfer-serve|unsloth-studio|ollama|LM Studio)' } | Select-Object Id,ProcessName); "
                  '@{total_mib=[int]($o.TotalVisibleMemorySize/1024); free_mib=[int]($o.FreePhysicalMemory/1024); '
                  'process_mib=if($p -and $p.Id){[int]($p.WorkingSet64/1MB)}else{$null}; external=$x} | ConvertTo-Json -Compress')
        raw = command(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script], 8)
        if raw:
            try:
                return json.loads(raw)
            except ValueError:
                pass
    return None


def telemetry(pid=None):
    return inventory(command, _windows_ram, pid)


def memory_free(hardware):
    ram = hardware.get('ram') or {}
    return {'RAM': ram.get('available_mib', ram.get('free_mib')),
            **{f'GPU {g["index"]}': g.get('free_mib') for g in hardware.get('gpus', [])}}


def reserve_floors(hardware, o, engine, policy):
    ram = hardware.get('ram') or {}
    gpus = {g['index']: g for g in hardware.get('gpus', [])}
    if engine == 'llama' and o.layers == 0 and o.kv_cpu and not o.devices:
        ids = []
    else:
        ids = o.devices or list(gpus)
        if not ids and (engine == 'ninfer' or not hardware.get('gpu_source')):
            raise ValueError('GPU inventory unavailable; verify GPU telemetry or explicitly select CPU-only for llama.cpp.')
    def floor(total, percent, name):
        if not total or total < 0:
            raise ValueError(f'{name} capacity unavailable; memory protection cannot start.')
        return (total * percent + 99) // 100
    floors = {f'GPU {i}': floor(gpus.get(i, {}).get('total_mib'), (policy.gpu_percent.get(i, policy.vram_percent) if engine == 'llama' else policy.vram_percent), f'GPU {i} dedicated VRAM') for i in ids}
    if engine == 'ninfer':
        floors = dict.fromkeys(floors, max(floors.values()))  # One native floor, in MiB, for all selected GPUs.
    return {'RAM': floor(ram.get('total_mib'), policy.ram_percent, 'System RAM'), **floors}, ids


def memory_budget(free, floors, *, startup=False):
    budget = {}
    for resource, reserve in floors.items():
        available = free.get(resource)
        if available is None:
            raise ValueError(f'{resource} available memory telemetry is missing.')
        if available < reserve or (startup and available == reserve):
            raise ValueError(f'{resource}: {available} MiB available; {reserve} MiB reserved. Free memory or adjust the reserve.')
        budget[resource] = available - reserve
    return budget


_REPORT_SIZE = r'([\d.,]+)\s*(GiB|MiB|KiB|B)'


def native_allocations(text):
    def size(hit):
        return float(hit[1].replace(',', '')) * {'gib': 1024, 'mib': 1, 'kib': 1/1024, 'b': 1/1048576}[hit[2].lower()]
    usage = {}
    vision_pinned = 0
    for line in text.splitlines():
        device = re.search(r'\bdevice (\d+)\s*\|(.+)', line)
        if device:
            parts = re.findall(r'\|\s*(?:weights|state|workspace|expert cache|KV(?: cache)?)\s+' + _REPORT_SIZE, '|' + device[2], re.I)
            if parts:
                usage[f'GPU {device[1]}'] = sum(size((None, *part)) for part in parts)
        pinned = re.search(r'\bhost\s*\|\s*' + _REPORT_SIZE + r' of pinned weights', line)
        if pinned:
            usage['RAM'] = size(pinned)
        vision = re.search(r'\bimage encoder blocks in pinned memory \(' + _REPORT_SIZE, line)
        if vision:
            vision_pinned = size(vision)
    if vision_pinned:
        usage['RAM'] = usage.get('RAM', 0) + vision_pinned
    return usage


class LocalInference:
    def __init__(self, config):
        settings = config.get('local_inference', {})
        self.roots = [Path(p).resolve() for p in settings.get('model_dirs', [])]
        self.engines = {e: Path(p).resolve() for e, p in settings.get('engines', {}).items() if e in ENGINES and p}
        self.port = int(settings.get('port', 8808))
        if not 1024 <= self.port <= 65535:
            raise ValueError('Invalid local inference port')
        self.base = f'http://127.0.0.1:{self.port}/v1'
        self.data = Path(config.get('paths', {}).get('data') or 'data') / 'local-inference'
        self.log = self.data / 'engine.log'
        self.guard = RLock()
        self.child = self.options = None
        self.started = 0.0
        self.state = 'idle'
        self.model_id = ''
        self.detail = ''
        self.watch = None
        self._fit_cache = None
        self.memory_warning = ''

    def models(self):
        models = {}
        for root in self.roots:
            for folder, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if not Path(folder, d).is_symlink()]
                for name in files:
                    file = Path(folder, name)
                    for engine, adapter in ENGINES.items():
                        if file.suffix.lower() != adapter.suffix or engine not in self.engines:
                            continue
                        shard = re.search(r'-(\d{5})-of-\d{5}\.gguf$', name, re.I)
                        if name.lower().startswith('mmproj') or (shard and shard[1] != '00001'):
                            continue
                        try:
                            real = file.resolve(strict=True)
                            if real.is_relative_to(root) and real.is_file() and real.stat().st_size:
                                models[str(file)] = {'path': str(file), 'engine': engine, 'name': name}
                        except (OSError, RuntimeError):
                            continue
        return sorted(models.values(), key=lambda m: m['name'].lower())

    def _resolve(self, o):
        path = Path(o.model)
        real = path.resolve(strict=True)
        if not any(real.is_relative_to(root) for root in self.roots) or not real.is_file():
            raise ValueError('Model must be a local file inside a configured model directory')
        engine = next((e for e, a in ENGINES.items() if a.suffix == path.suffix.lower()), '')
        exe = self.engines.get(engine)
        if exe is None or not exe.is_file() or exe.suffix.lower() not in ('', '.exe'):
            raise ValueError('Set a valid server executable for this engine in config/system.yaml')
        if len(set(o.devices)) != len(o.devices) or any(not 0 <= n <= 63 for n in o.devices):
            raise ValueError('GPU indices must be distinct and between 0 and 63')
        if engine == 'llama' and o.vision:
            if not any(projector(path).resolve(strict=True).is_relative_to(root) for root in self.roots):
                raise ValueError('Projector must be within a configured directory')
        return engine, exe, path

    def _request(self, path, method='GET', **kw):
        with httpx.Client(trust_env=False, timeout=3) as client:
            response = client.request(method, self.base + path, **kw)
            response.raise_for_status()
            return response.json()

    def protection(self):
        with self.guard:
            file = self.data / 'memory-protection.json'
            return MemoryProtection.model_validate_json(file.read_text(encoding='utf-8')) if file.exists() else MemoryProtection()

    def save_protection(self, policy):
        with self.guard:
            if self.child is not None:
                raise ValueError('Unload or cancel the current operation before changing memory protection.')
            self.data.mkdir(parents=True, exist_ok=True)
            atomic_write_text(str(self.data / 'memory-protection.json'), policy.model_dump_json())
            return policy

    def llama_fit_targets(self):
        with self.guard:
            exe = self.engines.get('llama')
            if not exe or not exe.is_file():
                return False
            mtime = exe.stat().st_mtime_ns
            if self._fit_cache is None or self._fit_cache[0] != mtime:
                help_text = command([str(exe), '--help'])
                self._fit_cache = (mtime, '--fit-target' in help_text) if help_text else None
            return self._fit_cache is not None and self._fit_cache[1]

    def _model_ready(self, expected):
        try:
            entries = self._request('/models')['data']
            return any(isinstance(entry, dict) and entry.get('id') == expected for entry in entries)
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            return False

    def status(self):
        with self.guard:
            return dict(state=self.state, endpoint=self.base if self.state == 'ready' else '',
                        model_id=self.model_id, detail=self.detail, pid=self.child.pid if self.child else None,
                        memory_warning=self.memory_warning, can_restart=self.options is not None,
                        elapsed_seconds=int(time.monotonic() - self.started)
                        if self.state in ('loading', 'planning', 'preflight') else None)

    def _check_port(self):
        with socket.socket() as sock:
            try:
                sock.bind(('127.0.0.1', self.port))
            except OSError:
                raise ValueError('Endpoint port is already in use; no external process was stopped') from None

    def _spawn(self, args, env, state):
        self.data.mkdir(parents=True, exist_ok=True)
        if self.log.exists():
            self.log.replace(self.log.with_name('engine.previous.log'))
        with self.log.open('wb') as output:
            self.child = sp.Popen(args, cwd=Path(args[0]).parent, stdout=output, stderr=sp.STDOUT, env=env,
                                  creationflags=getattr(sp, 'CREATE_NO_WINDOW', 0))
        self.state, self.detail = state, ''
        self.started = time.monotonic()

    def start(self, o, *, plan=False):
        with self.guard:
            if self.child is not None:
                raise ValueError('Unload or cancel the current operation first')
            engine, exe, path = self._resolve(o)
            adapter = ENGINES[engine]
            if plan and not adapter.plan:
                raise ValueError('This adapter has no verified standalone native memory planner')
            if not plan:
                self._check_port()
            hardware = telemetry()
            policy = self.protection()
            fit_targets = engine == 'llama' and self.llama_fit_targets()
            if not fit_targets:
                policy = policy.model_copy(update={'gpu_percent': {}})
            floors, ids = reserve_floors(hardware, o, engine, policy)
            budget = memory_budget(memory_free(hardware), floors, startup=True)
            env = os.environ.copy()
            if engine == 'ninfer':
                # Pin the detected selection so the planner and load target the same devices.
                o_engine = o.model_copy(update={'devices': ids})
                if o.experts == 'host':
                    if o.expert_host is not None and o.expert_host > budget['RAM']:
                        raise ValueError('Pinned expert budget exceeds RAM available after the reserve.')
                # Preserve NInfer's WDDM-aware pinned budget when automatic.
                args = adapter.args(path, o_engine, self.port, floors[f'GPU {ids[0]}'])
            else:
                args = adapter.args(path, o, self.port)
                env['CUDA_VISIBLE_DEVICES'] = ','.join(map(str, ids)) if ids else '-1'
                if ids and fit_targets:
                    args += ['--fit-target', ','.join(str(floors[f'GPU {i}']) for i in ids)]
            args.insert(0, str(exe))
            stage = 'planning' if plan else ('preflight' if adapter.plan else 'loading')
            self._spawn(args + ([adapter.plan] if adapter.plan else []), env, stage)
            self.model_id = path.stem
            if not plan:
                self.options = o
            self.watch = Event()
            Thread(target=self._monitor, args=(self.watch, floors, args, env), daemon=True).start()

    def _finish_plan(self, free, floors, args, env):
        budget = memory_budget(free, floors, startup=True)
        usage = native_allocations(self.tail())
        if set(usage).difference(floors) or not set(floors).difference({'RAM'}).issubset(usage):
            raise ValueError('Native planner did not report allocations for the selected GPUs. See engine log.')
        for resource, used in usage.items():
            if used > budget[resource]:
                raise ValueError(f'Native plan: {resource} reports {used:.0f} MiB of allocations but only {budget[resource]} MiB is available after reserve. Reduce context or offload, or free memory.')
        if self.state == 'preflight':
            self._check_port()
            self._spawn(args, env, 'loading')
        else:
            self.child = None
            self.state = 'planned'

    def _monitor(self, watch, floors, args, env):
        misses = 0
        while not watch.wait(1):
            with self.guard:
                child = self.child
                if self.watch is not watch or child is None:
                    return
                expected = self.model_id if self.state == 'loading' and child.poll() is None else None
            # Probe outside the guard so cancellation is not blocked by HTTP.
            ready = expected is not None and self._model_ready(expected)
            try:
                free = memory_free(telemetry())
            except (OSError, ValueError):
                free = {}
            with self.guard:
                if self.watch is not watch or self.child is not child:
                    return
                try:
                    code = child.poll()
                    planning = self.state in ('planning', 'preflight')
                    if ready and code is None and self.state == 'loading':
                        self.state = 'ready'
                    if code is not None:
                        if not planning or code != 0:
                            raise ValueError(f'Engine exited with code {code}. See engine log.')
                    elif self.state != 'ready' and time.monotonic() - self.started > (180 if planning else 600):
                        raise ValueError('Engine operation timed out. See engine log.')
                    # Don't let a missing counter mask another resource's measured breach.
                    present = {k: v for k, v in floors.items() if free.get(k) is not None}
                    memory_budget(free, present)
                    missing = floors.keys() - present.keys()
                    misses = misses + 1 if missing else 0
                    self.memory_warning = f'Memory telemetry temporarily unavailable: {", ".join(sorted(missing))} ({misses}/3).' if missing else ''
                    if misses >= 3:
                        raise ValueError('Required memory telemetry missing for three consecutive samples.')
                    if code == 0 and not missing:
                        self._finish_plan(free, floors, args, env)
                except (ValueError, OSError) as exc:
                    self.stop()
                    self.state, self.detail = 'error', str(exc)
                    return

    def stop(self):
        with self.guard:
            if self.watch is not None:
                self.watch.set()
                self.watch = None
            p = self.child
            if p and p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=4)
                except sp.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=4)
            self.child = None
            self.state, self.model_id, self.detail, self.memory_warning = 'idle', '', '', ''

    def restart(self):
        with self.guard:
            if self.options is None:
                raise ValueError('No previous managed load to restart')
            self.stop()
            self.start(self.options)

    def test(self):
        with self.guard:
            self._poll()
            if self.state != 'ready':
                raise ValueError('Managed model is not ready')
            return self._request('/models')

    def tail(self):
        with self.guard:
            if not self.log.exists():
                return ''
            with self.log.open('rb') as stream:
                stream.seek(max(0, self.log.stat().st_size - 24576))
                return stream.read(24576).decode('utf-8', errors='replace')

    def presets(self):
        with self.guard:
            file = self.data / 'presets.json'
            return json.loads(file.read_text(encoding='utf-8')) if file.exists() else {}

    def save(self, options):
        with self.guard:
            self._resolve(options)
            data = self.presets()
            data[options.model] = json.loads(options.model_dump_json())
            self.data.mkdir(parents=True, exist_ok=True)
            atomic_write_text(str(self.data / 'presets.json'), json.dumps(data, indent=2))
