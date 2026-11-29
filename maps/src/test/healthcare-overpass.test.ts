import {
  buildGoogleMapsDirectionsUrl,
  buildTelHref,
  formatStraightLineDistance,
  haversineDistanceKm,
  sanitizeWebsiteUrl,
} from "@/lib/healthcare/geo";
import {
  buildOverpassHealthcareQuery,
  clearOverpassCacheForTests,
  deduplicateFacilities,
  fetchOverpassFacilities,
  normalizeOverpassElements,
  OVERPASS_CLIENT_TIMEOUT_MS,
  OVERPASS_QL_TIMEOUT_SECONDS,
  OverpassQueryError,
} from "@/lib/healthcare/overpass";
import { beforeEach, describe, expect, it, vi } from "vitest";

describe("Overpass healthcare retrieval & resilience", () => {
  beforeEach(() => {
    clearOverpassCacheForTests();
  });

  it("ensures client timeout exceeds Overpass QL query timeout (fixes 10s vs 25s mismatch)", () => {
    expect(OVERPASS_QL_TIMEOUT_SECONDS).toBe(25);
    expect(OVERPASS_CLIENT_TIMEOUT_MS).toBeGreaterThan(OVERPASS_QL_TIMEOUT_SECONDS * 1000);
    const ql = buildOverpassHealthcareQuery({
      lat: 17.6868,
      lng: 83.2185,
      radiusMeters: 5000,
    });
    expect(ql).toContain("[out:json][timeout:25];");
    expect(ql).toContain("out center tags;");
  });

  it("falls back across mirrors on HTTP 502 and 406 and sends permissive Accept header", async () => {
    const calls: { url: string; accept: string | null }[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const headers = new Headers(init?.headers);
      calls.push({ url, accept: headers.get("Accept") });

      if (calls.length === 1) {
        return new Response("Bad Gateway", { status: 502 });
      }
      if (calls.length === 2) {
        return new Response("Not Acceptable", { status: 406 });
      }
      return new Response(
        JSON.stringify({
          elements: [
            {
              type: "way",
              id: 1001,
              center: { lat: 17.7105, lon: 83.3168 },
              tags: {
                amenity: "hospital",
                name: "King George Hospital",
                "addr:street": "Maharanipeta",
                "addr:city": "Visakhapatnam",
                phone: "+91 891 256 4891",
                emergency: "yes",
                "healthcare:speciality": "cardiology;general_medicine",
              },
            },
          ],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }) as unknown as typeof fetch;

    const result = await fetchOverpassFacilities({
      lat: 17.6868,
      lng: 83.2185,
      radiusKm: 10,
      fetchImpl: fetchMock,
      endpoints: [
        "https://mirror-1.example/api/interpreter",
        "https://mirror-2.example/api/interpreter",
        "https://mirror-3.example/api/interpreter",
      ],
    });

    expect(calls).toHaveLength(3);
    expect(calls[0]?.accept).toContain("application/json");
    expect(calls[0]?.accept).toContain("*/*");
    expect(result.providerUsed).toBe("https://mirror-3.example/api/interpreter");
    expect(result.providersTried).toHaveLength(3);
    expect(result.facilities).toHaveLength(1);

    const kgh = result.facilities[0]!;
    expect(kgh.name).toBe("King George Hospital");
    expect(kgh.category).toBe("hospital");
    expect(kgh.categories).toContain("emergency");
    expect(kgh.emergencyStatus).toBe("yes");
    expect(kgh.specialties).toEqual(["Cardiology", "General Medicine"]);
    expect(kgh.address).toContain("Visakhapatnam");
    expect(buildTelHref(kgh.phone)).toBe("tel:+918912564891");
  });

  it("treats Overpass HTTP 200 runtime timeout remarks as provider error, not zero results", async () => {
    const fetchMock = vi.fn(async () => {
      return new Response(
        JSON.stringify({
          remark: 'runtime error: Query timed out in "around" at line 4 after 25 seconds.',
          elements: [],
        }),
        { status: 200 },
      );
    }) as unknown as typeof fetch;

    await expect(
      fetchOverpassFacilities({
        lat: 17.385,
        lng: 78.4867,
        radiusKm: 20,
        fetchImpl: fetchMock,
        endpoints: [
          "https://mirror-a.example/api/interpreter",
          "https://mirror-b.example/api/interpreter",
        ],
      }),
    ).rejects.toBeInstanceOf(OverpassQueryError);
  });

  it("distinguishes genuine zero results from API failures", async () => {
    const fetchMock = vi.fn(async () => {
      return new Response(JSON.stringify({ elements: [] }), { status: 200 });
    }) as unknown as typeof fetch;

    const result = await fetchOverpassFacilities({
      lat: 12.9716,
      lng: 77.5946,
      radiusKm: 1,
      fetchImpl: fetchMock,
      endpoints: ["https://mirror-a.example/api/interpreter"],
    });

    expect(result.facilities).toEqual([]);
    expect(result.totalRawElements).toBe(0);
  });

  it("caches responses cleanly and supports caller AbortSignal cancellation without retries", async () => {
    const fetchMock = vi.fn(async () => {
      return new Response(
        JSON.stringify({
          elements: [
            {
              type: "node",
              id: 55,
              lat: 12.972,
              lon: 77.595,
              tags: { amenity: "pharmacy", name: "MedPlus Pharmacy" },
            },
          ],
        }),
        { status: 200 },
      );
    }) as unknown as typeof fetch;

    const first = await fetchOverpassFacilities({
      lat: 12.9716,
      lng: 77.5946,
      radiusKm: 5,
      fetchImpl: fetchMock,
      endpoints: ["https://mirror-a.example/api/interpreter"],
    });
    expect(first.cached).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    const second = await fetchOverpassFacilities({
      lat: 12.9716,
      lng: 77.5946,
      radiusKm: 5,
      fetchImpl: fetchMock,
      endpoints: ["https://mirror-a.example/api/interpreter"],
    });
    expect(second.cached).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    const controller = new AbortController();
    controller.abort();
    await expect(
      fetchOverpassFacilities({
        lat: 17.385,
        lng: 78.4867,
        radiusKm: 5,
        signal: controller.signal,
        fetchImpl: fetchMock,
        endpoints: [
          "https://mirror-a.example/api/interpreter",
          "https://mirror-b.example/api/interpreter",
        ],
      }),
    ).rejects.toMatchObject({ info: { type: "aborted" } });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("deduplicates overlapping same-name OSM nodes and ways while keeping distinct categories", () => {
    const raw = normalizeOverpassElements(
      [
        {
          type: "way",
          id: 200,
          center: { lat: 17.721, lon: 83.312 },
          tags: {
            amenity: "hospital",
            name: "Apollo Hospitals",
            phone: "+91 891 272 7272",
            website: "apollohospitals.com",
            emergency: "yes",
          },
        },
        {
          type: "node",
          id: 201,
          lat: 17.7212,
          lon: 83.3121,
          tags: {
            amenity: "hospital",
            name: "Apollo Hospitals",
          },
        },
        {
          type: "node",
          id: 202,
          lat: 17.7213,
          lon: 83.3122,
          tags: {
            amenity: "pharmacy",
            name: "Apollo Pharmacy",
          },
        },
      ],
      17.72,
      83.31,
    );

    const { facilities, removedCount } = deduplicateFacilities(raw);
    expect(removedCount).toBe(1);
    expect(facilities).toHaveLength(2);
    const hospital = facilities.find((f) => f.category === "hospital")!;
    expect(hospital.phone).toBe("+91 891 272 7272");
    expect(hospital.website).toBe("https://apollohospitals.com/");
  });

  it("formats straight-line distances, directions URLs, and rejects unsafe URLs", () => {
    const dist = haversineDistanceKm(17.6868, 83.2185, 17.7105, 83.3168);
    expect(dist).toBeGreaterThan(9);
    expect(dist).toBeLessThan(12);
    expect(formatStraightLineDistance(0.45)).toBe("450 m (straight-line)");
    expect(formatStraightLineDistance(2.34)).toBe("2.3 km (straight-line)");

    expect(sanitizeWebsiteUrl("javascript:alert(1)")).toBeNull();
    expect(sanitizeWebsiteUrl("https://kims.in")).toBe("https://kims.in/");

    const dirUrl = buildGoogleMapsDirectionsUrl(17.7105, 83.3168, 17.6868, 83.2185);
    expect(dirUrl).toContain("https://www.google.com/maps/dir/?");
    expect(dirUrl).toContain("destination=17.710500%2C83.316800");
    expect(dirUrl).toContain("origin=17.686800%2C83.218500");
  });
});
