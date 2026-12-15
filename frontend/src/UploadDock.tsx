// The upload card, shown on every screen while an upload runs (uploads.ts).
// Same card the Files screen always had, now app-wide, with bytes, speed, time
// left and a Cancel that asks first: one stray tap must not throw away hours.
import { useEffect, useState } from 'react'
import { useToast } from './toast'
import { cancelUpload, dismissUpload, onUploadFinished, useUploads } from './uploads'

function size(b: number) {
  if (b < 1024) return `${b} B`
  const u = ['KB', 'MB', 'GB', 'TB', 'PB']
  let v = b / 1024, i = 0
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++ }
  return `${v < 10 ? v.toFixed(1) : Math.round(v)} ${u[i]}`
}

function duration(s: number) {
  if (!isFinite(s) || s <= 0) return ''
  if (s < 60) return `${Math.ceil(s)} s`
  if (s < 3600) return `${Math.ceil(s / 60)} min`
  if (s < 86_400) return `${Math.floor(s / 3600)} h ${Math.ceil((s % 3600) / 60)} min`
  return `${Math.floor(s / 86_400)} d ${Math.round((s % 86_400) / 3600)} h`
}

export function UploadDock() {
  const jobs = useUploads()
  const [asking, setAsking] = useState(false)
  const toast = useToast()
  // Say how it ended, on whichever screen is open.
  useEffect(() => onUploadFinished((job) => {
    const r = job.result
    dismissUpload(job.id)
    if (!r) return
    const n = (k: number) => `${k.toLocaleString()} file${k === 1 ? '' : 's'}`
    const skipped = r.skipped ? ` · ${n(r.skipped)} empty or system, skipped` : ''
    toast(r.cancelled ? `Upload stopped · ${n(r.ok)} had already arrived in ${job.where}`
      : r.failed.length
        ? `${n(r.ok)} uploaded · ${r.failed.length} could not be added (${r.failed[0]})${skipped}`
        : `${n(r.ok)} uploaded to ${job.where}${skipped}`)
  }), [toast])
  const live = jobs.find((j) => j.state === 'running')
  const waiting = jobs.filter((j) => j.state === 'waiting').length
  if (!live) return null
  const p = live.progress
  const pct = Math.floor((p.fraction || 0) * 100)
  const sent = p.sent || 0
  const left = p.totalBytes && p.speed ? (p.totalBytes - sent) / p.speed : NaN
  const cur = p.current
  return (
    <div className="drv-up" role="status" aria-live="polite">
      <div className="drv-up-h">
        <strong>Uploading {live.label}</strong>
        <span>{pct}%</span>
      </div>
      <div className="drv-up-bar"><i style={{ width: `${pct}%` }} /></div>
      <small>
        File {Math.min(p.done + 1, p.total).toLocaleString()} of {p.total.toLocaleString()} to {live.where}
        {p.failed > 0 && <b className="bad"> · {p.failed} failed</b>}
      </small>
      <small>
        {size(sent)}{p.totalBytes ? ` of ${size(p.totalBytes)}` : ''}
        {p.speed ? ` · ${size(p.speed)}/s` : ''}
        {!p.note && duration(left) ? ` · ${duration(left)} left` : ''}
      </small>
      {cur && <small title={cur.name}>{cur.name}{cur.size > 50 * 1024 * 1024 ? ` — ${size(cur.sent)} of ${size(cur.size)}` : ''}</small>}
      {p.note && <small className="bad">{p.note}</small>}
      {waiting > 0 && <small>{waiting} more upload{waiting === 1 ? '' : 's'} waiting</small>}
      <div className="drv-up-act">
        {asking ? (
          <>
            <span>Stop this upload?</span>
            <button type="button" className="drv-up-keep" onClick={() => setAsking(false)}>Keep going</button>
            <button type="button" className="drv-up-stop" onClick={() => { setAsking(false); cancelUpload(live.id) }}>Stop</button>
          </>
        ) : (
          <>
            <span>Keeps going on any screen</span>
            <button type="button" className="drv-up-keep" onClick={() => setAsking(true)}>Cancel</button>
          </>
        )}
      </div>
    </div>
  )
}
