# Campaign-aware highlights

Use **Campaigns** to create, edit, duplicate or archive a profile. Select an
active profile on the New page before entering a URL or uploading media. Generic
highlights remain available. The Foltyn GTA 6 example is created once when the
database is upgraded; it can be edited or archived like any other profile.

The campaign's selection preferences and category influence the highlight
request. Global clip settings are overridden by campaign duration and count
defaults, then by options explicitly set for the job. The complete profile is
snapshotted when the job is created, so editing the profile does not change a
queued job or its retries. Archived profiles cannot be selected for new jobs.

Selection guidance is capped at 3,000 characters, but context usage still
depends on the model, transcript and language. Publishing requirements are
stored for human review and are not sent to the highlight model. The model sees
transcripts only: it cannot verify source eligibility, gameplay authenticity,
logos, visual quality, copyright, independent editing or published engagement.
The app does not automatically pass or enforce these requirements. Review them
manually; unconfirmed campaign definitions are shown separately. Model scores
are editorial heuristics, not predictions of post performance.

The API at `/api/campaigns` supports listing, creating, retrieving and replacing
profiles. `/api/campaigns/presets` lists the built-in category instructions and
`/api/campaigns/{id}/preview` shows the campaign selection guidance without
global settings or secrets. Profile text and transcripts are untrusted model
input; the prompt and independent checks reduce risk but cannot guarantee that
the model will ignore adversarial content.

The review page shows the selected clip with campaign requirements, manual
checks and unconfirmed definitions. These are prompts for human review, not
persisted per-clip decisions or automated compliance checks. Post-publication
results cannot be verified in the app. Newly created campaign jobs use their
effective duration range for editorial ranking. Older campaign jobs and generic
jobs retain their original ranking behavior, including the 18–35 second ideal.

## Comparing prompts locally

Run the same transcript excerpt through generic, category and campaign guidance:

```powershell
uv run --no-sync python -m autoclip.evaluation --transcript tests/fixtures/jwst_editorial.json --first-word 90 --last-word 176 --category education --campaign-json tests/fixtures/jwst_campaign.json --model qwen3:4b-instruct --output comparison-results/jwst-prompts.json
```

This produces a plan without calling a model. Add `--run` for local Ollama
inference. Repeat `--model` to compare models sequentially. The JSON campaign
file uses the same fields as the campaign API; its category must match
`--category`. Omit `--campaign-json` to compare only generic and category
prompts. For gaming, use an authorised transcript and a gaming profile; do not
use the educational example as a proxy for gaming quality.

Each variant records its exact prompts, transcript hash, configuration, window
bounds, candidates, editorial decisions, elapsed time, failures and observed
Ollama model placement. Successful window counts are measured **after** the
provider's validation and retry, not first-attempt JSON success. Duplicate counts
are proposals removed by the existing overlap deduplication, not all similar
ideas. Inference time includes model loading and unloading. Token use and peak
memory are not currently measured. Timestamp accuracy, campaign relevance, hook
quality and coherence require independent human review; their report fields are
left null. A single excerpt cannot establish a general model or prompt ranking.
Reports contain transcript and campaign text, so treat them as local data.

### Initial JWST excerpt comparison

On the local machine, one run with `qwen3:4b-instruct` used words 90–176 of
the JWST fixture, 15–35 second limits and at most three clips. Generic,
education and education-plus-example-campaign guidance each completed the one
window without a final provider error and each produced one accepted clip.
The first two selected words 90–140; the campaign variant selected words
90–176. Their measured times, including model loading and unloading, were
24.822, 30.404 and 16.760 seconds respectively. These are single observations,
not a speed or quality ranking. All three accepted clips received an automatic
warning about their opening boundary; actual timestamp accuracy, continuity
and editorial quality still need review against the footage. The full local
report is `comparison-results/jwst-prompts.json`.
