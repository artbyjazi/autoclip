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

This first iteration does not yet add candidate-level verification statuses or
automated campaign compliance checks. The existing editorial ranking continues
to prefer 18–35 second clips even when a campaign allows longer clips.
