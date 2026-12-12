import React from 'react'
import { Loader2 } from 'lucide-react'
import { cx } from '../lib/format.js'
import { CHUNK_STYLES, JOB_STATUS_STYLES } from '../lib/status.js'

export function Spinner({ className = 'h-4 w-4' }) {
  return <Loader2 strokeWidth={1.5} className={cx('animate-spin', className)} />
}

export function SectionTitle({ icon: Icon, title, subtitle, right }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-3 mb-4">
      <div className="flex items-start gap-2.5">
        {Icon && <Icon strokeWidth={1.5} className="h-4 w-4 text-[#6B7280] mt-1 shrink-0" />}
        <div>
          <h2 className="text-sm font-semibold text-[#111827] tracking-tight leading-snug">{title}</h2>
          {subtitle && <p className="text-xs text-[#6B7280] mt-0.5">{subtitle}</p>}
        </div>
      </div>
      {right}
    </div>
  )
}

export function Empty({ icon: Icon, title, children, action }) {
  return (
    <div className="card-pad flex flex-col items-center justify-center text-center py-14 bg-[#F9FAFB]">
      {Icon && <Icon strokeWidth={1.5} className="h-7 w-7 text-[#6B7280] mb-3" />}
      <div className="text-sm font-semibold text-[#111827]">{title}</div>
      {children && <div className="text-xs text-[#6B7280] mt-1 max-w-md leading-relaxed">{children}</div>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  )
}

export function ChunkStatusBadge({ status }) {
  const s = CHUNK_STYLES[status] || CHUNK_STYLES.pending
  return <span className={cx('chip', s.cls)}>{s.label || status}</span>
}

export function JobStatusBadge({ status }) {
  return (
    <span className={cx('chip uppercase tracking-wide', JOB_STATUS_STYLES[status] || JOB_STATUS_STYLES.created)}>
      {String(status || 'unknown').replace(/_/g, ' ')}
    </span>
  )
}

export function ModelBadge({ model, className }) {
  if (!model) return null
  return (
    <span className={cx('chip border-[#E5E7EB] text-[#374151] bg-[#F3F4F6] font-mono', className)}>
      {String(model).replace(/^models\//, '')}
    </span>
  )
}

export function ConfidenceBar({ value }) {
  if (value == null || value === '' || Number.isNaN(Number(value))) return null
  const raw = Number(value)
  const v = Math.round(Math.max(0, Math.min(100, raw > 0 && raw <= 1 ? raw * 100 : raw)))
  const color = v >= 80 ? 'bg-[#065F46]' : v >= 60 ? 'bg-[#92400E]' : 'bg-[#991B1B]'
  return (
    <div className="flex items-center gap-2 min-w-[88px]">
      <div className="h-1.5 flex-1 rounded-full bg-[#E5E7EB] overflow-hidden">
        <div className={cx('h-full rounded-full', color)} style={{ width: `${v}%` }} />
      </div>
      <span className="text-[11px] font-mono tabular-nums text-[#4B5563] w-8 text-right">{v}%</span>
    </div>
  )
}

export function Banner({ tone = 'amber', icon: Icon, title, children, right, className }) {
  const tones = {
    amber: 'border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]',
    crimson: 'border-[#FECACA] bg-[#FEF2F2] text-[#991B1B]',
    emerald: 'border-[#A7F3D0] bg-[#ECFDF5] text-[#065F46]',
    violet: 'border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]',
    neutral: 'border-[#E5E7EB] bg-[#F9FAFB] text-[#111827]',
  }
  const iconTone = {
    amber: 'text-[#92400E]',
    crimson: 'text-[#991B1B]',
    emerald: 'text-[#065F46]',
    violet: 'text-[#92400E]',
    neutral: 'text-[#6B7280]',
  }
  return (
    <div className={cx('rounded-lg border px-4 py-3 flex gap-3 items-start', tones[tone] || tones.neutral, className)}>
      {Icon && <Icon strokeWidth={1.5} className={cx('h-4 w-4 mt-0.5 shrink-0', iconTone[tone] || iconTone.neutral)} />}
      <div className="flex-1 min-w-0 text-sm">
        {title && <div className="font-medium leading-snug">{title}</div>}
        {children}
      </div>
      {right}
    </div>
  )
}

export function Tabs({ tabs, value, onChange, size = 'sm' }) {
  return (
    <div className="inline-flex rounded-md border border-[#E5E7EB] bg-[#F9FAFB] p-0.5">
      {tabs.map((t) => (
        <button
          key={t.id}
          type="button"
          onClick={() => onChange(t.id)}
          className={cx(
            'rounded px-2.5 transition-colors flex items-center gap-1.5 font-medium',
            size === 'sm' ? 'py-1 text-xs' : 'py-1.5 text-sm',
            value === t.id
              ? 'bg-white text-[#111827] border border-[#E5E7EB]'
              : 'text-[#6B7280] hover:text-[#111827] border border-transparent',
          )}
        >
          {t.icon && <t.icon strokeWidth={1.5} className="h-3.5 w-3.5 text-[#6B7280]" />}
          {t.label}
        </button>
      ))}
    </div>
  )
}

export function KV({ k, v, mono }) {
  return (
    <div className="flex justify-between gap-3 text-xs py-1">
      <span className="text-[#6B7280]">{k}</span>
      <span className={cx('text-[#111827] text-right', mono && 'font-mono')}>{v}</span>
    </div>
  )
}
