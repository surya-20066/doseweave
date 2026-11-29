import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  queryHealthcareFacilities,
  reverseGeocodeClient,
  searchLocationsClient,
} from "@/lib/healthcare/client-api";
import {
  formatCoordinatesLabel,
  haversineDistanceKm,
  isValidCoordinates,
} from "@/lib/healthcare/geo";
import { OverpassQueryError } from "@/lib/healthcare/overpass";
import { GeocodeError } from "@/lib/healthcare/nominatim";
import type {
  FacilityCategory,
  FacilityFetchError,
  FacilitySearchResult,
  FacilitySearchStatus,
  GeocodeResult,
  GeolocationStatus,
  HealthcareFacility,
  LocationPoint,
  SearchRadiusKm,
  ThemeMode,
} from "@/types/healthcare";

const SAVED_FACILITIES_KEY = "doseweave:saved-facilities:v1";
const THEME_STORAGE_KEY = "doseweave:theme:v1";

export const QUICK_INDIAN_CITIES: readonly LocationPoint[] = [
  { lat: 17.6868, lng: 83.2185, label: "Visakhapatnam, Andhra Pradesh", source: "search" },
  { lat: 17.385, lng: 78.4867, label: "Hyderabad, Telangana", source: "search" },
  { lat: 12.9716, lng: 77.5946, label: "Bengaluru, Karnataka", source: "search" },
] as const;

function readSavedFacilitiesFromStorage(): HealthcareFacility[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(SAVED_FACILITIES_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((item): item is HealthcareFacility =>
      Boolean(
        item &&
        typeof item === "object" &&
        typeof item.id === "string" &&
        isValidCoordinates(item.lat, item.lng),
      ),
    );
  } catch {
    return [];
  }
}

function writeSavedFacilitiesToStorage(items: HealthcareFacility[]): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(SAVED_FACILITIES_KEY, JSON.stringify(items));
  } catch {
    // Ignore storage quota errors
  }
}

export interface UseHealthcareMapOptions {
  initialLocation?: LocationPoint | null;
  initialRadiusKm?: SearchRadiusKm;
  initialCategory?: FacilityCategory;
  initialSpecialty?: string;
  initialFacilityQuery?: string;
  initialTheme?: ThemeMode;
  autoLocateOnMount?: boolean;
}

