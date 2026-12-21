# Local Inference

This workspace manages one child engine in a single JeanetteCompanion server process. The existing **Inference** workspace still configures Chat's provider; loading a local model does not change Chat or stop external engines.

Create `<configured data directory>/local-inference/config.yaml` on the server and restart JeanetteCompanion normally (one worker, no dev reloader while managing a model). Example using placeholder paths:

```yaml
port: 8808
model_dirs:
  - 'D:\path\to\local-models'
engines:
  ninfer: 'D:\path\to\ninfer-serve.exe'
  llama: 'D:\path\to\llama-server.exe'
```

These are trusted machine-local settings, not editable through the web API. Configure specific model directories rather than drive roots. The workspace lists `.ninfer` models, standalone GGUFs, and the first shard of split GGUFs. Keep all shards together. For GGUF vision, place one `mmproj*.gguf` beside the model and enable Vision. MTP is opt-in and requires support in both the installed runtime and the model.

Use **Memory plan** for NInfer's native per-device and host estimates before loading. The bundled llama-server build fits allocations during startup but does not expose a supported standalone pre-load plan; the workspace does not estimate its requirements from file size. Logs report native initialization progress. Per-GPU VRAM and total RAM are system-wide; managed process RAM is the working set. Windows/NVIDIA telemetry is best-effort.

### Memory protection

The workspace saves reserves independently of model presets in `local-inference/memory-protection.json` under the application data directory. RAM defaults to **25%** and dedicated VRAM to **15%**; both are adjustable from **5–50%** in 1% increments. Unload a managed model to change its policy. The dashboard shows the reserve and remaining budget (currently available minus reserve) per resource. Shared GPU memory never counts as dedicated VRAM.

- **Preflight:** Missing required telemetry or no budget blocks planning and loading. NInfer takes one uniform native auto-KV headroom value, so mixed GPUs use the largest selected GPU's reserve in MiB on every selected device. A fresh NInfer plan runs before each load or restart. It checks reported per-device allocations and known pinned host allocations against the current budget before starting the server. The aggregate runtime figure is not added to per-device values: it may overlap and does not identify device placement. Missing allocation breakdowns are not guessed.
- **llama.cpp:** No standalone forecast is available. Builds exposing `--fit-target` receive per-device margins, with optional percentage overrides in Advanced. Startup fitting adjusts only what the engine can fit; it is not a hard cap. Explicit CPU-only operation (zero GPU layers, KV offload disabled, no selected GPU) needs RAM telemetry but not GPU telemetry.
- **Runtime:** The managed process is monitored during planning, loading and serving, even with the workspace closed. A measured breach triggers the existing terminate/wait/kill path; missing required readings must persist for three consecutive samples. External engines are never terminated. On Windows, process termination may be abrupt and interrupt requests.

This is best-effort protection, not an OS reservation or quota. Native reports may omit KV bytes, transient compute buffers, runtime overhead, or allocations made later (for example during vision requests). Samples can lag on WDDM; an allocation spike or another process can exhaust headroom between readings. `psutil` and `nvidia-ml-py` are optional; Windows OS counters and `nvidia-smi` remain available as fallbacks.

After **Load** reaches `ready`, test the endpoint and copy the settings to AiderDesk as an OpenAI-compatible provider. The endpoint binds to `127.0.0.1` and is intended for trusted local clients; it is separate from the authenticated management API. Streaming, vision, and tool calling go directly to the engine, subject to runtime, model, and template support. **Restart** reuses the last managed load settings; **Save preset** stores the current settings per model. **Cancel** stops an ongoing managed load or plan. If a separate application owns the configured port, choose a free port or stop that application yourself.

Presets, the latest raw engine log, and its previous run are stored in the same local data directory. Use **Unload** before closing if you want to release resources immediately; normal server shutdown also stops the managed child.

### Dashboard browser smoke

Run `node tests/local_inference_browser.cjs` with Node 22+ and an existing Chromium browser. Set `COMPANION_CHROMIUM` to its executable path and optionally `COMPANION_SCREENSHOTS` to an output directory. The smoke uses the real UI modules and styles with fixture telemetry and planner responses; it does not load a model or require inference hardware.
