# Next phase — speed, and surviving long sessions

Written 2026-07-16, after the first successful end-to-end run.

Two goals, in this order:

1. **Make it fast enough to be useful.** Today a 48.5-minute session takes 92
   minutes. A real 1-hour session takes ~2 hours.
2. **Make a 1-hour+ session work at all.** Several limits are hard-coded at
   exactly 3600s and will bite before the CPU does.

Everything below is grounded in the measured run of session `cb2029d0`
(48.5 min of real audio, CPU-only, GTX 1650 box). No estimates where a
measurement exists.

---

## 1. Where the time actually goes

| Stage | Time | Share | Rate |
|---|---:|---:|---|
| Download + ffmpeg extract | 4s | 0.1% | — |
| Whisper `small`/int8 transcription | 14 min | 15% | 3.5× realtime |
| WhisperX wav2vec2 alignment | 10 min | 11% | 4.9× realtime |
| **pyannote diarization** | **67 min** | **73%** | **0.72× realtime** |
| Gemini analysis | 5s | 0.1% | — |
| **Total** | **92 min** | | **1.9× realtime** |

**Diarization is the whole problem.** Transcription is already fast — 3.5×
realtime on CPU. Optimising Whisper would buy nothing; optimising or removing
the diarization pass is the only change that matters.

Linear projections (diarization scales roughly linearly with duration):

| Session length | Projected wall time |
|---|---|
| 60 min | ~114 min (1.9 h) |
| 78.5 min (the full recording we trimmed) | ~150 min (2.5 h) |
| 90 min | ~171 min (2.9 h) |

---

## 2. Acceleration options, ranked by measured impact ÷ effort

### A. Move diarization (and Whisper) to the GPU — **do this first**

The box has an **NVIDIA GTX 1650, 4096 MiB VRAM, compute capability 7.5**
(Turing → real float16 support), driver 531.14, and 12.2 GB free disk. CUDA
torch wheels bundle their own runtime, so this needs **no CUDA toolkit and no
admin rights** — just a pip install (~2.5 GB).

Expected: diarization 67 min → **~5 min**; whisper 14 min → ~2 min. Overall
**92 min → ~10-15 min** for the same input. That is the single biggest lever
available today.

Risks, and they are real:
- **4 GB VRAM is the constraint.** `transcribe.py` caches the whisper, align,
  and diarize models at module level, so all three stay resident (~3 GB+
  combined in fp16). Likely needs explicit unload between stages
  (`del model; gc.collect(); torch.cuda.empty_cache()`), which the code already
  half-anticipates with its `gc.collect()`.
- `WHISPER_MODEL=large-v3` still will not fit (needs ~10 GB). Stay on
  `small` or try `medium`.
- Changes `DEVICE=cuda`, `COMPUTE_TYPE=float16` — untested on this box.

**Verification before committing:** load whisper + pyannote on GPU together and
watch `nvidia-smi` peak VRAM. If it OOMs at 4 GB, sequential load/unload is
mandatory, not optional.

### B. Use Zoom's own transcript — **investigate before building anything else**

Zoom cloud recordings usually ship a **`.vtt` transcript with speaker labels**
alongside the MP4. If iSchool's Zoom has cloud transcription enabled, that file
replaces Whisper *and* alignment *and* diarization outright — the 91 minutes
that are 99.9% of our runtime — with a download.

This would make the whole pipeline: download VTT → parse → Gemini → report.
Seconds, not hours. It also sidesteps the HuggingFace gates, the pyannote
version churn, the VRAM ceiling, and the whole ML dependency tree.

Cost: Zoom's transcription is less accurate than Whisper, and speaker labels
come from Zoom accounts rather than voice — which is *more* reliable than our
talk-time heuristic, not less.

**Unknown:** whether these recordings have it. The `cmr_byos` (bring-your-own-storage)
URL pattern suggests a Zoom setup where the transcript may or may not land in
the same bucket. **One person checking one recording folder answers this**, and
it could obsolete most of section A. Do this first — it is 10 minutes of
looking, against days of GPU work.

### C. Strip silence before diarization

The first recording we tried was **39 minutes of digital silence** (-91 dB
throughout). The second had 30 minutes we cut by hand. Zoom waiting rooms,
breaks, and dead air are normal.

Whisper's VAD already skips silence — that's why transcription is 3.5× realtime.
**pyannote does not**: it processes every second handed to it, which is exactly
why diarization is the slow stage.

Feed pyannote only the regions Whisper found speech in (or `ffmpeg
silenceremove` first, keeping an offset map to restore real timestamps).
Savings scale directly with how much dead air a session has — on a recording
like the first one, that is ~100%.

