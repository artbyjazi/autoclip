# AutoClip local pipeline investigation

## Reliability pass 2: artifact revisions, exports and cancellation

- Pipeline jobs, manual exports and dependent clip edits now share one
  process-wide resource gate. This protects the 4 GB GPU when review exports
  and queued jobs overlap. Existing stage execution order is unchanged.
  Disconnected export requests retain ownership until their render completes.
- Trims are checked against source duration and must contain timed speech.
  Caption edits/removals are preserved within the old interval; expanding a
  trim adds raw transcript words only for the newly included interval.
  Caption edits and trim metadata are updated in one database transaction.
- Crop paths record their source interval and aspect ratio. A trim or ratio
  change triggers recomputation; legacy caches are rebuilt when their revision
  cannot be established. Review reloads crop paths and words after trims and
  ignores stale responses from previously selected clips.
- New export storage paths include clip and export IDs, so duplicate titles
  and different style versions cannot overwrite historical exports. Render
  workspaces also use the full destination identity. Media is encoded to a
  partial MP4 and published only after successful completion.
- Completion markers fingerprint source file identity, boundaries, captions,
  crop plan, style and encoder settings. Pipeline retries reuse matching
  completed outputs and create neither duplicate records nor unnecessary
  renders. Legacy exports without markers remain accessible but are not
  assumed to be safe resume checkpoints.
- Audio extraction, transcript JSON, crop JSON and silence JSON are published
  atomically. Existing WAVs are checked for expected duration and a complete
  final frame before reuse. Partial renders and temporary files are never
  treated as completed artifacts.
- Cancellation uses a shared exception across transcription, FFmpeg and face
  tracking. Active provider requests are cancelled and Ollama release still
  runs. FFmpeg progress reads cannot prevent cancellation when stdout stalls;
  stderr is drained to a temporary file to avoid pipe deadlocks.
- Shutdown requests cancellation and joins the worker thread. Interrupted jobs
  are left queued for the next startup; explicit user cancellation stays
  cancelled. Cancellation is cooperative: individual native inference calls,
  optional diarization and a scene-detection call finish before their next
  cancellation checkpoint. The gate is scoped to one application process.

Validation includes isolated regressions for duplicate titles, export history,
resume fingerprints, failed render publication, trim/caption reconciliation,
resource contention, stalled FFmpeg cancellation, provider cleanup and joined
shutdown. No new dependencies or paid API requests were introduced.

Validation results: 308 fast tests passed (43 slow/e2e/golden deselected),
19 real FFmpeg render tests passed, and 24 NASA/JWST real-media pipeline tests
passed, including unchanged export record IDs and file timestamps on resume.
Ruff, whitespace checks and the frontend production build passed. Runs used
`uv run --no-sync` with the existing project environment and the installed
FFmpeg directory on PATH. This is functional verification, not a new GPU
performance benchmark.

## Reliability pass 1: settings and highlight diagnostics

Queued jobs now validate and use their saved settings snapshot; legacy jobs
with no snapshot use global settings. Explicit runner settings still take
precedence for CLI/test callers. Invalid snapshots fail the job without
terminating the queue worker.

Highlight detection records provider/model, detected language, per-window
errors and proposed candidates, editorial rejection reasons and final count
in `work/<job_id>/highlights_diagnostics.json`. Files remain local and are
replaced atomically. They contain transcript-derived text, not API keys.
Provider failures are surfaced with their original error instead of reporting
that the content had no highlights. Candidates rejected by all editorial
checks now fail explicitly instead of completing a zero-clip job.

This pass does not alter editorial thresholds or automatically retry paid
requests. Existing failed-job transcripts and database rows remain intact.

## OpenAI testing models (2026-11-28)

Updated new-install OpenAI default to `gpt-6.2-sol`, with current Sol/Astra,
Terra and Luna suggestions. Existing saved model choices remain explicit.
The Settings model input now offers account-discovered model names and still
accepts custom identifiers. Model discovery prioritizes current suggestions
and no longer truncates the list alphabetically before newer names.
Omit custom temperature for GPT-5/GPT-6 and o-series reasoning models, which
reject that parameter; retain it for legacy and compatible models.
Reference: https://developers.openai.com/api/docs/guides/latest-model
Ollama remains configured independently. Live OpenAI inference requires an API
key and was not used to validate these changes; mocked request tests check
the parameter compatibility without sending transcripts or incurring charges.

## YouTube extraction fix (2026-11-28)

Reproduced `Requested format is not available` for video `q-35yJjK4Fo`
using the saved Firefox cookie setting. yt-dlp exposed only image formats:
Node was not enabled and the matching EJS challenge solver was absent.
Enabled the existing Node runtime (plus Deno support), added yt-dlp's
official `default` dependency group for its local solver, disabled playlist
downloads, retained diagnostic warnings, and added a format-specific error
without terminal colour escapes. No remote script downloads are enabled.

