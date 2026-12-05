// Generic list-resource hook: load once, plus create/update/remove that refetch.
import { useCallback, useEffect, useRef, useState } from 'react'
import { api, errorMessage } from './api'

export function useResource<T>(path: string) {
  const [items, setItems] = useState<T[]>([])
  const [extra, setExtra] = useState<Record<string, unknown>>({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  // silent=true keeps the current list on screen (used by pull-to-refresh) instead
  // of flashing the full-screen spinner.
  // Only the newest request may write. When `path` changes (a filter, a month)
  // faster than the server answers, an older, slower reply used to land last
  // and overwrite the list with data for the previous selection.
  const seq = useRef(0)
  const load = useCallback(async (silent = false) => {
    const mine = ++seq.current
    if (!silent) setLoading(true)
    setError('')
    try {
      const data = await api<{ items: T[] } & Record<string, unknown>>(path)
      if (mine !== seq.current) return
      setItems(data.items || [])
      const { items: _drop, ...rest } = data
      void _drop
      setExtra(rest)
    } catch (e) {
      if (mine !== seq.current) return
      setError(errorMessage(e, 'Could not load this list'))
    } finally {
      // Not gated on `silent`: a silent refresh that superseded a full load must
      // still end that load's spinner.
      if (mine === seq.current) setLoading(false)
    }
  }, [path])

  // Bumping seq on unmount means a reply arriving after the screen closed is dropped.
  useEffect(() => { load(); return () => { seq.current++ } }, [load])

  const refresh = useCallback(() => load(true), [load])

  const create = useCallback(async (body: unknown) => {
    await api(path, { method: 'POST', body }); await load()
  }, [path, load])

  const update = useCallback(async (id: number, body: unknown) => {
    await api(`${path}/${id}`, { method: 'PUT', body }); await load()
  }, [path, load])

  const remove = useCallback(async (id: number) => {
    await api(`${path}/${id}`, { method: 'DELETE' }); await load()
  }, [path, load])

  return { items, extra, loading, error, reload: load, refresh, create, update, remove }
}