### D. Pin `num_speakers` for 1:1 sessions

`MIN_SPEAKERS=1`, `MAX_SPEAKERS=6` today, so pyannote's clustering searches the
whole range. Most sessions are 1 instructor + 1 student. Passing
`num_speakers=2` skips the search.

Cheap to try (one config value), plausibly 20-30% off diarization. Needs a way
to say "this is a 1:1" — either a submission field or a per-company default.

### E. Drop the alignment pass — 11%, and its main output is discarded

`_build_segments` reads only `start`, `end`, `speaker`, `text`. The word-level
timestamps that alignment exists to produce are **never consumed** — verified by
grep across `pipeline.py` and `schemas.py`.

It is not pure waste: alignment also sharpens segment boundaries, and
`assign_word_speakers` attributes speakers per-word when word data is present,
which is more precise at turn boundaries. But that is a quality nicety costing
10 minutes per session.

Make it a flag (`ENABLE_ALIGNMENT=false`), run one session both ways, and diff
the reports. If the scores don't move, delete the pass.

### F. Parallelise transcription and diarization

They are independent — neither consumes the other's output; `assign_word_speakers`
joins them at the end. Today they run sequentially.

On CPU they would fight for the same cores, so the gain is small. On a
GPU+CPU split (whisper on GPU, pyannote on CPU or vice versa) it is real.
Low priority until after (A).

### G. Cloud GPU (Replicate / Modal / RunPod)

The production answer for a real SaaS: no local hardware, no VRAM ceiling,
`large-v3` becomes affordable, and it scales past one machine. Roughly
$0.01-0.05 per session.

Right answer eventually; not the right *next* step, since (B) might make it
unnecessary and (A) is free.

---

## 3. What actually breaks on a 1-hour+ session

These are hard limits in the code, not performance concerns. Several trigger at
**exactly 3600s**, which a 1-hour session crosses by definition.

