import { useState, type FormEvent } from 'react'
import type { LocationPoint, PlanTripRequest, SampleIntervalMiles } from '../api/types'
import { LocationAutocomplete } from './LocationAutocomplete'

interface TripFormProps {
  isSubmitting: boolean
  onSubmit: (payload: PlanTripRequest) => void
}

interface FormErrors {
  origin?: string
  destination?: string
  departure?: string
  loadWeight?: string
}

const INTERVAL_OPTIONS: readonly SampleIntervalMiles[] = [10, 25, 50]

function defaultDepartureLocal(): string {
  const target = new Date(Date.now() + 60 * 60 * 1000)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${target.getFullYear()}-${pad(target.getMonth() + 1)}-${pad(target.getDate())}T${pad(
    target.getHours(),
  )}:${pad(target.getMinutes())}`
}

function toIsoWithOffset(localValue: string): string {
  const date = new Date(localValue)
  const offsetMin = -date.getTimezoneOffset()
  const sign = offsetMin >= 0 ? '+' : '-'
  const absMin = Math.abs(offsetMin)
  const pad = (n: number) => String(n).padStart(2, '0')
  const hh = pad(Math.floor(absMin / 60))
  const mm = pad(absMin % 60)
  return `${localValue}:00${sign}${hh}:${mm}`
}

export function TripForm({ isSubmitting, onSubmit }: TripFormProps) {
  const [origin, setOrigin] = useState<LocationPoint | null>(null)
  const [originText, setOriginText] = useState('')
  const [destination, setDestination] = useState<LocationPoint | null>(null)
  const [destinationText, setDestinationText] = useState('')
  const [departureLocal, setDepartureLocal] = useState<string>(() => defaultDepartureLocal())
  const [loadWeightText, setLoadWeightText] = useState('40000')
  const [intervalMiles, setIntervalMiles] = useState<SampleIntervalMiles>(25)
  const [errors, setErrors] = useState<FormErrors>({})

  function handleSwap() {
    setOrigin(destination)
    setOriginText(destinationText)
    setDestination(origin)
    setDestinationText(originText)
    setErrors((prev) => ({ ...prev, origin: undefined, destination: undefined }))
  }

  function validate(): FormErrors {
    const next: FormErrors = {}
    if (!origin) {
      next.origin = 'Select an origin from the suggestions.'
    }
    if (!destination) {
      next.destination = 'Select a destination from the suggestions.'
    }

    const parsedDate = new Date(departureLocal)
    if (!departureLocal || Number.isNaN(parsedDate.getTime())) {
      next.departure = 'Enter a valid departure date and time.'
    } else {
      const nowMs = Date.now()
      if (parsedDate.getTime() < nowMs - 60 * 60 * 1000) {
        next.departure = 'Departure cannot be more than 1 hour in the past.'
      } else if (parsedDate.getTime() > nowMs + 14 * 24 * 60 * 60 * 1000) {
        next.departure = 'Departure must be within 14 days.'
      }
    }

    const weight = Number(loadWeightText)
    if (
      loadWeightText.trim() === '' ||
      !Number.isInteger(weight) ||
      weight < 0 ||
      weight > 150_000
    ) {
      next.loadWeight = 'Load weight must be a whole number between 0 and 150,000 lb.'
    }

    return next
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const nextErrors = validate()
    setErrors(nextErrors)
    if (Object.keys(nextErrors).length > 0 || !origin || !destination) {
      return
    }

    onSubmit({
      origin,
      destination,
      departure_time: toIsoWithOffset(departureLocal),
      load_weight_lb: Number(loadWeightText),
      sample_interval_miles: intervalMiles,
    })
  }

  return (
    <form onSubmit={handleSubmit} noValidate className="space-y-4">
      <div className="space-y-3">
        <LocationAutocomplete
          id="origin-input"
          label="Origin"
          placeholder="Search US city or address..."
          value={origin}
          inputText={originText}
          error={errors.origin}
          onInputChange={(text) => {
            setOriginText(text)
            setOrigin(null)
            setErrors((prev) => ({ ...prev, origin: undefined }))
          }}
          onSelect={(loc) => {
            setOrigin(loc)
            setOriginText(loc.label)
            setErrors((prev) => ({ ...prev, origin: undefined }))
          }}
        />

        <div className="flex justify-end">
          <button
            type="button"
            onClick={handleSwap}
            aria-label="Swap origin and destination"
            className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs font-medium text-slate-200 hover:bg-slate-700 focus:outline-none focus:ring-2 focus:ring-sky-500/40"
          >
            <span>⇅</span>
            <span>Swap</span>
          </button>
        </div>

        <LocationAutocomplete
          id="destination-input"
          label="Destination"
          placeholder="Search US city or address..."
          value={destination}
          inputText={destinationText}
          error={errors.destination}
          onInputChange={(text) => {
            setDestinationText(text)
            setDestination(null)
            setErrors((prev) => ({ ...prev, destination: undefined }))
          }}
          onSelect={(loc) => {
            setDestination(loc)
            setDestinationText(loc.label)
            setErrors((prev) => ({ ...prev, destination: undefined }))
          }}
        />
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="departure-input"
            className="block text-xs font-medium uppercase tracking-wide text-slate-300"
          >
            Departure
          </label>
          <input
            id="departure-input"
            type="datetime-local"
            value={departureLocal}
            aria-invalid={Boolean(errors.departure)}
            onChange={(e) => {
              setDepartureLocal(e.target.value)
              setErrors((prev) => ({ ...prev, departure: undefined }))
            }}
            className={`mt-1 w-full rounded-lg border bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:outline-none focus:ring-2 ${
              errors.departure
                ? 'border-red-500 focus:ring-red-500/40'
                : 'border-slate-700 focus:border-sky-500 focus:ring-sky-500/30'
            }`}
          />
          {errors.departure && <p className="mt-1 text-xs text-red-400">{errors.departure}</p>}
        </div>

        <div>
          <label
            htmlFor="load-weight-input"
            className="block text-xs font-medium uppercase tracking-wide text-slate-300"
          >
            Load Weight (lb)
          </label>
          <input
            id="load-weight-input"
            type="number"
            min={0}
            max={150000}
            step={500}
            value={loadWeightText}
            aria-invalid={Boolean(errors.loadWeight)}
            onChange={(e) => {
              setLoadWeightText(e.target.value)
              setErrors((prev) => ({ ...prev, loadWeight: undefined }))
            }}
            className={`mt-1 w-full rounded-lg border bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:outline-none focus:ring-2 ${
              errors.loadWeight
                ? 'border-red-500 focus:ring-red-500/40'
                : 'border-slate-700 focus:border-sky-500 focus:ring-sky-500/30'
            }`}
          />
          {errors.loadWeight && <p className="mt-1 text-xs text-red-400">{errors.loadWeight}</p>}
        </div>
      </div>

      <div>
        <span className="block text-xs font-medium uppercase tracking-wide text-slate-300">
          Weather Sampling Interval
        </span>
        <div
          role="group"
          aria-label="Sampling interval miles"
          className="mt-1 grid grid-cols-3 gap-1 rounded-lg border border-slate-700 bg-slate-950 p-1"
        >
          {INTERVAL_OPTIONS.map((option) => {
            const active = intervalMiles === option
            return (
              <button
                key={option}
                type="button"
                aria-pressed={active}
                onClick={() => setIntervalMiles(option)}
                className={`rounded-md py-1.5 text-xs font-medium transition ${
                  active
                    ? 'bg-sky-600 text-white shadow-sm'
                    : 'text-slate-300 hover:bg-slate-800'
                }`}
              >
                {option} mi
              </button>
            )
          })}
        </div>
      </div>

      <button
        type="submit"
        className="w-full rounded-lg bg-sky-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-400/50"
      >
        {isSubmitting ? 'Recalculate Routes (Cancel & Retry)' : 'Plan Weather-Aware Trip'}
      </button>
    </form>
  )
}
