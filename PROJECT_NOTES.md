# AutoClip local pipeline investigation

## Editorial pass 3: multilingual validation and selection (2026-11-29)

Hook comparison now normalizes Unicode while retaining combining marks and
all lexical fragments in each ASR timing token. Hindi, mixed-language hooks,
curly apostrophes and decomposed accented text no longer fail exact matching
because of tokenization. Sentence/clause boundaries recognize Hindi danda,
CJK and Arabic punctuation. Raw transcript words and timings are unchanged.

Validate the provider's hook against its original indices before sentence
snapping; after restoring context, store the actual refined opening as the
clip hook. A genuinely shifted hook is still rejected. Validate/refine every
proposal before deduplication, so an invalid high-score proposal cannot erase
a valid overlapping alternative. Diagnostics include refined word/time ranges
and distinguish duplicate proposals from the final rank limit.

The versioned `highlight_v2` prompt includes measured word start/end times,
detected transcript language,
and observable quality warnings. Hooks must retain their source language.
The prompt recognizes jokes/exchanges as possible payoffs, alongside advice
and explanations. Out-of-window indices trigger the existing schema-repair
retry instead of silently being expanded to cover an entire window.

Ollama windows are limited to 120 timing tokens / 120 seconds, with bounded
overlap, to reduce context pressure on the 4 GB setup. Hosted windows have a
1200-word ceiling. This may increase the number of local requests on long
videos; it is not a speed optimization or a larger model/context allocation.
No dependencies, paid reranking calls or GPU settings were added.

Quality warnings flag replacement characters, runs of at least four repeated
words, missing sentence punctuation and timings over three seconds. They are
reported in progress/logs and local highlight diagnostics, not treated as
accuracy estimates or automatic rejection. Intentional short repetitions no
longer receive the old blanket transcription penalty.

Read-only checks on the failed Hindi transcript found replacement characters,
up to 17 consecutive repeated words and 7 tokens longer than three seconds.
The forced-English transcript had up to 12 consecutive repetitions. These
symptoms still require source/transcript review; selection fixes cannot
reconstruct missing or incorrect speech.

Boundary padding is constrained by adjacent transcript speech. Duration limits
remove optional room tone before selected speech, preventing a cap from cutting
the final captioned word. Sentence snapping still uses ASR segments as fallback
evidence; this pass does not add a full punctuation-restoration model or claim
that every segment is a complete semantic thought.

The previous prompt returned valid empty output on a local JWST excerpt. The
new version explicitly accepts coherent explanatory drafts with a weaker hook
while still rejecting incomplete/filler spans. Extraction defaults to
temperature 0 to reduce sampling variance (supported callers can override it).
A live `qwen3:4b-instruct` check on that excerpt accepted one 17.32-second clip
with an adjusted score of 85 and opening "in order to see the very first
galaxies". The provider was released in a `finally` block. This single English
smoke test is not an editorial benchmark or proof of Hindi transcription
accuracy; the full failed Hindi video was not reprocessed.

Small hardening fixes from the review also enforce resolved-path containment
for SPA static files, distinguish OpenAI insufficient-quota errors from rate
limits, limit response-format retries to that parameter, and make the yt-dlp
updater prefer uv with the active project interpreter and its local solver
extra. No actual package upgrade or hosted inference was used in validation.

Final verification: 329 fast tests passed (43 slow/e2e/golden deselected),
24 real-media NASA/JWST pipeline tests passed, and Ruff/whitespace checks
passed. Ollama `/api/ps` reported zero loaded models after the live local test.
Commands used the existing environment through `uv run --no-sync`.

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

## Priority fixes and controlled model comparison — 2026-11-29

The Llama investigation found accepted clips with unverifiable hooks, an
unfinished ending and a 13-second internal pause. Model age alone does not
explain quality: the previous Qwen and Llama runs also used different pipeline
conditions. These changes address observable failures before model tuning.

- Require a hook grounded in the proposed transcript span. Reject missing,
  fabricated or shifted hooks, unfinished sentence endings, and internal
  speech gaps over 2.5 seconds. Do not fill the requested count with rejected
  selections. This is intentionally conservative and can return fewer clips.
- Retain the exact JWST transcript as a regression fixture, including both
  problematic Llama proposals and a valid complete selection.
- Add `autoclip.evaluation`, which freezes transcript, prompt, windows and
  settings for sequential local Ollama comparisons. Its default is plan-only;
  `--run` performs inference and releases each model afterward. Reports contain
  hashes, prompts, rejection decisions, timings and observed runtime placement.
- Hold resource locks until underlying work finishes even after repeated request
  cancellation. Serialize edits and exports per clip; ordinary edits and valid
  cached crop reads no longer wait on unrelated GPU work. Block edits to clips
  whose own pipeline is still running.
- Validate settings before persistence and reject invalid providers, caption
  presets and duration limits before creating jobs.
- Protect unsaved captions during selection, navigation, trimming and export;
  provide save/discard controls. Saved manual text bypasses automatic cleanup.
- Subscribe to job events before reading the initial snapshot, retain terminal
  events under queue pressure, and reconcile browser progress periodically.
- Share backend caption cleanup/grouping between saved preview and export.
  Browser fonts and animation remain an approximation of the libass renderer.

Controlled local test (one English excerpt, words 90–176; temperature zero;
15–35 seconds; maximum three clips):

