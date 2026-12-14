import { useQuery } from '@tanstack/react-query'

interface HealthResponse {
  status: string
}

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000').replace(
  /\/+$/,
  '',
)

async function fetchHealth(): Promise<HealthResponse> {
  const response = await fetch(`${API_BASE_URL}/api/health/`)
  if (!response.ok) {
    throw new Error(`Health check failed with status ${response.status}`)
  }
  return response.json() as Promise<HealthResponse>
}

export function App() {
  const { data, isLoading, isError, error } = useQuery({
    queryKey: ['health'],
    queryFn: fetchHealth,
  })

  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-950 text-slate-100">
      <div className="rounded-xl border border-slate-800 bg-slate-900 px-8 py-6 text-center shadow-lg">
        <h1 className="text-2xl font-semibold tracking-tight">TruckAware</h1>
        <p className="mt-3 text-sm text-slate-300">
          {isLoading && 'Checking API...'}
          {isError && `API error: ${error instanceof Error ? error.message : 'Unknown error'}`}
          {data?.status === 'ok' && 'API ok'}
        </p>
      </div>
    </main>
  )
}

export default App
