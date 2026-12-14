import { useCorridor, useHealth, usePlanTrip } from './api/hooks'
import type { PlanTripRequest } from './api/types'
import { TripForm } from './components/TripForm'

export function App() {
  const healthQuery = useHealth()
  const planTripMutation = usePlanTrip()
  const planData = planTripMutation.data ?? null
  const corridorQuery = useCorridor(planData?.plan_id ?? null)

  function handlePlanSubmit(payload: PlanTripRequest) {
    planTripMutation.mutate(payload)
  }

  const isAbortedError =
    planTripMutation.isError &&
    planTripMutation.error instanceof DOMException &&
    planTripMutation.error.name === 'AbortError'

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
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-300">
                  Plan Response (JSON)
                </h2>
                <span className="text-xs text-slate-400">
                  {corridorQuery.isFetching
                    ? 'Loading corridor...'
                    : corridorQuery.data
                      ? `Corridor: ${corridorQuery.data.points.length} cells`
                      : null}
                </span>
              </div>
              <pre className="max-h-72 overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-3 text-[11px] leading-relaxed text-emerald-300">
                {JSON.stringify(planData, null, 2)}
              </pre>
            </div>
          )}
        </section>
      </aside>

      <main className="flex min-h-[420px] flex-1 items-center justify-center bg-slate-950 p-6">
        <div className="rounded-xl border border-dashed border-slate-800 bg-slate-900/40 px-6 py-5 text-center">
          <p className="text-sm font-medium text-slate-300">Map View</p>
          <p className="mt-1 text-xs text-slate-500">
            Mapbox route lines, checkpoints, and 0–48h corridor heatmap will render here.
          </p>
        </div>
      </main>
    </div>
  )
}

export default App
