import React from 'react'
import { Upload, Workflow, ListChecks, Scale, FileText } from 'lucide-react'
import { cx } from '../lib/format.js'
import ModelMeter from './ModelMeter.jsx'
import JobSelector from './JobSelector.jsx'
import { JobStatusBadge } from './ui.jsx'

export const VIEWS = [
  { id: 'upload', n: 1, label: 'Upload & Configure', icon: Upload, needsJob: false },
  { id: 'pipeline', n: 2, label: 'Pipeline & Graph', icon: Workflow, needsJob: true },
  { id: 'review', n: 3, label: 'Chunk Review', icon: ListChecks, needsJob: true },
  { id: 'benchmark', n: 4, label: 'Baseline & Parity', icon: Scale, needsJob: true },
  { id: 'report', n: 5, label: 'Migration Report', icon: FileText, needsJob: true },
]

export function Logo() {
  return (
    <div className="flex items-baseline gap-2.5">
      <span className="text-[15px] font-semibold tracking-tight text-[#111827]">
        CodeShift AI
      </span>
      <span className="hidden sm:inline text-xs text-[#6B7280]">
        Verified Legacy Modernization
      </span>
    </div>
  )
}

export default function Header({ job, jobId, view, setView, lastSwitch, onSelectJob, onNewJob, chunkStats }) {
  return (
    <header className="sticky top-0 z-30 bg-white border-b border-[#E5E7EB]">
      <div className="max-w-[1440px] mx-auto px-4 lg:px-8">
        <div className="flex flex-wrap items-center justify-between gap-3 py-3">
          <Logo />
          <div className="flex flex-wrap items-center gap-2">
            {job && <JobStatusBadge status={job.status} />}
            <JobSelector jobId={jobId} onSelect={onSelectJob} onNew={onNewJob} />
            <ModelMeter job={job} lastSwitch={lastSwitch} />
          </div>
        </div>
        <nav className="flex gap-5 overflow-x-auto -mb-px" aria-label="Primary navigation">
          {VIEWS.map((v) => {
            const disabled = v.needsJob && !jobId
            const active = view === v.id
            return (
              <button
                key={v.id}
                type="button"
                disabled={disabled}
                onClick={() => setView(v.id)}
                className={cx(
                  'flex items-center gap-1.5 py-2.5 text-sm border-b-2 whitespace-nowrap transition-colors',
                  active
                    ? 'border-[#111827] text-[#111827] font-medium'
                    : 'border-transparent text-[#6B7280] hover:text-[#111827] hover:border-[#D1D5DB]',
                  disabled && 'opacity-40 cursor-not-allowed hover:text-[#6B7280] hover:border-transparent',
                )}
                title={disabled ? 'Create or open a job first' : v.label}
              >
                <v.icon strokeWidth={1.5} className={cx('h-4 w-4 hidden sm:block', active ? 'text-[#111827]' : 'text-[#6B7280]')} />
                <span>{v.n}. {v.label}</span>
                {v.id === 'review' && chunkStats?.pendingReview > 0 && (
                  <span className="ml-1 rounded bg-[#F3F4F6] border border-[#E5E7EB] px-1.5 py-0.2 text-[11px] font-mono text-[#374151]">
                    {chunkStats.pendingReview}
                  </span>
                )}
              </button>
            )
          })}
        </nav>
      </div>
    </header>
  )
}
