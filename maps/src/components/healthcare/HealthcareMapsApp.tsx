import { DoseWeaveBrand } from "@/components/healthcare/DoseWeaveBrand";
import { EmergencySosPanel } from "@/components/healthcare/EmergencySosPanel";
import { FacilityCard } from "@/components/healthcare/FacilityCard";
import { FacilityDetailSheet } from "@/components/healthcare/FacilityDetailSheet";
import { HealthcareLeafletMap } from "@/components/healthcare/HealthcareLeafletMap";
import { SearchAndFiltersBar } from "@/components/healthcare/SearchAndFiltersBar";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { QUICK_INDIAN_CITIES, useHealthcareMap } from "@/hooks/use-healthcare-map";
import {
  buildFacilitySelectedPayload,
  buildLocationChangedPayload,
  getAllowedParentOrigins,
  isTrustedParentMessageEvent,
  postToTrustedParent,
  resolveTrustedTargetOrigin,
  sanitizeInboundPreferences,
} from "@/lib/healthcare/embed-bridge";
import { asCoordinatePair } from "@/lib/healthcare/geo";
import { cn } from "@/lib/utils";
import type { EmbedPreferences, HealthcareFacility } from "@/types/healthcare";
import {
  AlertCircle,
  Bookmark,
  Crosshair,
  List,
  Map as MapIcon,
  MapPin,
  Moon,
  RefreshCw,
  ShieldAlert,
  Sun,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

interface HealthcareMapsAppProps {
  mode: "standalone" | "embed";
  initialPreferences?: EmbedPreferences;
  parentOriginParam?: string | null;
  compactEmbed?: boolean;
}

export function HealthcareMapsApp({
  mode,
  initialPreferences,
  parentOriginParam,
  compactEmbed = false,
}: HealthcareMapsAppProps) {
  const initialLocation = useMemo(() => {
    const coords = asCoordinatePair(initialPreferences?.lat, initialPreferences?.lng);
    if (coords) {
      return {
        lat: coords.lat,
        lng: coords.lng,
        label:
          initialPreferences?.locationLabel ||
          `${coords.lat.toFixed(4)}° N, ${coords.lng.toFixed(4)}° E`,
        source: "embed" as const,
      };
    }
    return null;
  }, [initialPreferences]);

  const mapState = useHealthcareMap({
    initialLocation,
    ...(initialPreferences?.radiusKm !== undefined
      ? { initialRadiusKm: initialPreferences.radiusKm }
      : {}),
    ...(initialPreferences?.category !== undefined
      ? { initialCategory: initialPreferences.category }
      : {}),
    ...(initialPreferences?.specialty !== undefined
      ? { initialSpecialty: initialPreferences.specialty }
      : {}),
    ...(initialPreferences?.query !== undefined
      ? { initialFacilityQuery: initialPreferences.query }
      : {}),
    ...(initialPreferences?.theme !== undefined ? { initialTheme: initialPreferences.theme } : {}),
    autoLocateOnMount: false,
  });

  const [activeTab, setActiveTab] = useState<"results" | "saved">("results");
  const [mobileView, setMobileView] = useState<"split" | "map" | "list">("split");
  const [sosOpen, setSosOpen] = useState(false);

  const allowedOrigins = useMemo(
    () => getAllowedParentOrigins(parentOriginParam),
    [parentOriginParam],
  );
  const targetOrigin = useMemo(
    () => resolveTrustedTargetOrigin(allowedOrigins, parentOriginParam),
    [allowedOrigins, parentOriginParam],
  );

  const savedFacilityIds = useMemo(
    () => new Set(mapState.savedFacilities.map((f) => f.id)),
    [mapState.savedFacilities],
  );

  const {
    selectLocation,
    setCategory,
    setRadiusKm,
    setSpecialtyFilter,
    setTheme,
    setFacilityQuery,
  } = mapState;

  // Secure parent <-> iframe communication in /embed mode
  useEffect(() => {
    if (mode !== "embed") return;

    const handleMessage = (event: MessageEvent) => {
      if (!isTrustedParentMessageEvent(event, allowedOrigins)) return;
      const data = event.data as { type?: string; payload?: unknown } | null;
      if (!data || typeof data !== "object") return;

      if (data.type === "doseweave:ping") {
        postToTrustedParent(
          {
            type: "doseweave:map-ready",
            payload: {
              version: "1.0",
              route: "/embed",
              capabilities: [
                "geolocation",
                "fullscreen",
                "dynamic-preferences",
                "facility-selection",
              ],
            },
          },
          event.origin,
        );
        return;
      }

      if (data.type === "doseweave:set-context" || data.type === "doseweave:update-preferences") {
        const prefs = sanitizeInboundPreferences(data.payload);
        if (!prefs) return;

        const coords = asCoordinatePair(prefs.lat, prefs.lng);
        if (coords) {
          selectLocation({
            lat: coords.lat,
            lng: coords.lng,
            label:
              prefs.locationLabel || `${coords.lat.toFixed(4)}° N, ${coords.lng.toFixed(4)}° E`,
            source: "embed",
          });
        }
        if (prefs.category !== undefined) {
          setCategory(prefs.category);
        }
        if (prefs.radiusKm !== undefined) {
          setRadiusKm(prefs.radiusKm);
        }
        if (prefs.specialty !== undefined) {
          setSpecialtyFilter(prefs.specialty);
        }
        if (prefs.theme !== undefined) {
          setTheme(prefs.theme);
        }
        if (prefs.query !== undefined) {
          setFacilityQuery(prefs.query);
        }
      }
    };

    window.addEventListener("message", handleMessage);
    return () => window.removeEventListener("message", handleMessage);
  }, [
    mode,
    allowedOrigins,
    selectLocation,
    setCategory,
    setRadiusKm,
    setSpecialtyFilter,
    setTheme,
    setFacilityQuery,
  ]);

  // Notify parent when selected location/radius/category changes
  useEffect(() => {
    if (mode !== "embed" || !mapState.selectedLocation) return;
    postToTrustedParent(
      buildLocationChangedPayload(mapState.selectedLocation, mapState.radiusKm, mapState.category),
      targetOrigin,
    );
  }, [mode, targetOrigin, mapState.selectedLocation, mapState.radiusKm, mapState.category]);

  // Notify parent on provider errors (without sensitive data)
  useEffect(() => {
    if (mode !== "embed" || !mapState.fetchError) return;
    postToTrustedParent(
      {
        type: "doseweave:error",
        payload: {
          type: mapState.fetchError.type,
          message: mapState.fetchError.message,
        },
      },
      targetOrigin,
    );
  }, [mode, targetOrigin, mapState.fetchError]);

  const handleMapReady = useCallback(() => {
    if (mode !== "embed") return;
    postToTrustedParent(
      {
        type: "doseweave:map-ready",
        payload: {
          version: "1.0",
          route: "/embed",
          capabilities: ["geolocation", "fullscreen", "dynamic-preferences", "facility-selection"],
        },
      },
      targetOrigin,
    );
  }, [mode, targetOrigin]);

  const handleSelectFacility = useCallback(
    (facility: HealthcareFacility) => {
      mapState.setSelectedFacilityId(facility.id);
      if (mode === "embed") {
        postToTrustedParent(buildFacilitySelectedPayload(facility), targetOrigin);
      }
      const el = document.getElementById(`facility-card-${facility.id}`);
      el?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    },
    [mapState, mode, targetOrigin],
  );

  const isDarkActive =
    mapState.theme === "dark" ||
    (mapState.theme === "system" &&
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-color-scheme: dark)").matches);

  const activeList = activeTab === "saved" ? mapState.savedFacilities : mapState.filteredFacilities;

  return (
    <div className="flex h-dvh w-full flex-col overflow-hidden bg-background text-foreground">
      {/* Header */}
      <header
        className={cn(
          "relative z-30 flex shrink-0 items-center justify-between gap-2 border-b border-border/80 bg-card",
          compactEmbed ? "px-3 py-2" : "px-4 py-2.5 sm:px-6",
        )}
      >
        <DoseWeaveBrand compact={mode === "embed" || compactEmbed} />

        <div className="flex items-center gap-1.5 sm:gap-2">
          {mapState.selectedLocation && (
            <Badge
              variant="secondary"
              className="hidden max-w-[240px] items-center gap-1 truncate font-normal md:inline-flex"
              title={mapState.selectedLocation.label}
            >
              <MapPin className="size-3 shrink-0 text-sky-600 dark:text-sky-400" />
              <span className="truncate">{mapState.selectedLocation.label}</span>
              <span className="text-muted-foreground">· {mapState.radiusKm} km</span>
            </Badge>
          )}

          {/* Mobile layout switcher */}
          <div className="flex items-center rounded-lg border border-border p-0.5 lg:hidden">
            <button
              type="button"
              onClick={() => setMobileView("split")}
              className={cn(
                "rounded px-2 py-1 text-[11px] font-medium cursor-pointer",
                mobileView === "split"
                  ? "bg-primary text-primary-foreground"
                  : "text-muted-foreground",
              )}
            >
              Split
            </button>
            <button
              type="button"
              onClick={() => setMobileView("map")}
              className={cn(
                "inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] font-medium cursor-pointer",
                mobileView === "map"
                  ? "bg-primary text-primary-foreground"
                  : "text-muted-foreground",
              )}
            >
              <MapIcon className="size-3" />
              Map
            </button>
            <button
              type="button"
              onClick={() => setMobileView("list")}
              className={cn(
                "inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] font-medium cursor-pointer",
                mobileView === "list"
                  ? "bg-primary text-primary-foreground"
                  : "text-muted-foreground",
              )}
            >
              <List className="size-3" />
              List
            </button>
          </div>

          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="size-8 rounded-lg"
            onClick={mapState.toggleTheme}
            aria-label={isDarkActive ? "Switch to light mode" : "Switch to dark mode"}
            title={isDarkActive ? "Switch to light mode" : "Switch to dark mode"}
          >
            {isDarkActive ? <Sun className="size-4" /> : <Moon className="size-4" />}
          </Button>

          <Button
            type="button"
            size="sm"
            onClick={() => setSosOpen(true)}
            className="h-8 gap-1.5 bg-red-600 px-2.5 font-semibold text-white shadow-xs hover:bg-red-700"
          >
            <ShieldAlert className="size-4" />
            <span>SOS 112</span>
          </Button>
        </div>
      </header>

      {/* Search & Filters */}
      <SearchAndFiltersBar
        compact={mode === "embed" || compactEmbed}
        selectedLocation={mapState.selectedLocation}
        locationQuery={mapState.locationQuery}
        onLocationQueryChange={mapState.runLocationSearch}
        geocodeResults={mapState.geocodeResults}
        isGeocoding={mapState.isGeocoding}
        geocodeError={mapState.geocodeError}
        onSelectGeocodeResult={(item) =>
          mapState.selectLocation({
            lat: item.lat,
            lng: item.lng,
            label: item.label,
            source: "search",
          })
        }
        onDetectLocation={mapState.detectCurrentLocation}
        geolocationStatus={mapState.geolocationStatus}
        facilityQuery={mapState.facilityQuery}
        onFacilityQueryChange={mapState.setFacilityQuery}
        onRemoteFacilityNameSearch={mapState.searchByFacilityNameRemote}
        radiusKm={mapState.radiusKm}
        onRadiusChange={mapState.setRadiusKm}
        category={mapState.category}
        onCategoryChange={mapState.setCategory}
        categoryCounts={mapState.categoryCounts}
        specialtyFilter={mapState.specialtyFilter}
        onSpecialtyChange={mapState.setSpecialtyFilter}
        availableSpecialties={mapState.availableSpecialties}
        emergencyOnly={mapState.emergencyOnly}
        onEmergencyOnlyChange={mapState.setEmergencyOnly}
        onResetFilters={mapState.resetFilters}
      />

      {/* Geolocation Error/Permission Alert (when present) */}
      {mapState.geolocationMessage && (
        <div className="shrink-0 border-b border-amber-500/30 bg-amber-500/10 px-4 py-2 text-xs text-amber-800 dark:text-amber-200 sm:px-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>{mapState.geolocationMessage}</span>
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-6 px-2 text-[11px]"
              onClick={mapState.detectCurrentLocation}
            >
              Retry Location
            </Button>
          </div>
        </div>
      )}

      {/* Main Split Map + Facility List Workspace */}
      <main className="relative flex min-h-0 flex-1 flex-col lg:flex-row">
        {/* Left Sidebar: Facility Results & Saved Facilities */}
        <section
          aria-label="Healthcare Facilities List"
          className={cn(
            "flex min-h-0 flex-col border-border/80 bg-background lg:w-[410px] lg:shrink-0 lg:border-r xl:w-[440px]",
            mobileView === "map"
              ? "hidden lg:flex"
              : mobileView === "list"
                ? "flex-1"
                : "h-[48%] border-b lg:h-auto lg:border-b-0",
          )}
        >
          <Tabs
            value={activeTab}
            onValueChange={(v) => setActiveTab(v as "results" | "saved")}
            className="flex min-h-0 flex-1 flex-col"
          >
            <div className="flex shrink-0 items-center justify-between gap-2 border-b border-border/70 px-3 py-2 sm:px-4">
              <TabsList className="h-8">
                <TabsTrigger value="results" className="h-6 px-2.5 text-xs">
                  Nearby ({mapState.filteredFacilities.length})
                </TabsTrigger>
                <TabsTrigger value="saved" className="h-6 gap-1 px-2.5 text-xs">
                  <Bookmark className="size-3" />
                  Saved ({mapState.savedFacilities.length})
                </TabsTrigger>
              </TabsList>

              {mapState.searchMeta && activeTab === "results" && (
                <span className="truncate text-[11px] text-muted-foreground">
                  {mapState.searchMeta.cached ? "Cached · " : ""}
                  {new URL(mapState.searchMeta.providerUsed).hostname}
                </span>
              )}
            </div>

            <TabsContent value="results" className="mt-0 flex min-h-0 flex-1 flex-col">
              <ScrollArea className="flex-1">
                <div className="space-y-2.5 p-3 sm:p-4">
                  {/* No location selected yet (no silent fake default!) */}
                  {!mapState.selectedLocation && (
                    <div className="space-y-4 rounded-xl border border-dashed border-border bg-muted/20 p-5 text-center">
                      <div className="mx-auto flex size-10 items-center justify-center rounded-full bg-sky-500/12 text-sky-600 dark:text-sky-400">
                        <Crosshair className="size-5" />
                      </div>
                      <div className="space-y-1">
                        <h2 className="font-semibold text-sm text-foreground">
                          Choose a location to find nearby healthcare
                        </h2>
                        <p className="text-xs text-muted-foreground">
                          Detect your GPS location, search a city/PIN code above, click the map pin
                          tool, or pick a city below.
                        </p>
                      </div>

                      <div className="flex flex-wrap justify-center gap-2">
                        <Button
                          type="button"
                          size="sm"
                          onClick={mapState.detectCurrentLocation}
                          disabled={mapState.geolocationStatus === "requesting"}
                          className="bg-sky-600 text-white hover:bg-sky-700"
                        >
                          <Crosshair className="size-3.5" />
                          Use Current Location
                        </Button>
                      </div>

                      <div className="space-y-1.5 border-t border-border/60 pt-3">
                        <p className="text-[11px] font-medium text-muted-foreground">
                          Quick city selection
                        </p>
                        <div className="flex flex-wrap justify-center gap-1.5">
                          {QUICK_INDIAN_CITIES.map((city) => (
                            <Button
                              key={city.label}
                              type="button"
                              variant="outline"
                              size="sm"
                              className="h-7 px-2.5 text-xs"
                              onClick={() => mapState.selectLocation(city)}
                            >
                              {city.label.split(",")[0]}
                            </Button>
                          ))}
                        </div>
                      </div>
                    </div>
                  )}

                  {/* Loading State */}
                  {mapState.selectedLocation && mapState.searchStatus === "loading" && (
                    <div className="space-y-3" aria-busy="true" aria-label="Loading facilities">
                      <p className="text-xs text-muted-foreground">
                        Querying real-time OpenStreetMap healthcare data within {mapState.radiusKm}{" "}
                        km…
                      </p>
                      {[1, 2, 3, 4].map((idx) => (
                        <div
                          key={idx}
                          className="space-y-2 rounded-xl border border-border/70 p-3.5"
                        >
                          <Skeleton className="h-4 w-20" />
                          <Skeleton className="h-4 w-3/4" />
                          <Skeleton className="h-3 w-full" />
                          <Skeleton className="h-7 w-1/2" />
                        </div>
                      ))}
                    </div>
                  )}

                  {/* Provider / Network Error State (distinct from 0 results!) */}
                  {mapState.selectedLocation && mapState.searchStatus === "error" && (
                    <Alert variant="destructive" className="bg-destructive/5">
                      <AlertCircle className="size-4" />
                      <AlertTitle className="text-sm font-semibold">
                        Healthcare data provider error
                      </AlertTitle>
                      <AlertDescription className="mt-1 space-y-3 text-xs">
                        <p>
                          {mapState.fetchError?.message ??
                            "All Overpass API providers failed to respond."}
                        </p>
                        {mapState.fetchError?.providersTried &&
                          mapState.fetchError.providersTried.length > 0 && (
                            <p className="text-[11px] opacity-85">
                              Mirrors tried:{" "}
                              {mapState.fetchError.providersTried
                                .map((url) => {
                                  try {
                                    return new URL(url).hostname;
                                  } catch {
                                    return url;
                                  }
                                })
                                .join(", ")}
                            </p>
                          )}
                        <div className="flex flex-wrap gap-2">
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            onClick={mapState.retryFacilitySearch}
                            className="h-7 text-xs"
                          >
                            <RefreshCw className="size-3" />
                            Retry Search
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            onClick={() => setSosOpen(true)}
                            className="h-7 bg-red-600 text-xs text-white hover:bg-red-700"
                          >
                            <ShieldAlert className="size-3" />
                            SOS 112
                          </Button>
                        </div>
                      </AlertDescription>
                    </Alert>
                  )}

                  {/* True Zero Results from Provider vs Filtered-Out Zero */}
                  {mapState.selectedLocation &&
                    mapState.searchStatus !== "loading" &&
                    mapState.searchStatus !== "error" &&
                    mapState.filteredFacilities.length === 0 && (
                      <div className="space-y-3 rounded-xl border border-border bg-muted/20 p-5 text-center">
                        <p className="font-medium text-sm text-foreground">
                          {mapState.rawFacilities.length === 0
                            ? `No healthcare facilities returned within ${mapState.radiusKm} km`
                            : "No facilities match your active filters"}
                        </p>
                        <p className="text-xs text-muted-foreground">
                          {mapState.rawFacilities.length === 0
                            ? "OpenStreetMap returned 0 mapped healthcare facilities for this exact radius. Try expanding the search radius."
                            : `${mapState.rawFacilities.length} facilities exist in this area, but none match the selected category, specialty, or text filter.`}
                        </p>
                        <div className="flex flex-wrap justify-center gap-2">
                          {mapState.rawFacilities.length > 0 && (
                            <Button
                              type="button"
                              size="sm"
                              variant="outline"
                              onClick={mapState.resetFilters}
                            >
                              Reset Filters
                            </Button>
                          )}
                          {mapState.radiusKm < 50 && (
                            <Button
                              type="button"
                              size="sm"
                              onClick={() =>
                                mapState.setRadiusKm(
                                  mapState.radiusKm < 10 ? 10 : mapState.radiusKm < 20 ? 20 : 50,
                                )
                              }
                            >
                              Expand Radius
                            </Button>
                          )}
                        </div>
                      </div>
                    )}

                  {/* Facility Cards */}
                  {mapState.selectedLocation &&
                    mapState.searchStatus !== "loading" &&
                    mapState.filteredFacilities.map((facility) => (
                      <FacilityCard
                        key={facility.id}
                        facility={facility}
                        selectedLocation={mapState.selectedLocation}
                        isSelected={facility.id === mapState.selectedFacilityId}
                        isSaved={savedFacilityIds.has(facility.id)}
                        onSelect={handleSelectFacility}
                        onToggleSave={mapState.toggleSavedFacility}
                        onHover={mapState.setHoveredFacilityId}
                      />
                    ))}
                </div>
              </ScrollArea>
            </TabsContent>

            <TabsContent value="saved" className="mt-0 flex min-h-0 flex-1 flex-col">
              <ScrollArea className="flex-1">
                <div className="space-y-2.5 p-3 sm:p-4">
                  {activeList.length === 0 ? (
                    <div className="space-y-2 rounded-xl border border-dashed border-border p-6 text-center text-xs text-muted-foreground">
                      <Bookmark className="mx-auto size-5 opacity-60" />
                      <p className="font-medium text-foreground">No saved facilities yet</p>
                      <p>
                        Tap the bookmark icon on any hospital, clinic, pharmacy, or diagnostic
                        centre to keep it handy here.
                      </p>
                    </div>
                  ) : (
                    mapState.savedFacilities.map((facility) => (
                      <FacilityCard
                        key={facility.id}
                        facility={facility}
                        selectedLocation={mapState.selectedLocation}
                        isSelected={facility.id === mapState.selectedFacilityId}
                        isSaved={true}
                        onSelect={handleSelectFacility}
                        onToggleSave={mapState.toggleSavedFacility}
                        onHover={mapState.setHoveredFacilityId}
                      />
                    ))
                  )}
                </div>
              </ScrollArea>
            </TabsContent>
          </Tabs>
        </section>

        {/* Right Area: Interactive Leaflet Map */}
        <section
          aria-label="Interactive Map View"
          className={cn(
            "relative isolate z-0 min-h-0 flex-1",
            mobileView === "list"
              ? "hidden lg:block"
              : mobileView === "map"
                ? "flex-1"
                : "h-[52%] lg:h-auto",
          )}
        >
          <HealthcareLeafletMap
            selectedLocation={mapState.selectedLocation}
            userGpsLocation={mapState.userGpsLocation}
            radiusKm={mapState.radiusKm}
            facilities={
              activeTab === "saved" ? mapState.savedFacilities : mapState.filteredFacilities
            }
            selectedFacilityId={mapState.selectedFacilityId}
            hoveredFacilityId={mapState.hoveredFacilityId}
            savedFacilityIds={savedFacilityIds}
            onSelectFacility={handleSelectFacility}
            onPickCoordinates={(lat, lng) => void mapState.pickMapCoordinates(lat, lng)}
            onRecenterToGps={mapState.detectCurrentLocation}
            onMapReady={handleMapReady}
          />
        </section>
      </main>

      {/* Facility Details Drawer/Sheet */}
      <FacilityDetailSheet
        facility={mapState.selectedFacility}
        selectedLocation={mapState.selectedLocation}
        isSaved={
          mapState.selectedFacility ? mapState.isFacilitySaved(mapState.selectedFacility.id) : false
        }
        onClose={() => mapState.setSelectedFacilityId(null)}
        onToggleSave={mapState.toggleSavedFacility}
      />

      {/* SOS & Emergency Assistance Dialog */}
      <EmergencySosPanel
        open={sosOpen}
        onOpenChange={setSosOpen}
        selectedLocation={mapState.selectedLocation}
        emergencyFacilities={mapState.emergencyFacilities}
        searchStatus={mapState.searchStatus}
        fetchError={mapState.fetchError}
        onRetrySearch={mapState.retryFacilitySearch}
        onSelectFacility={handleSelectFacility}
      />
    </div>
  );
}
