import { reverseGeocode, searchLocations, GeocodeError } from "@/lib/healthcare/nominatim";
import { fetchOverpassFacilities, OverpassQueryError } from "@/lib/healthcare/overpass";
import type {
  FacilityCategory,
  FacilityFetchError,
  FacilitySearchResult,
  GeocodeResult,
} from "@/types/healthcare";

export interface QueryFacilitiesParams {
  lat: number;
  lng: number;
  radiusKm: number;
  category?: FacilityCategory;
  nameFilter?: string;
  signal?: AbortSignal;
  skipCache?: boolean;
}

/**
 * Queries real healthcare facilities via the TanStack Start `/api/facilities` server proxy first
 * (which attaches compliant headers, executes Overpass fallback mirrors, and prevents browser CORS issues),
 * and seamlessly falls back to direct client-side Overpass mirrors if the server route is unavailable.
 */
export async function queryHealthcareFacilities(
  params: QueryFacilitiesParams,
): Promise<FacilitySearchResult> {
  const { lat, lng, radiusKm, category = "all", nameFilter, signal, skipCache } = params;

  const searchParams = new URLSearchParams({
    lat: lat.toFixed(6),
    lng: lng.toFixed(6),
    radiusKm: String(radiusKm),
    category,
  });
  if (nameFilter?.trim()) {
    searchParams.set("q", nameFilter.trim());
  }
  if (skipCache) {
    searchParams.set("refresh", "1");
  }

  try {
    const response = await fetch(`/api/facilities?${searchParams.toString()}`, {
      method: "GET",
      headers: { Accept: "application/json" },
      ...(signal ? { signal } : {}),
    });

    if (response.status === 404) {
      // Static build / preview without server route -> fall back to direct Overpass client
      return await fetchOverpassFacilities({
        lat,
        lng,
        radiusKm,
        category,
        ...(nameFilter ? { nameFilter } : {}),
        ...(signal ? { signal } : {}),
        ...(skipCache !== undefined ? { skipCache } : {}),
      });
    }

    const payload = (await response.json()) as
      (FacilitySearchResult & { ok: true }) | { ok: false; error: FacilityFetchError };

    if (!response.ok || !("ok" in payload) || !payload.ok) {
      const errorInfo: FacilityFetchError =
        "error" in payload && payload.error
          ? payload.error
          : {
              type: response.status === 504 ? "timeout" : "http_error",
              statusCode: response.status,
              message: `Facility API returned HTTP ${response.status}.`,
              providersTried: ["/api/facilities"],
              retryable: true,
            };
      throw new OverpassQueryError(errorInfo);
    }

    return {
      facilities: payload.facilities,
      providerUsed: payload.providerUsed,
      providersTried: payload.providersTried,
      cached: payload.cached,
      fetchedAt: payload.fetchedAt,
      totalRawElements: payload.totalRawElements,
      deduplicatedCount: payload.deduplicatedCount,
    };
  } catch (err) {
    if (signal?.aborted || (err instanceof OverpassQueryError && err.info.type === "aborted")) {
      throw new OverpassQueryError({
        type: "aborted",
        message: "Facility search was cancelled.",
        providersTried: [],
        retryable: true,
      });
    }
    if (err instanceof OverpassQueryError) {
      throw err;
    }

    // If the local proxy route itself is unreachable (e.g. static SPA hosting), fall back to direct Overpass
    return await fetchOverpassFacilities({
      lat,
      lng,
      radiusKm,
      category,
      ...(nameFilter ? { nameFilter } : {}),
      ...(signal ? { signal } : {}),
      ...(skipCache !== undefined ? { skipCache } : {}),
    });
  }
}

export async function searchLocationsClient(options: {
  query: string;
  biasLat?: number;
  biasLng?: number;
  limit?: number;
  signal?: AbortSignal;
}): Promise<GeocodeResult[]> {
  const params = new URLSearchParams({
    mode: "search",
    q: options.query,
    limit: String(options.limit ?? 8),
  });
  if (options.biasLat !== undefined && options.biasLng !== undefined) {
    params.set("lat", String(options.biasLat));
    params.set("lng", String(options.biasLng));
  }

  try {
    const response = await fetch(`/api/geocode?${params.toString()}`, {
      headers: { Accept: "application/json" },
      ...(options.signal ? { signal: options.signal } : {}),
    });

    if (response.status === 404) {
      return await searchLocations(options);
    }

    const payload = (await response.json()) as
      | { ok: true; results: GeocodeResult[] }
      | { ok: false; message: string; type?: string; statusCode?: number };

    if (!response.ok || !("ok" in payload) || !payload.ok) {
      throw new GeocodeError(
        "message" in payload ? payload.message : `Geocoding failed (${response.status})`,
        "type" in payload &&
          (payload.type === "rate_limit" ||
            payload.type === "timeout" ||
            payload.type === "network" ||
            payload.type === "http_error")
          ? payload.type
          : "http_error",
        response.status,
      );
    }

    return payload.results;
  } catch (err) {
    if (options.signal?.aborted) {
      throw new GeocodeError("Location search cancelled.", "aborted");
    }
    if (err instanceof GeocodeError) throw err;
    return await searchLocations(options);
  }
}

export async function reverseGeocodeClient(options: {
  lat: number;
  lng: number;
  signal?: AbortSignal;
}): Promise<GeocodeResult | null> {
  const params = new URLSearchParams({
    mode: "reverse",
    lat: options.lat.toFixed(6),
    lng: options.lng.toFixed(6),
  });

  try {
    const response = await fetch(`/api/geocode?${params.toString()}`, {
      headers: { Accept: "application/json" },
      ...(options.signal ? { signal: options.signal } : {}),
    });
    if (response.status === 404) {
      return await reverseGeocode(options);
    }
    if (!response.ok) return null;
    const payload = (await response.json()) as { ok: boolean; result?: GeocodeResult | null };
    return payload.ok ? (payload.result ?? null) : null;
  } catch {
    if (options.signal?.aborted) return null;
    return await reverseGeocode(options);
  }
}
