import { useMutation, useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useRef } from 'react'
import { fetchCorridor, fetchHealth, geocodePlaces, planTrip } from './client'
import type {
  CorridorResponse,
  GeocodeResult,
  HealthResponse,
  PlanTripRequest,
  PlanTripResponse,
} from './types'

export function useHealth() {
  return useQuery<HealthResponse>({
    queryKey: ['health'],
    queryFn: ({ signal }) => fetchHealth(signal),
    retry: 4,
    retryDelay: 2000,
  })
}

export function useGeocode(query: string) {
  const trimmed = query.trim()
  return useQuery<GeocodeResult[]>({
    queryKey: ['geocode', trimmed],
    queryFn: ({ signal }) => geocodePlaces(trimmed, signal),
    enabled: trimmed.length >= 3,
    staleTime: 5 * 60 * 1000,
  })
}

export function usePlanTrip() {
  const abortRef = useRef<AbortController | null>(null)

  useEffect(() => {
    return () => {
      abortRef.current?.abort()
    }
  }, [])

  const mutation = useMutation<PlanTripResponse, Error, PlanTripRequest>({
    mutationFn: (payload) => {
      abortRef.current?.abort()
      const controller = new AbortController()
      abortRef.current = controller
      return planTrip(payload, controller.signal)
    },
  })

  const cancel = useCallback(() => {
    abortRef.current?.abort()
    abortRef.current = null
  }, [])

  return {
    ...mutation,
    cancel,
  }
}

export function useCorridor(planId: string | null) {
  return useQuery<CorridorResponse>({
    queryKey: ['corridor', planId],
    queryFn: ({ signal }) => fetchCorridor(planId as string, signal),
    enabled: planId !== null && planId.length > 0,
    staleTime: 25 * 60 * 1000,
  })
}
