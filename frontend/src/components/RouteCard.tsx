import type { PlannedRoute } from '../api/types'
import {
  RISK_ORDER,
  RISK_STYLES,
  ROUTE_COLORS,
  formatDuration,
  formatLocalTime,
  riskLevelFromScore,
} from '../utils/risk'

interface RouteCardProps {
  route: PlannedRoute
  colorIndex: number
  isSelected: boolean
  explanation?: string
  onSelect: (routeId: string) => void
  onHover: (routeId: string | null) => void
}

export function RouteCard({
  route,
  colorIndex,
  isSelected,
  explanation,
  onSelect,
  onHover,
}: RouteCardProps) {
  const avgLevel = riskLevelFromScore(route.summary.avg_risk)
  const avgStyle = RISK_STYLES[avgLevel]
  const routeColor = ROUTE_COLORS[colorIndex % ROUTE_COLORS.length]
  const totalMiles = RISK_ORDER.reduce(
    (sum, lvl) => sum + (route.summary.miles_by_level[lvl] ?? 0),
    0,
  )

  return (
    <button
      type="button"
      onClick={() => onSelect(route.id)}
      onMouseEnter={() => onHover(route.id)}
      onMouseLeave={() => onHover(null)}
      className={`w-full rounded-xl border p-3.5 text-left transition ${
        isSelected
          ? 'border-sky-500 bg-slate-800/80 shadow-md ring-1 ring-sky-500/40'
          : 'border-slate-800 bg-slate-900/70 hover:border-slate-700 hover:bg-slate-800/50'
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span
            aria-hidden="true"
            className="inline-block h-2.5 w-2.5 rounded-full"
            style={{ backgroundColor: routeColor }}
          />
          <span className="text-sm font-semibold text-white">{route.label}</span>
          {route.is_recommended && (
            <span className="rounded-full bg-sky-500/20 px-2 py-0.5 text-[11px] font-medium text-sky-300">
              Recommended
            </span>
          )}
          {route.summary.blocked && (
            <span className="rounded-full bg-purple-900/60 px-2 py-0.5 text-[11px] font-medium text-purple-200">
              Blocked
            </span>
          )}
        </div>

        <span
          className={`shrink-0 rounded-full border px-2 py-0.5 text-[11px] font-medium ${avgStyle.badgeClass}`}
        >
          Avg {route.summary.avg_risk.toFixed(2)}
        </span>
      </div>

      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-300">
        <span className="font-medium text-slate-100">{formatDuration(route.duration_minutes)}</span>
        <span>{Math.round(route.distance_miles)} mi</span>
        <span className="text-slate-400">ETA {formatLocalTime(route.arrival_time)}</span>
      </div>

      <div
        className="mt-3 flex h-2 w-full overflow-hidden rounded-full bg-slate-950"
        role="img"
        aria-label="Route miles by risk level"
      >
        {RISK_ORDER.map((level) => {
          const miles = route.summary.miles_by_level[level] ?? 0
          if (miles <= 0 || totalMiles <= 0) return null
          const pct = (miles / totalMiles) * 100
          return (
            <div
              key={level}
              title={`${RISK_STYLES[level].label}: ${miles.toFixed(1)} mi`}
              style={{ width: `${pct}%` }}
              className={RISK_STYLES[level].barClass}
            />
          )
        })}
      </div>

      {route.is_recommended && explanation && (
        <p className="mt-2.5 rounded-lg bg-slate-950/70 px-2.5 py-2 text-xs text-slate-300">
          <span className="font-semibold text-sky-300">Why: </span>
          {explanation}
        </p>
      )}
    </button>
  )
}
