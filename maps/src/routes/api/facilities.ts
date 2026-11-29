import { isValidCoordinates, normalizeCategory, normalizeRadiusKm } from "@/lib/healthcare/geo";
import {
  DEFAULT_OVERPASS_ENDPOINTS,
  fetchOverpassFacilities,
  OverpassQueryError,
} from "@/lib/healthcare/overpass";
import { createFileRoute } from "@tanstack/react-router";

const DEFAULT_USER_AGENT = "DoseWeaveHealthcareMaps/1.0 (+https://doseweave.app)";

function getServerEnv(key: string): string | undefined {
  if (typeof process !== "undefined" && process.env) {
    return process.env[key];
  }
  return undefined;
}

export const Route = createFileRoute("/api/facilities")({
  server: {
    handlers: {
      GET: async ({ request }) => {
        const url = new URL(request.url);
        const lat = Number(url.searchParams.get("lat"));
        const lng = Number(url.searchParams.get("lng"));

        if (!isValidCoordinates(lat, lng)) {
          return Response.json(
            {
              ok: false,
              error: {
                type: "invalid_response",
                message: "Valid lat and lng query parameters are required.",
                providersTried: [],
                retryable: false,
              },
            },
            { status: 400 },
          );
        }

        const radiusKm = normalizeRadiusKm(url.searchParams.get("radiusKm"));
        const category = normalizeCategory(url.searchParams.get("category"));
        const q = url.searchParams.get("q")?.trim() || undefined;
        const skipCache = url.searchParams.get("refresh") === "1";

        const customEndpointsRaw = getServerEnv("OVERPASS_ENDPOINTS");
        const endpoints = customEndpointsRaw
          ? customEndpointsRaw
              .split(",")
              .map((s) => s.trim())
              .filter(Boolean)
          : DEFAULT_OVERPASS_ENDPOINTS;

        const userAgent = getServerEnv("OSM_USER_AGENT") || DEFAULT_USER_AGENT;

        try {
          const result = await fetchOverpassFacilities({
            lat,
            lng,
            radiusKm,
            category,
            ...(q ? { nameFilter: q } : {}),
            signal: request.signal,
            endpoints,
            userAgent,
            skipCache,
          });

          return Response.json(
            { ok: true, ...result },
            {
              status: 200,
              headers: {
                "Cache-Control": "public, max-age=60",
              },
            },
          );
        } catch (err) {
          if (err instanceof OverpassQueryError) {
            const status =
              err.info.type === "timeout"
                ? 504
                : err.info.type === "rate_limit"
                  ? 429
                  : err.info.type === "aborted"
                    ? 499
                    : 502;
            return Response.json({ ok: false, error: err.info }, { status });
          }

          return Response.json(
            {
              ok: false,
              error: {
                type: "network",
                message:
                  err instanceof Error
                    ? err.message
                    : "Unexpected server error fetching facilities.",
                providersTried: [],
                retryable: true,
              },
            },
            { status: 502 },
          );
        }
      },
    },
  },
});
