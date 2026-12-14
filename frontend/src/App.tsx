import { useCallback, useRef, useState } from 'react'
import { useCorridor, useHealth, usePlanTrip } from './api/hooks'
import type { PlanTripRequest } from './api/types'
import { CorridorControls } from './components/CorridorControls'
import { ResultsPanel } from './components/ResultsPanel'
import { TripForm } from './components/TripForm'
import { TripMap, type TripMapHandle } from './components/TripMap'

export function App() {
  const healthQuery = useHealth()
  const planTripMutation = usePlanTrip()
  const planData = planTripMutation.data ?? null
  const corridorQuery = useCorridor(planData?.plan_id ?? null)

  const mapRef = useRef<TripMapHandle | null>(null)
  const [selectedRouteId, setSelectedRouteId] = useState<string | null>(null)
  const [hoveredRouteId, setHoveredRouteId] = useState<string | null>(null)

  const handlePlanSubmit = useCallback(
    (payload: PlanTripRequest) => {
      planTripMutation.mutate(payload, {
        onSuccess: (result) => {
          setSelectedRouteId(result.recommendation.route_id)
          setHoveredRouteId(null)
        },
      })
    },
    [planTripMutation],
  )

  const handleSelectRoute = useCallback((routeId: string) => {
    setSelectedRouteId(routeId)
  }, [])

  const handleHourChange = useCallback((hour: number) => {
    mapRef.current?.setHeatmapHour(hour)
  }, [])

  const handleToggleVisible = useCallback((visible: boolean) => {
    mapRef.current?.setHeatmapVisible(visible)
  }, [])

  const handleRetryCorridor = useCallback(() => {
    void corridorQuery.refetch()
  }, [corridorQuery])

  const isAbortedError =
    planTripMutation.isError &&
    planTripMutation.error instanceof DOMException &&
    planTripMutation.error.name === 'AbortError'

  const effectiveSelectedId =
    selectedRouteId ?? planData?.recommendation.route_id ?? planData?.routes[0]?.id ?? ''

  return (
    <div className="flex min-h-screen flex-col bg-slate-950 text-slate-100 lg:h-screen lg:flex-row lg:overflow-hidden">
      <aside className="flex w-full shrink-0 flex-col border-b border-slate-800 bg-slate-900/95 lg:w-[440px] lg:overflow-y-auto lg:border-b-0 lg:border-r">
        <header className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div>
            <h1 className="text-lg font-semibold tracking-tight text-white">TruckAware</h1>
            <p className="text-xs text-slate-400">Weather-aware truck routing</p>
          </div>
          <span className="rounded-full border border-slate-700 bg-slate-800 px-2.5 py-0.5 text-xs text-slate-300">
            {healthQuery.isLoading && 'Waking server...'}
            {healthQuery.isError && 'API offline'}
            {healthQuery.data?.status === 'ok' && 'API ok'}
          </span>
        </header>

        {healthQuery.isLoading && (
          <div className="border-b border-amber-500/30 bg-amber-950/30 px-5 py-2 text-xs text-amber-200">
            Waking server — free-tier cold starts may take a few seconds.
          </div>
        )}

        <div className="p-5">
          <TripForm isSubmitting={planTripMutation.isPending} onSubmit={handlePlanSubmit} />
        </div>

        <section aria-live="polite" className="flex-1 border-t border-slate-800 p-5">
          {planTripMutation.isPending && (
            <div className="rounded-lg border border-slate-800 bg-slate-950 p-4 text-sm text-slate-300">
              Calculating routes and sampling checkpoint weather...
            </div>
          )}

          {planTripMutation.isError && !isAbortedError && (
            <div
              role="alert"
              className="rounded-lg border border-red-800/60 bg-red-950/40 p-4 text-sm text-red-200"
            >
              {planTripMutation.error.message}
            </div>
          )}

          {!planTripMutation.isPending && !planTripMutation.isError && !planData && (
            <div className="rounded-lg border border-dashed border-slate-800 p-4 text-xs text-slate-400">
              Enter an origin, destination, departure time, and load weight to evaluate routes.
            </div>
          )}

          {planData && (
            <ResultsPanel
              key={planData.plan_id}
              plan={planData}
              selectedRouteId={effectiveSelectedId}
              onSelectRoute={handleSelectRoute}
              onHoverRoute={setHoveredRouteId}
            />
          )}
        </section>
      </aside>

      <main className="relative min-h-[420px] flex-1 bg-slate-950 lg:h-screen">
        <TripMap
          ref={mapRef}
          planId={planData?.plan_id ?? null}
          routes={planData?.routes ?? []}
          corridor={corridorQuery.data ?? null}
          selectedRouteId={effectiveSelectedId || null}
          hoveredRouteId={hoveredRouteId}
          onSelectRoute={handleSelectRoute}
        />

        {planData && (
          <div className="pointer-events-none absolute inset-x-4 bottom-4 z-10 mx-auto max-w-2xl">
            <CorridorControls
              key={planData.plan_id}
              corridor={corridorQuery.data ?? null}
              isLoading={corridorQuery.isLoading || corridorQuery.isFetching}
              isError={corridorQuery.isError}
              onRetry={handleRetryCorridor}
              onHourChange={handleHourChange}
              onToggleVisible={handleToggleVisible}
            />
          </div>
        )}
      </main>
    </div>
  )
}

export default App
