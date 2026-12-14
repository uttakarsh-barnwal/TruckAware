import type { RiskLevel } from '../api/types'

export const RISK_ORDER: readonly RiskLevel[] = [
  'low',
  'moderate',
  'high',
  'severe',
  'no_travel',
]

export interface RiskStyle {
  label: string
  hex: string
  badgeClass: string
  barClass: string
}

export const RISK_STYLES: Record<RiskLevel, RiskStyle> = {
  low: {
    label: 'Low',
    hex: '#22c55e',
    badgeClass: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
    barClass: 'bg-emerald-500',
  },
  moderate: {
    label: 'Moderate',
    hex: '#eab308',
    badgeClass: 'bg-yellow-500/20 text-yellow-300 border-yellow-500/40',
    barClass: 'bg-yellow-500',
  },
  high: {
    label: 'High',
    hex: '#f97316',
    badgeClass: 'bg-orange-500/20 text-orange-300 border-orange-500/40',
    barClass: 'bg-orange-500',
  },
  severe: {
    label: 'Severe',
    hex: '#ef4444',
    badgeClass: 'bg-red-500/20 text-red-300 border-red-500/40',
    barClass: 'bg-red-500',
  },
  no_travel: {
    label: 'No Travel',
    hex: '#4c1d95',
    badgeClass: 'bg-purple-950/80 text-purple-200 border-purple-500/50',
    barClass: 'bg-purple-900',
  },
}

export const ROUTE_COLORS: readonly string[] = ['#38bdf8', '#a78bfa', '#2dd4bf']

export function riskLevelFromScore(avgRisk: number): RiskLevel {
  if (avgRisk >= 3.5) return 'no_travel'
  if (avgRisk >= 2.5) return 'severe'
  if (avgRisk >= 1.5) return 'high'
  if (avgRisk >= 0.5) return 'moderate'
  return 'low'
}

export function formatDuration(minutes: number): string {
  const rounded = Math.round(minutes)
  const hrs = Math.floor(rounded / 60)
  const mins = rounded % 60
  if (hrs === 0) return `${mins}m`
  return `${hrs}h ${mins}m`
}

export function formatLocalTime(isoString: string): string {
  const date = new Date(isoString)
  if (Number.isNaN(date.getTime())) return isoString
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  })
}
