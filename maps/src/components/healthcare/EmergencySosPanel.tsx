import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  buildGoogleMapsDirectionsUrl,
  buildTelHref,
  formatStraightLineDistance,
} from "@/lib/healthcare/geo";
import type {
  FacilityFetchError,
  FacilitySearchStatus,
  HealthcareFacility,
  LocationPoint,
} from "@/types/healthcare";
import {
  AlertTriangle,
  ExternalLink,
  Navigation,
  Phone,
  PhoneCall,
  RefreshCw,
  ShieldAlert,
} from "lucide-react";

interface EmergencySosPanelProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  selectedLocation: LocationPoint | null;
  emergencyFacilities: HealthcareFacility[];
  searchStatus: FacilitySearchStatus;
  fetchError: FacilityFetchError | null;
  onRetrySearch: () => void;
  onSelectFacility: (facility: HealthcareFacility) => void;
}

const INDIA_EMERGENCY_NUMBERS = [
  {
    number: "112",
    label: "National Emergency (ERSS India)",
    description: "Unified emergency response for police, fire & medical emergencies across India.",
    primary: true,
  },
  {
    number: "108",
    label: "Emergency Ambulance",
    description: "State emergency medical & ambulance response service (varies by state).",
    primary: false,
  },
  {
    number: "102",
    label: "Maternal & Child Ambulance",
    description: "Emergency transport for pregnant women and infants in India.",
    primary: false,
  },
] as const;

