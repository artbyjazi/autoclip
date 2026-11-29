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
checks and unconfirmed definitions. Every campaign candidate is flagged for
visual review because selection uses transcript data only. You can record that
you reviewed it or found an issue; this is not a compliance determination.
Trimming or changing captions, style or ratio resets that review. Requirements
and post-publication results are not automatically verified.

Profiles distinguish detection limits from optional editorial duration
preferences. Campaign limits take precedence over preferences; where a campaign
limit is absent, a preference supplies that job's detection default. Explicit
project settings override both, and global settings fill in any remaining gaps.
The effective limits are applied by the detection pipeline. Preferences also
affect ranking and the prompt. The Foltyn example for new installations recommends
20–45 seconds without making that a mandatory rule. Existing saved profiles
are not rewritten: if an older Foltyn profile uses 20–45 as detection limits,
edit it to move those values into the preferred fields if desired.

New jobs snapshot the campaign guidance, and campaign requests use an Ollama
JSON schema in addition to independent validation. Generic jobs retain JSON
mode. Older jobs keep their prior ranking and prompt composition behavior.
Empty, successfully analyzed sources now finish without clips. If a window
fails while others yield candidates, the job records a warning so the review
page identifies incomplete coverage. Model-level prompt injection resistance
and the absence of context truncation cannot be guaranteed.

The schema-constrained path was smoke-tested with `qwen3:4b-instruct` on the
JWST words 90–176 excerpt: each of the three prompt variants completed its
single window without a final provider error and produced one accepted clip.
This is a compatibility check, not evidence of better quality or broad model
compatibility. The local report is `comparison-results/jwst-schema-prompts.json`.

## Facecam and gameplay layout

In a clip's review screen, use **Facecam + gameplay** to select a source frame.
Choose **Draw facecam** or **Draw gameplay** and drag each region on the source;
the percentage fields also allow precise keyboard entry. Adjust the facecam
height, then save the split layout. The 9:16 preview and export use the saved
regions for the whole clip. Both regions fit within their panels without further
cropping; empty space is filled with a dark background. Captions are drawn
over the composed frame, so review their placement in the rendered export.

If a facecam is embedded in the source, it can also appear in the gameplay
panel. Selecting a smaller gameplay region can remove that part of the source,
but cannot recover gameplay hidden behind the original overlay. The layout is
manual and static; videos that move or hide the camera need a different region
or manual editing. Select **Use standard layout** to return to normal framing.

## Comparing prompts locally

Run the same transcript excerpt through generic, category and campaign guidance:

```powershell
uv run --no-sync python -m autoclip.evaluation --transcript tests/fixtures/jwst_editorial.json --first-word 90 --last-word 176 --category education --campaign-json tests/fixtures/jwst_campaign.json --model qwen3:4b-instruct --output comparison-results/jwst-prompts.json
```

This produces a plan without calling a model. Add `--run` for local Ollama
inference. Repeat `--model` to compare models sequentially. The JSON campaign
file uses the same fields as the campaign API; its category must match
`--category`. Omit `--campaign-json` to compare only generic and category
prompts. All variants in a category comparison use the same schema-constrained
output for a fair prompt comparison; earlier JWST reports used JSON mode.
For gaming, use an authorised transcript and a gaming profile; do not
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

Two more excerpts from the same transcript were compared under the same model,
settings and prompt variants:

| Excerpt | Generic: proposed / accepted | Category: proposed / accepted | Campaign: proposed / accepted |
| --- | --- | --- | --- |
| Opening, words 0–89 | 2 / 0 | 2 / 0 | 1 / 0 |
| Research, words 292–381 | 1 / 0 | 1 / 0 | 1 / 0 |

All six windows completed without a final provider error. Opening proposals
were rejected for duration or boundaries, or for hooks that did not match the
proposed starting words. The three research proposals were rejected by the
duration or boundary check. This does not establish that the excerpts contain no
usable material: the test uses fixed excerpt boundaries and a 15–35 second
range. It also does not establish which prompt is best. In the previous excerpt,
the longer campaign-selected clip ends with a reference to an image, so review
the actual footage to decide whether it has enough visual context.

The additional reports are `comparison-results/jwst-prompts-opening.json` and
`comparison-results/jwst-prompts-research.json`. Repeat with other excerpts
and authorised gaming material before changing presets based on these results.
