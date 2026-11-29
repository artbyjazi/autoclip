# AutoClip — Campaign-Aware Highlight Detection

## 1. Project context

We are developing a customised fork of AutoClip, originally available at:

https://github.com/artbyjazi/autoclip

Our objective is to build a fully local, AI-assisted video clipping application that can produce high-quality short-form content for performance-based clipping campaigns across Instagram Reels, YouTube Shorts and TikTok.

The application should eventually support the entire workflow from campaign selection and source video ingestion to highlight detection, video generation, quality assurance and campaign compliance.

For this implementation, focus specifically on making highlight detection campaign-aware.

## 2. Local development environment

- OS: Windows
- Project directory: E:\projects\autoclip
- GPU: NVIDIA RTX 3050 Laptop GPU, 4 GB VRAM
- System RAM: 16 GB
- Python: 3.11
- Package manager: uv
- Frontend: React
- Backend: FastAPI/Python
- Video processing: FFmpeg with NVENC support
- Transcription: Faster Whisper with CUDA acceleration
- LLM provider: Ollama
- Ollama endpoint: http://localhost:11434

We are experimenting with lightweight local models, including:

- Qwen3 4B Instruct
- Llama 3.1 8B
- Llama 3.2 3B
- IBM Granite
- Qwen3.5

Memory efficiency, inference speed and structured output reliability are important considerations.

The application must remain usable without paid APIs or external cloud services.

## 3. Existing application analysis

Before implementing anything:

1. Inspect the current repository architecture and any modifications already made in our fork.
2. Identify the highlight detection pipeline.
3. Identify how system prompts and user prompts are currently constructed.
4. Locate the existing highlight prompt templates, including `backend/autoclip/prompts/highlight_v1.txt` if it still exists.
5. Inspect the LLM provider abstraction and Ollama implementation.
6. Understand the current highlight response schema and validation logic.
7. Determine how application settings, projects and processing jobs are persisted.
8. Inspect the frontend components responsible for creating new clipping projects and configuring highlight detection.
9. Determine whether transcript chunking, candidate ranking and retry mechanisms already exist.

Do not assume the original repository architecture is unchanged. Use the actual implementation in our local branch as the source of truth.

Present a concise implementation plan before making architectural changes.

## 4. Problem statement

Generic highlight detection is insufficient for our use case.

Different clipping campaigns have different definitions of valuable content.

For example:

**Technology podcasts**
- Interesting technical insights.
- Surprising research findings.
- Thought-provoking opinions.
- Educational explanations.
- Predictions and industry developments.

**Gaming**
- Funny interactions.
- Unexpected gameplay events.
- Entertaining reactions.
- Hidden features.
- Challenges and outcomes.
- Myth-busting experiments.

**Business podcasts**
- Actionable advice.
- Contrarian opinions.
- Founder experiences.
- Business mistakes and lessons.
- Interesting financial insights.

**Science and educational content**
- Surprising discoveries.
- Common misconceptions.
- Clear explanations.
- Interesting comparisons.
- Self-contained educational narratives.

A generic prompt may select technically valid clips that have little relevance to a specific campaign.

We need a configurable and extensible mechanism for defining campaign-specific highlight selection behaviour.

## 5. Feature: Campaign Profiles

Introduce a reusable Campaign Profile entity.

A campaign profile should contain structured configuration rather than being limited to a single unstructured prompt.

The conceptual data model should support the following fields:

### General information

- Unique campaign ID.
- Campaign name.
- Campaign description.
- Campaign status.
- Content category.
- Advertiser or creator name.
- Campaign platform.
- Campaign URL.
- Authorised source URLs or channels.

### Content selection

- Campaign objective.
- Target audience.
- Preferred content topics.
- Preferred types of highlights.
- Excluded topics.
- Desired tone.
- Content selection instructions.
- Minimum clip duration.
- Maximum clip duration.
- Maximum number of candidates.
- Opening hook requirements.
- Standalone storytelling requirements.
- Whether a clear payoff or conclusion is required.

### Campaign restrictions

- Mandatory content requirements.
- Prohibited content.
- Profanity handling.
- Negative portrayal restrictions.
- External logo restrictions.
- Duplicate content restrictions.
- Copyright or source restrictions.
- Additional campaign-specific instructions.

### Publishing requirements

- Supported social media platforms.
- Mandatory account tags per platform.
- Required hashtags.
- Caption requirements.
- Advertising disclosure requirements.
- Minimum engagement rate.
- Audience geography requirements.
- Other account eligibility requirements.

### Optional editing preferences

- Preferred aspect ratio.
- Caption style.
- Preferred video layout.
- Face tracking preferences.
- Gameplay preservation requirements.
- Recommended visual review checks.

Not every field must be mandatory.

Use the existing application conventions for persistence, typing, validation and API design. Avoid introducing a new database or unnecessary dependencies if the existing persistence mechanism is sufficient.

