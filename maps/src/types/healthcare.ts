export type FacilityCategory =
  "all" | "hospital" | "clinic" | "pharmacy" | "diagnostic" | "blood_bank" | "emergency";

export type ConcreteFacilityCategory = Exclude<FacilityCategory, "all">;

export const RADIUS_OPTIONS = [1, 2, 5, 10, 20, 50] as const;
export type SearchRadiusKm = (typeof RADIUS_OPTIONS)[number];

export type LocationSource = "gps" | "search" | "map" | "embed";

export interface LocationPoint {
  lat: number;
  lng: number;
  label: string;
  source: LocationSource;
}

export type GeolocationStatus =
  | "idle"
  | "requesting"
  | "granted"
  | "denied"
  | "unavailable"
  | "timeout"
  | "unsupported"
  | "iframe_blocked";

export type EmergencyServiceStatus = "yes" | "no" | "unknown";

export interface HealthcareFacility {
  id: string;
  osmType: "node" | "way" | "relation";
  osmId: number;
  name: string;
  isUnnamed: boolean;
  category: ConcreteFacilityCategory;
  categories: ConcreteFacilityCategory[];
  lat: number;
  lng: number;
  distanceKm: number | null;
  address: string | null;
  city: string | null;
  postcode: string | null;
  phone: string | null;
  phones: string[];
  website: string | null;
  specialties: string[];
  emergencyStatus: EmergencyServiceStatus;
  openingHours: string | null;
  operator: string | null;
  wheelchair: string | null;
  osmUrl: string;
}

export type FacilityErrorType =
  "timeout" | "http_error" | "network" | "rate_limit" | "invalid_response" | "aborted";

export interface FacilityFetchError {
  type: FacilityErrorType;
  message: string;
  statusCode?: number;
  providersTried: string[];
  retryable: boolean;
}

export type FacilitySearchStatus = "idle" | "loading" | "success" | "empty" | "error";

export interface FacilitySearchResult {
  facilities: HealthcareFacility[];
  providerUsed: string;
  providersTried: string[];
  cached: boolean;
  fetchedAt: string;
  totalRawElements: number;
  deduplicatedCount: number;
}

export interface GeocodeResult {
  id: string;
  lat: number;
  lng: number;
  label: string;
  displayName: string;
  type: string;
  postcode?: string;
  city?: string;
  state?: string;
  country?: string;
}

export type ThemeMode = "light" | "dark" | "system";

export interface EmbedPreferences {
  lat?: number;
  lng?: number;
  locationLabel?: string;
  category?: FacilityCategory;
  specialty?: string;
  radiusKm?: SearchRadiusKm;
  theme?: ThemeMode;
  query?: string;
}
