import { asCoordinatePair, isIndianPinCode, isValidCoordinates } from "@/lib/healthcare/geo";
import type { GeocodeResult } from "@/types/healthcare";

export const NOMINATIM_BASE_URL = "https://nominatim.openstreetmap.org";
const NOMINATIM_MIN_INTERVAL_MS = 1100; // Strictly honor Nominatim <= 1 req/s policy
const NOMINATIM_TIMEOUT_MS = 12_000;
const GEOCODE_CACHE_TTL_MS = 15 * 60 * 1000;
const MAX_CACHE_ENTRIES = 120;

interface NominatimAddress {
  road?: string;
  suburb?: string;
  neighbourhood?: string;
  city_district?: string;
  city?: string;
  town?: string;
  village?: string;
  state_district?: string;
  state?: string;
  postcode?: string;
  country?: string;
}

interface NominatimRawItem {
  place_id: number;
  lat: string;
  lon: string;
  display_name: string;
  type?: string;
  class?: string;
  name?: string;
  address?: NominatimAddress;
}

const forwardCache = new Map<string, { results: GeocodeResult[]; expiresAt: number }>();
const reverseCache = new Map<string, { result: GeocodeResult | null; expiresAt: number }>();

let lastRequestTimestamp = 0;
let rateQueue: Promise<void> = Promise.resolve();

export function clearNominatimCacheForTests(): void {
  forwardCache.clear();
  reverseCache.clear();
  lastRequestTimestamp = 0;
}

function scheduleRateSlot(
  signal?: AbortSignal,
  minIntervalMs = NOMINATIM_MIN_INTERVAL_MS,
): Promise<void> {
  const next = rateQueue.then(async () => {
    if (signal?.aborted) {
      throw new DOMException("Aborted", "AbortError");
    }
    const elapsed = Date.now() - lastRequestTimestamp;
    const waitMs = Math.max(0, minIntervalMs - elapsed);
    if (waitMs > 0) {
      await new Promise<void>((resolve, reject) => {
        const timer = setTimeout(() => {
          signal?.removeEventListener("abort", onAbort);
          resolve();
        }, waitMs);
        const onAbort = () => {
          clearTimeout(timer);
          reject(new DOMException("Aborted", "AbortError"));
        };
        signal?.addEventListener("abort", onAbort, { once: true });
      });
    }
    lastRequestTimestamp = Date.now();
  });

  // Never let a cancelled caller poison the queue for subsequent requests
  rateQueue = next.catch(() => {});
  return next;
}

function formatShortLabel(item: NominatimRawItem): string {
  const addr = item.address;
  if (!addr) {
    return item.display_name.split(",").slice(0, 2).join(", ").trim();
  }

  const locality =
    item.name ||
    addr.suburb ||
    addr.neighbourhood ||
    addr.road ||
    addr.village ||
    addr.town ||
    addr.city;
  const city = addr.city || addr.town || addr.village || addr.state_district;
  const state = addr.state;
  const postcode = addr.postcode;

  const parts = [locality, city !== locality ? city : null, postcode, state].filter(
    (part): part is string => Boolean(part?.trim()),
  );

  if (parts.length > 0) {
    return Array.from(new Set(parts)).slice(0, 3).join(", ");
  }
  return item.display_name.split(",").slice(0, 3).join(", ").trim();
}

function normalizeNominatimItem(item: NominatimRawItem): GeocodeResult | null {
  const lat = Number(item.lat);
  const lng = Number(item.lon);
  if (!isValidCoordinates(lat, lng)) return null;

  const addr = item.address;
  return {
    id: `nominatim:${item.place_id}`,
    lat,
    lng,
    label: formatShortLabel(item),
    displayName: item.display_name,
    type: item.type || item.class || "place",
    ...(addr?.postcode ? { postcode: addr.postcode } : {}),
    ...(addr?.city || addr?.town || addr?.village
      ? { city: addr.city || addr.town || addr.village }
      : {}),
    ...(addr?.state ? { state: addr.state } : {}),
    ...(addr?.country ? { country: addr.country } : {}),
  };
}

