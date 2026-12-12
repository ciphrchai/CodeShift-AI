export const fmtInt = (n) => (n == null || Number.isNaN(Number(n)) ? '—' : Number(n).toLocaleString('en-US'))

export const fmtTokens = (n) => {
  if (n == null) return '—'
  const v = Number(n)
  if (v >= 1_000_000) return (v / 1_000_000).toFixed(2) + 'M'
  if (v >= 10_000) return (v / 1000).toFixed(1) + 'k'
  return v.toLocaleString('en-US')
}

export const fmtCost = (n) => {
  if (n == null || Number.isNaN(Number(n))) return '—'
  const v = Number(n)
  if (v === 0) return '$0.00'
  if (v < 0.01) return '$' + v.toFixed(4)
  return '$' + v.toFixed(3)
}

export const fmtPct = (n, digits = 1) => (n == null || Number.isNaN(Number(n)) ? '—' : Number(n).toFixed(digits) + '%')

/** Returns a 0..100 percentage. Pass isRatio=true only when converting a 0..1 fraction. */
export const toPercent = (n, isRatio = false) => {
  if (n == null || Number.isNaN(Number(n))) return null
  const v = Number(n)
  return isRatio ? v * 100 : v
}

export const fmtMs = (ms) => {
  if (ms == null) return '—'
  const v = Number(ms)
  if (v < 1000) return `${Math.round(v)} ms`
  return `${(v / 1000).toFixed(1)} s`
}

export const fmtSec = (s) => (s == null ? '—' : `${Number(s).toFixed(1)} s`)

export const fmtTime = (iso) => {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

export const fmtDateTime = (iso) => {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

export const fmtBytes = (b) => {
  if (b == null) return '—'
  if (b < 1024) return `${b} B`
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`
  return `${(b / 1024 / 1024).toFixed(1)} MB`
}

export const fmtCountdown = (s) => {
  if (s == null) return '—'
  const v = Math.max(0, Math.ceil(Number(s)))
  const m = Math.floor(v / 60)
  const r = v % 60
  return m > 0 ? `${m}m ${String(r).padStart(2, '0')}s` : `${r}s`
}

export const shortModel = (m) => (m ? String(m).replace(/^models\//, '') : '—')

export const cx = (...parts) => parts.filter(Boolean).join(' ')
