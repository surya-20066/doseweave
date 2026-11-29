import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { CATEGORY_META } from "@/lib/healthcare/geo";
import { cn } from "@/lib/utils";
import {
  RADIUS_OPTIONS,
  type FacilityCategory,
  type GeocodeResult,
  type GeolocationStatus,
  type LocationPoint,
  type SearchRadiusKm,
} from "@/types/healthcare";
import {
  Crosshair,
  FilterX,
  Loader2,
  MapPin,
  Search,
  ShieldAlert,
  Stethoscope,
  X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";

interface SearchAndFiltersBarProps {
  compact?: boolean;
  selectedLocation: LocationPoint | null;
  locationQuery: string;
  onLocationQueryChange: (query: string, immediate?: boolean) => void;
  geocodeResults: GeocodeResult[];
  isGeocoding: boolean;
  geocodeError: string | null;
  onSelectGeocodeResult: (item: GeocodeResult) => void;
  onDetectLocation: () => void;
  geolocationStatus: GeolocationStatus;

  facilityQuery: string;
  onFacilityQueryChange: (q: string) => void;
  onRemoteFacilityNameSearch: () => void;

  radiusKm: SearchRadiusKm;
  onRadiusChange: (r: SearchRadiusKm) => void;

  category: FacilityCategory;
  onCategoryChange: (c: FacilityCategory) => void;
  categoryCounts: Record<FacilityCategory, number>;

  specialtyFilter: string;
  onSpecialtyChange: (s: string) => void;
  availableSpecialties: { name: string; count: number }[];

  emergencyOnly: boolean;
  onEmergencyOnlyChange: (value: boolean) => void;
  onResetFilters: () => void;
}

const CATEGORY_ORDER: FacilityCategory[] = [
  "all",
  "hospital",
  "clinic",
  "pharmacy",
  "diagnostic",
  "blood_bank",
  "emergency",
];

export function SearchAndFiltersBar({
  compact = false,
  selectedLocation,
  locationQuery,
  onLocationQueryChange,
  geocodeResults,
  isGeocoding,
  geocodeError,
  onSelectGeocodeResult,
  onDetectLocation,
  geolocationStatus,

  facilityQuery,
  onFacilityQueryChange,
  onRemoteFacilityNameSearch,

  radiusKm,
  onRadiusChange,

  category,
  onCategoryChange,
  categoryCounts,

  specialtyFilter,
  onSpecialtyChange,
  availableSpecialties,

  emergencyOnly,
  onEmergencyOnlyChange,
  onResetFilters,
}: SearchAndFiltersBarProps) {
  const [dropdownOpen, setDropdownOpen] = useState(false);
  const dropdownContainerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const onPointerDown = (e: MouseEvent) => {
      if (
        dropdownContainerRef.current &&
        !dropdownContainerRef.current.contains(e.target as Node)
      ) {
        setDropdownOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, []);

  const handleLocationInputChange = (value: string) => {
    setDropdownOpen(true);
    onLocationQueryChange(value, false);
  };

  const hasActiveFilters =
    category !== "all" ||
    specialtyFilter.trim() !== "" ||
    facilityQuery.trim() !== "" ||
    emergencyOnly;

  return (
    <div
      className={cn(
        "relative z-20 space-y-2.5 border-b border-border/80 bg-card/85 backdrop-blur-sm",
        compact ? "px-3 py-2.5" : "px-4 py-3 sm:px-6",
      )}
    >
      {/* Top Row: Location Search + GPS + Facility Name Search + Radius */}
      <div className="grid gap-2 md:grid-cols-12">
        {/* Location search (city, locality, address, PIN code) */}
        <div className="relative md:col-span-5" ref={dropdownContainerRef}>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              setDropdownOpen(true);
              onLocationQueryChange(locationQuery, true);
            }}
            className="flex items-center gap-1.5"
          >
            <div className="relative flex-1">
              <MapPin className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-sky-600 dark:text-sky-400" />
              <Input
                value={locationQuery}
                onChange={(e) => handleLocationInputChange(e.target.value)}
                onFocus={() => setDropdownOpen(true)}
                placeholder="Search city, locality, address or 6-digit PIN…"
                aria-label="Search city, locality, address or PIN code"
                className="h-9 pr-8 pl-8 text-sm"
              />
              {locationQuery && (
                <button
                  type="button"
                  aria-label="Clear location search"
                  onClick={() => {
                    onLocationQueryChange("");
                    setDropdownOpen(false);
                  }}
                  className="absolute top-1/2 right-2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:text-foreground"
                >
                  <X className="size-3.5" />
                </button>
              )}
            </div>

            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-9 shrink-0 px-2.5 text-xs"
              onClick={onDetectLocation}
              disabled={geolocationStatus === "requesting"}
              title="Detect my current GPS location"
            >
              {geolocationStatus === "requesting" ? (
                <Loader2 className="size-3.5 animate-spin" />
              ) : (
                <Crosshair className="size-3.5 text-sky-600 dark:text-sky-400" />
              )}
              <span className="hidden sm:inline">My Location</span>
            </Button>
          </form>

          {/* Geocoding dropdown */}
          {dropdownOpen && (isGeocoding || geocodeError || geocodeResults.length > 0) && (
            <div
              role="listbox"
              aria-label="Location suggestions"
              className="absolute top-full right-0 left-0 z-[1100] mt-1 max-h-64 overflow-y-auto rounded-lg border border-border bg-popover p-1 shadow-lg"
            >
              {isGeocoding && (
                <div className="flex items-center gap-2 px-3 py-2 text-xs text-muted-foreground">
                  <Loader2 className="size-3.5 animate-spin" />
                  Searching OpenStreetMap Nominatim…
                </div>
              )}

              {geocodeError && !isGeocoding && (
                <div className="px-3 py-2 text-xs text-destructive">{geocodeError}</div>
              )}

              {!isGeocoding &&
                geocodeResults.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    role="option"
                    aria-selected={false}
                    onClick={() => {
                      onSelectGeocodeResult(item);
                      setDropdownOpen(false);
                    }}
                    className="flex w-full items-start gap-2 rounded-md px-2.5 py-2 text-left text-xs transition-colors hover:bg-accent"
                  >
                    <MapPin className="mt-0.5 size-3.5 shrink-0 text-sky-600 dark:text-sky-400" />
                    <div className="min-w-0 flex-1">
                      <div className="truncate font-medium text-foreground">{item.label}</div>
                      <div className="line-clamp-1 text-[11px] text-muted-foreground">
                        {item.displayName}
                      </div>
                    </div>
                  </button>
                ))}
            </div>
          )}
        </div>

        {/* Facility / Hospital Name Search */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            onRemoteFacilityNameSearch();
          }}
          className="flex items-center gap-1.5 md:col-span-4"
        >
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={facilityQuery}
              onChange={(e) => onFacilityQueryChange(e.target.value)}
              placeholder="Filter or search hospital / clinic name…"
              aria-label="Filter or search hospital or facility name"
              className="h-9 pr-8 pl-8 text-sm"
            />
            {facilityQuery && (
              <button
                type="button"
                aria-label="Clear facility name filter"
                onClick={() => onFacilityQueryChange("")}
                className="absolute top-1/2 right-2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:text-foreground"
              >
                <X className="size-3.5" />
              </button>
            )}
          </div>
          {selectedLocation && facilityQuery.trim().length >= 2 && (
            <Button
              type="submit"
              size="sm"
              variant="secondary"
              className="h-9 shrink-0 px-2.5 text-xs"
              title="Query OpenStreetMap directly for this facility name"
            >
              Find
            </Button>
          )}
        </form>

        {/* Radius + Specialty Filter */}
        <div className="flex items-center gap-1.5 md:col-span-3">
          <Select
            value={String(radiusKm)}
            onValueChange={(val) => onRadiusChange(Number(val) as SearchRadiusKm)}
          >
            <SelectTrigger className="h-9 w-[108px] shrink-0 text-xs" aria-label="Search radius">
              <SelectValue placeholder="Radius" />
            </SelectTrigger>
            <SelectContent>
              {RADIUS_OPTIONS.map((km) => (
                <SelectItem key={km} value={String(km)}>
                  {km} km
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          <Select
            value={specialtyFilter || "__all__"}
            onValueChange={(val) => onSpecialtyChange(val === "__all__" ? "" : val)}
          >
            <SelectTrigger className="h-9 flex-1 text-xs" aria-label="Filter by specialty">
              <div className="flex items-center gap-1.5 truncate">
                <Stethoscope className="size-3.5 shrink-0 text-muted-foreground" />
                <SelectValue placeholder="Specialty" />
              </div>
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="__all__">All specialties</SelectItem>
              {availableSpecialties.map((spec) => (
                <SelectItem key={spec.name} value={spec.name}>
                  {spec.name} ({spec.count})
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      {/* Category Chips + Emergency Toggle */}
      <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5">
        {CATEGORY_ORDER.map((cat) => {
          const active = category === cat;
          const label = cat === "all" ? "All Facilities" : CATEGORY_META[cat].label;
          const count = categoryCounts[cat];

          return (
            <button
              key={cat}
              type="button"
              onClick={() => onCategoryChange(cat)}
              aria-pressed={active}
              className={cn(
                "inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer",
                active
                  ? "border-sky-600 bg-sky-600 text-white dark:border-sky-500 dark:bg-sky-500"
                  : "border-border bg-background text-muted-foreground hover:bg-accent hover:text-foreground",
              )}
            >
              <span>{label}</span>
              {selectedLocation && (
                <Badge
                  variant="secondary"
                  className={cn(
                    "h-4 rounded-full px-1.5 text-[10px]",
                    active ? "bg-white/20 text-white" : "bg-muted text-muted-foreground",
                  )}
                >
                  {count}
                </Badge>
              )}
            </button>
          );
        })}

        <button
          type="button"
          onClick={() => onEmergencyOnlyChange(!emergencyOnly)}
          aria-pressed={emergencyOnly}
          className={cn(
            "inline-flex shrink-0 items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer",
            emergencyOnly
              ? "border-red-600 bg-red-600 text-white"
              : "border-red-500/30 bg-red-500/8 text-red-700 hover:bg-red-500/15 dark:text-red-300",
          )}
        >
          <ShieldAlert className="size-3" />
          Emergency 24/7 Tagged
        </button>

        {hasActiveFilters && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={onResetFilters}
            className="ml-auto h-7 shrink-0 px-2 text-xs text-muted-foreground hover:text-foreground"
          >
            <FilterX className="size-3.5" />
            Reset
          </Button>
        )}
      </div>
    </div>
  );
}
