export type RiskLevel = 'low' | 'moderate' | 'high' | 'severe' | 'no_travel'

export type RiskScore = 0 | 1 | 2 | 3 | 4

export type SampleIntervalMiles = 10 | 25 | 50

export interface HealthResponse {
  status: string
}

export interface LocationPoint {
  label: string
  lat: number
  lon: number
}

export type GeocodeResult = LocationPoint

export interface PlanTripRequest {
  origin: LocationPoint
  destination: LocationPoint
  departure_time: string
  load_weight_lb: number
  sample_interval_miles?: SampleIntervalMiles
}

export interface CheckpointWeather {
  wind_mph: number
  rain_in_hr: number
  snow_in_hr: number
  forecast_hour_utc: string
}

export interface Checkpoint {
  index: number
  lat: number
  lon: number
  distance_miles: number
  eta: string
  weather: CheckpointWeather
  risk_level: RiskLevel
  risk_score: RiskScore
  reasons: string[]
}

export type MilesByLevel = Record<RiskLevel, number>

export interface RouteSummary {
  miles_by_level: MilesByLevel
  avg_risk: number
  max_risk: RiskScore
  blocked: boolean
}

export interface RouteGeometry {
  type: 'LineString'
  coordinates: [number, number][]
}

export interface PlannedRoute {
  id: string
  label: string
  rank: number
  is_recommended: boolean
  distance_miles: number
  duration_minutes: number
  arrival_time: string
  geometry: RouteGeometry
  summary: RouteSummary
  checkpoints: Checkpoint[]
}

export interface Recommendation {
  route_id: string
  explanation: string
}

export type WeatherSource = 'open-meteo' | 'nws' | 'mixed'

export interface PlanTripResponse {
  plan_id: string
  weather_source?: WeatherSource
  routes: PlannedRoute[]
  recommendation: Recommendation
  warnings: string[]
}

export interface CorridorPoint {
  lat: number
  lon: number
  risk: RiskScore[]
}

export interface CorridorResponse {
  start_time: string
  hours: number
  points: CorridorPoint[]
}
