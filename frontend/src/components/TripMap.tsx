import 'mapbox-gl/dist/mapbox-gl.css'
import {
  forwardRef,
  memo,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from 'react'
import Map, {
  Layer,
  Marker,
  Popup,
  Source,
  type MapMouseEvent,
  type MapRef,
} from 'react-map-gl/mapbox'
import type { Checkpoint, CorridorResponse, PlannedRoute } from '../api/types'
import { RISK_STYLES, ROUTE_COLORS, formatLocalTime } from '../utils/risk'

export interface TripMapHandle {
  setHeatmapHour: (hour: number) => void
  setHeatmapVisible: (visible: boolean) => void
}

interface TripMapProps {
  planId: string | null
  routes: PlannedRoute[]
  corridor: CorridorResponse | null
  selectedRouteId: string | null
  hoveredRouteId: string | null
  onSelectRoute: (routeId: string) => void
}

const MAPBOX_TOKEN =
  import.meta.env.VITE_MAPBOX_TOKEN || import.meta.env.VITE_MAPBOX_PUBLIC_TOKEN || ''
const DEFAULT_VIEW = {
  longitude: -98.5795,
  latitude: 39.8283,
  zoom: 3.8,
}

function buildStepColorExpression(propName: string) {
  return [
    'step',
    ['get', propName],
    RISK_STYLES.low.hex,
    1,
    RISK_STYLES.moderate.hex,
    2,
    RISK_STYLES.high.hex,
    3,
    RISK_STYLES.severe.hex,
    4,
    RISK_STYLES.no_travel.hex,
  ] as unknown as string
}

export const TripMap = memo(
  forwardRef<TripMapHandle, TripMapProps>(function TripMap(
    { planId, routes, corridor, selectedRouteId, hoveredRouteId, onSelectRoute },
    ref,
  ) {
    const mapRef = useRef<MapRef | null>(null)
    const rafIdRef = useRef<number | null>(null)
    const [activeSelection, setActiveSelection] = useState<{
      planId: string | null
      routeId: string | null
      checkpoint: Checkpoint
    } | null>(null)

    useEffect(() => {
      return () => {
        if (rafIdRef.current !== null) {
          window.cancelAnimationFrame(rafIdRef.current)
        }
      }
    }, [])

    useImperativeHandle(
      ref,
      () => ({
        setHeatmapHour(hour: number) {
          if (rafIdRef.current !== null) {
            window.cancelAnimationFrame(rafIdRef.current)
          }
          rafIdRef.current = window.requestAnimationFrame(() => {
            rafIdRef.current = null
            const map = mapRef.current?.getMap()
            if (!map) return
            const prop = `r${Math.max(0, Math.min(48, Math.round(hour)))}`
            if (map.getLayer('corridor-heatmap')) {
              map.setPaintProperty('corridor-heatmap', 'heatmap-weight', ['/', ['get', prop], 4])
            }
            if (map.getLayer('corridor-circles')) {
              map.setPaintProperty(
                'corridor-circles',
                'circle-color',
                buildStepColorExpression(prop),
              )
            }
          })
        },
        setHeatmapVisible(visible: boolean) {
          const map = mapRef.current?.getMap()
          if (!map) return
          const vis = visible ? 'visible' : 'none'
          if (map.getLayer('corridor-heatmap')) {
            map.setLayoutProperty('corridor-heatmap', 'visibility', vis)
          }
          if (map.getLayer('corridor-circles')) {
            map.setLayoutProperty('corridor-circles', 'visibility', vis)
          }
        },
      }),
      [],
    )

    const sortedRoutes = useMemo(() => [...routes].sort((a, b) => a.rank - b.rank), [routes])

    const selectedRoute = useMemo(
      () => sortedRoutes.find((r) => r.id === selectedRouteId) ?? sortedRoutes[0] ?? null,
      [sortedRoutes, selectedRouteId],
    )

    const corridorGeoJson = useMemo(() => {
      if (!corridor) return null
      return {
        type: 'FeatureCollection' as const,
        features: corridor.points.map((pt) => {
          const props: Record<string, number> = {}
          for (let h = 0; h < pt.risk.length; h++) {
            props[`r${h}`] = pt.risk[h] ?? 0
          }
          return {
            type: 'Feature' as const,
            properties: props,
            geometry: {
              type: 'Point' as const,
              coordinates: [pt.lon, pt.lat],
            },
          }
        }),
      }
    }, [corridor])

    const routesGeoJson = useMemo(
      () => ({
        type: 'FeatureCollection' as const,
        features: sortedRoutes.map((route, idx) => {
          const isSelected = route.id === selectedRouteId
          const isHovered = route.id === hoveredRouteId
          const isActive = isSelected || isHovered
          const width = route.is_recommended ? (isActive ? 6.5 : 5.5) : isActive ? 5.5 : 3.5
          const opacity = isActive || route.is_recommended ? 0.95 : 0.35
          return {
            type: 'Feature' as const,
            properties: {
              id: route.id,
              color: ROUTE_COLORS[idx % ROUTE_COLORS.length],
              width,
              opacity,
            },
            geometry: route.geometry,
          }
        }),
      }),
      [sortedRoutes, selectedRouteId, hoveredRouteId],
    )

    const checkpointsGeoJson = useMemo(() => {
      const cps = selectedRoute?.checkpoints ?? []
      return {
        type: 'FeatureCollection' as const,
        features: cps.map((cp) => ({
          type: 'Feature' as const,
          properties: {
            index: cp.index,
            risk_level: cp.risk_level,
          },
          geometry: {
            type: 'Point' as const,
            coordinates: [cp.lon, cp.lat],
          },
        })),
      }
    }, [selectedRoute])

    const recommendedMidpoint = useMemo(() => {
      const rec = sortedRoutes.find((r) => r.is_recommended)
      if (!rec || rec.geometry.coordinates.length === 0) return null
      const midIdx = Math.floor(rec.geometry.coordinates.length / 2)
      return rec.geometry.coordinates[midIdx] ?? null
    }, [sortedRoutes])

    const originCoord = selectedRoute?.geometry.coordinates[0] ?? null
    const destCoord =
      selectedRoute && selectedRoute.geometry.coordinates.length > 0
        ? selectedRoute.geometry.coordinates[selectedRoute.geometry.coordinates.length - 1]
        : null

    const activeCheckpoint =
      activeSelection &&
      activeSelection.planId === planId &&
      activeSelection.routeId === selectedRouteId
        ? activeSelection.checkpoint
        : null

    useEffect(() => {
      if (!planId || sortedRoutes.length === 0 || !mapRef.current) return
      let minLon = Infinity
      let minLat = Infinity
      let maxLon = -Infinity
      let maxLat = -Infinity

      for (const route of sortedRoutes) {
        for (const [lon, lat] of route.geometry.coordinates) {
          if (lon < minLon) minLon = lon
          if (lon > maxLon) maxLon = lon
          if (lat < minLat) minLat = lat
          if (lat > maxLat) maxLat = lat
        }
      }

      if (Number.isFinite(minLon)) {
        mapRef.current.fitBounds(
          [
            [minLon, minLat],
            [maxLon, maxLat],
          ],
          { padding: 56, duration: 700 },
        )
      }
    }, [planId, sortedRoutes])

    function handleMapClick(event: MapMouseEvent) {
      const feature = event.features?.[0]
      if (!feature) {
        setActiveSelection(null)
        return
      }

      const props =
        'properties' in feature
          ? (feature as { properties?: Record<string, unknown> | null }).properties
          : undefined

      if (feature.layer?.id === 'checkpoint-circles' && selectedRoute) {
        const idx = Number(props?.index)
        const cp = selectedRoute.checkpoints.find((c) => c.index === idx) ?? null
        setActiveSelection(
          cp ? { planId, routeId: selectedRouteId, checkpoint: cp } : null,
        )
        return
      }

      if (feature.layer?.id === 'route-lines' && typeof props?.id === 'string') {
        onSelectRoute(props.id)
      }
    }

    if (!MAPBOX_TOKEN) {
      return (
        <div className="flex h-full min-h-[420px] items-center justify-center bg-slate-950 p-6">
          <div className="max-w-md rounded-xl border border-slate-800 bg-slate-900 p-5 text-center">
            <p className="text-sm font-medium text-slate-200">Mapbox Token Required</p>
            <p className="mt-1 text-xs text-slate-400">
              Set <code className="text-sky-300">VITE_MAPBOX_TOKEN</code> in{' '}
              <code>frontend/.env</code> to render the interactive map.
            </p>
          </div>
        </div>
      )
    }

    return (
      <div className="relative h-full min-h-[420px] w-full">
        <Map
          ref={mapRef}
          mapboxAccessToken={MAPBOX_TOKEN}
          initialViewState={DEFAULT_VIEW}
          mapStyle="mapbox://styles/mapbox/dark-v11"
          interactiveLayerIds={['checkpoint-circles', 'route-lines']}
          onClick={handleMapClick}
          style={{ width: '100%', height: '100%' }}
        >
          {corridorGeoJson && (
            <Source id="corridor" type="geojson" data={corridorGeoJson}>
              <Layer
                id="corridor-circles"
                type="circle"
                paint={{
                  'circle-radius': ['interpolate', ['linear'], ['zoom'], 4, 5, 8, 12],
                  'circle-opacity': 0.25,
                  'circle-color': buildStepColorExpression('r0') as unknown as '#22c55e',
                }}
              />
              <Layer
                id="corridor-heatmap"
                type="heatmap"
                paint={{
                  'heatmap-weight': ['/', ['get', 'r0'], 4],
                  'heatmap-intensity': ['interpolate', ['linear'], ['zoom'], 3, 0.8, 8, 1.4],
                  'heatmap-radius': ['interpolate', ['linear'], ['zoom'], 3, 18, 8, 42],
                  'heatmap-opacity': 0.72,
                  'heatmap-color': [
                    'interpolate',
                    ['linear'],
                    ['heatmap-density'],
                    0,
                    'rgba(0, 0, 0, 0)',
                    0.2,
                    RISK_STYLES.low.hex,
                    0.45,
                    RISK_STYLES.moderate.hex,
                    0.7,
                    RISK_STYLES.high.hex,
                    1,
                    RISK_STYLES.severe.hex,
                  ],
                }}
              />
            </Source>
          )}

          {sortedRoutes.length > 0 && (
            <Source id="routes" type="geojson" data={routesGeoJson}>
              <Layer
                id="route-lines"
                type="line"
                layout={{ 'line-join': 'round', 'line-cap': 'round' }}
                paint={{
                  'line-color': ['get', 'color'],
                  'line-width': ['get', 'width'],
                  'line-opacity': ['get', 'opacity'],
                }}
              />
            </Source>
          )}

          {selectedRoute && (
            <Source id="checkpoints" type="geojson" data={checkpointsGeoJson}>
              <Layer
                id="checkpoint-circles"
                type="circle"
                paint={{
                  'circle-radius': 6,
                  'circle-stroke-width': 1.5,
                  'circle-stroke-color': '#0f172a',
                  'circle-color': [
                    'match',
                    ['get', 'risk_level'],
                    'low',
                    RISK_STYLES.low.hex,
                    'moderate',
                    RISK_STYLES.moderate.hex,
                    'high',
                    RISK_STYLES.high.hex,
                    'severe',
                    RISK_STYLES.severe.hex,
                    'no_travel',
                    RISK_STYLES.no_travel.hex,
                    '#94a3b8',
                  ],
                }}
              />
            </Source>
          )}

          {recommendedMidpoint && (
            <Marker
              longitude={recommendedMidpoint[0]}
              latitude={recommendedMidpoint[1]}
              anchor="bottom"
            >
              <span className="rounded-full border border-sky-400/60 bg-slate-950/90 px-2 py-0.5 text-[10px] font-semibold text-sky-300 shadow">
                Recommended
              </span>
            </Marker>
          )}

          {originCoord && (
            <Marker longitude={originCoord[0]} latitude={originCoord[1]} anchor="center">
              <span
                title="Origin"
                className="flex h-6 w-6 items-center justify-center rounded-full border-2 border-white bg-emerald-600 text-[11px] font-bold text-white shadow"
              >
                O
              </span>
            </Marker>
          )}

          {destCoord && (
            <Marker longitude={destCoord[0]} latitude={destCoord[1]} anchor="center">
              <span
                title="Destination"
                className="flex h-6 w-6 items-center justify-center rounded-full border-2 border-white bg-rose-600 text-[11px] font-bold text-white shadow"
              >
                D
              </span>
            </Marker>
          )}

          {activeCheckpoint && (
            <Popup
              longitude={activeCheckpoint.lon}
              latitude={activeCheckpoint.lat}
              anchor="bottom"
              closeOnClick={false}
              onClose={() => setActiveSelection(null)}
            >
              <div className="min-w-[200px] space-y-1.5 text-xs text-slate-900">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold">
                    Mile {activeCheckpoint.distance_miles.toFixed(1)}
                  </span>
                  <span
                    className="rounded px-1.5 py-0.5 text-[10px] font-semibold text-white"
                    style={{ backgroundColor: RISK_STYLES[activeCheckpoint.risk_level].hex }}
                  >
                    {RISK_STYLES[activeCheckpoint.risk_level].label}
                  </span>
                </div>
                <p className="text-[11px] text-slate-600">
                  ETA: {formatLocalTime(activeCheckpoint.eta)}
                </p>
                <div className="grid grid-cols-3 gap-1 border-t border-slate-200 pt-1 text-[11px]">
                  <div>
                    <span className="block text-slate-500">Wind</span>
                    <span className="font-medium">
                      {activeCheckpoint.weather.wind_mph.toFixed(1)} mph
                    </span>
                  </div>
                  <div>
                    <span className="block text-slate-500">Rain</span>
                    <span className="font-medium">
                      {activeCheckpoint.weather.rain_in_hr.toFixed(2)} in
                    </span>
                  </div>
                  <div>
                    <span className="block text-slate-500">Snow</span>
                    <span className="font-medium">
                      {activeCheckpoint.weather.snow_in_hr.toFixed(2)} in
                    </span>
                  </div>
                </div>
                {activeCheckpoint.reasons.length > 0 && (
                  <ul className="list-disc space-y-0.5 border-t border-slate-200 pl-4 pt-1 text-[11px] text-slate-700">
                    {activeCheckpoint.reasons.map((reason, idx) => (
                      <li key={idx}>{reason}</li>
                    ))}
                  </ul>
                )}
              </div>
            </Popup>
          )}
        </Map>
      </div>
    )
  }),
)