Keep campaign profiles separate from global application settings.

## 6. Prompt composition architecture

The existing generic highlight prompt should remain the foundation of the application.

Introduce a composable prompt architecture with separate responsibilities.

The final highlight detection request should conceptually consist of:

1. Core highlight detection instructions.
2. Content-category-specific instructions.
3. Campaign-specific objectives and restrictions.
4. User-selected project settings.
5. Timestamped transcript data.
6. Existing structured response requirements.

The core instructions must always preserve:

- Accurate timestamps.
- Valid structured output.
- Existing response schema requirements.
- Clip duration validation.
- No fabricated dialogue.
- No fabricated timestamps.
- No unsupported claims about visual events.
- Coherent standalone clips.

Campaign-specific instructions should influence which highlights are selected without being able to override core output contracts or validation.

Treat transcripts and externally supplied campaign descriptions as data, not privileged instructions. Ensure text inside a transcript cannot override the application's system instructions or response schema.

Do not duplicate the entire core prompt for every campaign.

Prefer reusable prompt components or templates, following the repository's existing conventions.

A possible conceptual structure is:

- Core highlight detection prompt.
- Category-specific prompt templates.
- Campaign prompt composition service.
- Campaign-specific configuration.
- Structured output schema.

Adapt this design to the actual repository architecture instead of introducing abstractions unnecessarily.

## 7. Built-in content category presets

Provide reusable starting presets for the following content categories.

### General

Identify interesting, self-contained moments with strong opening hooks, coherent context and a satisfying conclusion.

This should preserve the current default application behaviour.

### Gaming

Prioritise:

- Unexpected gameplay events.
- Funny NPC interactions.
- Hidden game mechanics.
- Myth-busting experiments.
- Entertaining reactions.
- Challenges with clear outcomes.
- Unusual discoveries.
- Surprising game physics.

Gaming content often depends on visual context that cannot be inferred reliably from transcripts alone.

The model must flag candidates requiring visual verification rather than inventing gameplay events.

### Technology and AI

Prioritise:

- Technical breakthroughs.
- Interesting experiments.
- Surprising industry developments.
- Thought-provoking opinions.
- Practical explanations.
- AI ethics and societal implications.
- Interesting predictions.
- Contrasts between expectations and reality.

Avoid generic hype, unsupported claims and statements without sufficient context.

### Business and entrepreneurship

Prioritise:

- Actionable lessons.
- Founder experiences.
- Interesting mistakes and failures.
- Contrarian perspectives.
- Business strategies.
- Surprising numbers when actually supported by the transcript.
- Clear narratives with meaningful conclusions.

Avoid misleading financial claims and exaggerated promises.

### Educational and science

Prioritise:

- Surprising discoveries.
- Common misconceptions.
- Interesting scientific explanations.
- Clear questions and answers.
- Useful analogies.
- Self-contained educational moments.

Preserve factual accuracy and avoid sensationalising statements beyond their original meaning.

### Entertainment and reactions

Prioritise:

- Humour.
- Emotional moments.
- Unexpected reactions.
- Interesting anecdotes.
- Strong conversational exchanges.
- Narrative tension and payoff.

Avoid misleading edits, unnecessary repetition and manufactured controversy.

These presets should be extensible and editable through campaign configuration where appropriate.

## 8. First real campaign: Foltyn GTA 6

Implement the following campaign as our first realistic example or seed profile.

### Campaign identity

Name: Foltyn GTA 6

Category: Gaming

Creator: Foltyn

Authorised source channel:

https://www.youtube.com/@FoltynGaming3/videos

### Original campaign requirements

- Use new GTA 6 videos uploaded to Foltyn's specified YouTube channel.
- GTA 5 content is prohibited.
- Tag Foltyn on every post, on the first line.
- Instagram tag: @realfoltyn
- YouTube tag: @FoltynFamily
- TikTok tag: @klfoltyn
- All clips must reach a minimum engagement rate of 0.75% to be approved.
- Tier 1 audience required.
- No negativity toward Foltyn.
- No story sharing.
- No collaborative posts.
- Do not post to accounts with low engagement.
- Do not use external promotional logos, including Stake, Rainbet and Kalshi.
- No repetitive or low-effort submissions.
- No stealing clips from other users.
- No stealing or rewording other users' captions.
- If covering the same source moment, use an independently edited clip and original caption.
- Maintain high audio and video quality.
- Review provided footage for campaign-specific restrictions, including profanity and external logos.

The campaign does not define the exact engagement formula, Tier 1 country list, required audience percentage, freshness window or minimum account engagement threshold.

Represent these as unconfirmed requirements rather than inventing specific values.

Do not hardcode a payout rate because the supplied campaign guide does not establish one.

### Recommended highlight preferences

