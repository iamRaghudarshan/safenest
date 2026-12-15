// The upload card, shown on every screen while an upload runs (uploads.ts).
// Same card the Files screen always had, now app-wide, with bytes, speed, time
// left and a Cancel that asks first: one stray tap must not throw away hours.
import { useState } from 'react'
import { answerClash, cancelUpload, dismissUpload, useUploads, type UploadJob } from './uploads'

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

const files = (k: number) => `${k.toLocaleString()} file${k === 1 ? '' : 's'}`

// How an upload ended. Stays on screen until OK is pressed: a toast that
// vanished after a few seconds was easy to miss after a long upload, and the
// one thing worth knowing at the end — did everything arrive — went with it.
function Finished({ job }: { job: UploadJob }) {
  const r = job.result || { ok: 0, failed: [], skipped: 0 }
  const total = job.progress.total
  const allIn = !r.cancelled && r.failed.length === 0
  const there = r.existing || 0
  const title = r.cancelled ? 'Upload stopped'
    : !allIn ? `${r.ok.toLocaleString()} of ${files(total)} uploaded`
      : r.ok === 0 && there ? 'Nothing new to upload'
        : there ? `${files(r.ok)} uploaded`
          : r.ok === 1 ? 'Uploaded' : `All ${files(r.ok)} uploaded`
  const took = job.finishedAt ? duration((job.finishedAt - job.startedAt) / 1000) : ''
  // What was actually sent: skipped files are measured but never sent.
  const bytes = r.ok ? (job.progress.sent || 0) : 0
  return (
    <div className={`drv-up drv-up-done ${allIn ? 'ok' : 'warn'}`} role="alertdialog" aria-live="assertive" aria-label={title}>
      <div className="drv-up-h">
        <strong><span className="drv-up-ic" aria-hidden>{allIn ? '✓' : '!'}</span>{title}</strong>
      </div>
      <small title={job.label}>{job.label} → {job.where}</small>
      <small>
        {r.cancelled ? `${files(r.ok)} had already arrived · the rest were not sent` : `${files(r.ok)} arrived`}
        {bytes ? ` · ${size(bytes)}` : ''}{took ? ` · took ${took}` : ''}
      </small>
      {there > 0 && <small>{files(there)} already there, skipped</small>}
      {(r.replaced || 0) > 0 && <small>{files(r.replaced || 0)} replaced (the old copies are kept as earlier versions)</small>}
      {r.skipped > 0 && <small>{files(r.skipped)} skipped (empty or system files)</small>}
      {r.failed.length > 0 && (
        <>
          <small className="bad">{files(r.failed.length)} could not be added:</small>
          <ul className="drv-up-fails">{r.failed.map((f, i) => <li key={i}>{f}</li>)}</ul>
        </>
      )}
      <div className="drv-up-act">
        <span />
        <button type="button" className="drv-up-ok" autoFocus onClick={() => dismissUpload(job.id)}>OK</button>
      </div>
    </div>
  )
}

// Files already in the folder: asked once for all of them, the way a file
// manager does, before anything is sent. Skip is first because uploading the
// same folder again is far more often a retry than a new version.
function Clash({ job }: { job: UploadJob }) {
  const c = job.clash!
  const differ = c.count - c.identical
  const more = c.count - c.names.length
  return (
    <div className="drv-up drv-up-done warn" role="alertdialog" aria-live="assertive" aria-label="Files already there">
      <div className="drv-up-h">
        <strong><span className="drv-up-ic" aria-hidden>!</span>{c.count === 1 ? '1 file is' : `${c.count.toLocaleString()} files are`} already there</strong>
      </div>
      <small title={job.label}>{job.label} → {job.where} · {files(job.progress.total)} in this upload</small>
      <small>
        {c.identical === c.count ? (c.count === 1 ? 'It is the same file (same name and size).' : 'All are the same files (same name and size).')
          : c.identical ? `${c.identical.toLocaleString()} ${c.identical === 1 ? 'is the same file' : 'are the same files'} · ${differ.toLocaleString()} ${differ === 1 ? 'has' : 'have'} the same name but different content`
            : 'Same name, different content.'}
      </small>
      <ul className="drv-up-fails">{c.names.map((n) => <li key={n}>{n}</li>)}{more > 0 && <li>and {more.toLocaleString()} more</li>}</ul>
      <div className="drv-up-ask">
        <button type="button" className="drv-up-ok" autoFocus onClick={() => answerClash(job.id, 'skip')}>Skip {c.count === 1 ? 'it' : 'them'}</button>
        <button type="button" className="drv-up-keep" onClick={() => answerClash(job.id, 'replace')}
          title={differ ? 'Different files replace the old ones; the old ones are kept as earlier versions. Identical files are skipped.' : 'Identical files are skipped.'}>Replace</button>
        <button type="button" className="drv-up-keep" onClick={() => answerClash(job.id, 'keep')} title='Upload as a second copy, named like "Report (2).pdf"'>Keep both</button>
        <button type="button" className="drv-up-link" onClick={() => answerClash(job.id, 'cancel')}>Cancel upload</button>
      </div>
      <small>Replace keeps the old file as an earlier version. Keep both names the new one like "Name (2)".</small>
    </div>
  )
}

export function UploadDock() {
  const jobs = useUploads()
  const [asking, setAsking] = useState(false)
  const clashJob = jobs.find((j) => j.state === 'asking')
  if (clashJob) return <Clash job={clashJob} />
  const checking = jobs.find((j) => j.state === 'checking')
  if (checking) {
    return (
      <div className="drv-up" role="status" aria-live="polite">
        <div className="drv-up-h"><strong>Checking {checking.label}</strong></div>
        <small>Looking for files already in {checking.where}…</small>
        <div className="drv-up-act"><span /><button type="button" className="drv-up-keep" onClick={() => cancelUpload(checking.id)}>Cancel</button></div>
      </div>
    )
  }
  const live = jobs.find((j) => j.state === 'running')
  const waiting = jobs.filter((j) => j.state === 'waiting').length
  // Finished cards wait while another upload runs, then show one at a time.
  const ended = jobs.find((j) => j.state === 'done' || j.state === 'cancelled')
  if (!live) return ended ? <Finished job={ended} /> : null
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
