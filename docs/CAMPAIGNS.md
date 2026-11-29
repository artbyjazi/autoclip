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
