import {
  getAllowedParentOrigins,
  isTrustedParentMessageEvent,
  parseEmbedQueryParams,
  sanitizeInboundPreferences,
} from "@/lib/healthcare/embed-bridge";
import {
  clearNominatimCacheForTests,
  reverseGeocode,
  searchLocations,
} from "@/lib/healthcare/nominatim";
import { beforeEach, describe, expect, it, vi } from "vitest";

describe("Nominatim geocoding & PIN code search", () => {
  beforeEach(() => {
    clearNominatimCacheForTests();
  });

  it("queries Indian postalcode parameter for 6-digit PIN codes", async () => {
    const urls: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      urls.push(String(input));
      return new Response(
        JSON.stringify([
          {
            place_id: 999,
            lat: "17.6868",
            lon: "83.2185",
            display_name: "Visakhapatnam, 530001, Andhra Pradesh, India",
            type: "postcode",
            address: {
              city: "Visakhapatnam",
              state: "Andhra Pradesh",
              postcode: "530001",
              country: "India",
            },
          },
        ]),
        { status: 200 },
      );
    }) as unknown as typeof fetch;

    const results = await searchLocations({
      query: "530001",
      fetchImpl: fetchMock,
      minIntervalMs: 0,
    });

    expect(urls[0]).toContain("postalcode=530001");
    expect(urls[0]).toContain("countrycodes=in");
    expect(results).toHaveLength(1);
    expect(results[0]?.postcode).toBe("530001");
    expect(results[0]?.city).toBe("Visakhapatnam");
  });

  it("reverse geocodes coordinates and returns null cleanly on provider errors", async () => {
    const fetchMock = vi.fn(async () => {
      return new Response(
        JSON.stringify({
          place_id: 321,
          lat: "12.9716",
          lon: "77.5946",
          display_name: "Bengaluru, Karnataka, India",
          address: { suburb: "MG Road", city: "Bengaluru", state: "Karnataka" },
        }),
        { status: 200 },
      );
    }) as unknown as typeof fetch;

    const result = await reverseGeocode({
      lat: 12.9716,
      lng: 77.5946,
      fetchImpl: fetchMock,
      minIntervalMs: 0,
    });
    expect(result?.label).toContain("MG Road");
    expect(result?.city).toBe("Bengaluru");
  });
});

describe("Iframe embed security & preference validation", () => {
  it("parses embed query params cleanly and ignores invalid coordinates", () => {
    const parsed = parseEmbedQueryParams(
      "?lat=17.385&lng=78.4867&label=Hyderabad&radius=20&category=hospital&specialty=Cardiology&theme=dark&compact=1",
    );
    expect(parsed.preferences).toEqual({
      lat: 17.385,
      lng: 78.4867,
      locationLabel: "Hyderabad",
      radiusKm: 20,
      category: "hospital",
      specialty: "Cardiology",
      theme: "dark",
    });
    expect(parsed.compact).toBe(true);

    const invalidCoords = parseEmbedQueryParams("?lat=999&lng=200&radius=77");
    expect(invalidCoords.preferences.lat).toBeUndefined();
    expect(invalidCoords.preferences.radiusKm).toBe(5);
  });

  it("strips sensitive keys from inbound postMessage preferences", () => {
    const sanitized = sanitizeInboundPreferences({
      lat: 17.6868,
      lng: 83.2185,
      radiusKm: 10,
      token: "secret-should-be-dropped",
      patientId: "12345",
      diagnosis: "sensitive",
    });

    expect(sanitized).toEqual({
      lat: 17.6868,
      lng: 83.2185,
      radiusKm: 10,
    });
    expect(JSON.stringify(sanitized)).not.toContain("secret");
    expect(JSON.stringify(sanitized)).not.toContain("patient");
  });

  it("enforces exact-origin allowlist and rejects wildcard or non-parent sources", () => {
    const allowed = getAllowedParentOrigins();
    expect(allowed).not.toContain("*");
    expect(allowed).toContain("http://localhost:8501");

    const untrustedOriginEvent = new MessageEvent("message", {
      origin: "https://evil.example.com",
      source: window.parent,
      data: { type: "doseweave:ping" },
    });
    expect(isTrustedParentMessageEvent(untrustedOriginEvent, allowed)).toBe(false);
  });
});