| Model | Time | Accepted clips | Errors |
| --- | --- | --- | --- |
| `qwen3:4b-instruct` | 41.405 s | 1 | 0 |
| `llama3.1:8b` | 49.551 s | 0 | 0 |

Both models were unloaded afterward. Ollama reported approximately 2.30/2.33 GB
GPU residency, respectively, with total runtime sizes of 7.91/9.55 GB. This is
partial GPU placement, not evidence of full GPU residency; the 4 GB laptop GPU
remains a constraint. One excerpt is insufficient for a general model ranking.
The local report is `comparison-results/jwst-excerpt.json` (ignored by Git).
No paid provider was called and no dependency was added.

Reproduce with the existing uv environment:

```powershell
uv run --no-sync python -m autoclip.evaluation --transcript tests/fixtures/jwst_editorial.json --first-word 90 --last-word 176 --run --output comparison-results/jwst-excerpt.json
```

Validation: the final fast suite passed 345 tests (43 deselected).
Ruff and `git diff --check` passed; the complete caption suite
passed 39 tests. The frontend TypeScript/Vite production build passed.
Real-media end-to-end and FFmpeg render tests passed: 43 tests in 98.85 seconds,
using the existing NASA/JWST video and a scripted LLM answer. This verifies the
rendering pipeline independently of the live Ollama comparison above.

## Remaining review fixes — 2026-11-29

Addressed all six remaining implementation issues from the follow-up review.
No dependencies were added, application settings/secrets were not changed, and
no hosted inference was used for verification.

### Cache provenance and safe retries

Existence-only checks allowed an old WAV, transcript, silence map, selection or
crop path to survive changed inputs. Versioned atomic cache markers now verify
artifact contents and the inputs relevant to each stage: source SHA-256,
Whisper settings, audio, transcript (including segments and language), detection
settings, provider/model/endpoint, prompt contents, clip bounds and reframing
configuration. Thumbnail manifests also verify the actual files. Export
fingerprints now include source content, audio-only mode and renderer version.
Hashing streams files in 1 MB chunks to bound memory use.

Legacy intermediates without provenance are rebuilt. If existing clips would
need replacement, the runner stops with an instruction to create a new job;
existing clips, titles, edits and exports are preserved. Matching retries still
reuse reviewed selections and completed exports. An empty successful selection
is also cached, avoiding an unnecessary repeated model request.

### Review requests and faithful preview

Review state is scoped to its job ID, and initial requests ignore responses
after cleanup. Caption, ratio and trim mutations block competing edits/selection
until completion. Router-level navigation is blocked while captions are dirty
or being saved, including browser back and the application header links.

After a successful export, the player switches to that actual rendered file
with clip-relative timing and no duplicate browser caption/crop overlays. Users
can return to the source preview. Content edits invalidate the rendered preview;
the source view explicitly identifies its caption appearance as approximate.
This provides exact libass fonts, animation, audio and framing for final review
without adding a browser subtitle engine or rendering twice.

### Literal subtitles and audio-only sources

User text previously entered ASS override syntax directly, and the ASS-to-SRT
conversion could discard literal braces or interpret backslash sequences.
ASS text now escapes braces and places an invisible word joiner after literal
backslashes, preventing escape interpretation while retaining the visible
backslash glyph. Generated styling tags remain separate. SRT is written as
plain timed text with HTML metacharacters escaped, preserving literal braces
and backslashes. The implementation follows the actual
[libass escape parser](https://github.com/libass/libass/blob/master/libass/ass_parse.c).

Audio-only export previously referenced a nonexistent `[0:v]` stream. It now
uses a finite dark background at the requested aspect ratio/frame rate, burns
captions onto it and maps the original audio. The background bypasses source
crop geometry. Both automatic pipeline exports and review-page exports carry
the source's video capability into the renderer.

### Provider connectivity checks

Anthropic health checks previously generated a one-token response. They now
retrieve model metadata and close the client, using the documented
[model retrieval endpoint](https://platform.claude.com/docs/en/api/http/models/retrieve).
The status explicitly says generation was not tested. Tests mock the service
and assert that message generation is never called; no real paid credentials
were used.

### Expanded local model checks and validation

Added two controlled passages to the earlier comparison. Each model receives
the same frozen prompt/window/settings for each passage (15–35 seconds,
temperature zero, up to three clips).

| Passage (word indices) | Qwen seconds / accepted | Llama seconds / accepted |
| --- | --- | --- |
| Opening, 0–89 | 33.641 / 0 | 53.503 / 0 |
| Infrared explanation, 90–176 (previous pass) | 41.405 / 1 | 49.551 / 0 |
| Research, 292–381 | 24.389 / 0 | 56.531 / 0 |

All six model runs had zero provider errors. Rejections include unverifiable
hooks and invalid duration/boundaries. Ollama `/api/ps` was empty after the new
runs. Reports are in the ignored `comparison-results/` directory. These three
passages come from one English NASA/JWST video; they expose contract failures
but do not establish general editorial quality across genres or languages.
Model output quality remains dependent on source material and instruction
following; these fixes do not promise a clip from every video.

- Fast regression suite: **355 passed**, 47 deselected.
- Real-media end-to-end and render suite: **47 passed** in 109.22 seconds.
- Final literal-caption renderer check: **1 passed** after the backslash fix.
- Final background-only graph checks: **3 passed**, covering all aspect ratios.
- Ruff, formatting, whitespace checks and frontend TypeScript/Vite build passed.
- Live browser interaction could not be verified because the browser access
  host was unavailable; the frontend was checked through its production build.
