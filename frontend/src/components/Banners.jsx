import React, { useEffect, useRef, useState } from 'react'
import { AlertOctagon, Play, Timer, KeyRound, WifiOff } from 'lucide-react'
import { api } from '../api.js'
import { useTicker } from '../hooks/usePolling.js'
import { fmtCountdown, shortModel } from '../lib/format.js'
import { Spinner } from './ui.jsx'

export function JobErrorBanner({ job, onJob }) {
  const err = job?.error
  const [busy, setBusy] = useState(false)
  const [resumeErr, setResumeErr] = useState(null)
  const receivedAt = useRef(Date.now())
  const sig = err ? JSON.stringify(err.failures || []) : ''
  useEffect(() => {
    receivedAt.current = Date.now()
  }, [sig])
  const exhausted = err?.code === 'ALL_MODELS_EXHAUSTED'
  const now = useTicker(!!exhausted, 1000)

  if (!err) return null
  const elapsed = (now - receivedAt.current) / 1000

  const resume = async () => {
    setBusy(true)
    setResumeErr(null)
    try {
      const j = await api.resume(job.id)
      onJob(j)
    } catch (e) {
      setResumeErr(e.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="rounded-lg border border-[#FECACA] bg-[#FEF2F2] px-4 py-3.5 text-[#991B1B]">
      <div className="flex flex-wrap items-start gap-3">
        {err.code === 'GEMINI_NOT_CONFIGURED' ? (
          <KeyRound strokeWidth={1.5} className="h-4 w-4 text-[#991B1B] mt-0.5 shrink-0" />
        ) : (
          <AlertOctagon strokeWidth={1.5} className="h-4 w-4 text-[#991B1B] mt-0.5 shrink-0" />
        )}
        <div className="flex-1 min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-semibold text-[#991B1B]">
              {exhausted ? 'All Gemini models exhausted — pipeline paused' : 'Pipeline error'}
            </span>
            <span className="chip border-[#FECACA] bg-white text-[#991B1B] font-mono">{err.code}</span>
          </div>
          <div className="text-xs text-[#991B1B] mt-1">{err.message}</div>

          {(err.failures || []).length > 0 && (
            <div className="mt-3 grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
              {err.failures.map((f, i) => {
                const remaining = f.cooldown_remaining_s != null ? Math.max(0, f.cooldown_remaining_s - elapsed) : null
                return (
                  <div key={i} className="rounded-md border border-[#FECACA] bg-white px-3 py-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-xs text-[#111827]">{shortModel(f.model)}</span>
                      <span className="chip border-[#FECACA] bg-[#FEF2F2] text-[#991B1B]">{f.reason}</span>
                    </div>
                    {f.detail && <div className="text-[11px] text-[#6B7280] mt-1 line-clamp-2" title={f.detail}>{f.detail}</div>}
                    {remaining != null && (
                      <div className="flex items-center gap-1 text-[11px] mt-1.5 text-[#92400E] font-mono">
                        <Timer strokeWidth={1.5} className="h-3 w-3" />
                        {remaining > 0 ? `cooldown ${fmtCountdown(remaining)}` : 'cooldown elapsed — ready'}
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
          {resumeErr && <div className="text-xs text-[#991B1B] mt-2">Resume failed: {resumeErr}</div>}
        </div>
        {exhausted && job.status === 'paused' && (
          <button type="button" className="btn-primary text-xs" onClick={resume} disabled={busy}>
            {busy ? <Spinner /> : <Play strokeWidth={1.5} className="h-3.5 w-3.5" />}
            Resume from {err.resume_from_chunk || 'failed chunk'}
          </button>
        )}
      </div>
    </div>
  )
}

export function OfflineBanner({ onRetry }) {
  return (
    <div className="rounded-lg border border-[#FECACA] bg-[#FEF2F2] px-4 py-3 flex flex-wrap items-center gap-3">
      <WifiOff strokeWidth={1.5} className="h-4 w-4 text-[#991B1B] shrink-0" />
      <div className="flex-1 text-sm">
        <div className="font-medium text-[#991B1B]">Backend offline</div>
        <div className="text-[#991B1B] text-xs mt-0.5">
          Cannot reach the CodeShift API at <span className="font-mono">http://localhost:8000</span>. Start the FastAPI
          backend in <span className="font-mono">/backend</span> on port 8000 — this page reconnects automatically.
        </div>
      </div>
      <button type="button" className="btn-ghost text-xs" onClick={onRetry}>Retry</button>
    </div>
  )
}
