import { useEffect, useState } from 'react'

import { formatDuration, type Job } from '../api'

const STAGES = [
  ['prepare', 'Prepare'],
  ['transcribe', 'Transcribe'],
  ['highlights', 'Highlights'],
  ['reframe', 'Reframe'],
  ['captions', 'Captions'],
  ['export', 'Export'],
] as const

export function JobTimings({ job }: { job: Job }) {
  const [now, setNow] = useState(() => Date.now())

  useEffect(() => {
    if (job.status !== 'running' || !job.started_at) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [job.status, job.started_at])

  const elapsed = elapsedSeconds(job, now)
  if (elapsed === null && Object.keys(job.stage_timings).length === 0) return null

  return (
    <section className="mt-8 border-y border-ink-850 py-4">
      <div className="flex items-baseline justify-between gap-4">
        <h2 className="eyebrow">Job timing</h2>
        <span className="numeric text-sm text-ink-200">
          Total {elapsed === null ? '—' : formatDuration(elapsed)}
        </span>
      </div>
      <dl className="mt-4 grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-3 lg:grid-cols-6">
        {STAGES.map(([key, label]) => (
          <div key={key}>
            <dt className="text-xs text-ink-600">{label}</dt>
            <dd className="numeric mt-0.5 text-xs text-ink-300">
              {job.stage_timings[key] === undefined
                ? '—'
                : formatDuration(job.stage_timings[key])}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  )
}

function elapsedSeconds(job: Job, now: number): number | null {
  if (job.elapsed_s !== null && job.finished_at) return job.elapsed_s
  if (!job.started_at) return null
  const end = job.finished_at ? Date.parse(job.finished_at) : now
  return Math.max(0, (end - Date.parse(job.started_at)) / 1000)
}
