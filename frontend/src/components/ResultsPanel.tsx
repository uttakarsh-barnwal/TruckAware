import { useState } from 'react'
import type { PlanTripResponse } from '../api/types'
import { CheckpointTimeline } from './CheckpointTimeline'
import { RouteCard } from './RouteCard'

interface ResultsPanelProps {
  plan: PlanTripResponse
  selectedRouteId: string
  onSelectRoute: (routeId: string) => void
  onHoverRoute: (routeId: string | null) => void
}

export function ResultsPanel({
  plan,
  selectedRouteId,
  onSelectRoute,
  onHoverRoute,
}: ResultsPanelProps) {
  const [dismissedIndices, setDismissedIndices] = useState<number[]>([])

  const sortedRoutes = [...plan.routes].sort((a, b) => a.rank - b.rank)
  const selectedRoute =
    sortedRoutes.find((r) => r.id === selectedRouteId) ?? sortedRoutes[0] ?? null

  const visibleWarnings = plan.warnings
    .map((text, index) => ({ text, index }))
    .filter(({ index }) => !dismissedIndices.includes(index))

  const weatherSourceLabel =
    plan.weather_source === 'nws'
      ? 'NWS'
      : plan.weather_source === 'mixed'
        ? 'Mixed'
        : 'Open-Meteo'

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between text-[11px] text-slate-400">
        <span>{sortedRoutes.length} routes evaluated</span>
        <span className="rounded border border-slate-700 bg-slate-800/80 px-2 py-0.5 text-slate-300">
          Weather: {weatherSourceLabel}
        </span>
      </div>
      {visibleWarnings.length > 0 && (
        <div className="space-y-2">
          {visibleWarnings.map(({ text, index }) => (
            <div
              key={`${plan.plan_id}-warn-${index}`}
              role="status"
              className="flex items-start justify-between gap-2 rounded-lg border border-amber-500/40 bg-amber-950/40 px-3 py-2 text-xs text-amber-200"
            >
              <span>{text}</span>
              <button
                type="button"
                aria-label="Dismiss warning"
                onClick={() => setDismissedIndices((prev) => [...prev, index])}
                className="shrink-0 rounded px-1 text-amber-300 hover:bg-amber-900/60 hover:text-white"
              >
                ×
              </button>
            </div>
          ))}
        </div>
      )}

      <div className="space-y-2.5">
        {sortedRoutes.map((route, idx) => (
          <RouteCard
            key={route.id}
            route={route}
            colorIndex={idx}
            isSelected={route.id === selectedRouteId}
            explanation={route.is_recommended ? plan.recommendation.explanation : undefined}
            onSelect={onSelectRoute}
            onHover={onHoverRoute}
          />
        ))}
      </div>

      {selectedRoute && (
        <CheckpointTimeline
          routeLabel={selectedRoute.label}
          checkpoints={selectedRoute.checkpoints}
        />
      )}
    </div>
  )
}
