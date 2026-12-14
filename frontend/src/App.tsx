import { useCallback, useState } from 'react'
import { useHealth, usePlanTrip } from './api/hooks'
import type { PlanTripRequest } from './api/types'
import { ResultsPanel } from './components/ResultsPanel'
import { TripForm } from './components/TripForm'
import { TripMap } from './components/TripMap'

export function App() {
  const healthQuery = useHealth()
  const planTripMutation = usePlanTrip()
  const planData = planTripMutation.data ?? null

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
            {healthQuery.isLoading && 'API...'}
            {healthQuery.isError && 'API offline'}
            {healthQuery.data?.status === 'ok' && 'API ok'}
          </span>
        </header>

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
          planId={planData?.plan_id ?? null}
          routes={planData?.routes ?? []}
          selectedRouteId={effectiveSelectedId || null}
          hoveredRouteId={hoveredRouteId}
          onSelectRoute={handleSelectRoute}
        />
      </main>
    </div>
  )
}

export default App
