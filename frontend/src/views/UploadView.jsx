import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Check,
  ChevronDown,
  ChevronRight,
  Cpu,
  FileArchive,
  FileCode2,
  FolderOpen,
  KeyRound,
  Layers,
  Play,
  Settings2,
  ShieldAlert,
  Trash2,
  Upload,
} from 'lucide-react'
import { api } from '../api.js'
import { cx, fmtBytes, shortModel } from '../lib/format.js'
import { Banner, SectionTitle, Spinner } from '../components/ui.jsx'

const DEFAULT_CHAIN = [
  'gemini-3.1-flash-lite',
  'gemini-3.5-flash-lite',
  'gemini-3.6-flash',
  'gemini-3.8-flash',
]

const DEFAULT_TARGETS = [
  {
    id: 'python312',
    label: 'Modern Python 3.12',
    description: 'Dataclasses, Decimal arithmetic, strict type hints, pathlib, and pytest suite.',
  },
  {
    id: 'typescript',
    label: 'Modern TypeScript (Node 22+)',
    description: 'Strict TypeScript modules run natively on Node 22+ with node:test unit tests.',
  },
]

const DEFAULT_SAMPLES = [
  {
    id: 'legacy_payroll_app',
    name: 'Legacy Payroll System',
    description: '4-file Python 2-style payroll calculator with float rounding bugs, weak auth, and date parsing edge cases.',
    language: 'python',
    files: ['db_util.py', 'tax_calc.py', 'auth_mod.py', 'payroll_runner.py'],
    target_default: 'python312',
  },
]

const FALLBACK_EXTENSIONS = new Set([
  '.py', '.js', '.jsx', '.ts', '.tsx', '.mjs', '.cjs', '.java', '.cbl', '.cob',
  '.txt', '.json', '.csv', '.md', '.yml', '.yaml', '.xml', '.sql', '.ini', '.cfg', '.zip',
])

function getExt(filename = '') {
  const idx = filename.lastIndexOf('.')
  return idx >= 0 ? filename.slice(idx).toLowerCase() : ''
}