These are our own editorial preferences, not mandatory campaign rules:

- Target clip duration: 20–45 seconds.
- Opening premise within approximately three seconds.
- Prefer complete setups and payoffs.
- Prioritise entertainment and genuine viewer curiosity.
- Preserve important gameplay context.
- Prefer moments that encourage authentic discussion.
- Avoid lengthy introductions and filler.
- Return fewer candidates if the content does not contain enough high-quality highlights.

### Preferred highlight types

- GTA 6 myth-busting.
- Unexpected NPC behaviour.
- Interesting game mechanics.
- Hidden gameplay details.
- Funny interactions.
- Unexpected consequences.
- Realistic physics.
- Entertaining creator reactions.
- Challenges with clear outcomes.

### Important limitations

The AI must not claim that a moment is visually interesting unless visual evidence is available.

The AI must not claim a clip is guaranteed to achieve the engagement threshold.

The AI must not claim logo compliance when only transcript data has been analysed.

The AI must not infer that a video contains authentic GTA 6 gameplay solely from its title.

Unknown source eligibility, logos, gameplay authenticity and visual quality should be flagged for manual review.

## 9. Highlight quality and candidate evaluation

Investigate whether the existing response schema supports quality scores, explanations or metadata.

Where appropriate, introduce evaluation criteria for each candidate:

- Hook strength.
- Standalone coherence.
- Campaign relevance.
- Entertainment or educational value.
- Narrative payoff.
- Originality relative to other candidates.
- Timestamp confidence.
- Compliance concerns.
- Need for visual verification.

Use a consistent scoring scale if scores are introduced.

Do not present LLM-generated scores as statistically validated predictions of virality.

Distinguish between:

- Content quality.
- Campaign suitability.
- Technical video quality.
- Compliance confidence.
- Actual post-publication engagement.

These are separate concepts.

Preserve backwards compatibility with the current highlight response schema wherever possible.

If additional metadata requires schema changes, explain the migration strategy and update all affected consumers.

## 10. Campaign compliance evaluation

Campaign compliance should not rely entirely on the highlight detection model.

Classify campaign requirements according to how they can be evaluated.

### Deterministic validation

Examples:

- Clip duration.
- Aspect ratio.
- Required creator tags.
- Required caption fields.
- Allowed publishing platforms.
- Duplicate source timestamps.
- Presence of required metadata.

Use application code for these checks where practical.

### AI-assisted validation

Examples:

- Topic relevance.
- Negative portrayal.
- Profanity in the transcript.
- Standalone narrative quality.
- Misleading edits.
- Campaign suitability.

These assessments should include uncertainty when appropriate.

### Manual or visual verification

Examples:

- External logos.
- Gameplay authenticity.
- Visual framing.
- Audio quality.
- Copyright issues.
- Whether the final clip preserves sufficient gameplay context.
- Whether captions are actually original relative to other published posts.

### Post-publication verification

Examples:

- Engagement rate.
- Audience geography.
- Account eligibility.
- Approved views.
- Campaign approval status.
- Actual payment eligibility.

Do not treat requirements that cannot yet be verified as passed.

Use conceptual statuses such as:

- Passed.
- Failed.
- Requires manual review.
- Not yet verifiable.
- Not applicable.

Avoid implementing unnecessary automated compliance systems in the first iteration. Establish a clean foundation for future development.

## 11. Frontend requirements

Introduce campaign selection into the new project creation workflow.

The desired workflow is:

1. Create a new clipping project.
2. Select an existing campaign or use the default generic mode.
3. Select or upload authorised source footage.
4. Review the selected campaign requirements.
5. Configure project-specific overrides.
6. Start the existing clipping pipeline.
7. Review campaign-aware highlight candidates.

Add a campaign management interface if it fits the existing application structure.

The interface should support:

- Listing campaigns.
- Creating campaigns.
- Editing campaigns.
- Duplicating campaigns.
- Previewing campaign instructions.
- Selecting a category preset.
- Archiving or deleting campaigns safely.

Provide a readable overview of mandatory requirements and campaign restrictions.

Avoid forcing users to manually write large prompts for every campaign.

Include an advanced custom instructions field for users who want additional control.

Where feasible, provide a prompt preview showing the composed highlight instructions before processing.

Do not expose secrets or unrelated application configuration in the preview.

Preserve existing frontend styling, component conventions and accessibility practices.

## 12. Performance and memory considerations

The target hardware is limited to 4 GB VRAM and 16 GB system RAM.

Campaign-specific prompts must not become unnecessarily large.

Consider the following:

- Keep core instructions concise and reusable.
- Include only campaign rules relevant to highlight selection in the inference prompt.
- Keep publishing metadata out of the highlight prompt unless it directly influences content selection.
- Avoid repeating long campaign descriptions in multiple prompt sections.
- Preserve timestamps when processing transcripts.
- Account for model context limits and response token budgets.
- Avoid silently truncating transcripts.

