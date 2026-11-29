import { EmergencySosPanel } from "@/components/healthcare/EmergencySosPanel";
import { FacilityCard } from "@/components/healthcare/FacilityCard";
import { HealthcareMapsApp } from "@/components/healthcare/HealthcareMapsApp";
import type { HealthcareFacility, LocationPoint } from "@/types/healthcare";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const SAMPLE_LOCATION: LocationPoint = {
  lat: 17.6868,
  lng: 83.2185,
  label: "Visakhapatnam, Andhra Pradesh",
  source: "search",
};

const SAMPLE_FACILITY: HealthcareFacility = {
  id: "osm:way/1001",
  osmType: "way",
  osmId: 1001,
  name: "King George Hospital",
  isUnnamed: false,
  category: "hospital",
  categories: ["hospital", "emergency"],
  lat: 17.7105,
  lng: 83.3168,
  distanceKm: 10.7,
  address: "Maharanipeta, Visakhapatnam, 530002",
  city: "Visakhapatnam",
  postcode: "530002",
  phone: "+91 891 256 4891",
  phones: ["+91 891 256 4891"],
  website: "https://kghvisakhapatnam.org/",
  specialties: ["Cardiology", "Emergency Medicine"],
  emergencyStatus: "yes",
  openingHours: "24/7",
  operator: "Government of Andhra Pradesh",
  wheelchair: "yes",
  osmUrl: "https://www.openstreetmap.org/way/1001",
};

const SPARSE_FACILITY: HealthcareFacility = {
  id: "osm:node/2002",
  osmType: "node",
  osmId: 2002,
  name: "Local Medical Clinic",
  isUnnamed: false,
  category: "clinic",
  categories: ["clinic"],
  lat: 17.69,
  lng: 83.22,
  distanceKm: 0.4,
  address: null,
  city: null,
  postcode: null,
  phone: null,
  phones: [],
  website: null,
  specialties: [],
  emergencyStatus: "unknown",
  openingHours: null,
  operator: null,
  wheelchair: null,
  osmUrl: "https://www.openstreetmap.org/node/2002",
};

describe("Healthcare UI accuracy & emergency resilience", () => {
  it("renders genuine facility data, straight-line distance, tel link, and Google Maps directions", () => {
    render(
      <FacilityCard
        facility={SAMPLE_FACILITY}
        selectedLocation={SAMPLE_LOCATION}
        isSelected={false}
        isSaved={false}
        onSelect={vi.fn()}
        onToggleSave={vi.fn()}
      />,
    );

    expect(screen.getByText("King George Hospital")).toBeInTheDocument();
    expect(screen.getByText("11 km (straight-line)")).toBeInTheDocument();
    expect(screen.getByText("Emergency Listed")).toBeInTheDocument();
    expect(screen.getByText("Cardiology")).toBeInTheDocument();

    const telLink = screen.getByRole("link", { name: /Call King George Hospital/i });
    expect(telLink).toHaveAttribute("href", "tel:+918912564891");

    const dirLink = screen.getByRole("link", { name: /Get Google Maps directions/i });
    expect(dirLink).toHaveAttribute(
      "href",
      expect.stringContaining("https://www.google.com/maps/dir/"),
    );
  });

  it("explicitly labels missing provider info instead of fabricating hours or phone numbers", () => {
    render(
      <FacilityCard
        facility={SPARSE_FACILITY}
        selectedLocation={SAMPLE_LOCATION}
        isSelected={false}
        isSaved={false}
        onSelect={vi.fn()}
        onToggleSave={vi.fn()}
      />,
    );

    expect(screen.getByText("Address not listed in OpenStreetMap")).toBeInTheDocument();
    expect(screen.getByText("Hours not listed")).toBeInTheDocument();
    expect(screen.getByText("Phone unavailable")).toBeInTheDocument();
  });

  it("keeps India 112 emergency calling accessible even when Overpass API fails", () => {
    render(
      <EmergencySosPanel
        open={true}
        onOpenChange={vi.fn()}
        selectedLocation={SAMPLE_LOCATION}
        emergencyFacilities={[]}
        searchStatus="error"
        fetchError={{
          type: "http_error",
          statusCode: 502,
          message: "All Overpass mirrors returned 502.",
          providersTried: ["https://overpass-api.de/api/interpreter"],
          retryable: true,
        }}
        onRetrySearch={vi.fn()}
        onSelectFacility={vi.fn()}
      />,
    );

    const call112 = screen.getByRole("link", {
      name: /Call India National Emergency Number 112/i,
    });
    expect(call112).toHaveAttribute("href", "tel:112");
    expect(screen.getByText(/Live facility lookup failed/i)).toBeInTheDocument();
    expect(
      screen.getByText(/does not dispatch ambulances or verify live emergency bed availability/i),
    ).toBeInTheDocument();
  });

  it("does not silently pick an unrelated default location on initial load", () => {
    render(<HealthcareMapsApp mode="standalone" />);
    expect(screen.getByText("Choose a location to find nearby healthcare")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Visakhapatnam" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hyderabad" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Bengaluru" })).toBeInTheDocument();
  });
});
