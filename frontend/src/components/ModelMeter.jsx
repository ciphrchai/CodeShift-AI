import React, { useEffect, useRef, useState } from 'react'
import { Cpu, ArrowRight, X, RefreshCw, Shuffle } from 'lucide-react'
import { api } from '../api.js'
import { usePolling, useTicker } from '../hooks/usePolling.js'
import { cx, fmtCost, fmtCountdown, fmtTime, fmtTokens, shortModel } from '../lib/format.js'
import { ROUTER_STATE_STYLES } from '../lib/status.js'

const DEFAULT_CHAIN = [
  'gemini-3.1-flash-lite',
  'gemini-3.5-flash-lite',
  'gemini-3.6-flash',
  'gemini-3.8-flash',
]

export default function ModelMeter({ job, lastSwitch }) {
  const [open, setOpen] = useState(false)
  const [badge, setBadge] = useState(null)
  const ref = useRef(null)
  const router = usePolling(() => api.routerStatus(), 5000)
  useTicker(open, 1000)

  // Highlight "Auto-switched" briefly (~8s) whenever a model_switch SSE event arrives.
  useEffect(() => {
    if (!lastSwitch) return undefined
    const to = lastSwitch.ev?.data?.to_model ?? lastSwitch.ev?.data?.to ?? null
    setBadge({ to, at: lastSwitch.at })
    router.reload()
    const t = setTimeout(() => setBadge(null), 8000)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lastSwitch])

  useEffect(() => {
    if (!open) return undefined
    const onDoc = (e) => {
      if (ref.current && !ref.current.contains(e.target)) setOpen(false)
    }
    document.addEventListener('mousedown', onDoc)
    return () => document.removeEventListener('mousedown', onDoc)
  }, [open])

  const usage = job?.model_usage
  const rs = router.data
  const activeChain = rs?.chain?.length ? rs.chain : DEFAULT_CHAIN
  const firstAvailable = rs?.models?.find((m) => m.state === 'available')?.model || activeChain[0]
  const current = usage?.current_model || firstAvailable || null
  const switches = usage?.switch_events || []
  const offline = router.error?.offline

  return (
    <div className="relative" ref={ref}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className={cx(
          'flex items-center gap-2.5 rounded-md border bg-[#F9FAFB] px-2.5 py-1.5 text-xs text-[#374151] transition-colors hover:border-[#D1D5DB]',
          badge ? 'border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]' : 'border-[#E5E7EB]',
        )}
        title="Active model & token meter — click for router state"
      >
        <span className="flex items-center gap-1.5">
          <span
            className={cx(
              'h-2 w-2 rounded-full',
              offline ? 'bg-[#991B1B]' : 'bg-[#065F46]',
            )}
          />
          <Cpu strokeWidth={1.5} className="h-3.5 w-3.5 text-[#6B7280]" />
          <span className="font-mono text-[#111827]">{offline ? 'offline' : shortModel(current)}</span>
        </span>
        <span className="hidden sm:flex items-center gap-1 text-[#6B7280] border-l border-[#E5E7EB] pl-2.5 font-mono">
          <span className="text-[#111827] tabular-nums">{fmtTokens(usage?.total_tokens ?? 0)}</span> tok
          <span className="mx-0.5 text-[#D1D5DB]">·</span>
          <span className="text-[#111827] tabular-nums">{fmtCost(usage?.total_cost_usd ?? 0)}</span>
        </span>
        {switches.length > 0 && (
          <span className="hidden md:flex items-center gap-1 text-[#92400E] border-l border-[#E5E7EB] pl-2.5 font-mono">
            <Shuffle strokeWidth={1.5} className="h-3 w-3" />
            {switches.length}
          </span>
        )}
        {badge && (
          <span className="flex items-center gap-1 rounded border border-[#FDE68A] bg-[#FFFBEB] text-[#92400E] px-1.5 py-0.5 font-mono text-[11px]">
            Switched <ArrowRight strokeWidth={1.5} className="h-3 w-3" /> {shortModel(badge.to) || 'next'}
          </span>
        )}
      </button>

      {open && (
        <div className="absolute right-0 mt-1.5 w-[min(560px,92vw)] z-50 bg-white border border-[#E5E7EB] rounded-lg p-4">
          <div className="flex items-center justify-between mb-3">
            <div>
              <div className="text-sm font-semibold text-[#111827]">Model Router</div>
              <div className="text-[11px] text-[#6B7280]">Process-wide fallback chain state · refreshes every 5s</div>
            </div>
            <div className="flex gap-1">
              <button type="button" className="btn-ghost !px-2 !py-1" onClick={() => router.reload()} title="Refresh">
                <RefreshCw strokeWidth={1.5} className="h-3.5 w-3.5 text-[#6B7280]" />
              </button>
              <button type="button" className="btn-ghost !px-2 !py-1" onClick={() => setOpen(false)} title="Close">
                <X strokeWidth={1.5} className="h-3.5 w-3.5 text-[#6B7280]" />
              </button>
            </div>
          </div>

          {router.error && <div className="text-xs text-[#991B1B] mb-2">{router.error.message}</div>}

          {activeChain.length > 0 && (
            <div className="flex flex-wrap items-center gap-1 mb-3">
              {activeChain.map((m, i) => (
                <React.Fragment key={m}>
                  {i > 0 && <ArrowRight strokeWidth={1.5} className="h-3 w-3 text-[#9CA3AF]" />}
                  <span
                    className={cx(
                      'chip font-mono',
                      m === current
                        ? 'border-[#111827] bg-[#111827] text-white'
                        : 'border-[#E5E7EB] bg-[#F3F4F6] text-[#374151]',
                    )}
                  >
                    {shortModel(m)}
                  </span>
                </React.Fragment>
              ))}
            </div>
          )}

          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="text-[#6B7280] text-left border-b border-[#E5E7EB] bg-[#F9FAFB]">
                  <th className="py-1.5 px-2 font-medium">Model</th>
                  <th className="py-1.5 px-2 font-medium">State</th>
                  <th className="py-1.5 px-2 font-medium text-right">Calls</th>
                  <th className="py-1.5 px-2 font-medium text-right">Tokens</th>
                  <th className="py-1.5 px-2 font-medium">Last error</th>
                </tr>
              </thead>
              <tbody>
                {(rs?.models || []).map((m) => (
                  <tr key={m.model} className="border-t border-[#E5E7EB]">
                    <td className="py-1.5 px-2 font-mono text-[#111827]">{shortModel(m.model)}</td>
                    <td className="py-1.5 px-2">
                      <span className={cx('chip', ROUTER_STATE_STYLES[m.state] || ROUTER_STATE_STYLES.unavailable)}>
                        {String(m.state).replace('_', ' ')}
                        {m.state === 'cooldown' && m.cooldown_remaining_s > 0 && ` · ${fmtCountdown(m.cooldown_remaining_s)}`}
                      </span>
                    </td>
                    <td className="py-1.5 px-2 text-right font-mono tabular-nums text-[#374151]">{m.calls ?? 0}</td>
                    <td className="py-1.5 px-2 text-right font-mono tabular-nums text-[#374151]">{fmtTokens(m.tokens_used ?? 0)}</td>
                    <td className="py-1.5 px-2 text-[#991B1B] max-w-[160px] truncate" title={m.last_error || ''}>
                      {m.last_error || <span className="text-[#9CA3AF]">—</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {rs && (
              <div className="text-[11px] text-[#6B7280] mt-2">
                Token budget per model: <span className="font-mono text-[#374151]">{rs.max_tokens_per_model ? fmtTokens(rs.max_tokens_per_model) : 'API quota (no local cap)'}</span>
              </div>
            )}
          </div>

          <div className="mt-4 pt-3 border-t border-[#E5E7EB]">
            <div className="label mb-1.5">Switch log {job ? `· ${job.id}` : ''}</div>
            {switches.length === 0 ? (
              <div className="text-xs text-[#6B7280]">No model switches yet.</div>
            ) : (
              <div className="max-h-48 overflow-y-auto space-y-1">
                {switches.slice().reverse().map((s, i) => (
                  <div key={i} className="flex flex-wrap items-center gap-1.5 text-xs bg-[#F9FAFB] border border-[#E5E7EB] rounded px-2 py-1.5">
                    <span className="text-[#6B7280] font-mono">{fmtTime(s.timestamp)}</span>
                    <span className="font-mono text-[#374151]">{shortModel(s.from_model)}</span>
                    <ArrowRight strokeWidth={1.5} className="h-3 w-3 text-[#6B7280]" />
                    <span className="font-mono text-[#111827] font-medium">{s.to_model ? shortModel(s.to_model) : 'none'}</span>
                    <span className="chip border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]">{s.reason}</span>
                    {s.simulated && <span className="chip border-[#E5E7EB] bg-[#F3F4F6] text-[#374151]">simulated</span>}
                    {s.chunk_id && <span className="font-mono text-[#6B7280]">{s.chunk_id}</span>}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
