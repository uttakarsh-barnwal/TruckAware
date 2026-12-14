import { useEffect, useState } from 'react'
import type { CorridorResponse } from '../api/types'
import { RISK_ORDER, RISK_STYLES } from '../utils/risk'

interface CorridorControlsProps {
  corridor: CorridorResponse | null
  isLoading: boolean
  isError: boolean
  onRetry: () => void
  onHourChange: (hour: number) => void
  onToggleVisible: (visible: boolean) => void
}

function formatOffsetLocalTime(startTimeIso: string, hourOffset: number): string {
  const base = new Date(startTimeIso)
  if (Number.isNaN(base.getTime())) return `+${hourOffset}h`
  const target = new Date(base.getTime() + hourOffset * 3_600_000)
  return target.toLocaleString(undefined, {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  })
}

export function CorridorControls({
  corridor,
  isLoading,
  isError,
  onRetry,
  onHourChange,
  onToggleVisible,
}: CorridorControlsProps) {
  const [hour, setHour] = useState(0)
  const [isPlaying, setIsPlaying] = useState(false)
  const [visible, setVisible] = useState(true)

  useEffect(() => {
    if (!isPlaying || !corridor) return
    const timer = window.setInterval(() => {
      setHour((prev) => {
        const next = prev >= 48 ? 0 : prev + 1
        onHourChange(next)
        return next
      })
    }, 350)
    return () => window.clearInterval(timer)
  }, [isPlaying, corridor, onHourChange])

  if (isLoading) {
    return (
      <div className="pointer-events-auto rounded-xl border border-slate-700/80 bg-slate-900/90 px-4 py-3 shadow-xl backdrop-blur">
        <div className="flex items-center gap-2.5 text-xs text-slate-300">
          <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-sky-400 border-t-transparent" />
          <span>Loading 0–48h corridor weather heatmap...</span>
        </div>
      </div>
    )
  }

  if (isError) {
    return (
      <div className="pointer-events-auto flex items-center justify-between gap-3 rounded-xl border border-red-700/60 bg-slate-900/95 px-4 py-2.5 text-xs text-red-200 shadow-xl backdrop-blur">
        <span>Could not load corridor weather heatmap.</span>
        <button
          type="button"
          onClick={onRetry}
          className="rounded-md bg-red-600/80 px-2.5 py-1 font-medium text-white hover:bg-red-500"
        >
          Retry
        </button>
      </div>
    )
  }

  if (!corridor) {
    return null
  }

  function handleSliderChange(nextHour: number) {
    setHour(nextHour)
    onHourChange(nextHour)
  }

  function handleToggle() {
    const next = !visible
    setVisible(next)
    onToggleVisible(next)
  }

  return (
    <div className="pointer-events-auto space-y-2.5 rounded-xl border border-slate-700/80 bg-slate-900/90 px-4 py-3 shadow-xl backdrop-blur">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setIsPlaying((p) => !p)}
            aria-label={isPlaying ? 'Pause forecast playback' : 'Play forecast playback'}
            className="rounded-md border border-slate-600 bg-slate-800 px-2.5 py-1 text-xs font-medium text-slate-100 hover:bg-slate-700"
          >
            {isPlaying ? 'Pause' : 'Play'}
          </button>
          <span className="text-xs font-medium text-slate-200">
            {formatOffsetLocalTime(corridor.start_time, hour)}{' '}
            <span className="text-slate-400">(+{hour}h)</span>
          </span>
        </div>

        <button
          type="button"
          aria-pressed={visible}
          onClick={handleToggle}
          className={`rounded-md border px-2.5 py-1 text-xs font-medium transition ${
            visible
              ? 'border-sky-500/60 bg-sky-500/20 text-sky-200'
              : 'border-slate-700 bg-slate-800 text-slate-400'
          }`}
        >
          Heatmap {visible ? 'On' : 'Off'}
        </button>
      </div>

      <div className="flex items-center gap-3">
        <span className="text-[11px] text-slate-400">0h</span>
        <input
          type="range"
          min={0}
          max={48}
          step={1}
          value={hour}
          aria-label="Corridor weather forecast hour offset"
          onChange={(e) => handleSliderChange(Number(e.target.value))}
          className="h-1.5 w-full cursor-pointer accent-sky-500"
        />
        <span className="text-[11px] text-slate-400">48h</span>
      </div>

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-300">
        {RISK_ORDER.map((level) => (
          <span key={level} className="inline-flex items-center gap-1.5">
            <span
              aria-hidden="true"
              className="inline-block h-2.5 w-2.5 rounded-full"
              style={{ backgroundColor: RISK_STYLES[level].hex }}
            />
            <span>{RISK_STYLES[level].label}</span>
          </span>
        ))}
      </div>
    </div>
  )
}