export function EmergencySosPanel({
  open,
  onOpenChange,
  selectedLocation,
  emergencyFacilities,
  searchStatus,
  fetchError,
  onRetrySearch,
  onSelectFacility,
}: EmergencySosPanelProps) {
  const nearestEmergency = emergencyFacilities.slice(0, 8);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] max-w-xl overflow-y-auto border-red-500/30 p-0">
        <DialogHeader className="border-b border-red-500/20 bg-red-500/8 px-5 py-4 text-left dark:bg-red-500/12">
          <div className="flex items-center gap-2 text-red-700 dark:text-red-300">
            <ShieldAlert className="size-5 shrink-0" />
            <DialogTitle className="text-base font-bold sm:text-lg">
              Emergency Assistance &amp; SOS (India)
            </DialogTitle>
          </div>
          <DialogDescription className="text-xs text-muted-foreground sm:text-sm">
            Direct telephone access to India&apos;s national emergency helpline (112) and nearby
            emergency facilities from OpenStreetMap.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 p-5">
          {/* Primary 112 Call Card - always available regardless of map/API state */}
          <div className="rounded-xl border border-red-500/35 bg-red-500/8 p-4 dark:bg-red-500/12">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="space-y-1">
                <div className="flex items-center gap-2">
                  <Badge className="bg-red-600 text-white hover:bg-red-600">SOS · 112</Badge>
                  <span className="font-semibold text-sm text-foreground">
                    {INDIA_EMERGENCY_NUMBERS[0].label}
                  </span>
                </div>
                <p className="text-xs text-muted-foreground">
                  {INDIA_EMERGENCY_NUMBERS[0].description}
                </p>
              </div>
              <Button
                asChild
                size="lg"
                className="shrink-0 bg-red-600 font-semibold text-white hover:bg-red-700"
              >
                <a href="tel:112" aria-label="Call India National Emergency Number 112">
                  <PhoneCall className="size-4" />
                  Call 112 Now
                </a>
              </Button>
            </div>

            <div className="mt-3 grid gap-2 border-t border-red-500/20 pt-3 sm:grid-cols-2">
              {INDIA_EMERGENCY_NUMBERS.slice(1).map((item) => (
                <div
                  key={item.number}
                  className="flex items-center justify-between gap-2 rounded-lg border border-border/70 bg-background/80 px-3 py-2"
                >
                  <div className="min-w-0">
                    <div className="font-medium text-xs text-foreground">{item.label}</div>
                    <div className="truncate text-[11px] text-muted-foreground">
                      Dial {item.number}
                    </div>
                  </div>
                  <Button asChild size="sm" variant="outline" className="h-7 shrink-0 text-xs">
                    <a href={`tel:${item.number}`}>
                      <Phone className="size-3" />
                      {item.number}
                    </a>
                  </Button>
                </div>
              ))}
            </div>
          </div>

          <Alert className="border-amber-500/35 bg-amber-500/8 text-foreground">
            <AlertTriangle className="size-4 text-amber-600 dark:text-amber-400" />
            <AlertTitle className="text-xs font-semibold">Important Medical Notice</AlertTitle>
            <AlertDescription className="text-xs text-muted-foreground">
              DoseWeave Maps does not dispatch ambulances or verify live emergency bed availability.
              In a life-threatening emergency, call <strong>112</strong> directly before travelling.
            </AlertDescription>
          </Alert>

          {/* Nearby Emergency Facilities */}
          <div className="space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <h3 className="font-semibold text-sm text-foreground">
                Nearby Emergency &amp; Hospital Facilities
              </h3>
              {selectedLocation && (
                <span className="truncate max-w-[200px] text-xs text-muted-foreground">
                  Near {selectedLocation.label}
                </span>
              )}
            </div>

            {!selectedLocation ? (
              <div className="rounded-lg border border-dashed border-border p-4 text-center text-xs text-muted-foreground">
                No location selected yet. Close this dialog and detect your current location or
                search a city/PIN code to see nearby emergency hospitals, or call{" "}
                <strong>112</strong> immediately.
              </div>
            ) : searchStatus === "loading" ? (
              <div className="rounded-lg border border-border p-4 text-center text-xs text-muted-foreground">
                Retrieving nearby emergency facilities from OpenStreetMap…
              </div>
            ) : searchStatus === "error" ? (
              <div className="space-y-3 rounded-lg border border-destructive/40 bg-destructive/5 p-4 text-xs">
                <p className="font-medium text-destructive">
                  Live facility lookup failed: {fetchError?.message ?? "Provider unavailable."}
                </p>
                <p className="text-muted-foreground">
                  Emergency dialing (112 / 108) remains active above. You can also retry loading
                  nearby facilities.
                </p>
                <Button type="button" size="sm" variant="outline" onClick={onRetrySearch}>
                  <RefreshCw className="size-3.5" />
                  Retry Nearby Lookup
                </Button>
              </div>
            ) : nearestEmergency.length === 0 ? (
              <div className="rounded-lg border border-border p-4 text-center text-xs text-muted-foreground">
                No emergency facilities or hospitals were returned within the current search radius.
                Try increasing the radius or call <strong>112</strong> directly.
              </div>
            ) : (
              <div className="space-y-2">
                {nearestEmergency.map((facility) => {
                  const telHref = buildTelHref(facility.phone);
                  const directionsUrl = buildGoogleMapsDirectionsUrl(
                    facility.lat,
                    facility.lng,
                    selectedLocation.lat,
                    selectedLocation.lng,
                  );

                  return (
                    <div
                      key={facility.id}
                      className="flex flex-col gap-2 rounded-lg border border-border/80 bg-card p-3 sm:flex-row sm:items-center sm:justify-between"
                    >
                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => {
                              onSelectFacility(facility);
                              onOpenChange(false);
                            }}
                            className="truncate text-left font-medium text-sm text-foreground hover:text-sky-600 hover:underline dark:hover:text-sky-400"
                          >
                            {facility.name}
                          </button>
                          {facility.emergencyStatus === "yes" ? (
                            <Badge
                              variant="outline"
                              className="border-red-500/30 bg-red-500/10 text-[10px] text-red-700 dark:text-red-300"
                            >
                              Emergency Listed
                            </Badge>
                          ) : (
                            <Badge variant="secondary" className="text-[10px]">
                              Hospital (Emergency unverified)
                            </Badge>
                          )}
                        </div>
                        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                          <span className="inline-flex items-center gap-1 font-medium text-foreground/85">
                            <Navigation className="size-3" />
                            {formatStraightLineDistance(facility.distanceKm)}
                          </span>
                          {facility.address && (
                            <span className="truncate max-w-[260px]">{facility.address}</span>
                          )}
                        </div>
                      </div>

                      <div className="flex shrink-0 items-center gap-1.5">
                        {telHref ? (
                          <Button
                            asChild
                            size="sm"
                            variant="outline"
                            className="h-7 px-2.5 text-xs"
                          >
                            <a href={telHref}>
                              <Phone className="size-3" />
                              Call
                            </a>
                          </Button>
                        ) : (
                          <span className="px-1.5 text-[11px] text-muted-foreground">No phone</span>
                        )}
                        <Button
                          asChild
                          size="sm"
                          className="h-7 bg-red-600 px-2.5 text-xs text-white hover:bg-red-700"
                        >
                          <a href={directionsUrl} target="_blank" rel="noopener noreferrer">
                            Directions
                            <ExternalLink className="size-3" />
                          </a>
                        </Button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
