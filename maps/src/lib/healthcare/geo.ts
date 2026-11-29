import {
  RADIUS_OPTIONS,
  type ConcreteFacilityCategory,
  type FacilityCategory,
  type SearchRadiusKm,
} from "@/types/healthcare";

const EARTH_RADIUS_KM = 6371;

export function isValidCoordinates(lat: unknown, lng: unknown): lat is number {
  return (
    typeof lat === "number" &&
    typeof lng === "number" &&
    Number.isFinite(lat) &&
    Number.isFinite(lng) &&
    lat >= -90 &&
    lat <= 90 &&
    lng >= -180 &&
    lng <= 180
  );
}

export function asCoordinatePair(lat: unknown, lng: unknown): { lat: number; lng: number } | null {
  if (
    typeof lat === "number" &&
    typeof lng === "number" &&
    Number.isFinite(lat) &&
    Number.isFinite(lng) &&
    lat >= -90 &&
    lat <= 90 &&
    lng >= -180 &&
    lng <= 180
  ) {
    return { lat, lng };
  }
  return null;
}

/**
 * Computes great-circle (straight-line) distance between two WGS84 coordinates in kilometers.
 */
export function haversineDistanceKm(
  aLat: number,
  aLng: number,
  bLat: number,
  bLng: number,
): number {
  const toRad = (deg: number) => (deg * Math.PI) / 180;
  const dLat = toRad(bLat - aLat);
  const dLng = toRad(bLng - aLng);
  const lat1 = toRad(aLat);
  const lat2 = toRad(bLat);

  const sinDLat = Math.sin(dLat / 2);
  const sinDLng = Math.sin(dLng / 2);

  const h = sinDLat * sinDLat + Math.cos(lat1) * Math.cos(lat2) * sinDLng * sinDLng;
  return 2 * EARTH_RADIUS_KM * Math.asin(Math.min(1, Math.sqrt(h)));
}

export function formatStraightLineDistance(km: number | null): string {
  if (km == null || !Number.isFinite(km)) {
    return "Distance unavailable";
  }
  if (km < 1) {
    const meters = Math.max(1, Math.round(km * 1000));
    return `${meters} m (straight-line)`;
  }
  if (km < 10) {
    return `${km.toFixed(1)} km (straight-line)`;
  }
  return `${Math.round(km)} km (straight-line)`;
}

export function formatShortDistance(km: number | null): string {
  if (km == null || !Number.isFinite(km)) {
    return "—";
  }
  if (km < 1) {
    return `${Math.max(1, Math.round(km * 1000))} m`;
  }
  if (km < 10) {
    return `${km.toFixed(1)} km`;
  }
  return `${Math.round(km)} km`;
}

export function buildGoogleMapsDirectionsUrl(
  destLat: number,
  destLng: number,
  originLat?: number | null,
  originLng?: number | null,
): string {
  const params = new URLSearchParams({
    api: "1",
    destination: `${destLat.toFixed(6)},${destLng.toFixed(6)}`,
  });
  const origin = asCoordinatePair(originLat, originLng);
  if (origin) {
    params.set("origin", `${origin.lat.toFixed(6)},${origin.lng.toFixed(6)}`);
  }
  return `https://www.google.com/maps/dir/?${params.toString()}`;
}

export function extractPhones(raw: string | undefined): string[] {
  if (!raw) return [];
  const parts = raw
    .split(/[;,]/)
    .map((part) => part.trim())
    .filter((part) => {
      const digits = part.replace(/\D/g, "");
      return digits.length >= 3;
    });
  return Array.from(new Set(parts));
}

export function buildTelHref(phone: string | null | undefined): string | null {
  if (!phone) return null;
  const trimmed = phone.trim();
  const hasPlus = trimmed.startsWith("+");
  const digits = trimmed.replace(/\D/g, "");
  if (digits.length < 3) return null;
  return `tel:${hasPlus ? "+" : ""}${digits}`;
}

export function sanitizeWebsiteUrl(raw: string | undefined): string | null {
  if (!raw) return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;

  const candidate = /^https?:\/\//i.test(trimmed)
    ? trimmed
    : /^[a-z0-9.-]+\.[a-z]{2,}(?:\/.*)?$/i.test(trimmed)
      ? `https://${trimmed}`
      : null;

  if (!candidate) return null;

  try {
    const parsed = new URL(candidate);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return null;
    }
    return parsed.toString();
  } catch {
    return null;
  }
}

export function isIndianPinCode(query: string): boolean {
  return /^\d{6}$/.test(query.trim());
}

export function normalizeRadiusKm(value: unknown): SearchRadiusKm {
  const num = typeof value === "number" ? value : Number(value);
  if (RADIUS_OPTIONS.includes(num as SearchRadiusKm)) {
    return num as SearchRadiusKm;
  }
  return 5;
}

export function normalizeCategory(value: unknown): FacilityCategory {
  const valid: FacilityCategory[] = [
    "all",
    "hospital",
    "clinic",
    "pharmacy",
    "diagnostic",
    "blood_bank",
    "emergency",
  ];
  return typeof value === "string" && valid.includes(value as FacilityCategory)
    ? (value as FacilityCategory)
    : "all";
}

export const CATEGORY_META: Record<
  ConcreteFacilityCategory,
  {
    label: string;
    shortLabel: string;
    colorHex: string;
    bgClass: string;
    textClass: string;
    borderClass: string;
  }
> = {
  hospital: {
    label: "Hospitals",
    shortLabel: "Hospital",
    colorHex: "#0284c7",
    bgClass: "bg-sky-500/12 dark:bg-sky-400/15",
    textClass: "text-sky-700 dark:text-sky-300",
    borderClass: "border-sky-500/25",
  },
  clinic: {
    label: "Clinics",
    shortLabel: "Clinic",
    colorHex: "#0d9488",
    bgClass: "bg-teal-500/12 dark:bg-teal-400/15",
    textClass: "text-teal-700 dark:text-teal-300",
    borderClass: "border-teal-500/25",
  },
  pharmacy: {
    label: "Pharmacies",
    shortLabel: "Pharmacy",
    colorHex: "#16a34a",
    bgClass: "bg-emerald-500/12 dark:bg-emerald-400/15",
    textClass: "text-emerald-700 dark:text-emerald-300",
    borderClass: "border-emerald-500/25",
  },
  diagnostic: {
    label: "Diagnostic Centres",
    shortLabel: "Diagnostic",
    colorHex: "#7c3aed",
    bgClass: "bg-violet-500/12 dark:bg-violet-400/15",
    textClass: "text-violet-700 dark:text-violet-300",
    borderClass: "border-violet-500/25",
  },
  blood_bank: {
    label: "Blood Banks",
    shortLabel: "Blood Bank",
    colorHex: "#e11d48",
    bgClass: "bg-rose-500/12 dark:bg-rose-400/15",
    textClass: "text-rose-700 dark:text-rose-300",
    borderClass: "border-rose-500/25",
  },
  emergency: {
    label: "Emergency",
    shortLabel: "Emergency",
    colorHex: "#dc2626",
    bgClass: "bg-red-500/15 dark:bg-red-400/20",
    textClass: "text-red-700 dark:text-red-300",
    borderClass: "border-red-500/30",
  },
};

export function formatCoordinatesLabel(lat: number, lng: number): string {
  return `${lat.toFixed(4)}° N, ${lng.toFixed(4)}° E`;
}