export class GeocodeError extends Error {
  public readonly statusCode?: number;
  public readonly type: "rate_limit" | "timeout" | "network" | "http_error" | "aborted";

  constructor(
    message: string,
    type: "rate_limit" | "timeout" | "network" | "http_error" | "aborted",
    statusCode?: number,
  ) {
    super(message);
    this.name = "GeocodeError";
    this.type = type;
    if (statusCode !== undefined) {
      this.statusCode = statusCode;
    }
  }
}

export interface SearchLocationsOptions {
  query: string;
  limit?: number;
  biasLat?: number;
  biasLng?: number;
  signal?: AbortSignal;
  userAgent?: string;
  fetchImpl?: typeof fetch;
  minIntervalMs?: number;
}

export async function searchLocations(options: SearchLocationsOptions): Promise<GeocodeResult[]> {
  const trimmed = options.query.trim();
  if (trimmed.length < 2) {
    return [];
  }

  const limit = Math.min(10, Math.max(1, options.limit ?? 8));
  const cacheKey = `${trimmed.toLowerCase()}:${limit}:${options.biasLat?.toFixed(2) ?? ""}:${options.biasLng?.toFixed(2) ?? ""}`;
  const cached = forwardCache.get(cacheKey);
  if (cached && cached.expiresAt > Date.now()) {
    return cached.results;
  }

  await scheduleRateSlot(options.signal, options.minIntervalMs);

  const params = new URLSearchParams({
    format: "jsonv2",
    addressdetails: "1",
    limit: String(limit),
    "accept-language": "en",
  });

  if (isIndianPinCode(trimmed)) {
    params.set("postalcode", trimmed);
    params.set("countrycodes", "in");
  } else {
    params.set("q", trimmed);
  }

  const bias = asCoordinatePair(options.biasLat, options.biasLng);
  if (bias) {
    const delta = 0.45;
    params.set(
      "viewbox",
      `${(bias.lng - delta).toFixed(4)},${(bias.lat + delta).toFixed(4)},${(bias.lng + delta).toFixed(4)},${(bias.lat - delta).toFixed(4)}`,
    );
  }

  const fetchImpl = options.fetchImpl ?? fetch;
  const controller = new AbortController();
  const timeoutHandle = setTimeout(() => {
    controller.abort(new DOMException("Geocoding timed out", "TimeoutError"));
  }, NOMINATIM_TIMEOUT_MS);

  const onAbort = () => controller.abort(new DOMException("Aborted", "AbortError"));
  options.signal?.addEventListener("abort", onAbort, { once: true });

  try {
    const headers: Record<string, string> = {
      Accept: "application/json",
    };
    if (options.userAgent) {
      headers["User-Agent"] = options.userAgent;
    }

    let response = await fetchImpl(`${NOMINATIM_BASE_URL}/search?${params.toString()}`, {
      headers,
      signal: controller.signal,
    });

    if (!response.ok) {
      if (response.status === 429) {
        throw new GeocodeError(
          "Geocoding service rate limit reached. Please wait a moment and try again.",
          "rate_limit",
          429,
        );
      }
      throw new GeocodeError(
        `Geocoding service returned HTTP ${response.status}.`,
        "http_error",
        response.status,
      );
    }

    let rawItems = (await response.json()) as NominatimRawItem[];

    // Fallback free-text query for PIN codes if strict postalcode parameter returned empty
    if (isIndianPinCode(trimmed) && Array.isArray(rawItems) && rawItems.length === 0) {
      await scheduleRateSlot(options.signal, options.minIntervalMs);
      const fallbackParams = new URLSearchParams({
        format: "jsonv2",
        addressdetails: "1",
        limit: String(limit),
        q: `${trimmed}, India`,
        "accept-language": "en",
      });
      response = await fetchImpl(`${NOMINATIM_BASE_URL}/search?${fallbackParams.toString()}`, {
        headers,
        signal: controller.signal,
      });
      if (response.ok) {
        rawItems = (await response.json()) as NominatimRawItem[];
      }
    }

    const normalized = Array.isArray(rawItems)
      ? rawItems.map(normalizeNominatimItem).filter((item): item is GeocodeResult => item !== null)
      : [];

    if (forwardCache.size >= MAX_CACHE_ENTRIES) {
      const oldest = forwardCache.keys().next().value;
      if (oldest) forwardCache.delete(oldest);
    }
    forwardCache.set(cacheKey, {
      results: normalized,
      expiresAt: Date.now() + GEOCODE_CACHE_TTL_MS,
    });

    return normalized;
  } catch (err) {
    if (options.signal?.aborted) {
      throw new GeocodeError("Location search cancelled.", "aborted");
    }
    if (err instanceof GeocodeError) throw err;
    const isTimeout =
      (err instanceof DOMException && err.name === "TimeoutError") || controller.signal.aborted;
    throw new GeocodeError(
      isTimeout
        ? "Location search timed out."
        : `Network error during location search: ${err instanceof Error ? err.message : "Unknown error"}`,
      isTimeout ? "timeout" : "network",
    );
  } finally {
    clearTimeout(timeoutHandle);
    options.signal?.removeEventListener("abort", onAbort);
  }
}

