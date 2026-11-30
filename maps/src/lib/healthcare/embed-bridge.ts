import { isValidCoordinates, normalizeCategory, normalizeRadiusKm } from "@/lib/healthcare/geo";
import type {
  EmbedPreferences,
  FacilityCategory,
  HealthcareFacility,
  LocationPoint,
  SearchRadiusKm,
  ThemeMode,
} from "@/types/healthcare";

export const DEFAULT_LOCAL_PARENT_ORIGINS = [
  "http://localhost:8501",
  "http://127.0.0.1:8501",
  "http://localhost:3000",
  "http://127.0.0.1:3000",
  "http://localhost:5173",
  "http://127.0.0.1:5173",
  "https://doseweave.onrender.com",
] as const;

export type InboundParentMessage =
  | {
      type: "doseweave:set-context" | "doseweave:update-preferences";
      payload: EmbedPreferences;
    }
  | {
      type: "doseweave:ping";
    };

export type OutboundChildMessage =
  | {
      type: "doseweave:map-ready";
      payload: {
        version: "1.0";
        route: "/embed";
        capabilities: string[];
      };
    }
  | {
      type: "doseweave:location-changed";
      payload: {
        lat: number;
        lng: number;
        label: string;
        radiusKm: SearchRadiusKm;
        category: FacilityCategory;
      };
    }
  | {
      type: "doseweave:facility-selected";
      payload: {
        id: string;
        name: string;
        category: string;
        lat: number;
        lng: number;
        distanceKm: number | null;
        phone: string | null;
        emergencyStatus: string;
      };
    }
  | {
      type: "doseweave:error";
      payload: {
        type: string;
        message: string;
      };
    };

export function getAllowedParentOrigins(explicitParentOrigin?: string | null): string[] {
  const origins = new Set<string>();

  if (typeof window !== "undefined" && window.location?.origin) {
    origins.add(window.location.origin);
  }

  for (const localOrigin of DEFAULT_LOCAL_PARENT_ORIGINS) {
    origins.add(localOrigin);
  }

  const configured =
    typeof import.meta !== "undefined"
      ? (import.meta.env as Record<string, string | undefined>)["VITE_ALLOWED_PARENT_ORIGINS"]
      : undefined;

  if (configured) {
    for (const raw of configured.split(",")) {
      const cleaned = raw.trim();
      if (!cleaned || cleaned === "*") continue; // Never allow wildcard origins
      try {
        origins.add(new URL(cleaned).origin);
      } catch {
        // Ignore malformed entries
      }
    }
  }

  // Only honor explicitParentOrigin when it matches an already-allowlisted exact origin
  if (explicitParentOrigin) {
    try {
      const parsedOrigin = new URL(explicitParentOrigin).origin;
      if (origins.has(parsedOrigin)) {
        origins.add(parsedOrigin);
      }
    } catch {
      // Ignore invalid origin strings
    }
  }

  return Array.from(origins);
}

export function resolveTrustedTargetOrigin(
  allowedOrigins: readonly string[],
  preferredOrigin?: string | null,
): string | null {
  if (preferredOrigin) {
    try {
      const normalized = new URL(preferredOrigin).origin;
      if (allowedOrigins.includes(normalized)) {
        return normalized;
      }
    } catch {
      // Ignore invalid URL
    }
  }

  if (typeof document !== "undefined" && document.referrer) {
    try {
      const referrerOrigin = new URL(document.referrer).origin;
      if (allowedOrigins.includes(referrerOrigin)) {
        return referrerOrigin;
      }
    } catch {
      // Ignore invalid referrer
    }
  }

  if (typeof window !== "undefined" && window.location?.origin) {
    if (allowedOrigins.includes(window.location.origin)) {
      return window.location.origin;
    }
  }

  return null;
}

export function isTrustedParentMessageEvent(
  event: MessageEvent,
  allowedOrigins: readonly string[],
): boolean {
  if (typeof window === "undefined") return false;
  if (window.parent === window) return false;
  if (event.source !== window.parent) return false;
  if (!event.origin || event.origin === "null") return false;
  return allowedOrigins.includes(event.origin);
}

const SENSITIVE_KEY_PATTERN =
  /(token|secret|password|auth|patient|ssn|aadhaar|abha|mrn|diagnosis|prescription)/i;

