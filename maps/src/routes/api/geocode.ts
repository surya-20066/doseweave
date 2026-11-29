import { asCoordinatePair, isValidCoordinates } from "@/lib/healthcare/geo";
import { GeocodeError, reverseGeocode, searchLocations } from "@/lib/healthcare/nominatim";
import { createFileRoute } from "@tanstack/react-router";

const DEFAULT_USER_AGENT = "DoseWeaveHealthcareMaps/1.0 (+https://doseweave.app)";

function getServerEnv(key: string): string | undefined {
  if (typeof process !== "undefined" && process.env) {
    return process.env[key];
  }
  return undefined;
}

export const Route = createFileRoute("/api/geocode")({
  server: {
    handlers: {
      GET: async ({ request }) => {
        const url = new URL(request.url);
        const mode = url.searchParams.get("mode") || "search";
        const userAgent = getServerEnv("OSM_USER_AGENT") || DEFAULT_USER_AGENT;

        if (mode === "reverse") {
          const lat = Number(url.searchParams.get("lat"));
          const lng = Number(url.searchParams.get("lng"));
          if (!isValidCoordinates(lat, lng)) {
            return Response.json(
              { ok: false, message: "Valid lat and lng are required." },
              { status: 400 },
            );
          }

          const result = await reverseGeocode({
            lat,
            lng,
            signal: request.signal,
            userAgent,
          });
          return Response.json({ ok: true, result });
        }

        const q = url.searchParams.get("q")?.trim() ?? "";
        if (q.length < 2) {
          return Response.json({ ok: true, results: [] });
        }

        const limit = Number(url.searchParams.get("limit") ?? 8);
        const latParam = url.searchParams.get("lat");
        const lngParam = url.searchParams.get("lng");
        const bias = asCoordinatePair(
          latParam !== null ? Number(latParam) : undefined,
          lngParam !== null ? Number(lngParam) : undefined,
        );

        try {
          const results = await searchLocations({
            query: q,
            limit: Number.isFinite(limit) ? limit : 8,
            ...(bias ? { biasLat: bias.lat, biasLng: bias.lng } : {}),
            signal: request.signal,
            userAgent,
          });

          return Response.json(
            { ok: true, results },
            { headers: { "Cache-Control": "public, max-age=300" } },
          );
        } catch (err) {
          if (err instanceof GeocodeError) {
            const status =
              err.type === "rate_limit"
                ? 429
                : err.type === "timeout"
                  ? 504
                  : err.type === "aborted"
                    ? 499
                    : 502;
            return Response.json(
              {
                ok: false,
                type: err.type,
                message: err.message,
                ...(err.statusCode !== undefined ? { statusCode: err.statusCode } : {}),
              },
              { status },
            );
          }

          return Response.json(
            {
              ok: false,
              type: "network",
              message: err instanceof Error ? err.message : "Geocoding request failed.",
            },
            { status: 502 },
          );
        }
      },
    },
  },
});