export interface ReverseGeocodeOptions {
  lat: number;
  lng: number;
  signal?: AbortSignal;
  userAgent?: string;
  fetchImpl?: typeof fetch;
  minIntervalMs?: number;
}

export async function reverseGeocode(
  options: ReverseGeocodeOptions,
): Promise<GeocodeResult | null> {
  if (!isValidCoordinates(options.lat, options.lng)) {
    return null;
  }

  const cacheKey = `${options.lat.toFixed(3)}:${options.lng.toFixed(3)}`;
  const cached = reverseCache.get(cacheKey);
  if (cached && cached.expiresAt > Date.now()) {
    return cached.result;
  }

  await scheduleRateSlot(options.signal, options.minIntervalMs);

  const params = new URLSearchParams({
    format: "jsonv2",
    lat: options.lat.toFixed(6),
    lon: options.lng.toFixed(6),
    addressdetails: "1",
    zoom: "16",
    "accept-language": "en",
  });

  const fetchImpl = options.fetchImpl ?? fetch;
  const controller = new AbortController();
  const timeoutHandle = setTimeout(() => {
    controller.abort(new DOMException("Reverse geocoding timed out", "TimeoutError"));
  }, NOMINATIM_TIMEOUT_MS);

  const onAbort = () => controller.abort(new DOMException("Aborted", "AbortError"));
  options.signal?.addEventListener("abort", onAbort, { once: true });

  try {
    const headers: Record<string, string> = {
      Accept: "application/json",
    };
    if (options.userAgent) {
      headers["User-Agent"] = options.userAgent;
    }

    const response = await fetchImpl(`${NOMINATIM_BASE_URL}/reverse?${params.toString()}`, {
      headers,
      signal: controller.signal,
    });

    if (!response.ok) {
      return null;
    }

    const item = (await response.json()) as NominatimRawItem & { error?: string };
    if (item.error || !item.lat || !item.lon) {
      return null;
    }

    const normalized = normalizeNominatimItem(item);
    if (reverseCache.size >= MAX_CACHE_ENTRIES) {
      const oldest = reverseCache.keys().next().value;
      if (oldest) reverseCache.delete(oldest);
    }
    reverseCache.set(cacheKey, {
      result: normalized,
      expiresAt: Date.now() + GEOCODE_CACHE_TTL_MS,
    });
    return normalized;
  } catch {
    return null;
  } finally {
    clearTimeout(timeoutHandle);
    options.signal?.removeEventListener("abort", onAbort);
  }
}
