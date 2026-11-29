import { Button } from "@/components/ui/button";
import { CATEGORY_META, formatShortDistance, haversineDistanceKm } from "@/lib/healthcare/geo";
import { cn } from "@/lib/utils";
import type { HealthcareFacility, LocationPoint, SearchRadiusKm } from "@/types/healthcare";
import type * as LeafletNS from "leaflet";
import {
  Crosshair,
  LocateFixed,
  MapPin,
  Maximize2,
  Minimize2,
  Minus,
  Plus,
  RefreshCw,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

interface HealthcareLeafletMapProps {
  selectedLocation: LocationPoint | null;
  userGpsLocation: LocationPoint | null;
  radiusKm: SearchRadiusKm;
  facilities: HealthcareFacility[];
  selectedFacilityId: string | null;
  hoveredFacilityId: string | null;
  savedFacilityIds: Set<string>;
  onSelectFacility: (facility: HealthcareFacility) => void;
  onPickCoordinates: (lat: number, lng: number) => void;
  onRecenterToGps?: () => void;
  onMapReady?: () => void;
  className?: string;
}

const INDIA_OVERVIEW_CENTER: [number, number] = [20.5937, 78.9629];
const INDIA_OVERVIEW_ZOOM = 5;

function getZoomForRadius(radiusKm: SearchRadiusKm): number {
  switch (radiusKm) {
    case 1:
      return 15;
    case 2:
      return 14;
    case 5:
      return 13;
    case 10:
      return 12;
    case 20:
      return 11;
    case 50:
      return 10;
  }
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function HealthcareLeafletMap({
  selectedLocation,
  userGpsLocation,
  radiusKm,
  facilities,
  selectedFacilityId,
  hoveredFacilityId,
  savedFacilityIds,
  onSelectFacility,
  onPickCoordinates,
  onRecenterToGps,
  onMapReady,
  className,
}: HealthcareLeafletMapProps) {
  const wrapperRef = useRef<HTMLDivElement | null>(null);
  const mapContainerRef = useRef<HTMLDivElement | null>(null);

  const leafletRef = useRef<typeof LeafletNS | null>(null);
  const mapRef = useRef<LeafletNS.Map | null>(null);
  const markersLayerRef = useRef<LeafletNS.LayerGroup | null>(null);
  const locationLayerRef = useRef<LeafletNS.LayerGroup | null>(null);
  const markerByIdRef = useRef<Map<string, LeafletNS.Marker>>(new Map());

  const [isMapInitialized, setIsMapInitialized] = useState(false);
  const [mapInitError, setMapInitError] = useState<string | null>(null);
  const [tileWarning, setTileWarning] = useState(false);
  const [isPickMode, setIsPickMode] = useState(false);
  const [isCssFullscreen, setIsCssFullscreen] = useState(false);
  const [isNativeFullscreen, setIsNativeFullscreen] = useState(false);
  const [pannedCenter, setPannedCenter] = useState<{ lat: number; lng: number } | null>(null);

  const isPickModeRef = useRef(isPickMode);
  isPickModeRef.current = isPickMode;

  const selectedLocationRef = useRef(selectedLocation);
  selectedLocationRef.current = selectedLocation;

  const radiusKmRef = useRef(radiusKm);
  radiusKmRef.current = radiusKm;

  const onSelectFacilityRef = useRef(onSelectFacility);
  onSelectFacilityRef.current = onSelectFacility;

  const onPickCoordinatesRef = useRef(onPickCoordinates);
  onPickCoordinatesRef.current = onPickCoordinates;

  const onMapReadyRef = useRef(onMapReady);
  onMapReadyRef.current = onMapReady;

  const isFullscreen = isNativeFullscreen || isCssFullscreen;

  // Initialize Leaflet asynchronously (SSR-safe & StrictMode-safe)
  useEffect(() => {
    const container = mapContainerRef.current;
    const markerMap = markerByIdRef.current;
    if (!container || typeof window === "undefined") return;

    let cancelled = false;
    let resizeObserver: ResizeObserver | null = null;
    let mapInstance: LeafletNS.Map | null = null;

    const init = async () => {
      try {
        const LModule = await import("leaflet");
        const L = (LModule.default ?? LModule) as typeof LeafletNS;
        if (cancelled) return;

        // Guard against stale Leaflet state left behind by StrictMode remounts
        const containerWithLeafletId = container as HTMLDivElement & { _leaflet_id?: number };
        if (containerWithLeafletId._leaflet_id) {
          delete containerWithLeafletId._leaflet_id;
          container.innerHTML = "";
        }

        const initialCenter: [number, number] = selectedLocationRef.current
          ? [selectedLocationRef.current.lat, selectedLocationRef.current.lng]
          : INDIA_OVERVIEW_CENTER;
        const initialZoom = selectedLocationRef.current
          ? getZoomForRadius(radiusKmRef.current)
          : INDIA_OVERVIEW_ZOOM;

        mapInstance = L.map(container, {
          center: initialCenter,
          zoom: initialZoom,
          zoomControl: false,
          attributionControl: true,
        });

        const tileLayer = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
          maxZoom: 19,
          attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
        });

        let tileErrorCount = 0;
        tileLayer.on("tileerror", () => {
          tileErrorCount += 1;
          if (tileErrorCount >= 3 && !cancelled) {
            setTileWarning(true);
          }
        });
        tileLayer.on("tileload", () => {
          if (tileErrorCount > 0 && !cancelled) {
            tileErrorCount = 0;
            setTileWarning(false);
          }
        });

        tileLayer.addTo(mapInstance);

        const locationLayer = L.layerGroup().addTo(mapInstance);
        const markersLayer = L.layerGroup().addTo(mapInstance);

        mapInstance.on("click", (e: LeafletNS.LeafletMouseEvent) => {
          if (isPickModeRef.current) {
            setIsPickMode(false);
            setPannedCenter(null);
            onPickCoordinatesRef.current(e.latlng.lat, e.latlng.lng);
          }
        });

        mapInstance.on("moveend", () => {
          if (!mapInstance || cancelled) return;
          const center = mapInstance.getCenter();
          const current = selectedLocationRef.current;
          if (!current) {
            setPannedCenter({ lat: center.lat, lng: center.lng });
            return;
          }
          const movedKm = haversineDistanceKm(current.lat, current.lng, center.lat, center.lng);
          const thresholdKm = Math.max(0.35, radiusKmRef.current * 0.18);
          if (movedKm > thresholdKm) {
            setPannedCenter({ lat: center.lat, lng: center.lng });
          } else {
            setPannedCenter(null);
          }
        });

        leafletRef.current = L;
        mapRef.current = mapInstance;
        locationLayerRef.current = locationLayer;
        markersLayerRef.current = markersLayer;

        // Keep Leaflet synchronized when container dimensions change (responsive/split/iframe/fullscreen)
        if (typeof ResizeObserver !== "undefined") {
          resizeObserver = new ResizeObserver(() => {
            mapInstance?.invalidateSize({ animate: false });
          });
          resizeObserver.observe(container);
        }

        // Wait one animation frame to ensure layout dimensions settled before marking ready
        requestAnimationFrame(() => {
          if (!cancelled && mapInstance) {
            mapInstance.invalidateSize({ animate: false });
            setIsMapInitialized(true);
            setMapInitError(null);
            onMapReadyRef.current?.();
          }
        });
      } catch (err) {
        if (!cancelled) {
          setMapInitError(
            err instanceof Error ? err.message : "Failed to initialize map component.",
          );
        }
      }
    };

    void init();

    return () => {
      cancelled = true;
      resizeObserver?.disconnect();
      markerMap.clear();
      if (mapInstance) {
        mapInstance.remove();
      }
      mapRef.current = null;
      locationLayerRef.current = null;
      markersLayerRef.current = null;
      setIsMapInitialized(false);
    };
  }, []);

  // Native fullscreen change listener
  useEffect(() => {
    if (typeof document === "undefined") return;
    const handleFsChange = () => {
      const active = document.fullscreenElement === wrapperRef.current;
      setIsNativeFullscreen(active);
      requestAnimationFrame(() => {
        mapRef.current?.invalidateSize({ animate: false });
      });
    };
    document.addEventListener("fullscreenchange", handleFsChange);
    return () => document.removeEventListener("fullscreenchange", handleFsChange);
  }, []);

  // Trigger invalidateSize when CSS fallback fullscreen toggles
  useEffect(() => {
    if (!isMapInitialized) return;
    const frame = requestAnimationFrame(() => {
      mapRef.current?.invalidateSize({ animate: false });
    });
    return () => cancelAnimationFrame(frame);
  }, [isCssFullscreen, isMapInitialized]);

  // Update center pin, GPS dot, search radius circle & viewport when selectedLocation/radius changes
  useEffect(() => {
    const L = leafletRef.current;
    const map = mapRef.current;
    const layer = locationLayerRef.current;
    if (!isMapInitialized || !L || !map || !layer) return;

    layer.clearLayers();
    setPannedCenter(null);

    if (userGpsLocation) {
      const gpsIcon = L.divIcon({
        className: "doseweave-gps-marker",
        html: `<div style="width:14px;height:14px;border-radius:9999px;background:#0284c7;border:2.5px solid #ffffff;box-shadow:0 0 0 4px rgba(2,132,199,0.28);"></div>`,
        iconSize: [14, 14],
        iconAnchor: [7, 7],
      });
      L.marker([userGpsLocation.lat, userGpsLocation.lng], {
        icon: gpsIcon,
        zIndexOffset: 500,
      })
        .bindTooltip("Your GPS location", { direction: "top" })
        .addTo(layer);
    }

    if (!selectedLocation) return;

    const circle = L.circle([selectedLocation.lat, selectedLocation.lng], {
      radius: radiusKm * 1000,
      color: "#0284c7",
      weight: 1.5,
      opacity: 0.55,
      fillColor: "#0ea5e9",
      fillOpacity: 0.08,
      interactive: false,
    }).addTo(layer);

    const centerIcon = L.divIcon({
      className: "doseweave-center-pin",
      html: `<div style="width:18px;height:18px;border-radius:9999px;background:#0f172a;border:3px solid #38bdf8;box-shadow:0 2px 8px rgba(0,0,0,0.35);"></div>`,
      iconSize: [18, 18],
      iconAnchor: [9, 9],
    });

    L.marker([selectedLocation.lat, selectedLocation.lng], {
      icon: centerIcon,
      zIndexOffset: 600,
    })
      .bindTooltip(`Search center: ${selectedLocation.label}`, { direction: "top" })
      .addTo(layer);

    const bounds = circle.getBounds();
    if (bounds.isValid()) {
      map.fitBounds(bounds, { padding: [28, 28], maxZoom: getZoomForRadius(radiusKm) });
    } else {
      map.setView([selectedLocation.lat, selectedLocation.lng], getZoomForRadius(radiusKm));
    }
  }, [isMapInitialized, selectedLocation, userGpsLocation, radiusKm]);

  // Synchronize facility markers whenever facilities, selection, hover, or saved state updates
  useEffect(() => {
    const L = leafletRef.current;
    const layer = markersLayerRef.current;
    if (!isMapInitialized || !L || !layer) return;

    layer.clearLayers();
    markerByIdRef.current.clear();

    for (const facility of facilities) {
      const catMeta = CATEGORY_META[facility.category];
      const isSelected = facility.id === selectedFacilityId;
      const isHovered = facility.id === hoveredFacilityId;
      const isSaved = savedFacilityIds.has(facility.id);
      const isEmergency = facility.emergencyStatus === "yes";

      const size = isSelected ? 34 : isHovered ? 30 : 26;
      const borderColor = isSelected ? "#0f172a" : "#ffffff";
      const ringShadow = isSelected
        ? `0 0 0 4px rgba(14,165,233,0.45), 0 4px 12px rgba(0,0,0,0.35)`
        : isEmergency
          ? `0 0 0 2px rgba(220,38,38,0.45), 0 2px 6px rgba(0,0,0,0.28)`
          : `0 2px 6px rgba(0,0,0,0.28)`;

      const badgeHtml = isSaved
        ? `<span style="position:absolute;top:-3px;right:-3px;width:9px;height:9px;border-radius:9999px;background:#f59e0b;border:1.5px solid #fff;"></span>`
        : "";

      const letter =
        facility.category === "hospital"
          ? "H"
          : facility.category === "clinic"
            ? "C"
            : facility.category === "pharmacy"
              ? "P"
              : facility.category === "diagnostic"
                ? "D"
                : facility.category === "blood_bank"
                  ? "B"
                  : "E";

      const icon = L.divIcon({
        className: "doseweave-facility-marker",
        html: `<div style="position:relative;display:flex;align-items:center;justify-content:center;width:${size}px;height:${size}px;border-radius:9999px;background:${catMeta.colorHex};color:#fff;font-weight:700;font-size:${isSelected ? 13 : 11}px;border:2px solid ${borderColor};box-shadow:${ringShadow};transition:transform 0.15s ease;">${letter}${badgeHtml}</div>`,
        iconSize: [size, size],
        iconAnchor: [size / 2, size / 2],
      });

      const marker = L.marker([facility.lat, facility.lng], {
        icon,
        zIndexOffset: isSelected ? 1000 : isHovered ? 800 : isEmergency ? 300 : 100,
      });

      const tooltipHtml = `<div style="min-width:140px;font-family:system-ui,sans-serif;">
        <div style="font-weight:600;font-size:12px;line-height:1.3;">${escapeHtml(facility.name)}</div>
        <div style="font-size:11px;opacity:0.8;margin-top:2px;">${escapeHtml(catMeta.shortLabel)} · ${escapeHtml(formatShortDistance(facility.distanceKm))} straight-line</div>
      </div>`;

      marker.bindTooltip(tooltipHtml, {
        direction: "top",
        offset: [0, -size / 2],
      });

      marker.on("click", () => {
        onSelectFacilityRef.current(facility);
      });

      marker.addTo(layer);
      markerByIdRef.current.set(facility.id, marker);
    }
  }, [isMapInitialized, facilities, selectedFacilityId, hoveredFacilityId, savedFacilityIds]);

  // Pan map smoothly when user clicks a facility card
  useEffect(() => {
    const map = mapRef.current;
    if (!isMapInitialized || !map || !selectedFacilityId) return;
    const target = facilities.find((f) => f.id === selectedFacilityId);
    if (!target) return;

    map.panTo([target.lat, target.lng], { animate: true });
    const marker = markerByIdRef.current.get(selectedFacilityId);
    marker?.openTooltip();
  }, [isMapInitialized, selectedFacilityId, facilities]);

  const handleZoomIn = useCallback(() => {
    mapRef.current?.zoomIn();
  }, []);

  const handleZoomOut = useCallback(() => {
    mapRef.current?.zoomOut();
  }, []);

  const handleRecenter = useCallback(() => {
    const map = mapRef.current;
    if (!map) return;

    if (selectedLocation) {
      map.setView([selectedLocation.lat, selectedLocation.lng], getZoomForRadius(radiusKm), {
        animate: true,
      });
      setPannedCenter(null);
      return;
    }

    if (userGpsLocation) {
      map.setView([userGpsLocation.lat, userGpsLocation.lng], getZoomForRadius(radiusKm), {
        animate: true,
      });
      return;
    }

    onRecenterToGps?.();
  }, [selectedLocation, userGpsLocation, radiusKm, onRecenterToGps]);

  const handleToggleFullscreen = useCallback(async () => {
    const el = wrapperRef.current;
    if (!el) return;

    if (isFullscreen) {
      if (document.fullscreenElement === el) {
        try {
          await document.exitFullscreen();
        } catch {
          // Ignore exit failures
        }
      }
      setIsCssFullscreen(false);
      return;
    }

    if (typeof el.requestFullscreen === "function") {
      try {
        await el.requestFullscreen();
        return;
      } catch {
        // Iframe without allow="fullscreen" falls back gracefully to CSS fullscreen overlay
      }
    }
    setIsCssFullscreen(true);
  }, [isFullscreen]);

  const legendItems = useMemo(
    () => [
      { key: "hospital", label: "Hospital", color: CATEGORY_META.hospital.colorHex },
      { key: "clinic", label: "Clinic", color: CATEGORY_META.clinic.colorHex },
      { key: "pharmacy", label: "Pharmacy", color: CATEGORY_META.pharmacy.colorHex },
      { key: "diagnostic", label: "Diagnostic", color: CATEGORY_META.diagnostic.colorHex },
      { key: "blood_bank", label: "Blood Bank", color: CATEGORY_META.blood_bank.colorHex },
    ],
    [],
  );

  return (
    <div
      ref={wrapperRef}
      className={cn(
        "relative isolate overflow-hidden bg-muted/40",
        isCssFullscreen ? "fixed inset-0 z-[1050] h-screen w-screen" : "z-0 h-full w-full",
        isPickMode ? "[&_.leaflet-container]:!cursor-crosshair" : "",
        className,
      )}
    >
      {/* Leaflet DOM mount node */}
      <div
        ref={mapContainerRef}
        className="doseweave-leaflet-host h-full w-full"
        aria-label="Interactive Healthcare Facilities Map"
      />

      {mapInitError && (
        <div className="absolute inset-0 z-20 flex flex-col items-center justify-center bg-background/90 p-6 text-center">
          <p className="font-semibold text-sm text-destructive">Map could not be initialized</p>
          <p className="mt-1 max-w-sm text-xs text-muted-foreground">{mapInitError}</p>
        </div>
      )}

      {/* Pick Mode Prompt Banner */}
      {isPickMode && (
        <div className="pointer-events-none absolute top-3 left-1/2 z-[450] -translate-x-1/2">
          <div className="pointer-events-auto flex items-center gap-2 rounded-full border border-sky-500/40 bg-background/95 px-3.5 py-1.5 text-xs font-medium text-foreground shadow-lg backdrop-blur-sm">
            <Crosshair className="size-3.5 text-sky-600 dark:text-sky-400" />
            <span>Click anywhere on the map to search there</span>
            <button
              type="button"
              onClick={() => setIsPickMode(false)}
              className="rounded px-1.5 py-0.5 text-[11px] text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {/* Search This Area Floating Button */}
      {pannedCenter && !isPickMode && (
        <div className="absolute top-3 left-1/2 z-[450] -translate-x-1/2">
          <Button
            type="button"
            size="sm"
            onClick={() => {
              const target = pannedCenter;
              setPannedCenter(null);
              onPickCoordinates(target.lat, target.lng);
            }}
            className="h-8 rounded-full bg-background/95 px-3.5 text-xs font-medium text-foreground shadow-lg ring-1 ring-border hover:bg-accent"
          >
            <RefreshCw className="size-3.5 text-sky-600 dark:text-sky-400" />
            Search this area
          </Button>
        </div>
      )}

      {/* Tile Error Notice */}
      {tileWarning && (
        <div className="absolute top-12 left-3 z-[450] max-w-xs rounded-lg border border-amber-500/40 bg-background/95 px-3 py-2 text-[11px] text-amber-700 shadow-md backdrop-blur-sm dark:text-amber-300">
          Map background tiles are slow or unavailable. Facility pins, distance calculations, and
          SOS access remain functional.
        </div>
      )}

      {/* Right Map Controls Stack */}
      <div className="absolute top-3 right-3 z-[450] flex flex-col gap-1.5">
        <div className="flex flex-col overflow-hidden rounded-lg border border-border/80 bg-background/95 shadow-md backdrop-blur-sm">
          <button
            type="button"
            onClick={handleZoomIn}
            aria-label="Zoom in"
            title="Zoom in"
            className="flex size-8 items-center justify-center border-b border-border/60 text-foreground transition-colors hover:bg-accent cursor-pointer"
          >
            <Plus className="size-4" />
          </button>
          <button
            type="button"
            onClick={handleZoomOut}
            aria-label="Zoom out"
            title="Zoom out"
            className="flex size-8 items-center justify-center text-foreground transition-colors hover:bg-accent cursor-pointer"
          >
            <Minus className="size-4" />
          </button>
        </div>

        <Button
          type="button"
          size="icon"
          variant="outline"
          onClick={handleRecenter}
          aria-label="Recenter map"
          title="Recenter on active location"
          className="size-8 rounded-lg bg-background/95 shadow-md backdrop-blur-sm"
        >
          <LocateFixed className="size-4" />
        </Button>

        <Button
          type="button"
          size="icon"
          variant={isPickMode ? "default" : "outline"}
          onClick={() => setIsPickMode((v) => !v)}
          aria-label="Pick location on map"
          aria-pressed={isPickMode}
          title="Click map to pick a custom location"
          className={cn(
            "size-8 rounded-lg shadow-md backdrop-blur-sm",
            isPickMode ? "bg-sky-600 text-white hover:bg-sky-700" : "bg-background/95",
          )}
        >
          <MapPin className="size-4" />
        </Button>

        <Button
          type="button"
          size="icon"
          variant="outline"
          onClick={() => void handleToggleFullscreen()}
          aria-label={isFullscreen ? "Exit fullscreen" : "Enter fullscreen"}
          title={isFullscreen ? "Exit fullscreen" : "Fullscreen map"}
          className="size-8 rounded-lg bg-background/95 shadow-md backdrop-blur-sm"
        >
          {isFullscreen ? <Minimize2 className="size-4" /> : <Maximize2 className="size-4" />}
        </Button>
      </div>

      {/* Bottom Legend Bar */}
      <div className="pointer-events-none absolute right-3 bottom-3 left-3 z-[400] hidden items-center justify-between gap-2 sm:flex">
        <div className="pointer-events-auto flex flex-wrap items-center gap-2.5 rounded-lg border border-border/80 bg-background/90 px-2.5 py-1.5 text-[11px] text-muted-foreground shadow-sm backdrop-blur-sm">
          {legendItems.map((item) => (
            <span key={item.key} className="inline-flex items-center gap-1.5">
              <span
                className="inline-block size-2.5 rounded-full"
                style={{ backgroundColor: item.color }}
              />
              <span>{item.label}</span>
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}
