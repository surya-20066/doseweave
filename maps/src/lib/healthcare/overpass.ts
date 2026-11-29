import {
  asCoordinatePair,
  buildTelHref,
  extractPhones,
  haversineDistanceKm,
  isValidCoordinates,
  sanitizeWebsiteUrl,
} from "@/lib/healthcare/geo";
import type {
  ConcreteFacilityCategory,
  EmergencyServiceStatus,
  FacilityCategory,
  FacilityFetchError,
  FacilitySearchResult,
  HealthcareFacility,
} from "@/types/healthcare";

export const DEFAULT_OVERPASS_ENDPOINTS = [
  "https://overpass-api.de/api/interpreter",
  "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
  "https://overpass.openstreetmap.fr/api/interpreter",
  "https://overpass.kumi.systems/api/interpreter",
] as const;

// Overpass QL timeout MUST be strictly shorter than the HTTP client timeout so the client
// does not abort at 10s while Overpass is legitimately processing a 25s query.
export const OVERPASS_QL_TIMEOUT_SECONDS = 25;
export const OVERPASS_CLIENT_TIMEOUT_MS = 32_000;

const CACHE_TTL_MS = 5 * 60 * 1000;
const MAX_CACHE_ENTRIES = 80;
const MIRROR_COOLDOWN_MS = 120_000;

export interface OverpassRawElement {
  type: "node" | "way" | "relation";
  id: number;
  lat?: number;
  lon?: number;
  center?: { lat: number; lon: number };
  tags?: Record<string, string>;
}

interface OverpassJsonResponse {
  version?: number;
  generator?: string;
  remark?: string;
  elements?: OverpassRawElement[];
}

interface CacheEntry {
  result: FacilitySearchResult;
  expiresAt: number;
}

const searchCache = new Map<string, CacheEntry>();
const inFlightRequests = new Map<string, Promise<FacilitySearchResult>>();
const unhealthyMirrors = new Map<string, number>();

export function clearOverpassCacheForTests(): void {
  searchCache.clear();
  inFlightRequests.clear();
  unhealthyMirrors.clear();
}

export class OverpassQueryError extends Error {
  public readonly info: FacilityFetchError;

  constructor(info: FacilityFetchError) {
    super(info.message);
    this.name = "OverpassQueryError";
    this.info = info;
  }
}