export function useHealthcareMap(options: UseHealthcareMapOptions = {}) {
  const [selectedLocation, setSelectedLocation] = useState<LocationPoint | null>(
    options.initialLocation ?? null,
  );
  const [userGpsLocation, setUserGpsLocation] = useState<LocationPoint | null>(null);
  const [geolocationStatus, setGeolocationStatus] = useState<GeolocationStatus>("idle");
  const [geolocationMessage, setGeolocationMessage] = useState<string | null>(null);

  const [radiusKm, setRadiusKm] = useState<SearchRadiusKm>(options.initialRadiusKm ?? 5);
  const [category, setCategory] = useState<FacilityCategory>(options.initialCategory ?? "all");
  const [specialtyFilter, setSpecialtyFilter] = useState<string>(options.initialSpecialty ?? "");
  const [facilityQuery, setFacilityQuery] = useState<string>(options.initialFacilityQuery ?? "");
  const [emergencyOnly, setEmergencyOnly] = useState<boolean>(false);

  const [locationQuery, setLocationQuery] = useState<string>("");
  const [geocodeResults, setGeocodeResults] = useState<GeocodeResult[]>([]);
  const [isGeocoding, setIsGeocoding] = useState<boolean>(false);
  const [geocodeError, setGeocodeError] = useState<string | null>(null);

  const [searchStatus, setSearchStatus] = useState<FacilitySearchStatus>("idle");
  const [rawFacilities, setRawFacilities] = useState<HealthcareFacility[]>([]);
  const [searchMeta, setSearchMeta] = useState<Omit<FacilitySearchResult, "facilities"> | null>(
    null,
  );
  const [fetchError, setFetchError] = useState<FacilityFetchError | null>(null);

  const [selectedFacilityId, setSelectedFacilityId] = useState<string | null>(null);
  const [hoveredFacilityId, setHoveredFacilityId] = useState<string | null>(null);
  const [savedFacilities, setSavedFacilities] = useState<HealthcareFacility[]>([]);

  const [theme, setThemeState] = useState<ThemeMode>(options.initialTheme ?? "light");

  // Track active Overpass request cancellation & monotonic sequence to eliminate stale overwrites
  const facilityAbortRef = useRef<AbortController | null>(null);
  const geocodeAbortRef = useRef<AbortController | null>(null);
  const geocodeDebounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const requestSeqRef = useRef(0);
  const didAutoLocateRef = useRef(false);

  // Hydrate saved facilities & theme from localStorage on client mount + sync across tabs
  useEffect(() => {
    setSavedFacilities(readSavedFacilitiesFromStorage());

    if (!options.initialTheme) {
      try {
        const storedTheme = window.localStorage.getItem(THEME_STORAGE_KEY);
        if (storedTheme === "light" || storedTheme === "dark" || storedTheme === "system") {
          setThemeState(storedTheme);
        } else if (window.matchMedia?.("(prefers-color-scheme: dark)").matches) {
          setThemeState("dark");
        }
      } catch {
        // Ignore storage read issues
      }
    }

    const onStorage = (event: StorageEvent) => {
      if (event.key === SAVED_FACILITIES_KEY) {
        setSavedFacilities(readSavedFacilitiesFromStorage());
      }
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, [options.initialTheme]);

  // Apply light/dark theme class to document root
  useEffect(() => {
    if (typeof document === "undefined") return;
    const prefersDark =
      typeof window !== "undefined" && window.matchMedia?.("(prefers-color-scheme: dark)").matches;
    const isDark = theme === "dark" || (theme === "system" && prefersDark);
    document.documentElement.classList.toggle("dark", isDark);
  }, [theme]);

  const setTheme = useCallback((next: ThemeMode) => {
    setThemeState(next);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, next);
    } catch {
      // Ignore storage write error
    }
  }, []);

  const toggleTheme = useCallback(() => {
    setThemeState((prev) => {
      const next: ThemeMode = prev === "dark" ? "light" : "dark";
      try {
        window.localStorage.setItem(THEME_STORAGE_KEY, next);
      } catch {
        // Ignore
      }
      return next;
    });
  }, []);

  const fetchFacilitiesForLocation = useCallback(
    async (
      loc: LocationPoint,
      radKm: SearchRadiusKm,
      opts?: { skipCache?: boolean; serverCategory?: FacilityCategory; nameFilter?: string },
    ) => {
      facilityAbortRef.current?.abort();
      const controller = new AbortController();
      facilityAbortRef.current = controller;

      const seq = ++requestSeqRef.current;
      setSearchStatus("loading");
      setFetchError(null);

      try {
        const result = await queryHealthcareFacilities({
          lat: loc.lat,
          lng: loc.lng,
          radiusKm: radKm,
          // Query all categories on initial/radius loads so client-side category/specialty tabs stay instant
          category: opts?.serverCategory ?? "all",
          ...(opts?.nameFilter ? { nameFilter: opts.nameFilter } : {}),
          signal: controller.signal,
          ...(opts?.skipCache !== undefined ? { skipCache: opts.skipCache } : {}),
        });

        if (seq !== requestSeqRef.current || controller.signal.aborted) {
          return;
        }

        const withFreshDistance = result.facilities
          .map((item) => ({
            ...item,
            distanceKm: haversineDistanceKm(loc.lat, loc.lng, item.lat, item.lng),
          }))
          .sort((a, b) => (a.distanceKm ?? 9999) - (b.distanceKm ?? 9999));

        setRawFacilities(withFreshDistance);
        setSearchMeta({
          providerUsed: result.providerUsed,
          providersTried: result.providersTried,
          cached: result.cached,
          fetchedAt: result.fetchedAt,
          totalRawElements: result.totalRawElements,
          deduplicatedCount: result.deduplicatedCount,
        });
        setSearchStatus(withFreshDistance.length > 0 ? "success" : "empty");
      } catch (err) {
        if (seq !== requestSeqRef.current || controller.signal.aborted) {
          return;
        }
        if (err instanceof OverpassQueryError && err.info.type === "aborted") {
          return;
        }

        const errorInfo: FacilityFetchError =
          err instanceof OverpassQueryError
            ? err.info
            : {
                type: "network",
                message:
                  err instanceof Error ? err.message : "Unable to retrieve healthcare facilities.",
                providersTried: [],
                retryable: true,
              };

        // Clear stale facilities when moving to a new location and failing so old city pins never linger
        setRawFacilities([]);
        setSearchMeta(null);
        setFetchError(errorInfo);
        setSearchStatus("error");
      }
    },
    [],
  );

  // Trigger search whenever selectedLocation or radiusKm changes
  useEffect(() => {
    if (!selectedLocation) return;
    setSelectedFacilityId(null);
    void fetchFacilitiesForLocation(selectedLocation, radiusKm);
  }, [selectedLocation, radiusKm, fetchFacilitiesForLocation]);

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      facilityAbortRef.current?.abort();
      geocodeAbortRef.current?.abort();
      if (geocodeDebounceRef.current) {
        clearTimeout(geocodeDebounceRef.current);
      }
    };
  }, []);

  const selectLocation = useCallback((loc: LocationPoint) => {
    setSelectedLocation(loc);
    setGeocodeResults([]);
    setGeocodeError(null);
  }, []);

  const pickMapCoordinates = useCallback(async (lat: number, lng: number) => {
    const fallbackLabel = formatCoordinatesLabel(lat, lng);
    const point: LocationPoint = {
      lat,
      lng,
      label: fallbackLabel,
      source: "map",
    };
    setSelectedLocation(point);

    // Enrich label via reverse geocoding without blocking facility fetch
    const resolved = await reverseGeocodeClient({ lat, lng });
    if (resolved) {
      setSelectedLocation((current) => {
        if (
          current &&
          Math.abs(current.lat - lat) < 0.0001 &&
          Math.abs(current.lng - lng) < 0.0001
        ) {
          return { ...current, label: resolved.label };
        }
        return current;
      });
    }
  }, []);

  const detectCurrentLocation = useCallback(() => {
    if (typeof window === "undefined" || !("geolocation" in navigator)) {
      setGeolocationStatus("unsupported");
      setGeolocationMessage(
        "Geolocation is not supported by this browser. Search for a city, locality, or PIN code instead.",
      );
      return;
    }

    setGeolocationStatus("requesting");
    setGeolocationMessage(null);

    navigator.geolocation.getCurrentPosition(
      async (position) => {
        const { latitude, longitude } = position.coords;
        if (!isValidCoordinates(latitude, longitude)) {
          setGeolocationStatus("unavailable");
          setGeolocationMessage("Browser returned invalid GPS coordinates.");
          return;
        }

        const initialPoint: LocationPoint = {
          lat: latitude,
          lng: longitude,
          label: `Current location (${formatCoordinatesLabel(latitude, longitude)})`,
          source: "gps",
        };
        setGeolocationStatus("granted");
        setGeolocationMessage(null);
        setUserGpsLocation(initialPoint);
        setSelectedLocation(initialPoint);

        const resolved = await reverseGeocodeClient({ lat: latitude, lng: longitude });
        if (resolved) {
          const namedPoint: LocationPoint = {
            lat: latitude,
            lng: longitude,
            label: resolved.label,
            source: "gps",
          };
          setUserGpsLocation(namedPoint);
          setSelectedLocation((current) => {
            if (
              current &&
              current.source === "gps" &&
              Math.abs(current.lat - latitude) < 0.0001 &&
              Math.abs(current.lng - longitude) < 0.0001
            ) {
              return namedPoint;
            }
            return current;
          });
        }
      },
      (error) => {
        const msg = error.message || "";
        const isPermissionsPolicyBlocked =
          error.code === error.PERMISSION_DENIED &&
          /permissions policy|feature policy|iframe|embedded/i.test(msg);

        if (isPermissionsPolicyBlocked) {
          setGeolocationStatus("iframe_blocked");
          setGeolocationMessage(
            'Location permission is blocked by the parent frame. Ensure the iframe includes allow="geolocation", or search manually below.',
          );
        } else if (error.code === error.PERMISSION_DENIED) {
          setGeolocationStatus("denied");
          setGeolocationMessage(
            "Location access was denied. Enable location permissions in your browser or search for a city, locality, or PIN code.",
          );
        } else if (error.code === error.TIMEOUT) {
          setGeolocationStatus("timeout");
          setGeolocationMessage("Location detection timed out. Try again or search manually.");
        } else {
          setGeolocationStatus("unavailable");
          setGeolocationMessage(
            "Current location could not be determined. Please search for a city, locality, or PIN code.",
          );
        }
      },
      {
        enableHighAccuracy: true,
        timeout: 12_000,
        maximumAge: 60_000,
      },
    );
  }, []);

  // Optional auto-detect on mount only if explicitly enabled and no initial location provided
  useEffect(() => {
    if (!options.autoLocateOnMount || didAutoLocateRef.current || selectedLocation) {
      return;
    }
    didAutoLocateRef.current = true;
    detectCurrentLocation();
  }, [options.autoLocateOnMount, selectedLocation, detectCurrentLocation]);

  const runLocationSearch = useCallback(
    (queryText: string, immediate = false) => {
      const trimmed = queryText.trim();
      setLocationQuery(queryText);

      if (geocodeDebounceRef.current) {
        clearTimeout(geocodeDebounceRef.current);
        geocodeDebounceRef.current = null;
      }
      geocodeAbortRef.current?.abort();

      if (trimmed.length < 2) {
        setGeocodeResults([]);
        setGeocodeError(null);
        setIsGeocoding(false);
        return;
      }

      const executeSearch = async () => {
        const controller = new AbortController();
        geocodeAbortRef.current = controller;
        setIsGeocoding(true);
        setGeocodeError(null);

        try {
          const results = await searchLocationsClient({
            query: trimmed,
            ...(selectedLocation
              ? { biasLat: selectedLocation.lat, biasLng: selectedLocation.lng }
              : {}),
            limit: 8,
            signal: controller.signal,
          });
          if (!controller.signal.aborted) {
            setGeocodeResults(results);
          }
        } catch (err) {
          if (controller.signal.aborted) return;
          if (err instanceof GeocodeError && err.type === "aborted") return;
          setGeocodeError(
            err instanceof Error ? err.message : "Location search failed due to a network error.",
          );
          setGeocodeResults([]);
        } finally {
          if (!controller.signal.aborted) {
            setIsGeocoding(false);
          }
        }
      };

      if (immediate) {
        void executeSearch();
      } else {
        setIsGeocoding(true);
        geocodeDebounceRef.current = setTimeout(() => {
          void executeSearch();
        }, 350);
      }
    },
    [selectedLocation],
  );

  const retryFacilitySearch = useCallback(() => {
    if (!selectedLocation) return;
    void fetchFacilitiesForLocation(selectedLocation, radiusKm, { skipCache: true });
  }, [selectedLocation, radiusKm, fetchFacilitiesForLocation]);

  const searchByFacilityNameRemote = useCallback(() => {
    if (!selectedLocation) return;
    const trimmed = facilityQuery.trim();
    if (!trimmed) {
      void fetchFacilitiesForLocation(selectedLocation, radiusKm);
      return;
    }
    void fetchFacilitiesForLocation(selectedLocation, radiusKm, {
      serverCategory: category,
      nameFilter: trimmed,
      skipCache: true,
    });
  }, [selectedLocation, radiusKm, category, facilityQuery, fetchFacilitiesForLocation]);

  const toggleSavedFacility = useCallback((facility: HealthcareFacility) => {
    setSavedFacilities((prev) => {
      const exists = prev.some((item) => item.id === facility.id);
      const next = exists ? prev.filter((item) => item.id !== facility.id) : [facility, ...prev];
      writeSavedFacilitiesToStorage(next);
      return next;
    });
  }, []);

  const isFacilitySaved = useCallback(
    (facilityId: string) => savedFacilities.some((item) => item.id === facilityId),
    [savedFacilities],
  );

  const availableSpecialties = useMemo(() => {
    const counts = new Map<string, number>();
    for (const item of rawFacilities) {
      for (const spec of item.specialties) {
        counts.set(spec, (counts.get(spec) ?? 0) + 1);
      }
    }
    return Array.from(counts.entries())
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
      .map(([name, count]) => ({ name, count }));
  }, [rawFacilities]);

  const filteredFacilities = useMemo(() => {
    const queryLower = facilityQuery.trim().toLowerCase();
    const specLower = specialtyFilter.trim().toLowerCase();

    return rawFacilities.filter((facility) => {
      if (category !== "all" && !facility.categories.includes(category)) {
        return false;
      }
      if (
        emergencyOnly &&
        facility.emergencyStatus !== "yes" &&
        !facility.categories.includes("emergency")
      ) {
        return false;
      }
      if (specLower) {
        const hasSpec = facility.specialties.some((s) => s.toLowerCase().includes(specLower));
        if (!hasSpec) return false;
      }
      if (queryLower) {
        const haystack = [
          facility.name,
          facility.address ?? "",
          facility.city ?? "",
          facility.postcode ?? "",
          facility.operator ?? "",
          ...facility.specialties,
        ]
          .join(" ")
          .toLowerCase();
        if (!haystack.includes(queryLower)) {
          return false;
        }
      }
      return true;
    });
  }, [rawFacilities, category, emergencyOnly, specialtyFilter, facilityQuery]);

  const emergencyFacilities = useMemo(() => {
    return rawFacilities
      .filter(
        (f) =>
          f.emergencyStatus === "yes" ||
          f.categories.includes("emergency") ||
          f.category === "hospital",
      )
      .sort((a, b) => {
        const aExplicit = a.emergencyStatus === "yes" ? 0 : 1;
        const bExplicit = b.emergencyStatus === "yes" ? 0 : 1;
        if (aExplicit !== bExplicit) return aExplicit - bExplicit;
        return (a.distanceKm ?? 9999) - (b.distanceKm ?? 9999);
      });
  }, [rawFacilities]);

  const resetFilters = useCallback(() => {
    setCategory("all");
    setSpecialtyFilter("");
    setFacilityQuery("");
    setEmergencyOnly(false);
  }, []);

  const categoryCounts = useMemo(() => {
    const counts: Record<FacilityCategory, number> = {
      all: rawFacilities.length,
      hospital: 0,
      clinic: 0,
      pharmacy: 0,
      diagnostic: 0,
      blood_bank: 0,
      emergency: 0,
    };
    for (const facility of rawFacilities) {
      for (const cat of facility.categories) {
        counts[cat] += 1;
      }
    }
    return counts;
  }, [rawFacilities]);

  const selectedFacility = useMemo(() => {
    if (!selectedFacilityId) return null;
    return (
      filteredFacilities.find((f) => f.id === selectedFacilityId) ??
      rawFacilities.find((f) => f.id === selectedFacilityId) ??
      savedFacilities.find((f) => f.id === selectedFacilityId) ??
      null
    );
  }, [selectedFacilityId, filteredFacilities, rawFacilities, savedFacilities]);

  const savedFacilitiesWithDistance = useMemo(() => {
    if (!selectedLocation) return savedFacilities;
    return savedFacilities.map((facility) => ({
      ...facility,
      distanceKm: haversineDistanceKm(
        selectedLocation.lat,
        selectedLocation.lng,
        facility.lat,
        facility.lng,
      ),
    }));
  }, [savedFacilities, selectedLocation]);

  return {
    selectedLocation,
    selectLocation,
    pickMapCoordinates,
    userGpsLocation,
    geolocationStatus,
    geolocationMessage,
    detectCurrentLocation,

    radiusKm,
    setRadiusKm,
    category,
    setCategory,
    specialtyFilter,
    setSpecialtyFilter,
    facilityQuery,
    setFacilityQuery,
    emergencyOnly,
    setEmergencyOnly,
    resetFilters,

    locationQuery,
    setLocationQuery,
    runLocationSearch,
    geocodeResults,
    isGeocoding,
    geocodeError,

    searchStatus,
    rawFacilities,
    filteredFacilities,
    emergencyFacilities,
    categoryCounts,
    availableSpecialties,
    searchMeta,
    fetchError,
    retryFacilitySearch,
    searchByFacilityNameRemote,

    selectedFacilityId,
    setSelectedFacilityId,
    selectedFacility,
    hoveredFacilityId,
    setHoveredFacilityId,

    savedFacilities: savedFacilitiesWithDistance,
    toggleSavedFacility,
    isFacilitySaved,

    theme,
    setTheme,
    toggleTheme,
  };
}
