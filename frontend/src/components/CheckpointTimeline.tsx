import { useState } from 'react'
import type { Checkpoint } from '../api/types'
import { RISK_STYLES, formatLocalTime } from '../utils/risk'

interface CheckpointTimelineProps {
  routeLabel: string
  checkpoints: Checkpoint[]
}

export function CheckpointTimeline({ routeLabel, checkpoints }: CheckpointTimelineProps) {
  const [isOpen, setIsOpen] = useState(false)

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/60">
      <button
        type="button"
        aria-expanded={isOpen}
        onClick={() => setIsOpen((prev) => !prev)}
        className="flex w-full items-center justify-between px-3.5 py-2.5 text-left text-xs font-semibold uppercase tracking-wide text-slate-200 hover:bg-slate-800/60"
      >
        <span>
          {routeLabel} Checkpoints ({checkpoints.length})
        </span>
        <span className="text-slate-400">{isOpen ? 'Hide' : 'Show'}</span>
      </button>

      {isOpen && (
        <ol className="max-h-72 divide-y divide-slate-800/80 overflow-y-auto border-t border-slate-800 px-3.5">
          {checkpoints.map((cp) => {
            const style = RISK_STYLES[cp.risk_level]
            return (
              <li key={cp.index} className="py-2.5 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium text-slate-200">
                    Mile {cp.distance_miles.toFixed(1)} · {formatLocalTime(cp.eta)}
                  </span>
                  <span
                    className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${style.badgeClass}`}
                  >
                    {style.label}
                  </span>
                </div>
                <p className="mt-1 text-[11px] text-slate-400">
                  Wind {cp.weather.wind_mph.toFixed(1)} mph · Rain{' '}
                  {cp.weather.rain_in_hr.toFixed(2)} in/hr · Snow{' '}
                  {cp.weather.snow_in_hr.toFixed(2)} in/hr
                </p>
                {cp.reasons.length > 0 && (
                  <p className="mt-1 text-[11px] text-amber-300">{cp.reasons.join('; ')}</p>
                )}
              </li>
            )
          })}
        </ol>
      )}
    </div>
  )
}
