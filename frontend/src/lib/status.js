// Shared status -> flat light-theme semantic style maps.

export const STAGE_STYLES = {
  pending: { cls: 'border-[#E5E7EB] bg-white text-[#6B7280]', dot: 'bg-[#D1D5DB]', label: 'Pending' },
  running: { cls: 'border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]', dot: 'bg-[#92400E]', label: 'Running' },
  passed: { cls: 'border-[#A7F3D0] bg-[#ECFDF5] text-[#065F46]', dot: 'bg-[#065F46]', label: 'Passed' },
  retrying: { cls: 'border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]', dot: 'bg-[#92400E]', label: 'Retrying' },
  flagged: { cls: 'border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]', dot: 'bg-[#92400E]', label: 'Review' },
  failed: { cls: 'border-[#FECACA] bg-[#FEF2F2] text-[#991B1B]', dot: 'bg-[#991B1B]', label: 'Failed' },
  skipped: { cls: 'border-[#E5E7EB] bg-[#F9FAFB] text-[#9CA3AF] line-through', dot: 'bg-[#D1D5DB]', label: 'Skipped' },
}

export const CHUNK_STYLES = {
  pending: { cls: 'border-[#E5E7EB] text-[#374151] bg-[#F3F4F6]', label: 'Pending', color: '#9CA3AF' },
  converting: { cls: 'border-[#FDE68A] text-[#92400E] bg-[#FFFBEB]', label: 'Converting', color: '#92400E' },
  verifying: { cls: 'border-[#FDE68A] text-[#92400E] bg-[#FFFBEB]', label: 'Verifying', color: '#92400E' },
  repairing: { cls: 'border-[#FECACA] text-[#991B1B] bg-[#FEF2F2]', label: 'Repairing', color: '#991B1B' },
  verified: { cls: 'border-[#A7F3D0] text-[#065F46] bg-[#ECFDF5]', label: 'Verified', color: '#065F46' },
  needs_human_review: { cls: 'border-[#FDE68A] text-[#92400E] bg-[#FFFBEB]', label: 'Needs review', color: '#92400E' },
  failed: { cls: 'border-[#FECACA] text-[#991B1B] bg-[#FEF2F2]', label: 'Failed', color: '#991B1B' },
  accepted: { cls: 'border-[#A7F3D0] text-[#065F46] bg-[#ECFDF5]', label: 'Accepted', color: '#065F46' },
  rejected: { cls: 'border-[#FECACA] text-[#991B1B] bg-[#FEF2F2]', label: 'Rejected', color: '#991B1B' },
}

export const JOB_STATUS_STYLES = {
  created: 'border-[#E5E7EB] text-[#374151] bg-[#F3F4F6]',
  running: 'border-[#FDE68A] text-[#92400E] bg-[#FFFBEB]',
  awaiting_review: 'border-[#FDE68A] text-[#92400E] bg-[#FFFBEB]',
  finalizing: 'border-[#FDE68A] text-[#92400E] bg-[#FFFBEB]',
  completed: 'border-[#A7F3D0] text-[#065F46] bg-[#ECFDF5]',
  paused: 'border-[#FECACA] text-[#991B1B] bg-[#FEF2F2]',
  failed: 'border-[#FECACA] text-[#991B1B] bg-[#FEF2F2]',
}

export const ROUTER_STATE_STYLES = {
  available: 'border-[#A7F3D0] text-[#065F46] bg-[#ECFDF5]',
  cooldown: 'border-[#FDE68A] text-[#92400E] bg-[#FFFBEB]',
  exhausted: 'border-[#FECACA] text-[#991B1B] bg-[#FEF2F2]',
  budget_reached: 'border-[#FDE68A] text-[#92400E] bg-[#FFFBEB]',
  unavailable: 'border-[#E5E7EB] text-[#374151] bg-[#F3F4F6]',
}

export const LAYER_COLORS = {
  Ingestion: '#9CA3AF',
  Analysis: '#6B7280',
  'AI Conversion': '#4B5563',
  Verification: '#374151',
  Delivery: '#111827',
}

export const LAYER_ORDER = ['Ingestion', 'Analysis', 'AI Conversion', 'Verification', 'Delivery']

export const RECORD_STATUS_STYLES = {
  match: 'border-[#A7F3D0] text-[#065F46] bg-[#ECFDF5]',
  intentional_fix: 'border-[#FDE68A] text-[#92400E] bg-[#FFFBEB]',
  regression: 'border-[#FECACA] text-[#991B1B] bg-[#FEF2F2]',
  missing: 'border-[#FECACA] text-[#991B1B] bg-[#FEF2F2]',
  extra: 'border-[#FDE68A] text-[#92400E] bg-[#FFFBEB]',
}

/** Derived risk badges for a chunk. */
export function chunkRiskBadges(chunk) {
  const out = []
  const flags = chunk?.risk_flags || []
  const has = (cat) => flags.some((f) => f.category === cat)
  if (has('security') || chunk?.risk_category === 'high-security')
    out.push({ key: 'sec', label: 'Security Review', cls: 'border-[#FECACA] text-[#991B1B] bg-[#FEF2F2]' })
  if (has('rounding'))
    out.push({ key: 'round', label: 'Rounding Change', cls: 'border-[#FDE68A] text-[#92400E] bg-[#FFFBEB]' })
  if (has('date'))
    out.push({ key: 'date', label: 'Date Handling', cls: 'border-[#E5E7EB] text-[#374151] bg-[#F3F4F6]' })
  if (has('ambiguous') || chunk?.risk_category === 'ambiguous-logic')
    out.push({ key: 'amb', label: 'Ambiguous Logic', cls: 'border-[#FDE68A] text-[#92400E] bg-[#FFFBEB]' })
  if (chunk?.sandbox?.passed)
    out.push({ key: 'ver', label: 'Verified', cls: 'border-[#A7F3D0] text-[#065F46] bg-[#ECFDF5]' })
  return out
}