export default function UploadView({ health, config, onCreated }) {
  const targets = config?.targets?.length ? config.targets : DEFAULT_TARGETS
  const samples = config?.samples?.length ? config.samples : DEFAULT_SAMPLES
  const limits = config?.limits || { max_upload_bytes: 2 * 1024 * 1024 }
  const maxBytes = limits.max_upload_bytes || 2 * 1024 * 1024

  const allowedExts = useMemo(() => {
    const code = limits.allowed_code_extensions || []
    const asset = limits.allowed_asset_extensions || []
    if (!code.length && !asset.length) return FALLBACK_EXTENSIONS
    return new Set([...code, ...asset, '.zip'].map((e) => e.toLowerCase()))
  }, [limits])

  const [target, setTarget] = useState('python312')
  const [files, setFiles] = useState([])
  const [dragActive, setDragActive] = useState(false)
  const [validationError, setValidationError] = useState(null)
  const [busyKey, setBusyKey] = useState(null)

  // Collapsible Model & Resilience Settings
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [chainItems, setChainItems] = useState(() =>
    DEFAULT_CHAIN.map((m) => ({ model: m, enabled: true })),
  )
  const [chainInitialized, setChainInitialized] = useState(false)
  const [maxTokensPerModel, setMaxTokensPerModel] = useState(0)
  const [maxRepairAttempts, setMaxRepairAttempts] = useState(2)
  const [simulate429, setSimulate429] = useState(false)

  const fileInputRef = useRef(null)

  useEffect(() => {
    if (chainInitialized) return
    const src = config?.model_chain?.length
      ? config.model_chain
      : health?.model_chain?.length
        ? health.model_chain
        : null
    if (src) {
      setChainItems(src.map((m) => ({ model: m, enabled: true })))
      setChainInitialized(true)
    }
    const cfgBudget = config?.max_tokens_per_model ?? health?.max_tokens_per_model
    if (typeof cfgBudget === 'number' && cfgBudget > 0) {
      setMaxTokensPerModel(cfgBudget)
    }
  }, [config, health, chainInitialized])

  useEffect(() => {
    if (targets.length && !targets.some((t) => t.id === target)) {
      setTarget(targets[0].id)
    }
  }, [targets, target])

  const primarySample = useMemo(
    () => samples.find((s) => s.id === 'legacy_payroll_app') || samples[0],
    [samples],
  )
  const secondarySamples = useMemo(
    () => samples.filter((s) => s.id !== primarySample?.id),
    [samples, primarySample],
  )

  const buildSettings = () => {
    const activeChain = chainItems.filter((c) => c.enabled).map((c) => c.model)
    return {
      simulate_429: Boolean(simulate429),
      max_tokens_per_model: Math.max(0, Number(maxTokensPerModel) || 0),
      model_chain: activeChain.length ? activeChain : null,
      max_repair_attempts: Math.max(0, Math.min(5, Number(maxRepairAttempts) || 0)),
    }
  }

  const validateFiles = (list) => {
    if (!list || list.length === 0) {
      return { code: 'EMPTY_UPLOAD', message: 'Please select at least one source file or .zip archive.' }
    }
    let total = 0
    const hasZip = list.some((f) => getExt(f.name) === '.zip')
    if (hasZip && list.length > 1) {
      return {
        code: 'BAD_ZIP',
        message: 'Upload either a single .zip archive or individual source files — not both together.',
      }
    }
    for (const f of list) {
      if (f.size === 0) {
        return { code: 'EMPTY_UPLOAD', message: `File "${f.name}" is empty (0 bytes).` }
      }
      total += f.size
      const ext = getExt(f.name)
      if (!ext || !allowedExts.has(ext)) {
        return {
          code: 'UNSUPPORTED_EXTENSION',
          message: `Unsupported file "${f.name}" (${ext || 'no extension'}). Allowed: ${Array.from(allowedExts).join(', ')}`,
        }
      }
    }
    if (total > maxBytes) {
      return {
        code: 'PAYLOAD_TOO_LARGE',
        message: `Total upload size (${fmtBytes(total)}) exceeds the ${fmtBytes(maxBytes)} limit.`,
      }
    }
    return null
  }

  const addFiles = (incoming) => {
    const arr = Array.from(incoming || [])
    if (!arr.length) return
    const next = arr.some((f) => getExt(f.name) === '.zip')
      ? arr
      : [...files.filter((f) => getExt(f.name) !== '.zip'), ...arr]
    const dedup = []
    const seen = new Set()
    for (const f of next) {
      const k = `${f.name}:${f.size}`
      if (!seen.has(k)) {
        seen.add(k)
        dedup.push(f)
      }
    }
    setFiles(dedup)
    setValidationError(validateFiles(dedup))
  }

  const removeFile = (idx) => {
    const next = files.filter((_, i) => i !== idx)
    setFiles(next)
    setValidationError(next.length ? validateFiles(next) : null)
  }

  const handleDrop = (e) => {
    e.preventDefault()
    e.stopPropagation()
    setDragActive(false)
    addFiles(e.dataTransfer?.files)
  }

  const runDemo = async (sample) => {
    setValidationError(null)
    setBusyKey(sample.id)
    try {
      const chosenTarget = sample.id === 'legacy_payroll_app' ? target : (target || sample.target_default || 'python312')
      const job = await api.createDemoJob(sample.id, chosenTarget, buildSettings())
      onCreated(job)
    } catch (e) {
      setValidationError({ code: e.code || 'ERROR', message: e.message || 'Failed to create demo job' })
    } finally {
      setBusyKey(null)
    }
  }

  const runUpload = async () => {
    const err = validateFiles(files)
    if (err) {
      setValidationError(err)
      return
    }
    setValidationError(null)
    setBusyKey('upload')
    try {
      const job = await api.uploadJob(files, target, buildSettings())
      onCreated(job)
    } catch (e) {
      setValidationError({ code: e.code || 'UPLOAD_ERROR', message: e.message || 'Upload failed' })
    } finally {
      setBusyKey(null)
    }
  }

  const moveModel = (idx, dir) => {
    const swap = idx + dir
    if (swap < 0 || swap >= chainItems.length) return
    setChainItems((prev) => {
      const next = prev.slice()
      const tmp = next[idx]
      next[idx] = next[swap]
      next[swap] = tmp
      return next
    })
  }

  const toggleModel = (idx) => {
    setChainItems((prev) => {
      const enabledCount = prev.filter((c) => c.enabled).length
      if (prev[idx].enabled && enabledCount <= 1) return prev
      return prev.map((c, i) => (i === idx ? { ...c, enabled: !c.enabled } : c))
    })
  }

  const totalSize = files.reduce((s, f) => s + f.size, 0)
  const enabledChain = chainItems.filter((c) => c.enabled).map((c) => c.model)

  return (
    <div className="space-y-6">
      {health && health.gemini_configured === false && (
        <Banner
          tone="amber"
          icon={KeyRound}
          title="Gemini API key is not configured on the backend"
        >
          <p className="text-xs text-[#92400E] mt-0.5">
            Set <span className="font-mono">GEMINI_API_KEY</span> in <span className="font-mono">.env</span> and restart
            the FastAPI server so Stage 05 conversion can call Gemini models.
          </p>
        </Banner>
      )}

      {validationError && (
        <Banner
          tone="crimson"
          icon={ShieldAlert}
          title={`Validation failed${validationError.code ? ` (${validationError.code})` : ''}`}
          right={
            <button
              type="button"
              className="btn-ghost !px-2.5 !py-1 text-xs"
              onClick={() => setValidationError(null)}
            >
              Dismiss
            </button>
          }
        >
          <div className="text-xs text-[#991B1B] mt-0.5">{validationError.message}</div>
        </Banner>
      )}

      {/* Compact Page Header with Demo Loaders */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 pb-5 border-b border-[#E5E7EB]">
        <div>
          <h1 className="text-xl font-semibold text-[#111827] tracking-tight">
            Upload &amp; Configure Modernization
          </h1>
          <p className="text-sm text-[#6B7280] mt-1">
            Dependency-ordered AST chunking, isolated sandbox verification, and output parity checks against legacy code.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          {primarySample && (
            <button
              type="button"
              className="btn-ghost text-xs"
              disabled={busyKey !== null}
              onClick={() => runDemo(primarySample)}
              title={primarySample.description}
            >
              {busyKey === primarySample.id ? <Spinner className="h-3.5 w-3.5" /> : <FolderOpen strokeWidth={1.5} className="h-4 w-4 text-[#6B7280]" />}
              <span>Load Demo: {primarySample.name} ({primarySample.files?.length || 4} files)</span>
            </button>
          )}
          {secondarySamples.map((s) => (
            <button
              key={s.id}
              type="button"
              className="btn-ghost text-xs"
              disabled={busyKey !== null}
              onClick={() => runDemo(s)}
              title={s.description}
            >
              {busyKey === s.id ? <Spinner className="h-3.5 w-3.5" /> : <Play strokeWidth={1.5} className="h-3.5 w-3.5 text-[#6B7280]" />}
              <span>{s.name} ({s.files?.length || 0} {s.language})</span>
            </button>
          ))}
        </div>
      </div>

      {/* Main 2-column grid */}
      <div className="grid gap-6 lg:grid-cols-12 items-start">
        {/* Left: Minimal Dashed Dropzone */}
        <div className="lg:col-span-7 card-pad flex flex-col">
          <SectionTitle
            icon={Upload}
            title="Legacy Source Files"
            subtitle={`Drop multiple source files or a single .zip archive (max ${fmtBytes(maxBytes)})`}
          />

          <div
            onDragEnter={(e) => {
              e.preventDefault()
              setDragActive(true)
            }}
            onDragOver={(e) => {
              e.preventDefault()
              setDragActive(true)
            }}
            onDragLeave={(e) => {
              e.preventDefault()
              setDragActive(false)
            }}
            onDrop={handleDrop}
            onClick={() => fileInputRef.current?.click()}
            className={cx(
              'min-h-[210px] rounded-lg border border-dashed transition-colors cursor-pointer flex flex-col items-center justify-center text-center p-6',
              dragActive
                ? 'border-[#111827] bg-[#F3F4F6]'
                : 'border-[#D1D5DB] bg-[#F9FAFB] hover:border-[#9CA3AF]',
            )}
          >
            <input
              ref={fileInputRef}
              type="file"
              multiple
              className="hidden"
              onChange={(e) => {
                addFiles(e.target.files)
                e.target.value = ''
              }}
            />
            <FileArchive strokeWidth={1.5} className="h-6 w-6 text-[#6B7280] mb-2.5" />
            <div className="text-sm font-medium text-[#111827]">
              Drop legacy files or a <span className="font-mono">.zip</span> archive here
            </div>
            <div className="text-xs text-[#6B7280] mt-1">
              or click to browse · Python, JavaScript, TypeScript, Java, COBOL &amp; data fixtures
            </div>
          </div>

          {files.length > 0 && (
            <div className="mt-4 space-y-2">
              <div className="flex items-center justify-between text-xs">
                <span className="label">
                  {files.length} file{files.length === 1 ? '' : 's'} queued · {fmtBytes(totalSize)} / {fmtBytes(maxBytes)}
                </span>
                <button
                  type="button"
                  className="text-[#6B7280] hover:text-[#991B1B] transition-colors text-xs"
                  onClick={() => {
                    setFiles([])
                    setValidationError(null)
                  }}
                >
                  Clear all
                </button>
              </div>
              <div className="max-h-48 overflow-y-auto divide-y divide-[#E5E7EB] border border-[#E5E7EB] rounded-md">
                {files.map((f, idx) => (
                  <div
                    key={`${f.name}-${idx}`}
                    className="flex items-center justify-between gap-2 bg-white px-3 py-2 text-xs"
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <FileCode2 strokeWidth={1.5} className="h-4 w-4 text-[#6B7280] shrink-0" />
                      <span className="font-mono text-[#111827] truncate">{f.name}</span>
                      <span className="text-[#6B7280] font-mono shrink-0">{fmtBytes(f.size)}</span>
                    </div>
                    <button
                      type="button"
                      className="text-[#6B7280] hover:text-[#991B1B] p-1"
                      onClick={(e) => {
                        e.stopPropagation()
                        removeFile(idx)
                      }}
                      title="Remove file"
                    >
                      <Trash2 strokeWidth={1.5} className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="mt-5 pt-4 border-t border-[#E5E7EB] flex items-center justify-between gap-3">
            <div className="text-xs text-[#6B7280]">
              Client &amp; server input validation active.
            </div>
            <button
              type="button"
              className="btn-primary"
              disabled={busyKey !== null || files.length === 0}
              onClick={runUpload}
            >
              {busyKey === 'upload' ? <Spinner /> : <Play strokeWidth={1.5} className="h-4 w-4" />}
              Start Modernization
            </button>
          </div>
        </div>

        {/* Right: Target Stack + Model Resilience Card */}
        <div className="lg:col-span-5 space-y-5">
          <div className="card-pad">
            <SectionTitle
              icon={Layers}
              title="Target Modernization Stack"
              subtitle="Runtime and test framework for generated modules"
            />
            <div className="space-y-2.5">
              {targets.map((t) => {
                const selected = target === t.id
                return (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => setTarget(t.id)}
                    className={cx(
                      'w-full text-left rounded-lg border p-3.5 transition-colors',
                      selected
                        ? 'border-[#111827] bg-white'
                        : 'border-[#E5E7EB] bg-white hover:border-[#D1D5DB] hover:bg-[#F9FAFB]',
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-sm text-[#111827]">{t.label}</span>
                      <span
                        className={cx(
                          'h-4 w-4 rounded-full border flex items-center justify-center shrink-0',
                          selected ? 'border-[#111827] bg-[#111827] text-white' : 'border-[#D1D5DB] bg-white',
                        )}
                      >
                        {selected && <Check strokeWidth={2.5} className="h-2.5 w-2.5" />}
                      </span>
                    </div>
                    <div className="text-xs text-[#6B7280] mt-1 leading-relaxed">{t.description}</div>
                    <div className="mt-2">
                      <span className="chip border-[#E5E7EB] bg-[#F3F4F6] text-[#374151] font-mono">{t.id}</span>
                    </div>
                  </button>
                )
              })}
            </div>
          </div>

          {/* Model Fallback Chain & Resilience Settings Card */}
          <div className="card overflow-hidden">
            <button
              type="button"
              onClick={() => setSettingsOpen((o) => !o)}
              className="w-full px-5 py-3.5 flex items-center justify-between gap-3 hover:bg-[#F9FAFB] transition-colors text-left"
            >
              <div className="flex items-center gap-2.5 min-w-0">
                <Settings2 strokeWidth={1.5} className="h-4 w-4 text-[#6B7280] shrink-0" />
                <div className="min-w-0">
                  <div className="text-sm font-semibold text-[#111827]">Model Fallback &amp; Resilience</div>
                  <div className="text-[11px] font-mono text-[#6B7280] truncate mt-0.5">
                    {enabledChain.map(shortModel).join(' → ')}
                  </div>
                </div>
              </div>
              <div className="flex items-center gap-2 shrink-0">
                {simulate429 && (
                  <span className="chip border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]">429 Sim ON</span>
                )}
                {settingsOpen ? (
                  <ChevronDown strokeWidth={1.5} className="h-4 w-4 text-[#6B7280]" />
                ) : (
                  <ChevronRight strokeWidth={1.5} className="h-4 w-4 text-[#6B7280]" />
                )}
              </div>
            </button>

            {settingsOpen && (
              <div className="border-t border-[#E5E7EB] p-5 space-y-4 bg-[#F9FAFB]">
                {/* Fallback chain ordering */}
                <div className="space-y-2">
                  <div className="label flex items-center gap-1.5">
                    <Cpu strokeWidth={1.5} className="h-3.5 w-3.5 text-[#6B7280]" />
                    Ordered Gemini Fallback Chain
                  </div>
                  <div className="space-y-1.5">
                    {chainItems.map((item, idx) => (
                      <div
                        key={item.model}
                        className={cx(
                          'flex items-center justify-between gap-2 rounded-md border px-2.5 py-1.5 bg-white',
                          item.enabled ? 'border-[#E5E7EB] text-[#111827]' : 'border-[#E5E7EB] text-[#9CA3AF] opacity-60',
                        )}
                      >
                        <div className="flex items-center gap-2 min-w-0">
                          <span className="text-[11px] font-mono text-[#6B7280] w-5">#{idx + 1}</span>
                          <button
                            type="button"
                            onClick={() => toggleModel(idx)}
                            className={cx(
                              'h-4 w-4 rounded border flex items-center justify-center shrink-0',
                              item.enabled ? 'border-[#111827] bg-[#111827] text-white' : 'border-[#D1D5DB] bg-white',
                            )}
                            title={item.enabled ? 'Disable model' : 'Enable model'}
                          >
                            {item.enabled && <Check strokeWidth={2.5} className="h-2.5 w-2.5" />}
                          </button>
                          <span className="font-mono text-xs truncate">{shortModel(item.model)}</span>
                        </div>
                        <div className="flex items-center gap-1">
                          <button
                            type="button"
                            disabled={idx === 0}
                            onClick={() => moveModel(idx, -1)}
                            className="btn-ghost !p-1"
                            title="Move up"
                          >
                            <ArrowUp strokeWidth={1.5} className="h-3 w-3 text-[#6B7280]" />
                          </button>
                          <button
                            type="button"
                            disabled={idx === chainItems.length - 1}
                            onClick={() => moveModel(idx, 1)}
                            className="btn-ghost !p-1"
                            title="Move down"
                          >
                            <ArrowDown strokeWidth={1.5} className="h-3 w-3 text-[#6B7280]" />
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>

                {/* Budgets */}
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="label block mb-1" htmlFor="max-tokens">
                      Token Budget / Model
                    </label>
                    <input
                      id="max-tokens"
                      type="number"
                      min={0}
                      step={1000}
                      value={maxTokensPerModel}
                      onChange={(e) => setMaxTokensPerModel(e.target.value)}
                      className="input w-full font-mono text-xs"
                      placeholder="0 = API quota"
                    />
                  </div>
                  <div>
                    <label className="label block mb-1" htmlFor="max-repairs">
                      Max Repair Loops
                    </label>
                    <input
                      id="max-repairs"
                      type="number"
                      min={0}
                      max={5}
                      value={maxRepairAttempts}
                      onChange={(e) => setMaxRepairAttempts(e.target.value)}
                      className="input w-full font-mono text-xs"
                    />
                  </div>
                </div>

                {/* 429 Simulation toggle */}
                <div className="rounded-md border border-[#FDE68A] bg-[#FFFBEB] p-3">
                  <label className="flex items-start gap-2.5 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={simulate429}
                      onChange={(e) => setSimulate429(e.target.checked)}
                      className="mt-0.5 h-4 w-4 accent-[#111827] rounded"
                    />
                    <div>
                      <div className="text-xs font-medium text-[#92400E] flex items-center gap-1.5">
                        <AlertTriangle strokeWidth={1.5} className="h-3.5 w-3.5" />
                        Simulate Quota Exhaustion (429) / Model Switch
                      </div>
                      <div className="text-[11px] text-[#92400E] mt-0.5 leading-relaxed opacity-90">
                        Injects one synthetic 429 on the primary model to demonstrate live automatic failover.
                      </div>
                    </div>
                  </label>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
