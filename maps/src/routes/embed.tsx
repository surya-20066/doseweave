import { HealthcareMapsApp } from "@/components/healthcare/HealthcareMapsApp";
import { parseEmbedQueryParams } from "@/lib/healthcare/embed-bridge";
import type { EmbedPreferences } from "@/types/healthcare";
import { createFileRoute } from "@tanstack/react-router";
import { useMemo } from "react";

interface EmbedRouteSearch {
  lat?: string;
  lng?: string;
  label?: string;
  locationLabel?: string;
  category?: string;
  specialty?: string;
  radius?: string;
  radiusKm?: string;
  theme?: string;
  q?: string;
  query?: string;
  compact?: string;
  parentOrigin?: string;
}

export const Route = createFileRoute("/embed")({
  validateSearch: (search: Record<string, unknown>): EmbedRouteSearch => {
    const out: EmbedRouteSearch = {};
    const keys: (keyof EmbedRouteSearch)[] = [
      "lat",
      "lng",
      "label",
      "locationLabel",
      "category",
      "specialty",
      "radius",
      "radiusKm",
      "theme",
      "q",
      "query",
      "compact",
      "parentOrigin",
    ];
    for (const key of keys) {
      const val = search[key];
      if (typeof val === "string" || typeof val === "number") {
        out[key] = String(val);
      }
    }
    return out;
  },
  head: () => ({
    meta: [
      { title: "DoseWeave Healthcare Maps (Embedded)" },
      {
        name: "description",
        content: "Embedded DoseWeave Healthcare Maps view for Streamlit and iframe integrations.",
      },
      { name: "robots", content: "noindex, nofollow" },
    ],
  }),
  component: EmbedPage,
});

function EmbedPage() {
  const search = Route.useSearch();

  const parsed = useMemo(() => {
    const queryStr = new URLSearchParams(
      Object.entries(search).filter((entry): entry is [string, string] => Boolean(entry[1])),
    ).toString();
    return parseEmbedQueryParams(queryStr);
  }, [search]);

  const initialPreferences: EmbedPreferences = parsed.preferences;

  return (
    <HealthcareMapsApp
      mode="embed"
      initialPreferences={initialPreferences}
      parentOriginParam={parsed.parentOriginParam}
      compactEmbed={parsed.compact}
    />
  );
}
