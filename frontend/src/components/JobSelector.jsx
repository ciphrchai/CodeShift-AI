import React, { useEffect, useRef, useState } from 'react'
import { ChevronDown, FolderClock, Plus } from 'lucide-react'
import { api } from '../api.js'
import { cx, fmtDateTime } from '../lib/format.js'
import { JobStatusBadge } from './ui.jsx'

export default function JobSelector({ jobId, onSelect, onNew }) {
  const [open, setOpen] = useState(false)
  const [jobs, setJobs] = useState([])
  const [err, setErr] = useState(null)
  const ref = useRef(null)

  useEffect(() => {
    if (!open) return undefined
    let alive = true
    api.listJobs().then((j) => alive && (setJobs(Array.isArray(j) ? j : []), setErr(null))).catch((e) => alive && setErr(e))
    const onDoc = (e) => ref.current && !ref.current.contains(e.target) && setOpen(false)
    document.addEventListener('mousedown', onDoc)
    return () => {
      alive = false
      document.removeEventListener('mousedown', onDoc)
    }
  }, [open])

  return (
    <div className="relative" ref={ref}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="flex items-center gap-2 rounded-md border border-[#E5E7EB] bg-white px-2.5 py-1.5 text-xs text-[#374151] hover:border-[#D1D5DB] hover:bg-[#F9FAFB] transition-colors"
      >
        <FolderClock strokeWidth={1.5} className="h-3.5 w-3.5 text-[#6B7280]" />
        <span className="font-mono max-w-[140px] truncate text-[#111827]">{jobId || 'Select job'}</span>
        <ChevronDown strokeWidth={1.5} className="h-3.5 w-3.5 text-[#6B7280]" />
      </button>
      {open && (
        <div className="absolute right-0 mt-1.5 w-[min(400px,92vw)] z-50 bg-white border border-[#E5E7EB] rounded-lg p-1.5">
          <button
            type="button"
            className="w-full flex items-center gap-2 rounded-md px-2.5 py-2 text-xs font-medium text-[#111827] hover:bg-[#F9FAFB] transition-colors"
            onClick={() => {
              setOpen(false)
              onNew()
            }}
          >
            <Plus strokeWidth={1.5} className="h-3.5 w-3.5 text-[#6B7280]" /> New modernization job
          </button>
          <div className="border-t border-[#E5E7EB] my-1" />
          {err && <div className="text-xs text-[#991B1B] px-2.5 py-2">{err.message}</div>}
          {!err && jobs.length === 0 && <div className="text-xs text-[#6B7280] px-2.5 py-2">No previous jobs.</div>}
          <div className="max-h-80 overflow-y-auto space-y-0.5">
            {jobs.map((j) => (
              <button
                key={j.id}
                type="button"
                onClick={() => {
                  setOpen(false)
                  onSelect(j.id)
                }}
                className={cx(
                  'w-full text-left rounded-md px-2.5 py-2 hover:bg-[#F9FAFB] flex items-center gap-2 transition-colors',
                  j.id === jobId && 'bg-[#F9FAFB] border border-[#E5E7EB]',
                )}
              >
                <div className="flex-1 min-w-0">
                  <div className="text-xs font-medium text-[#111827] truncate">{j.source_name || j.id}</div>
                  <div className="text-[11px] text-[#6B7280] font-mono truncate">
                    {j.id} · {j.target} · {fmtDateTime(j.created_at)}
                  </div>
                </div>
                <div className="flex flex-col items-end gap-1">
                  <JobStatusBadge status={j.status} />
                  <span className="text-[10px] text-[#6B7280] font-mono">
                    {j.chunks_verified ?? 0}/{j.chunks_total ?? 0} verified
                  </span>
                </div>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