export function sanitizeInboundPreferences(raw: unknown): EmbedPreferences | null {
  if (!raw || typeof raw !== "object") return null;
  const obj = raw as Record<string, unknown>;

  for (const key of Object.keys(obj)) {
    if (SENSITIVE_KEY_PATTERN.test(key)) {
      // Strip/ignore any sensitive keys if ever sent accidentally; never store or echo them
      delete obj[key];
    }
  }

  const result: EmbedPreferences = {};

  const lat = typeof obj["lat"] === "number" ? obj["lat"] : Number(obj["lat"]);
  const lng = typeof obj["lng"] === "number" ? obj["lng"] : Number(obj["lng"]);
  if (obj["lat"] !== undefined && obj["lng"] !== undefined && isValidCoordinates(lat, lng)) {
    result.lat = lat;
    result.lng = lng;
  }

  if (typeof obj["locationLabel"] === "string" && obj["locationLabel"].trim()) {
    result.locationLabel = obj["locationLabel"].trim().slice(0, 120);
  }

  if (obj["category"] !== undefined) {
    result.category = normalizeCategory(obj["category"]);
  }

  if (typeof obj["specialty"] === "string") {
    result.specialty = obj["specialty"].trim().slice(0, 80);
  }

  if (obj["radiusKm"] !== undefined || obj["radius"] !== undefined) {
    result.radiusKm = normalizeRadiusKm(obj["radiusKm"] ?? obj["radius"]);
  }

  const theme = obj["theme"];
  if (theme === "light" || theme === "dark" || theme === "system") {
    result.theme = theme;
  }

  if (typeof obj["query"] === "string") {
    result.query = obj["query"].trim().slice(0, 100);
  }

  return result;
}

export function parseEmbedQueryParams(search: string): {
  preferences: EmbedPreferences;
  parentOriginParam: string | null;
  compact: boolean;
} {
  const params = new URLSearchParams(search);
  const prefs: EmbedPreferences = {};

  const latParam = params.get("lat");
  const lngParam = params.get("lng");
  if (latParam !== null && lngParam !== null) {
    const lat = Number(latParam);
    const lng = Number(lngParam);
    if (isValidCoordinates(lat, lng)) {
      prefs.lat = lat;
      prefs.lng = lng;
    }
  }

  const label = params.get("label") ?? params.get("locationLabel");
  if (label && label.trim()) {
    prefs.locationLabel = label.trim().slice(0, 120);
  }

  const category = params.get("category");
  if (category) {
    prefs.category = normalizeCategory(category);
  }

  const specialty = params.get("specialty");
  if (specialty !== null) {
    prefs.specialty = specialty.trim().slice(0, 80);
  }

  const radius = params.get("radius") ?? params.get("radiusKm");
  if (radius) {
    prefs.radiusKm = normalizeRadiusKm(radius);
  }

  const theme = params.get("theme");
  if (theme === "light" || theme === "dark" || theme === "system") {
    prefs.theme = theme as ThemeMode;
  }

  const q = params.get("q") ?? params.get("query");
  if (q !== null) {
    prefs.query = q.trim().slice(0, 100);
  }

  return {
    preferences: prefs,
    parentOriginParam: params.get("parentOrigin"),
    compact: params.get("compact") === "1" || params.get("compact") === "true",
  };
}

export function postToTrustedParent(
  message: OutboundChildMessage,
  targetOrigin: string | null,
): void {
  if (typeof window === "undefined") return;
  if (window.parent === window) return;
  if (!targetOrigin) return;
  try {
    window.parent.postMessage(message, targetOrigin);
  } catch {
    // Ignore cross-origin posting exceptions cleanly
  }
}

export function buildFacilitySelectedPayload(facility: HealthcareFacility): OutboundChildMessage {
  return {
    type: "doseweave:facility-selected",
    payload: {
      id: facility.id,
      name: facility.name,
      category: facility.category,
      lat: facility.lat,
      lng: facility.lng,
      distanceKm: facility.distanceKm,
      phone: facility.phone,
      emergencyStatus: facility.emergencyStatus,
    },
  };
}

export function buildLocationChangedPayload(
  location: LocationPoint,
  radiusKm: SearchRadiusKm,
  category: FacilityCategory,
): OutboundChildMessage {
  return {
    type: "doseweave:location-changed",
    payload: {
      lat: location.lat,
      lng: location.lng,
      label: location.label,
      radiusKm,
      category,
    },
  };
}