Validation: the original selector and Firefox cookies now pass a real
`--simulate` request, solve the challenge locally with Node, and select
1080p video plus audio (`399+140`). This verifies extraction and selection,
not a complete media download. No GPU or model settings changed.

`uv sync --extra gpu --extra dev` resolved dependencies but the running server
locked `autoclip.exe`. Installed the missing dependencies using
`uv pip install --python .venv\Scripts\python.exe "yt-dlp[default]"`.
Restart the server to load the code change, then finish the normal uv sync
with the server stopped if needed.

Date: 2026-11-28 (Europe/Berlin)

## Outcome

The transcription failure was reproduced and fixed. AutoClip now completes a
real-media end-to-end run locally on the RTX 3050 Laptop GPU, and the configured
Ollama model is explicitly unloaded after highlight detection so it cannot
retain most of the 4 GB VRAM into the next job.

Whisper `small` with `float16` remains the recommended configuration on this
machine. `int8_float16` saves about 358 MiB during the measured transcription,
but was about 33% slower. The Ollama cleanup is more important than quantising
Whisper because the retained Qwen model occupied about 2.30 GB of VRAM by
itself.

## Architecture and execution order

AutoClip is a single FastAPI process with a FIFO job queue. The relevant stages
are:

```text
ingest -> prepare -> transcribe -> highlights -> reframe -> captions -> export
```

- `prepare` extracts 16 kHz mono WAV audio with FFmpeg.
- `transcribe` runs faster-whisper/CTranslate2 and creates word-level timings.
- `highlights` sends transcript text only to the configured provider. Ollama is
  local and uses one request at a time.
- `reframe` uses SceneDetect and MediaPipe.
- `export` burns ASS captions and uses NVENC when its functional probe passes.
- Jobs are serialized, but Ollama is a separate process and normally retains a
  model for five minutes. That retained allocation can outlive one queued job
  and overlap the next job's Whisper stage unless it is explicitly released.

## Root cause and reproduced error

The two failed jobs in `C:\Users\ASUS\.autoclip\autoclip.db` stopped in the
transcription stage. The first persisted this exact error:

```text
Library cublas64_12.dll is not found or cannot be loaded
```

A direct faster-whisper run reproduced the same traceback while consuming the
lazy segment generator in `faster_whisper.transcribe`, at the first
CTranslate2 encoder call. Model construction itself succeeded.

Primary cause: the project virtual environment did not contain the
`nvidia-cublas-cu12` or `nvidia-cudnn-cu12` runtime packages.

Contributing repository issues:

1. `ctranslate2.get_cuda_device_count()` succeeded without loading cuBLAS or
   cuDNN, so `autoclip doctor` incorrectly reported that CUDA was usable.
2. The CUDA error handler wrapped model construction but not iteration of the
   lazy transcription result, so the UI received the raw DLL error rather than
   the actionable AutoClip message.
3. On Windows, `os.add_dll_directory()` returns a handle that must remain alive.
   AutoClip discarded it immediately, which removed the registered search path.
4. The unconstrained Windows GPU extra resolved
   `nvidia-cublas-cu12==12.9.3.13`, a release with no Windows wheel. The newest
   installable resolution selected during validation was 12.8.4.1.

## CUDA and cuDNN compatibility

Validated runtime:

| Component | Result |
| --- | --- |
| GPU | NVIDIA GeForce RTX 3050 Laptop GPU, 4096 MiB, compute capability 8.6 |
| NVIDIA driver | 621.01 |
| Driver CUDA UMD | 13.5 |
| Python | 3.11.0, 64-bit |
| CTranslate2 | 4.9.1 |
| faster-whisper | 1.2.1 |
| cuBLAS wheel | `nvidia-cublas-cu12==12.8.4.1` |
| cuDNN wheel | `nvidia-cudnn-cu12==9.28.1.4` |
| Functional DLL probe | `cublas64_12.dll` and `cudnn_ops64_9.dll` both load |
| CTranslate2 CUDA device count | Greater than zero |
| Supported compute types | float16, float32, int8, int8_float16, int8_float32, bfloat16, int8_bfloat16 |
| Real CUDA inference | Passed |

The newer driver is backward-compatible with the installed CUDA 12 user-mode
runtime. Compatibility was verified with a full inference, not inferred from
version numbers alone.

## Whisper compute-type benchmark

Input: the authorised 3:48.744 NASA/JWST sample, pre-extracted to 16 kHz mono
WAV. Model: faster-whisper `small`, English, VAD enabled, word timestamps.

| Compute type | Time | Peak total VRAM | Increment from baseline | Output |
| --- | ---: | ---: | ---: | --- |
| `float16` | 11.749 s | 2104 MiB | 939 MiB | 480 words, 33 segments |
| `int8_float16` | 15.674 s | 1749 MiB | 581 MiB | 478 words, 42 segments |

Recommendation: keep the automatic `float16` selection. Its measured peak left
roughly 2 GB of physical VRAM free, and it was materially faster. Use
`int8_float16` explicitly only if other non-AutoClip GPU applications cannot be
closed and measured memory pressure requires the extra ~358 MiB headroom.

