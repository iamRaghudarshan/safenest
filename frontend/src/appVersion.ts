import { useEffect, useState } from 'react'
import { api } from './api'

/** The version this copy runs ("3.50"), for the small label on every page.
 *
 *  Asked once for the whole app and kept. The side menu, the top menu and the
 *  line above the phone's bottom bar all show it, and three requests for one
 *  number would be silly.
 *
 *  It comes from a route that needs a sign-in, on purpose: the label is not
 *  shown before sign-in, so a stranger cannot read which version runs.
 *
 *  '' until it is known, and '' when it cannot be read (offline, or a copy
 *  that reports "0"). The label is then not drawn at all, which is better
 *  than "Version 0". */
let known = ''
let asking: Promise<string> | null = null

function ask(): Promise<string> {
  asking ??= api<{ version?: string }>('/api/system/status')
    .then((s) => {
      const v = String(s.version || '').trim()
      known = v && v !== '0' ? v : ''
      return known
    })
    .catch(() => '')
    // Not known yet (offline just now): let the next caller ask again.
    .finally(() => { if (!known) asking = null })
  return asking
}

export function useAppVersion(): string {
  const [version, setVersion] = useState(known)
  useEffect(() => {
    let live = true
    // Once it is known this is the same kept answer, and setting the same
    // value again draws nothing.
    const read = () => { void ask().then((got) => { if (live && got) setVersion(got) }) }
    read()
    // Opened with no connection: read it when the connection is back.
    window.addEventListener('online', read)
    return () => { live = false; window.removeEventListener('online', read) }
  }, [])
  return version
}