| # | Limit | Where | What happens |
|---|---|---|---|
| 1 | `task_time_limit=3600` | `services/jobs/celery_app.py` | Celery kills the task at 60 min. Not enforced under `--pool=solo` (no child to kill), so on Windows it silently does nothing — but it *will* fire the moment anyone runs a prefork worker on Linux. A latent trap that only appears in production. |
| 2 | `visibility_timeout=3600` | same file | **Observed today.** The 39-min task we killed was redelivered by the broker exactly one hour later and ran a second time. Any job over 60 min risks duplicate execution. |
| 3 | `MAX_DOWNLOAD_SIZE_MB=500` | `.env` | A 1-hour 1080p recording can exceed this. The 78.5-min gallery file was 135 MB, so this is close but not yet fatal. |
| 4 | RAM: 7.9 GB total, ~1.2-1.9 GB free | machine | Three models resident (~2 GB) + audio arrays. Survived 48.5 min. A 90-min session is untested and OOM strands the row (see #5). |
| 5 | No stale-session reaper | — | A crashed/OOM-killed worker leaves rows in `transcribing` forever; the UI polls them indefinitely. We produced three of these today by hand. Nothing reconciles them. |
| 6 | No sub-stage progress | `models.py` status enum | Two hours on a single "Transcribing" bar is indistinguishable from a hang. Users *will* assume it's broken — we did, twice, and we wrote it. |
| 7 | `DELETE_INTERMEDIATE_FILES=false` | `.env` | Raw video + WAV accumulate. 1 hour ≈ 135 MB video + 115 MB WAV per session, on a box with 12 GB free. |

### Minimum work to make 1-hour sessions safe

- Raise/remove `task_time_limit`; set it from a realistic multiple of duration.
- Raise `visibility_timeout` well past worst-case runtime (or enable
  `task_acks_late` + idempotency, which is the more correct fix).
- Raise `MAX_DOWNLOAD_SIZE_MB` to ~2000 once disk is understood.
- Add the stale-session reaper (a periodic task marking non-terminal rows older
  than N minutes as failed). Cheap, and it removes a whole class of confusion.
- Split status into finer states, or add a `progress_pct`. Needed regardless of
  speed work: even at 10 minutes, a blank bar is bad.

---

## 4. Recommended sequence — REVISED after the GPU benchmark

Steps 2 and 3 of the original plan are done. The GPU result kills the original
step ordering: **this laptop cannot hit "under an hour, while I wait."** At
~1.5× it turns a 92-min job into a ~48-min one for a 48-min clip — meaning a
real 60-78 min session still takes 60-78 min. The GPU is 98% utilised; there is
no headroom to reclaim.

So the question is no longer "how do we make the GPU faster" but **"how do we do
less work, or use different silicon."**

**Start here tomorrow — cheapest first, and they compound:**

1. **Strip silence before diarization (C).** The single biggest remaining lever
   on this hardware. Diarization is ~73% of runtime and pyannote processes every
   second handed to it, including dead air — and these recordings have a lot
   (the first one was 39 min of pure silence; the second had 30 min we cut by
   hand). Whisper already VAD-skips silence, which is why transcription is the
   fast stage. Feed pyannote only Whisper's speech regions. **Savings scale
   directly with dead air, and could plausibly halve real sessions.**
2. **Narrow speaker bounds (D).** Already set to `MIN_SPEAKERS=2 / MAX_SPEAKERS=3`
   in `.env` (was 1-6) but **never benchmarked** — the run that would have
   measured it was halted. Free to test.
3. **Drop alignment (E).** `ENABLE_ALIGNMENT=false` now exists. Worth 7.7 min
   (16% of the GPU run) and nothing reads its word-level output. Run one session
   both ways and diff the reports.
4. **Set `LOW_VRAM=true`** — done in `.env`, but **unbenchmarked**. It costs a
   reload per job and buys ~1 GB of activation headroom. At 96% VRAM this is
   probably load-bearing for a 60+ min session, not optional.

If 1-4 don't get a 60-min session under an hour — and they may not —
then the honest answer is:

5. **Cloud GPU (G).** An RTX/A10/L4 has tensor cores; expect 10-20× rather than
   1.5×. ~$0.01-0.05/session. This is also the only path that scales past one
   laptop, and the answer regardless if this ever serves more than one reviewer.

**Deferred:** progress granularity (#6) — still worth doing, since even a
10-minute job needs more than a blank "Transcribing" bar.

**Re-open if circumstances change:** switching Zoom cloud transcription ON for
*future* sessions (see 5. Answers) would delete 99.9% of this runtime and make
the entire speed problem moot. It cannot help existing recordings, but it is by
far the highest-leverage change available.

---

## 5. Answers (2026-07-16)

**Do the Zoom recordings include transcripts? — No.** The team previously used
the external Zoom app, which produced its own transcript. They have since moved
to internal meetings via the Zoom API, and only the recording URL is available;
no `.vtt` is exposed. **Option (B) is off the table** for existing recordings.

> Worth one look later, not now: the Zoom API's `recording_files` array *does*
> include a `TRANSCRIPT` (VTT) entry — but only when **cloud audio transcription
> is enabled** in the account's recording settings. If that switch is simply off,
> turning it on would give every *future* session a free, speaker-labelled
> transcript and delete 99.9% of our runtime. It cannot help recordings already
> made. Cheap to check; potentially the highest-leverage change in this document.

**Are sessions 1:1? — Yes, mostly.** Occasionally a parent joins for a short
meeting, but not routinely. So `num_speakers=2` is wrong as a hard default;
`min_speakers=2, max_speakers=3` still narrows the search from today's 1–6 and
stays correct when a parent is present.

**Acceptable turnaround? — "While I wait", and under 1 hour.** Their words:
past an hour it is useless, because a human could watch the session and review
it themselves in that time.

> **This is the constraint that matters most, and today we fail it.** 92 min for
> a 48.5-min session means the tool is currently *slower than the human it
> replaces*. A 1-hour session projects to ~114 min. Speed is not an optimisation
> here — it is the product working at all. Target: comfortably under 1 hour for a
> 1-hour session, ideally ~10-15 min.

**Staying on this laptop? — Undecided; start with the laptop GPU.** So (A) is
the active path. (G) stays open if 4 GB VRAM proves too tight.

## 5b. Decisions taken

- **(B) Zoom transcript — dropped** (no transcript available). Re-open only if
  cloud transcription gets switched on for future sessions.
- **(A) GPU — in progress.** The whole plan now.
- **(D) `num_speakers`** → `min=2, max=3`, not a hard 2.
- Everything else unchanged.

## 5c. Progress log

**Done and verified:**

- **The 3600s traps are gone.** `MAX_JOB_SECONDS = 4h` now drives
  `task_time_limit`, `task_soft_time_limit` (4h − 5min, catchable so the session
  gets marked FAILED with a real message instead of vanishing), and
  `visibility_timeout`. One constant, so they cannot drift apart again.
- **Stale-session reaper.** `reap_stale_sessions` task + `worker_ready` signal
  (a booting worker cleans up after the one that died) + `python -m backend.cli
  reap-stale`. Tested 11/11 on SQLite in both directions — importantly it
  *spares* live jobs (5-min-old and just-under-cutoff sessions survive), since a
  false positive would destroy hours of work.
- **`LOW_VRAM`** flag: unloads each model as its stage completes, for the 4GB card.
- **`ENABLE_ALIGNMENT`** flag: lets us A/B the 11% alignment pass.

**GPU — working, but the speedup is disappointing.**

Getting there took two fixes:

1. **Driver.** `torch 2.13.0+cu126` installed fine and `torch.cuda.is_available()`
   returned True, but no CUDA context could be created
   (`cudaErrorDevicesUnavailable`). Driver 531.14 (Mar 2023) capped out at CUDA
   12.1 against a 12.6 runtime. **Updating the driver to 610.74 fixed it** —
   diagnosis confirmed. (Worth noting the error was 46, not the textbook
   "insufficient driver" 35, which made this look less like a version gap than
   it was.)
2. **VRAM turned out to be a non-issue.** Measured, all three models resident:

   | model | VRAM |
   |---|---:|
   | whisper small/fp16 | 663 MB |
   | + wav2vec2 align | +398 MB |
   | + pyannote diarization | **+26 MB** |
   | **peak** | **1494 MB of 4096 (36%)** — 2.6 GB spare |

   The `LOW_VRAM` unload machinery was built against an estimate of ~3 GB+ and
   is **not needed**; it stays as a documented escape hatch, set false. The
   striking number is pyannote at 26 MB — its models are ~13M params. **pyannote
   is compute-bound, not memory-bound**, which is exactly why it dominated the
   CPU run.

### Measured GPU results (same 48.5-min clip, same code) — 2026-07-17

| Stage | CPU | GPU | Speedup |
|---|---:|---:|---|
| Transcription | 14 min | **7.9 min** | 1.8× |
| Alignment | 10 min | **7.7 min** | 1.3× |
| Diarization | 67 min | **>42 min, halted unfinished** | ≤1.6× |

**Verdict: the GTX 1650 is the ceiling. This is not a bug.**

357 samples through the diarization stage, taken to distinguish "weak GPU" from
"work secretly on the CPU":

```
avg GPU utilisation : 98%
avg SM clock        : 1381 MHz   (idle is 300 MHz — it is boosting)
avg power draw      : 17.6 W
worker CPU          : 117% of one core
```

The GPU is **pegged**. The work genuinely runs on it, and it is still only
~1.3–1.8× a modern CPU. TU117 **has no tensor cores** (the GTX 16 series dropped
them; only RTX 20+ have them), so `float16` buys half-precision on ordinary CUDA
cores at ~2.9 TFLOPS — nothing like tensor-core throughput. There is no fix here
short of different silicon.

Projection: ~48 min GPU-total for a 48.5-min session (vs 92 min CPU). A real
60-min session ≈ 60 min; a 78-min session ≈ 78 min. **That misses the
"under an hour, while I wait" bar**, or scrapes it with no margin.

### VRAM: the earlier measurement was wrong

| | |
|---|---:|
| weights only (measured at load) | 1494 MB / 4096 — 36% |
| **actual peak during diarization** | **3926 MB / 4096 — 96%** ⚠ |

Loading the models measures **weights**; inference **activations** are the real
consumer, and they take the card to 96% — ~170 MB from OOM, on a 48-minute clip.
A 60–78 minute session would plausibly OOM, and an OOM mid-diarization strands
the session (which is what the reaper now catches).

So the earlier conclusion "LOW_VRAM is not needed, 2.6 GB spare" was wrong.
**`LOW_VRAM=true` is the right setting on this card** — not for the reason it was
built (weights don't fit) but because unloading whisper + wav2vec2 before
diarization frees ~1 GB of activation headroom. `.env` should be flipped back.

**Disk: 6.4 GB free** (CUDA torch cost ~5 GB). A second parallel torch install is
no longer comfortable.

**A caution learned the hard way:** the machine was put to sleep mid-benchmark,
which suspends the GPU and silently inflates wall-clock timings. The first GPU
run's numbers were discarded for this reason. Idle sleep is already disabled;
only a manual sleep/lid-close can do it. Don't benchmark through one.

---

## 6. Unrelated but open, from today's run

- **The rubric assumes a complete session.** We scored a mid-session excerpt and
  got `greeting: 6` with evidence quotes that are not greetings — the model had
  no greeting to judge and reached for unrelated lines. Partial input should
  either score only applicable categories or be refused.
- **`ScoreBadge` in `app/sessions/page.tsx` duplicates the 80/60 tier
  thresholds** now living in `ScoreRing.tsx`. One source of truth.