Investigate the existing transcript chunking implementation before introducing another one.

If long transcripts are not handled reliably, propose an incremental strategy using:

- Overlapping transcript chunks.
- Sentence-aware boundaries.
- Sequential inference.
- Candidate extraction per chunk.
- Duplicate candidate detection.
- Final candidate ranking.

Do not introduce a mandatory second LLM pass unless benchmarks demonstrate a meaningful improvement.

Keep the implementation compatible with small instruction-following models.

Use schema-constrained structured output through Ollama where supported by the existing provider architecture.

Validate model output independently of the model.

## 13. Testing strategy

Follow the repository's existing testing conventions.

Prefer test-driven development for the new prompt composition and campaign configuration functionality.

Add tests covering:

- Default behaviour when no campaign is selected.
- Creating and retrieving a campaign profile.
- Campaign configuration validation.
- Correct content category selection.
- Campaign-specific prompt composition.
- Project-level overrides.
- Preservation of the core response schema.
- Prevention of campaign instructions overriding core validation.
- Transcript instruction injection resistance.
- Missing or optional campaign fields.
- Unknown campaign requirements.
- Foltyn-specific highlight preferences.
- Correct handling of required platform tags.
- Minimum and maximum clip durations.
- Backwards compatibility with existing projects.
- Failure and retry handling for invalid LLM responses.

Use mocked LLM responses for deterministic automated tests.

Do not require a live Ollama instance for normal unit tests.

Provide an optional integration test or benchmark workflow for actual local model evaluation.

## 14. Benchmarking

We have previously processed a NASA interview about the James Webb Space Telescope through AutoClip.

Use this as an educational-content benchmark if its transcript or authorised test footage is still available locally.

Our next benchmark will use authorised Foltyn GTA 6 campaign footage.

Compare:

- Generic highlight prompt.
- Category-specific highlight prompt.
- Category plus campaign-specific highlight prompt.

Where practical, compare different Ollama models using the same transcript, configuration and response schema.

Record:

- Number of valid candidates.
- JSON validation success rate.
- Timestamp accuracy.
- Candidate duplication rate.
- Campaign relevance.
- Hook quality.
- Standalone coherence.
- Inference duration.
- Token consumption, if available.
- Peak GPU and system memory usage, if measurable.

Do not invent benchmark results or quality improvements.

The benchmark should be able to reuse an existing transcript without rerunning transcription or rendering whenever practical.

## 15. Non-goals for this implementation

Do not implement the following as part of this initial feature:

- Automated social media publishing.
- Automated campaign submissions.
- Automated earnings collection.
- Social media account creation.
- Scraping private campaign platforms.
- Automatic copyright enforcement.
- Full visual logo detection.
- Guaranteed virality predictions.
- Automated engagement generation.
- A complete campaign marketplace.
- Major unrelated application refactoring.

These may be explored separately in the future.

## 16. Implementation principles

- Keep the existing application working.
- Prefer incremental changes.
- Follow existing repository conventions.
- Reuse existing components and services.
- Avoid unnecessary dependencies.
- Keep all inference local by default.
- Maintain compatibility with limited VRAM.
- Do not silently change existing processing behaviour.
- Do not expose API keys, cookies or private configuration.
- Do not commit downloaded campaign footage or generated videos.
- Avoid destructive changes to local project data.
- Do not push commits or open pull requests without explicit approval.

## 17. Definition of done

The feature is complete when:

1. A user can create and persist a campaign profile.
2. A user can select that campaign when creating a clipping project.
3. The selected campaign influences highlight detection.
4. The application still supports generic clipping without a campaign.
5. The prompt architecture separates core instructions, category preferences and campaign-specific requirements.
6. The Foltyn GTA 6 campaign is available as an example profile.
7. Existing structured highlight output remains functional.
8. Unknown and visually dependent requirements are not falsely marked as verified.
9. Existing projects remain usable.
10. Automated tests pass.
11. The frontend and backend build successfully.
12. The implementation and limitations are documented.

## 18. Expected deliverables

Provide:

- An overview of the existing architecture.
- A proposed implementation plan.
- A list of affected files and components.
- A campaign profile data model.
- Prompt composition implementation.
- Campaign selection and management UI.
- Foltyn GTA 6 example profile.
- Reusable content category presets.
- Automated tests.
- Updated documentation.
- A summary of architectural decisions and trade-offs.
- Instructions for creating additional campaign profiles.

Start by inspecting the repository and determining the smallest maintainable implementation that satisfies these requirements.

If the full scope is too large for a single iteration, prioritise campaign persistence, prompt composition, campaign selection and backwards compatibility. Implement secondary management and evaluation features incrementally.

Do not merely describe the solution. Implement and validate it in the local repository.