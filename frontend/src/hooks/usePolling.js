import { useCallback, useEffect, useRef, useState } from 'react'

/** Polls an async loader every `intervalMs` (0 = once). Returns { data, error, reload }. */
export function usePolling(loader, intervalMs = 0, deps = []) {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const loaderRef = useRef(loader)
  loaderRef.current = loader

  const reload = useCallback(async () => {
    try {
      const d = await loaderRef.current()
      setData(d)
      setError(null)
      return d
    } catch (e) {
      setError(e)
      return null
    }
  }, [])

  useEffect(() => {
    reload()
    if (!intervalMs) return undefined
    const t = setInterval(reload, intervalMs)
    return () => clearInterval(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [intervalMs, reload, ...deps])

  return { data, error, reload }
}

/** Re-renders every `ms` while `active` (for countdowns). Returns Date.now(). */
export function useTicker(active = true, ms = 1000) {
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    if (!active) return undefined
    const t = setInterval(() => setNow(Date.now()), ms)
    return () => clearInterval(t)
  }, [active, ms])
  return now
}
