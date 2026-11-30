import { useEffect, useState } from 'react'
import { api, type Campaign } from '../api'
import { ErrorNote } from '../components/ErrorNote'

const blank = (): Campaign => ({ name: '', category: 'general', status: 'active', objective: '', instructions: '', requirements: [], restrictions: [], unconfirmed: [], review_checks: [], source_urls: [], platform_tags: {}, min_duration_s: null, max_duration_s: null })

const categoryObjectives: Record<string, string> = {
  general: 'Find self-contained moments with a clear setup and payoff.',
  gaming: 'Find entertaining gameplay moments, discoveries, challenges and reactions.',
  technology: 'Find clear technical insights, experiments and practical explanations.',
  business: 'Find actionable lessons, experiences and useful business insights.',
  education: 'Find clear explanations, discoveries and useful examples.',
  entertainment: 'Find funny reactions, engaging anecdotes and satisfying stories.',
}

export function Campaigns() {
  const [campaigns, setCampaigns] = useState<Campaign[]>([])
  const [draft, setDraft] = useState<Campaign>(blank())
  const [error, setError] = useState<Error | null>(null)
  const [saving, setSaving] = useState(false)
  const [preview, setPreview] = useState<string | null>(null)
  const refresh = () => api.listCampaigns().then(setCampaigns).catch((e) => setError(e as Error))
  useEffect(() => { void refresh() }, [])
  const set = (key: string, value: unknown) => setDraft((current) => ({ ...current, [key]: value }))
  const changeCategory = (category: Campaign['category']) => setDraft((current) => ({
    ...current,
    category,
    // Update the suggested objective only if it is empty or still an untouched suggestion.
    objective: !current.objective.trim() || (!current.id && Object.values(categoryObjectives).includes(current.objective))
      ? categoryObjectives[category]
      : current.objective,
  }))
  const save = async (event: React.FormEvent) => {
    event.preventDefault(); setSaving(true); setError(null)
    try { const saved = await api.saveCampaign(draft); setDraft(saved); await refresh() }
    catch (e) { setError(e as Error) } finally { setSaving(false) }
  }
  return <div className="max-w-4xl pt-14">
    <h1 className="font-display text-5xl text-ink-100">Campaigns</h1>
    <div className="mt-8 flex flex-wrap gap-3">
      <button className="btn btn-quiet" onClick={() => setDraft(blank())}>New campaign</button>
      {campaigns.map((c) => <button className="btn btn-quiet" key={c.id} onClick={() => setDraft(c)}>{c.name}{c.status === 'archived' ? ' (archived)' : ''}</button>)}
    </div>
    {error && <div className="mt-4"><ErrorNote error={error} onDismiss={() => setError(null)} /></div>}
    <form className="mt-8 grid gap-5" onSubmit={save}>
      <label>Name<input className="field mt-1" required value={draft.name} onChange={(e) => set('name', e.target.value)} /></label>
      <label>Category<select className="field mt-1" value={draft.category} onChange={(e) => changeCategory(e.target.value as Campaign['category'])}>{['general', 'gaming', 'technology', 'business', 'education', 'entertainment'].map((c) => <option key={c} value={c}>{c}</option>)}</select></label>
      <p className="text-sm text-ink-400">Choosing a category suggests an objective. You can edit it to suit your campaign.</p>
      <label>What kind of clips do you want?<textarea className="field mt-1" value={draft.objective} onChange={(e) => set('objective', e.target.value)} placeholder="Describe the moments you want to find" /></label>
      <label>Anything else the AI should look for? <span className="text-ink-400">(optional)</span><textarea className="field mt-1" value={draft.instructions} onChange={(e) => set('instructions', e.target.value)} placeholder="For example: keep the setup and payoff together" /></label>
      <details className="grid gap-5 rounded border border-ink-800 p-4">
        <summary className="cursor-pointer text-ink-100">More options (optional)</summary>
        <div className="mt-5 grid gap-5">      {(['description', 'creator', 'campaign_url', 'campaign_platform', 'audience', 'tone', 'hook_requirements', 'storytelling_requirements', 'caption_requirements', 'disclosure_requirements', 'audience_geography', 'account_eligibility', 'preferred_caption_style', 'preferred_video_layout', 'face_tracking_preferences', 'gameplay_preservation'] as const).map((key) => <label key={key}>{key.replaceAll('_', ' ')}<input className="field mt-1" value={(draft[key] as string | undefined) ?? ''} onChange={(e) => set(key, e.target.value)} /></label>)}
      {(['source_urls', 'preferred_topics', 'highlight_types', 'excluded_topics', 'content_restrictions', 'requirements', 'restrictions', 'supported_platforms', 'required_hashtags', 'unconfirmed', 'review_checks'] as const).map((key) => <label key={key}>{key.replaceAll('_', ' ')} (one per line)<textarea className="field mt-1" rows={3} value={((draft[key] as string[] | undefined) ?? []).join('\n')} onChange={(e) => set(key, e.target.value.split('\n'))} /></label>)}
      {['instagram', 'youtube', 'tiktok'].map((platform) => <label key={platform}>{platform} tag<input className="field mt-1" value={draft.platform_tags[platform] ?? ''} onChange={(e) => set('platform_tags', { ...draft.platform_tags, [platform]: e.target.value })} /></label>)}
      <div className="grid grid-cols-2 gap-4">{(['min_duration_s', 'max_duration_s'] as const).map((key) => <label key={key}>{key === 'min_duration_s' ? 'Minimum' : 'Maximum'} duration (seconds)<input className="field mt-1" type="number" min="1" value={draft[key] ?? ''} onChange={(e) => set(key, e.target.value ? Number(e.target.value) : null)} /></label>)}</div>
      <div className="grid grid-cols-2 gap-4">{(['preferred_min_duration_s', 'preferred_max_duration_s'] as const).map((key) => <label key={key}>{key === 'preferred_min_duration_s' ? 'Preferred minimum' : 'Preferred maximum'} duration (seconds)<input className="field mt-1" type="number" min="1" value={draft[key] ?? ''} onChange={(e) => set(key, e.target.value ? Number(e.target.value) : null)} /></label>)}</div>
      <label>Maximum candidates<input className="field mt-1" type="number" min="1" max="50" value={(draft.max_clips as number | null | undefined) ?? ''} onChange={(e) => set('max_clips', e.target.value ? Number(e.target.value) : null)} /></label>
      <label>Minimum engagement rate (%)<input className="field mt-1" type="number" min="0" max="100" step="any" value={(draft.minimum_engagement_rate as number | null | undefined) ?? ''} onChange={(e) => set('minimum_engagement_rate', e.target.value ? Number(e.target.value) : null)} /></label>
      <label>Payoff requirement<select className="field mt-1" value={draft.payoff_required === true ? 'yes' : draft.payoff_required === false ? 'no' : ''} onChange={(e) => set('payoff_required', e.target.value === '' ? null : e.target.value === 'yes')}><option value="">Unspecified</option><option value="yes">Required</option><option value="no">Not specified as required</option></select></label>
      <label>Preferred aspect ratio<select className="field mt-1" value={(draft.preferred_aspect_ratio as string | undefined) ?? ''} onChange={(e) => set('preferred_aspect_ratio', e.target.value || null)}><option value="">Unspecified</option><option value="9:16">9:16</option><option value="1:1">1:1</option><option value="16:9">16:9</option></select></label>
      <label><input type="checkbox" checked={draft.status === 'archived'} onChange={(e) => set('status', e.target.checked ? 'archived' : 'active')} /> Archive campaign</label>
        </div>
      </details>
      <div className="flex gap-3"><button className="btn btn-primary" disabled={saving}>Save campaign</button>{draft.id && <button type="button" className="btn btn-quiet" onClick={() => setDraft({ ...draft, id: undefined, name: `${draft.name} copy` })}>Duplicate</button>}</div>
      <button type="button" className="btn btn-quiet" onClick={() => { setError(null); api.previewCampaign(draft).then((result) => setPreview(`${result.core}\n\n${result.selection_guidance}`)).catch((e) => setError(e as Error)) }}>Preview detection instructions</button>
      {preview && <pre className="whitespace-pre-wrap break-words border border-ink-800 p-4 text-xs text-ink-300">{preview}</pre>}
    </form>
    <p className="mt-8 text-sm text-ink-400">Requirements are displayed for review. Source eligibility, visual content and post-publication results are not verified automatically.</p>
  </div>
}
