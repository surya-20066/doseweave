import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import {
  buildGoogleMapsDirectionsUrl,
  buildTelHref,
  CATEGORY_META,
  formatStraightLineDistance,
} from "@/lib/healthcare/geo";
import { cn } from "@/lib/utils";
import type { HealthcareFacility, LocationPoint } from "@/types/healthcare";
import {
  Bookmark,
  Building2,
  Clock,
  ExternalLink,
  Globe,
  MapPin,
  Navigation,
  Phone,
  ShieldAlert,
  Stethoscope,
} from "lucide-react";

interface FacilityDetailSheetProps {
  facility: HealthcareFacility | null;
  selectedLocation: LocationPoint | null;
  isSaved: boolean;
  onClose: () => void;
  onToggleSave: (facility: HealthcareFacility) => void;
}

export function FacilityDetailSheet({
  facility,
  selectedLocation,
  isSaved,
  onClose,
  onToggleSave,
}: FacilityDetailSheetProps) {
  if (!facility) {
    return (
      <Sheet open={false} onOpenChange={(open) => !open && onClose()}>
        <SheetContent side="right" />
      </Sheet>
    );
  }

  const catMeta = CATEGORY_META[facility.category];
  const telHref = buildTelHref(facility.phone);
  const directionsUrl = buildGoogleMapsDirectionsUrl(
    facility.lat,
    facility.lng,
    selectedLocation?.lat,
    selectedLocation?.lng,
  );

  const emergencyLabel =
    facility.emergencyStatus === "yes"
      ? "Emergency services listed in OpenStreetMap"
      : facility.emergencyStatus === "no"
        ? "No emergency department listed in OpenStreetMap"
        : "Emergency availability not specified in OpenStreetMap";

  return (
    <Sheet open={Boolean(facility)} onOpenChange={(open) => !open && onClose()}>
      <SheetContent
        side="right"
        className="flex w-full flex-col gap-0 overflow-y-auto p-0 sm:max-w-md"
      >
        <SheetHeader className="border-b border-border/80 px-5 py-4 text-left">
          <div className="flex flex-wrap items-center gap-1.5 pr-7">
            <Badge
              variant="outline"
              className={cn(
                "text-xs font-medium",
                catMeta.bgClass,
                catMeta.textClass,
                catMeta.borderClass,
              )}
            >
              {catMeta.shortLabel}
            </Badge>
            {facility.emergencyStatus === "yes" && (
              <Badge
                variant="outline"
                className="border-red-500/30 bg-red-500/12 text-xs text-red-700 dark:text-red-300"
              >
                <ShieldAlert className="mr-1 size-3" />
                Emergency Listed
              </Badge>
            )}
          </div>
          <SheetTitle className="pt-1 text-lg leading-snug">{facility.name}</SheetTitle>
          <SheetDescription className="text-xs">
            Source: OpenStreetMap ({facility.osmType}/{facility.osmId})
          </SheetDescription>
        </SheetHeader>

        <div className="flex-1 space-y-5 p-5 text-sm">
          <div className="grid grid-cols-2 gap-2">
            <Button
              asChild
              className="bg-sky-600 text-white hover:bg-sky-700 dark:bg-sky-500 dark:hover:bg-sky-600"
            >
              <a href={directionsUrl} target="_blank" rel="noopener noreferrer">
                <Navigation className="size-4" />
                Google Directions
              </a>
            </Button>

            {telHref ? (
              <Button asChild variant="outline">
                <a href={telHref}>
                  <Phone className="size-4" />
                  Call Facility
                </a>
              </Button>
            ) : (
              <Button type="button" variant="outline" disabled>
                <Phone className="size-4" />
                No Phone Listed
              </Button>
            )}
          </div>

          <Button
            type="button"
            variant="secondary"
            className="w-full"
            onClick={() => onToggleSave(facility)}
          >
            <Bookmark
              className={cn("size-4", isSaved ? "fill-sky-600 text-sky-600 dark:text-sky-400" : "")}
            />
            {isSaved ? "Saved to Your Facilities" : "Save Facility"}
          </Button>

          <dl className="space-y-4 rounded-xl border border-border/80 bg-muted/25 p-4">
            <div className="space-y-1">
              <dt className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <Navigation className="size-3.5" />
                Distance from selected location
              </dt>
              <dd className="font-medium text-foreground">
                {formatStraightLineDistance(facility.distanceKm)}
              </dd>
            </div>

            <div className="space-y-1">
              <dt className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <MapPin className="size-3.5" />
                Address
              </dt>
              <dd className="text-foreground">
                {facility.address ?? "Address not listed in OpenStreetMap"}
              </dd>
            </div>

            <div className="space-y-1">
              <dt className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <Phone className="size-3.5" />
                Contact Number
              </dt>
              <dd className="space-y-1 text-foreground">
                {facility.phones.length > 0 ? (
                  facility.phones.map((phone) => {
                    const href = buildTelHref(phone);
                    return href ? (
                      <div key={phone}>
                        <a href={href} className="text-sky-600 hover:underline dark:text-sky-400">
                          {phone}
                        </a>
                      </div>
                    ) : (
                      <div key={phone}>{phone}</div>
                    );
                  })
                ) : (
                  <span className="text-muted-foreground">Not provided by provider</span>
                )}
              </dd>
            </div>

            <div className="space-y-1">
              <dt className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <Globe className="size-3.5" />
                Website
              </dt>
              <dd>
                {facility.website ? (
                  <a
                    href={facility.website}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 break-all text-sky-600 hover:underline dark:text-sky-400"
                  >
                    {facility.website}
                    <ExternalLink className="size-3.5 shrink-0" />
                  </a>
                ) : (
                  <span className="text-muted-foreground">Not provided by provider</span>
                )}
              </dd>
            </div>

            <div className="space-y-1">
              <dt className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <ShieldAlert className="size-3.5" />
                Emergency Services
              </dt>
              <dd className="text-foreground">{emergencyLabel}</dd>
            </div>

            <div className="space-y-1">
              <dt className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <Clock className="size-3.5" />
                Opening Hours
              </dt>
              <dd className="text-foreground">
                {facility.openingHours ?? "Opening hours not provided by provider"}
              </dd>
            </div>

            <div className="space-y-1">
              <dt className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <Stethoscope className="size-3.5" />
                Available Specialties
              </dt>
              <dd>
                {facility.specialties.length > 0 ? (
                  <div className="flex flex-wrap gap-1.5 pt-1">
                    {facility.specialties.map((spec) => (
                      <Badge key={spec} variant="secondary" className="text-xs font-normal">
                        {spec}
                      </Badge>
                    ))}
                  </div>
                ) : (
                  <span className="text-muted-foreground">
                    Specialties not specified in OpenStreetMap
                  </span>
                )}
              </dd>
            </div>

            {facility.operator && (
              <div className="space-y-1">
                <dt className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                  <Building2 className="size-3.5" />
                  Operator
                </dt>
                <dd className="text-foreground">{facility.operator}</dd>
              </div>
            )}
          </dl>

          <div className="flex items-center justify-between rounded-lg border border-border/70 px-3 py-2 text-xs text-muted-foreground">
            <span>
              Coordinates: {facility.lat.toFixed(5)}, {facility.lng.toFixed(5)}
            </span>
            <a
              href={facility.osmUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 font-medium text-foreground hover:underline"
            >
              OpenStreetMap
              <ExternalLink className="size-3" />
            </a>
          </div>
        </div>
      </SheetContent>
    </Sheet>
  );
}