export function buildOverpassHealthcareQuery(options: {
  lat: number;
  lng: number;
  radiusMeters: number;
  category?: FacilityCategory;
  nameFilter?: string;
  timeoutSeconds?: number;
}): string {
  const {
    lat,
    lng,
    radiusMeters,
    category = "all",
    nameFilter,
    timeoutSeconds = OVERPASS_QL_TIMEOUT_SECONDS,
  } = options;

  const around = `(around:${Math.round(radiusMeters)},${lat.toFixed(6)},${lng.toFixed(6)})`;
  const escapedName = nameFilter?.trim()
    ? nameFilter.trim().replace(/[.*+?^${}()|[\]\\"]/g, "\\$&")
    : null;
  const nameClause = escapedName ? `["name"~"${escapedName}",i]` : "";

  const lines: string[] = [];

  const include = (cat: ConcreteFacilityCategory) => category === "all" || category === cat;

  if (include("hospital")) {
    lines.push(`  nwr["amenity"="hospital"]${nameClause}${around};`);
    lines.push(`  nwr["healthcare"="hospital"]${nameClause}${around};`);
  }
  if (include("clinic")) {
    lines.push(`  nwr["amenity"~"^(clinic|doctors)$"]${nameClause}${around};`);
    lines.push(`  nwr["healthcare"~"^(clinic|doctor|centre)$"]${nameClause}${around};`);
  }
  if (include("pharmacy")) {
    lines.push(`  nwr["amenity"="pharmacy"]${nameClause}${around};`);
    lines.push(`  nwr["healthcare"="pharmacy"]${nameClause}${around};`);
  }
  if (include("diagnostic")) {
    lines.push(
      `  nwr["healthcare"~"^(laboratory|diagnostics|diagnostic_centre|radiology|imaging|sample_collection)$"]${nameClause}${around};`,
    );
    lines.push(`  nwr["amenity"="diagnostic_centre"]${nameClause}${around};`);
  }
  if (include("blood_bank")) {
    lines.push(`  nwr["healthcare"~"^(blood_bank|blood_donation)$"]${nameClause}${around};`);
    lines.push(`  nwr["amenity"~"^(blood_bank|blood_donation)$"]${nameClause}${around};`);
  }
  if (include("emergency")) {
    lines.push(`  nwr["emergency"~"^(yes|designated|er)$"]${nameClause}${around};`);
    lines.push(`  nwr["healthcare"="emergency"]${nameClause}${around};`);
    lines.push(`  nwr["amenity"="emergency_service"]${nameClause}${around};`);
    if (category === "emergency") {
      // Also fetch hospitals when filtering strictly by emergency so emergency-tagged hospitals are never missed
      lines.push(`  nwr["amenity"="hospital"]["emergency"!="no"]${nameClause}${around};`);
    }
  }

  return `[out:json][timeout:${timeoutSeconds}];
(
${lines.join("\n")}
);
out center tags;`;
}

function classifyElement(tags: Record<string, string>): {
  primary: ConcreteFacilityCategory;
  all: ConcreteFacilityCategory[];
  emergencyStatus: EmergencyServiceStatus;
} | null {
  const amenity = (tags["amenity"] ?? "").toLowerCase();
  const healthcare = (tags["healthcare"] ?? "").toLowerCase();
  const emergencyTag = (tags["emergency"] ?? "").toLowerCase();
  const nameLower = (tags["name"] ?? "").toLowerCase();

  const categories = new Set<ConcreteFacilityCategory>();

  if (
    amenity === "blood_bank" ||
    amenity === "blood_donation" ||
    healthcare === "blood_bank" ||
    healthcare === "blood_donation"
  ) {
    categories.add("blood_bank");
  }

  if (
    healthcare === "laboratory" ||
    healthcare === "diagnostics" ||
    healthcare === "diagnostic_centre" ||
    healthcare === "radiology" ||
    healthcare === "imaging" ||
    healthcare === "sample_collection" ||
    amenity === "diagnostic_centre"
  ) {
    categories.add("diagnostic");
  }

  if (amenity === "pharmacy" || healthcare === "pharmacy") {
    categories.add("pharmacy");
  }

  if (amenity === "hospital" || healthcare === "hospital") {
    categories.add("hospital");
  }

  if (
    amenity === "clinic" ||
    amenity === "doctors" ||
    healthcare === "clinic" ||
    healthcare === "doctor" ||
    healthcare === "centre"
  ) {
    categories.add("clinic");
  }

  let emergencyStatus: EmergencyServiceStatus = "unknown";
  if (
    emergencyTag === "yes" ||
    emergencyTag === "designated" ||
    emergencyTag === "er" ||
    healthcare === "emergency" ||
    amenity === "emergency_service"
  ) {
    emergencyStatus = "yes";
    categories.add("emergency");
  } else if (emergencyTag === "no") {
    emergencyStatus = "no";
  }

  // Fallback inference from strict OSM healthcare tags if primary wasn't matched
  if (categories.size === 0) {
    if (nameLower.includes("blood bank")) {
      categories.add("blood_bank");
    } else if (nameLower.includes("diagnostic") || nameLower.includes("pathology")) {
      categories.add("diagnostic");
    } else if (emergencyStatus === "yes") {
      categories.add("emergency");
    } else {
      return null;
    }
  }

  const priorityOrder: ConcreteFacilityCategory[] = [
    "hospital",
    "blood_bank",
    "diagnostic",
    "pharmacy",
    "clinic",
    "emergency",
  ];
  const primary = priorityOrder.find((cat) => categories.has(cat)) ?? Array.from(categories)[0]!;

  return {
    primary,
    all: Array.from(categories),
    emergencyStatus,
  };
}

function formatAddress(tags: Record<string, string>): {
  address: string | null;
  city: string | null;
  postcode: string | null;
} {
  const full = tags["addr:full"]?.trim();
  const city =
    tags["addr:city"]?.trim() ||
    tags["addr:town"]?.trim() ||
    tags["addr:village"]?.trim() ||
    tags["addr:district"]?.trim() ||
    null;
  const postcode = tags["addr:postcode"]?.trim() || null;

  if (full) {
    return { address: full, city, postcode };
  }

  const streetPart = [tags["addr:housenumber"], tags["addr:street"]]
    .filter((v): v is string => Boolean(v?.trim()))
    .join(" ")
    .trim();

  const parts = [
    tags["addr:housename"]?.trim(),
    streetPart || null,
    tags["addr:suburb"]?.trim() ||
      tags["addr:neighbourhood"]?.trim() ||
      tags["addr:locality"]?.trim(),
    city,
    tags["addr:state"]?.trim(),
    postcode,
  ].filter((v): v is string => Boolean(v));

  const uniqueParts = Array.from(new Set(parts));
  return {
    address: uniqueParts.length > 0 ? uniqueParts.join(", ") : null,
    city,
    postcode,
  };
}

function formatSpecialties(tags: Record<string, string>): string[] {
  const raw = tags["healthcare:speciality"] || tags["speciality"];
  if (!raw) return [];

  const formatted = raw
    .split(/[;,]/)
    .map((item) => item.trim())
    .filter(Boolean)
    .map((item) => item.replace(/[_-]+/g, " ").replace(/\b\w/g, (ch) => ch.toUpperCase()));

  return Array.from(new Set(formatted));
}

function getFallbackUnnamedLabel(category: ConcreteFacilityCategory): string {
  switch (category) {
    case "hospital":
      return "Unnamed Hospital (OSM)";
    case "clinic":
      return "Unnamed Clinic (OSM)";
    case "pharmacy":
      return "Unnamed Pharmacy (OSM)";
    case "diagnostic":
      return "Unnamed Diagnostic Centre (OSM)";
    case "blood_bank":
      return "Unnamed Blood Bank (OSM)";
    case "emergency":
      return "Unnamed Emergency Facility (OSM)";
  }
}

export function normalizeOverpassElements(
  elements: OverpassRawElement[],
  centerLat?: number,
  centerLng?: number,
): HealthcareFacility[] {
  const facilities: HealthcareFacility[] = [];

  const centerCoords = asCoordinatePair(centerLat, centerLng);

  for (const el of elements) {
    const tags = el.tags ?? {};
    const pointCoords = asCoordinatePair(el.lat ?? el.center?.lat, el.lon ?? el.center?.lon);
    if (!pointCoords) continue;

    const classification = classifyElement(tags);
    if (!classification) continue;

    const rawName =
      tags["name:en"]?.trim() ||
      tags["name"]?.trim() ||
      tags["official_name"]?.trim() ||
      tags["short_name"]?.trim() ||
      "";
    const isUnnamed = rawName.length === 0;
    const name = isUnnamed ? getFallbackUnnamedLabel(classification.primary) : rawName;

    const { address, city, postcode } = formatAddress(tags);
    const phoneRaw =
      tags["contact:phone"] ||
      tags["phone"] ||
      tags["contact:mobile"] ||
      tags["mobile"] ||
      tags["phone:mobile"];
    const phones = extractPhones(phoneRaw);
    const primaryPhone = phones.find((p) => buildTelHref(p) !== null) ?? null;

    const website =
      sanitizeWebsiteUrl(tags["contact:website"]) ??
      sanitizeWebsiteUrl(tags["website"]) ??
      sanitizeWebsiteUrl(tags["url"]) ??
      sanitizeWebsiteUrl(tags["contact:url"]);

    const specialties = formatSpecialties(tags);
    const openingHours = tags["opening_hours"]?.trim() || null;
    const operator = tags["operator"]?.trim() || null;
    const wheelchair = tags["wheelchair"]?.trim() || null;

    const distanceKm = centerCoords
      ? haversineDistanceKm(centerCoords.lat, centerCoords.lng, pointCoords.lat, pointCoords.lng)
      : null;

    facilities.push({
      id: `osm:${el.type}/${el.id}`,
      osmType: el.type,
      osmId: el.id,
      name,
      isUnnamed,
      category: classification.primary,
      categories: classification.all,
      lat: pointCoords.lat,
      lng: pointCoords.lng,
      distanceKm,
      address,
      city,
      postcode,
      phone: primaryPhone,
      phones,
      website,
      specialties,
      emergencyStatus: classification.emergencyStatus,
      openingHours,
      operator,
      wheelchair,
      osmUrl: `https://www.openstreetmap.org/${el.type}/${el.id}`,
    });
  }

  return facilities;
}

function normalizeNameForDedup(name: string): string {
  return name
    .toLowerCase()
    .replace(/\([^)]*\)/g, " ")
    .replace(/[^a-z0-9\s]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function scoreFacilityCompleteness(facility: HealthcareFacility): number {
  let score = 0;
  if (!facility.isUnnamed) score += 10;
  if (facility.address) score += 4;
  if (facility.phone) score += 4;
  if (facility.website) score += 3;
  if (facility.specialties.length > 0) score += 2;
  if (facility.openingHours) score += 2;
  if (facility.emergencyStatus !== "unknown") score += 2;
  if (facility.osmType === "way" || facility.osmType === "relation") score += 1;
  return score;
}

function mergeDuplicatePair(
  preferred: HealthcareFacility,
  duplicate: HealthcareFacility,
): HealthcareFacility {
  const mergedCategories = Array.from(new Set([...preferred.categories, ...duplicate.categories]));
  const mergedPhones = Array.from(new Set([...preferred.phones, ...duplicate.phones]));
  const mergedSpecialties = Array.from(
    new Set([...preferred.specialties, ...duplicate.specialties]),
  );

  return {
    ...preferred,
    categories: mergedCategories,
    address: preferred.address ?? duplicate.address,
    city: preferred.city ?? duplicate.city,
    postcode: preferred.postcode ?? duplicate.postcode,
    phone: preferred.phone ?? duplicate.phone,
    phones: mergedPhones,
    website: preferred.website ?? duplicate.website,
    specialties: mergedSpecialties,
    openingHours: preferred.openingHours ?? duplicate.openingHours,
    operator: preferred.operator ?? duplicate.operator,
    wheelchair: preferred.wheelchair ?? duplicate.wheelchair,
    emergencyStatus:
      preferred.emergencyStatus !== "unknown"
        ? preferred.emergencyStatus
        : duplicate.emergencyStatus,
  };
}

/**
 * Removes duplicate OSM records (e.g. a hospital way polygon and an inner node with the same name
 * within 150 m) while keeping genuinely distinct facilities (like an independent pharmacy nearby).
 */
export function deduplicateFacilities(facilities: HealthcareFacility[]): {
  facilities: HealthcareFacility[];
  removedCount: number;
} {
  const byId = new Map<string, HealthcareFacility>();
  for (const item of facilities) {
    if (!byId.has(item.id)) {
      byId.set(item.id, item);
    }
  }

  const uniqueById = Array.from(byId.values());
  const accepted: HealthcareFacility[] = [];
  let removedCount = facilities.length - uniqueById.length;

  for (const candidate of uniqueById) {
    if (candidate.isUnnamed) {
      accepted.push(candidate);
      continue;
    }

    const candName = normalizeNameForDedup(candidate.name);
    if (candName.length < 3) {
      accepted.push(candidate);
      continue;
    }

    let matchedIndex = -1;
    for (let i = 0; i < accepted.length; i++) {
      const existing = accepted[i]!;
      if (existing.isUnnamed) continue;
      if (existing.category !== candidate.category) continue;

      const distKm = haversineDistanceKm(existing.lat, existing.lng, candidate.lat, candidate.lng);
      if (distKm > 0.15) continue;

      const existingName = normalizeNameForDedup(existing.name);
      const exactOrContained =
        existingName === candName ||
        (Math.min(existingName.length, candName.length) >= 6 &&
          (existingName.includes(candName) || candName.includes(existingName)));

      if (exactOrContained) {
        matchedIndex = i;
        break;
      }
    }

    if (matchedIndex === -1) {
      accepted.push(candidate);
    } else {
      removedCount += 1;
      const existing = accepted[matchedIndex]!;
      const existingScore = scoreFacilityCompleteness(existing);
      const candidateScore = scoreFacilityCompleteness(candidate);
      accepted[matchedIndex] =
        candidateScore > existingScore
          ? mergeDuplicatePair(candidate, existing)
          : mergeDuplicatePair(existing, candidate);
    }
  }

  accepted.sort((a, b) => {
    if (a.distanceKm != null && b.distanceKm != null) {
      return a.distanceKm - b.distanceKm;
    }
    if (a.distanceKm != null) return -1;
    if (b.distanceKm != null) return 1;
    return a.name.localeCompare(b.name);
  });

  return { facilities: accepted, removedCount };
}

function getOrderedMirrors(customMirrors?: readonly string[]): string[] {
  const base = customMirrors?.length ? [...customMirrors] : [...DEFAULT_OVERPASS_ENDPOINTS];
  const now = Date.now();
  const healthy: string[] = [];
  const cooledDown: string[] = [];

  for (const endpoint of base) {
    const failedAt = unhealthyMirrors.get(endpoint);
    if (failedAt && now - failedAt < MIRROR_COOLDOWN_MS) {
      cooledDown.push(endpoint);
    } else {
      if (failedAt) unhealthyMirrors.delete(endpoint);
      healthy.push(endpoint);
    }
  }

  return [...healthy, ...cooledDown];
}

function sleepWithAbort(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

function buildCacheKey(params: {
  lat: number;
  lng: number;
  radiusKm: number;
  category: FacilityCategory;
  nameFilter?: string;
}): string {
  const nameKey = params.nameFilter?.trim().toLowerCase() || "";
  return `${params.lat.toFixed(3)}:${params.lng.toFixed(3)}:${params.radiusKm}:${params.category}:${nameKey}`;
}

function setBoundedCache(key: string, result: FacilitySearchResult): void {
  if (searchCache.size >= MAX_CACHE_ENTRIES) {
    const oldestKey = searchCache.keys().next().value;
    if (oldestKey) searchCache.delete(oldestKey);
  }
  searchCache.set(key, {
    result,
    expiresAt: Date.now() + CACHE_TTL_MS,
  });
}

export interface FetchOverpassOptions {
  lat: number;
  lng: number;
  radiusKm: number;
  category?: FacilityCategory;
  nameFilter?: string;
  signal?: AbortSignal;
  endpoints?: readonly string[];
  userAgent?: string;
  fetchImpl?: typeof fetch;
  timeoutMs?: number;
  skipCache?: boolean;
}

export async function fetchOverpassFacilities(
  options: FetchOverpassOptions,
): Promise<FacilitySearchResult> {
  const {
    lat,
    lng,
    radiusKm,
    category = "all",
    nameFilter,
    signal,
    endpoints,
    userAgent,
    fetchImpl = fetch,
    timeoutMs = OVERPASS_CLIENT_TIMEOUT_MS,
    skipCache = false,
  } = options;

  if (!isValidCoordinates(lat, lng)) {
    throw new OverpassQueryError({
      type: "invalid_response",
      message: "Invalid coordinates supplied for facility search.",
      providersTried: [],
      retryable: false,
    });
  }

  const cacheKey = buildCacheKey({
    lat,
    lng,
    radiusKm,
    category,
    ...(nameFilter !== undefined ? { nameFilter } : {}),
  });

  if (!skipCache) {
    const cached = searchCache.get(cacheKey);
    if (cached && cached.expiresAt > Date.now()) {
      return {
        ...cached.result,
        cached: true,
      };
    }

    const existingInFlight = inFlightRequests.get(cacheKey);
    if (existingInFlight && !signal) {
      return existingInFlight;
    }
  }

  const execute = async (): Promise<FacilitySearchResult> => {
    const radiusMeters = Math.min(50_000, Math.max(500, Math.round(radiusKm * 1000)));
    const mirrors = getOrderedMirrors(endpoints);
    const providersTried: string[] = [];
    let lastError: FacilityFetchError | null = null;

    for (let index = 0; index < mirrors.length; index++) {
      const endpoint = mirrors[index]!;
      if (signal?.aborted) {
        throw new OverpassQueryError({
          type: "aborted",
          message: "Facility search was cancelled.",
          providersTried,
          retryable: true,
        });
      }

      providersTried.push(endpoint);

      // For very large radii on secondary fallback attempts, keep QL timeout 20s so mirrors respond cleanly
      const qlTimeout = index === 0 ? OVERPASS_QL_TIMEOUT_SECONDS : 20;
      const query = buildOverpassHealthcareQuery({
        lat,
        lng,
        radiusMeters,
        category,
        ...(nameFilter !== undefined ? { nameFilter } : {}),
        timeoutSeconds: qlTimeout,
      });

      const attemptController = new AbortController();
      const timeoutHandle = setTimeout(() => {
        attemptController.abort(new DOMException("Overpass request timed out", "TimeoutError"));
      }, timeoutMs);

      const onCallerAbort = () => {
        attemptController.abort(new DOMException("Aborted by caller", "AbortError"));
      };
      signal?.addEventListener("abort", onCallerAbort, { once: true });

      try {
        const headers: Record<string, string> = {
          "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
          // Avoid strict "application/json" only header which triggers HTTP 406 on mirrors
          // returning text/plain or text/xml error payloads.
          Accept: "application/json, text/plain, */*",
        };
        if (userAgent) {
          headers["User-Agent"] = userAgent;
        }

        const response = await fetchImpl(endpoint, {
          method: "POST",
          headers,
          body: new URLSearchParams({ data: query }).toString(),
          signal: attemptController.signal,
        });

        if (!response.ok) {
          unhealthyMirrors.set(endpoint, Date.now());
          const status = response.status;
          const errorType =
            status === 429 ? "rate_limit" : status === 504 ? "timeout" : "http_error";
          lastError = {
            type: errorType,
            statusCode: status,
            message: `Provider ${new URL(endpoint).hostname} returned HTTP ${status}.`,
            providersTried: [...providersTried],
            retryable: true,
          };
          if (index < mirrors.length - 1) {
            await sleepWithAbort(300 + index * 150, signal);
          }
          continue;
        }

        const rawText = await response.text();
        let parsed: OverpassJsonResponse;
        try {
          parsed = JSON.parse(rawText) as OverpassJsonResponse;
        } catch {
          unhealthyMirrors.set(endpoint, Date.now());
          lastError = {
            type: "invalid_response",
            message: `Provider ${new URL(endpoint).hostname} returned non-JSON response.`,
            providersTried: [...providersTried],
            retryable: true,
          };
          if (index < mirrors.length - 1) {
            await sleepWithAbort(250, signal);
          }
          continue;
        }

        if (parsed.remark && /error|timed out|timeout|out of memory/i.test(parsed.remark)) {
          unhealthyMirrors.set(endpoint, Date.now());
          lastError = {
            type: /timed out|timeout/i.test(parsed.remark) ? "timeout" : "http_error",
            message: `Overpass runtime failure on ${new URL(endpoint).hostname}: ${parsed.remark}`,
            providersTried: [...providersTried],
            retryable: true,
          };
          if (index < mirrors.length - 1) {
            await sleepWithAbort(350, signal);
          }
          continue;
        }

        if (!Array.isArray(parsed.elements)) {
          unhealthyMirrors.set(endpoint, Date.now());
          lastError = {
            type: "invalid_response",
            message: `Provider ${new URL(endpoint).hostname} returned malformed payload.`,
            providersTried: [...providersTried],
            retryable: true,
          };
          continue;
        }

        const normalized = normalizeOverpassElements(parsed.elements, lat, lng);
        const { facilities, removedCount } = deduplicateFacilities(normalized);

        const result: FacilitySearchResult = {
          facilities,
          providerUsed: endpoint,
          providersTried: [...providersTried],
          cached: false,
          fetchedAt: new Date().toISOString(),
          totalRawElements: parsed.elements.length,
          deduplicatedCount: removedCount,
        };

        setBoundedCache(cacheKey, result);
        return result;
      } catch (err) {
        if (signal?.aborted) {
          throw new OverpassQueryError({
            type: "aborted",
            message: "Facility search was cancelled.",
            providersTried: [...providersTried],
            retryable: true,
          });
        }

        unhealthyMirrors.set(endpoint, Date.now());
        const isTimeout =
          (err instanceof DOMException && err.name === "TimeoutError") ||
          attemptController.signal.aborted;

        lastError = {
          type: isTimeout ? "timeout" : "network",
          message: isTimeout
            ? `Request to ${new URL(endpoint).hostname} timed out after ${Math.round(timeoutMs / 1000)}s.`
            : `Network failure contacting ${new URL(endpoint).hostname}: ${err instanceof Error ? err.message : "Unknown error"}`,
          providersTried: [...providersTried],
          retryable: true,
        };

        if (index < mirrors.length - 1) {
          await sleepWithAbort(300 + index * 150, signal);
        }
      } finally {
        clearTimeout(timeoutHandle);
        signal?.removeEventListener("abort", onCallerAbort);
      }
    }

    throw new OverpassQueryError(
      lastError ?? {
        type: "network",
        message: "All OpenStreetMap Overpass providers failed to respond.",
        providersTried,
        retryable: true,
      },
    );
  };

  if (!signal && !skipCache) {
    const promise = execute().finally(() => {
      inFlightRequests.delete(cacheKey);
    });
    inFlightRequests.set(cacheKey, promise);
    return promise;
  }

  return execute();
}