CPU fallback is not needed on this machine. When CUDA hardware is present but
its runtime cannot be loaded, AutoClip now records the reason in `doctor` and
logs an explicit warning before selecting CPU; it does not fall back silently.

## Ollama configuration and GPU memory

Persisted configuration was verified:

```text
active_provider = ollama
model           = qwen3:4b-instruct
base_url        = http://localhost:11434
quantisation    = Q4_K_M
```

The model is installed and `/api/tags` reports a 4.0B Q4_K_M model. A real
highlight request against the 480-word transcript completed successfully in
86.676 seconds total including the 12.290-second transcription. It returned
three schema-valid candidates.

Ollama retention measurement:

| State | Measurement |
| --- | ---: |
| Ollama model `size_vram` | 2,299,265,023 bytes (~2193 MiB) |
| Total GPU usage with model retained | 3206 MiB |
| Total GPU usage after explicit unload | 852-865 MiB |

Retained Ollama plus measured Whisper float16 demand would exceed the 4096 MiB
card after display/desktop allocations. AutoClip now keeps the model loaded
across all highlight windows in one stage, then calls Ollama with
`keep_alive: 0` in a `finally` block. The post-run `/api/ps` response was empty,
confirming release even at the API level.

## Windows-specific findings

- CUDA device enumeration is not a functional cuBLAS/cuDNN test; the DLLs are
  loaded lazily on first inference.
- `os.add_dll_directory()` handles must be retained for the process lifetime.
- One published cuBLAS version in the valid version range has no Windows wheel;
  the Windows dependency excludes only that broken release.
- FFmpeg 9.1 full build is installed through WinGet and passed functional
  checks for libass, fontconfig, libx264, `h264_nvenc`, and every required
  filter. Its WinGet directory must be on the process `PATH`.
- Hugging Face emitted the expected Windows symlink-cache warning during the
  integration test. It affects cache disk efficiency, not correctness, and
  does not justify enabling Developer Mode or adding a dependency.
- WhisperX is intentionally absent and diarization is disabled. This is an
  optional feature and was not involved in the failure.

## Changes made

- `pyproject.toml`
  - Split cuBLAS markers by Windows/Linux and excluded the single Windows
    release that has no compatible wheel.
- `backend/autoclip/cuda.py`
  - Retain Windows DLL-directory handles.
  - Add a lightweight functional probe for the required cuBLAS/cuDNN DLLs.
- `backend/autoclip/system.py` and `backend/autoclip/cli.py`
  - Treat lazy CUDA runtime loadability as part of the GPU readiness result and
    show its exact failure in `doctor`.
- `backend/autoclip/pipeline/transcribe.py`
  - Translate CUDA failures raised while consuming the segment generator.
  - Log the reason whenever detected NVIDIA hardware must use CPU inference.
- `backend/autoclip/providers/base.py`, `ollama_provider.py`, and
  `pipeline/runner.py`
  - Add a provider resource-release hook and explicitly unload Ollama after the
    full highlight stage.
- `tests/test_cuda.py` and `tests/test_providers.py`
  - Cover Windows DLL handle lifetime, deferred CUDA error translation, and the
    Ollama unload request.

## Validation results

| Check | Result |
| --- | --- |
| `autoclip doctor` with installed FFmpeg on `PATH` | Ready; CUDA, NVENC, libass and Ollama all passed |
| Ruff | All checks passed |
| Unit/API suite excluding slow/e2e/golden | 279 passed, 42 deselected in 6.49 s |
| Focused CUDA/system/provider tests | 53 passed in 0.59 s |
| Real-media end-to-end suite | 24 passed in 167.37 s |
| Real Whisper small float16 transcription | Passed, 480 words |
| Real Ollama highlight generation | Passed, 3 candidates |
| Ollama cleanup | Passed; `/api/ps` empty after release |

The end-to-end suite used the authorised NASA/JWST WebM in `demo-video/` and
exercised real FFmpeg, faster-whisper CUDA inference, MediaPipe, SceneDetect,
caption generation, reframing, and export. The test's LLM answer is scripted by
design; Ollama was validated separately against the real transcript to keep the
render test deterministic.

## Operational notes

Use the project environment with both GPU and development extras when
reproducing the validation:

```powershell
uv sync --extra gpu --extra dev
autoclip doctor
```

Keep `whisper.compute_type` empty to retain hardware-based selection. The
persisted value is currently empty and resolves to `float16`. Do not enable
WhisperX unless speaker diarization is actually required; it adds substantial
PyTorch/pyannote weight and is unrelated to core clipping.

Two pre-investigation database rows remain from the original attempts: one is
failed with the captured cuBLAS error and one is marked running from the
interrupted server process. They were preserved as diagnostic evidence rather
than silently deleted or rewritten. A normal server restart requeues the
interrupted row.
