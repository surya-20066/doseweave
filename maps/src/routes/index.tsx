import { HealthcareMapsApp } from "@/components/healthcare/HealthcareMapsApp";
import { createFileRoute } from "@tanstack/react-router";

export const Route = createFileRoute("/")({
  head: () => ({
    meta: [
      { title: "DoseWeave Healthcare Maps — Real-Time Hospital & Clinic Locator" },
      {
        name: "description",
        content:
          "Search nearby hospitals, clinics, pharmacies, diagnostic centres, blood banks, and 112 emergency services with real-time OpenStreetMap data.",
      },
    ],
  }),
  component: Index,
});

function Index() {
  return <HealthcareMapsApp mode="standalone" />;
}
