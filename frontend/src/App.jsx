import React, { useEffect, useMemo, useState } from 'react'
import { api } from './api.js'
import { useJob } from './hooks/useJob.js'
import { usePolling } from './hooks/usePolling.js'
import Header from './components/Header.jsx'
import { JobErrorBanner, OfflineBanner } from './components/Banners.jsx'
import UploadView from './views/UploadView.jsx'
import PipelineView from './views/PipelineView.jsx'
import ChunkReviewView from './views/ChunkReviewView.jsx'
import BenchmarkView from './views/BenchmarkView.jsx'
import ReportView from './views/ReportView.jsx'

export default function App() {
  const [view, setView] = useState('upload')
  const [jobId, setJobId] = useState(null)
  const [selectedChunkId, setSelectedChunkId] = useState(null)

  const health = usePolling(() => api.health(), 10000)
  const config = usePolling(() => api.config(), 0)
  const { job, events, connected, lastSwitch, error: jobError, setJob, patchChunk, refresh } = useJob(jobId)

  const backendOffline = Boolean(health.error?.offline || config.error?.offline || jobError?.offline)

  const chunkStats = useMemo(() => {
    const chunks = job?.chunks || []
    const pendingReview = chunks.filter((c) => !c.review?.decision).length
    const verified = chunks.filter((c) => c.status === 'verified' || c.status === 'accepted').length
    return { total: chunks.length, verified, pendingReview }
  }, [job?.chunks])

  const handleCreated = (newJob) => {
    setJobId(newJob.id)
    setJob(newJob)
    setSelectedChunkId(null)
    setView('pipeline')
  }

  const handleSelectJob = (id) => {
    setJobId(id)
    setSelectedChunkId(null)
    setView('pipeline')
  }

  const handleNewJob = () => {
    setView('upload')
  }

  const handleOpenChunk = (chunkId) => {
    setSelectedChunkId(chunkId)
    setView('review')
  }

  const retryConnection = () => {
    health.reload()
    config.reload()
    if (jobId) refresh()
  }

  // Refresh full saved job state whenever switching tabs on an active job.
  useEffect(() => {
    if (jobId && view !== 'upload') {
      refresh()
    }
  }, [view, jobId, refresh])

  return (
    <div className="min-h-screen flex flex-col bg-white text-[#111827]">
      <Header
        job={job}
        jobId={jobId}
        view={view}
        setView={setView}
        lastSwitch={lastSwitch}
        onSelectJob={handleSelectJob}
        onNewJob={handleNewJob}
        chunkStats={chunkStats}
      />

      <main className="flex-1 max-w-[1440px] w-full mx-auto px-4 lg:px-8 py-6 space-y-6">
        {backendOffline && <OfflineBanner onRetry={retryConnection} />}
        {job?.error && <JobErrorBanner job={job} onJob={setJob} />}

        {view === 'upload' && (
          <UploadView
            health={health.data}
            config={config.data}
            onCreated={handleCreated}
          />
        )}

        {view === 'pipeline' && (
          <PipelineView
            job={job}
            events={events}
            connected={connected}
            onGoReview={() => setView('review')}
            onGoBenchmark={() => setView('benchmark')}
            onGoReport={() => setView('report')}
            onOpenChunk={handleOpenChunk}
          />
        )}

        {view === 'review' && (
          <ChunkReviewView
            job={job}
            selectedChunkId={selectedChunkId}
            onSelectChunk={setSelectedChunkId}
            onJob={setJob}
            onPatchChunk={patchChunk}
            onFinalized={() => setView('pipeline')}
          />
        )}

        {view === 'benchmark' && (
          <BenchmarkView
            job={job}
            onJob={setJob}
          />
        )}

        {view === 'report' && (
          <ReportView job={job} />
        )}
      </main>
    </div>
  )
}
