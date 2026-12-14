// Minimal toast: a context + auto-dismissing bubble.
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { ApiError } from './api'
import { installGlobalErrorHandlers } from './errors'

const Ctx = createContext<(msg: string) => void>(() => {})

export function ToastProvider({ children }: { children: ReactNode }) {
  const [msg, setMsg] = useState<string | null>(null)
  // One timer at a time: two toasts in quick succession used to have the
  // FIRST one's timer clear the second after a fraction of its time.
  const timer = useRef<number | undefined>(undefined)
  const show = useCallback((m: string) => {
    setMsg(m)
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => setMsg(null), 2400)
  }, [])
  useEffect(() => () => window.clearTimeout(timer.current), [])

  // Safety net for the many `async function save() { await create(...) }`
  // handlers that never caught: a refused save or delete was an unhandled
  // rejection, so the sheet simply sat there and the button looked dead. Only
  // server/API errors are surfaced (they carry a sentence meant for people);
  // a 401 is left alone because the app is already returning to sign-in.
  useEffect(() => {
    const onRejection = (e: PromiseRejectionEvent) => {
      const err = e.reason
      // Offline/unreachable is the connection banner's job, not a toast's.
      if (err instanceof ApiError && err.status !== 401 && !err.offline) show(err.message)
    }
    window.addEventListener('unhandledrejection', onRejection)
    // Everything that is NOT a server reply: reported to the computer's
    // errors.log and answered with a sentence instead of a dead button.
    const uninstall = installGlobalErrorHandlers(show)
    return () => { window.removeEventListener('unhandledrejection', onRejection); uninstall() }
  }, [show])

  return (
    <Ctx.Provider value={show}>
      {children}
      {msg && <div className="toast">{msg}</div>}
    </Ctx.Provider>
  )
}

export const useToast = () => useContext(Ctx)
