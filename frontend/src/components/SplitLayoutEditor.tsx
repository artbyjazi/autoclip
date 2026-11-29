import { useEffect, useRef, useState } from 'react'
import type { LayoutRegion, SplitLayout } from '../api'

const initial = (): SplitLayout => ({ mode: 'split', facecam: { x: 0, y: 0, width: 0.3, height: 0.3 }, gameplay: { x: 0, y: 0, width: 1, height: 1 }, top_fraction: 0.4 })

export function SplitLayoutEditor({ src, startS, endS, layout, onSave, disabled }: {
  src: string; startS: number; endS: number; layout: SplitLayout | null
  onSave: (layout: SplitLayout | null) => void; disabled: boolean
}) {
  const [draft, setDraft] = useState<SplitLayout>(layout ?? initial())
  const [region, setRegion] = useState<'facecam' | 'gameplay'>('facecam')
  const [time, setTime] = useState(startS)
  const [sourceRatio, setSourceRatio] = useState('16 / 9')
  const video = useRef<HTMLVideoElement>(null)
  const start = useRef<{ x: number; y: number } | null>(null)
  useEffect(() => { setDraft(layout ?? initial()) }, [layout])
  useEffect(() => { setTime(startS); if (video.current) video.current.currentTime = startS }, [src, startS])

  const point = (event: React.PointerEvent<HTMLDivElement>) => {
    const rect = event.currentTarget.getBoundingClientRect()
    return { x: Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width)), y: Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height)) }
  }
  const draw = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!start.current) return
    const end = point(event), first = start.current
    const box: LayoutRegion = { x: Math.min(first.x, end.x), y: Math.min(first.y, end.y), width: Math.abs(first.x - end.x), height: Math.abs(first.y - end.y) }
    if (box.width >= 0.01 && box.height >= 0.01) setDraft((current) => ({ ...current, [region]: box }))
  }
  return <div className="border-t border-ink-800 pt-6">
    <p className="eyebrow">Facecam + gameplay</p>
    <p className="mt-2 text-xs text-ink-400">Choose a frame, select a region, then drag a box on the source. Both regions are fitted without cropping. The original facecam may also remain visible in the gameplay region.</p>
    <div className="mt-3 flex gap-2">
      {(['facecam', 'gameplay'] as const).map((name) => <button type="button" key={name} className={`btn ${region === name ? 'btn-primary' : 'btn-ghost'}`} onClick={() => setRegion(name)}>{name === 'facecam' ? 'Draw facecam' : 'Draw gameplay'}</button>)}
    </div>
    <div className="relative mt-3 w-full touch-none overflow-hidden bg-black" style={{ aspectRatio: sourceRatio }} onPointerDown={(event) => { start.current = point(event); event.currentTarget.setPointerCapture(event.pointerId) }} onPointerMove={draw} onPointerUp={(event) => { draw(event); start.current = null }} onPointerCancel={() => { start.current = null }}>
      <video ref={video} src={src} muted playsInline preload="metadata" className="pointer-events-none absolute inset-0 h-full w-full" onLoadedMetadata={(event) => { event.currentTarget.currentTime = startS; setSourceRatio(`${event.currentTarget.videoWidth} / ${event.currentTarget.videoHeight}`) }} />
      {(['facecam', 'gameplay'] as const).map((name) => { const box = draft[name]; return <div key={name} className={`pointer-events-none absolute border-2 ${name === 'facecam' ? 'border-yellow-400' : 'border-cyan-400'}`} style={{ left: `${box.x * 100}%`, top: `${box.y * 100}%`, width: `${box.width * 100}%`, height: `${box.height * 100}%` }}><span className="bg-black/80 px-1 text-xs text-white">{name}</span></div> })}
    </div>
    <label className="mt-3 block text-xs text-ink-400">Source frame
      <input type="range" min={startS} max={endS} step="0.1" value={time} className="mt-1 w-full" onChange={(event) => { const value = Number(event.target.value); setTime(value); if (video.current) video.current.currentTime = value }} />
    </label>
    <div className="mt-3 grid grid-cols-2 gap-3">
      {(['x', 'y', 'width', 'height'] as const).map((key) => <label key={key} className="text-xs text-ink-400">{region} {key} (%)
        <input type="number" min={key === 'width' || key === 'height' ? 1 : 0} max="100" step="0.1" className="field mt-1" value={Number((draft[region][key] * 100).toFixed(1))} onChange={(event) => setDraft((current) => ({ ...current, [region]: { ...current[region], [key]: Number(event.target.value) / 100 } }))} />
      </label>)}
    </div>
    <label className="mt-3 block text-xs text-ink-400">Facecam height: {Math.round(draft.top_fraction * 100)}%
      <input type="range" min="20" max="60" step="1" value={draft.top_fraction * 100} className="mt-1 w-full" onChange={(event) => setDraft({ ...draft, top_fraction: Number(event.target.value) / 100 })} />
    </label>
    <div className="mt-3 flex gap-2"><button type="button" disabled={disabled} className="btn btn-primary" onClick={() => onSave(draft)}>Save split layout</button>{layout && <button type="button" disabled={disabled} className="btn btn-ghost" onClick={() => onSave(null)}>Use standard layout</button>}</div>
    <p className="mt-2 text-xs text-ink-500">Changes apply after saving. Source selection uses a fixed region throughout this clip.</p>
  </div>
}
