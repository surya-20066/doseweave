import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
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
  Clock,
  ExternalLink,
  Globe,
  MapPin,
  Navigation,
  Phone,
  ShieldAlert,
  Stethoscope,
} from "lucide-react";

interface FacilityCardProps {
  facility: HealthcareFacility;
  selectedLocation: LocationPoint | null;
  isSelected: boolean;
  isSaved: boolean;
  onSelect: (facility: HealthcareFacility) => void;
  onToggleSave: (facility: HealthcareFacility) => void;
  onHover?: (facilityId: string | null) => void;
}

export function FacilityCard({
  facility,
  selectedLocation,
  isSelected,
  isSaved,
  onSelect,
  onToggleSave,
  onHover,
}: FacilityCardProps) {
  const catMeta = CATEGORY_META[facility.category];
  const telHref = buildTelHref(facility.phone);
  const directionsUrl = buildGoogleMapsDirectionsUrl(
    facility.lat,
    facility.lng,
    selectedLocation?.lat,
    selectedLocation?.lng,
  );

  return (
    <Card
      id={`facility-card-${facility.id}`}
      role="button"
      tabIndex={0}
      aria-pressed={isSelected}
      onClick={() => onSelect(facility)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelect(facility);
        }
      }}
      onMouseEnter={() => onHover?.(facility.id)}
      onMouseLeave={() => onHover?.(null)}
      className={cn(
        "group cursor-pointer border transition-all duration-150 hover:shadow-md focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring",
        isSelected
          ? "border-sky-500 bg-sky-500/[0.04] ring-1 ring-sky-500/40 dark:border-white/75 dark:bg-white/[0.05] dark:ring-white/30"
          : "border-border/80 bg-card hover:border-border",
      )}
    >
      <CardContent className="space-y-2.5 p-3.5 sm:p-4">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge
                variant="outline"
                className={cn(
                  "text-[11px] font-medium",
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
                  className="border-red-500/30 bg-red-500/12 text-[11px] font-medium text-red-700 dark:bg-red-400/15 dark:text-red-300"
                >
                  <ShieldAlert className="mr-1 size-3" />
                  Emergency Listed
                </Badge>
              )}
            </div>

            <h3 className="line-clamp-2 font-semibold leading-snug text-foreground text-sm sm:text-[15px]">
              {facility.name}
            </h3>
          </div>

          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="size-8 shrink-0 rounded-lg text-muted-foreground hover:text-foreground"
            aria-label={isSaved ? `Remove ${facility.name} from saved` : `Save ${facility.name}`}
            aria-pressed={isSaved}
            onClick={(e) => {
              e.stopPropagation();
              onToggleSave(facility);
            }}
          >
            <Bookmark
              className={cn(
                "size-4 transition-colors",
                isSaved ? "fill-sky-600 text-sky-600 dark:fill-sky-400 dark:text-sky-400" : "",
              )}
            />
          </Button>
        </div>

        <div className="space-y-1.5 text-xs text-muted-foreground">
          <div className="flex items-start gap-2">
            <MapPin className="mt-0.5 size-3.5 shrink-0 text-sky-600 dark:text-sky-400" />
            <span className="line-clamp-2">
              {facility.address ?? "Address not listed in OpenStreetMap"}
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="inline-flex items-center gap-1 font-medium text-foreground/90">
              <Navigation className="size-3 text-teal-600 dark:text-teal-400" />
              {formatStraightLineDistance(facility.distanceKm)}
            </span>

            {facility.openingHours ? (
              <span className="inline-flex items-center gap-1 truncate max-w-[220px]">
                <Clock className="size-3 shrink-0" />
                <span className="truncate">{facility.openingHours}</span>
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 text-muted-foreground/80">
                <Clock className="size-3 shrink-0" />
                Hours not listed
              </span>
            )}
          </div>

          {facility.specialties.length > 0 && (
            <div className="flex items-start gap-1.5 pt-0.5">
              <Stethoscope className="mt-0.5 size-3.5 shrink-0 text-violet-600 dark:text-violet-400" />
              <div className="flex flex-wrap gap-1">
                {facility.specialties.slice(0, 3).map((spec) => (
                  <span
                    key={spec}
                    className="rounded bg-muted px-1.5 py-0.5 text-[11px] text-foreground/85"
                  >
                    {spec}
                  </span>
                ))}
                {facility.specialties.length > 3 && (
                  <span className="rounded bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">
                    +{facility.specialties.length - 3} more
                  </span>
                )}
              </div>
            </div>
          )}
        </div>

        <div
          className="flex flex-wrap items-center gap-2 border-t border-border/60 pt-2.5"
          onClick={(e) => e.stopPropagation()}
        >
          {telHref ? (
            <Button asChild size="sm" variant="outline" className="h-7 px-2.5 text-xs">
              <a href={telHref} aria-label={`Call ${facility.name} at ${facility.phone}`}>
                <Phone className="size-3" />
                Call
              </a>
            </Button>
          ) : (
            <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
              <Phone className="size-3" />
              Phone unavailable
            </span>
          )}

          {facility.website && (
            <Button asChild size="sm" variant="outline" className="h-7 px-2.5 text-xs">
              <a
                href={facility.website}
                target="_blank"
                rel="noopener noreferrer"
                aria-label={`Visit website for ${facility.name}`}
              >
                <Globe className="size-3" />
                Website
              </a>
            </Button>
          )}

          <Button
            asChild
            size="sm"
            variant="default"
            className="ml-auto h-7 bg-sky-600 px-2.5 text-xs text-white hover:bg-sky-700 dark:bg-sky-500 dark:hover:bg-sky-600"
          >
            <a
              href={directionsUrl}
              target="_blank"
              rel="noopener noreferrer"
              aria-label={`Get Google Maps directions to ${facility.name}`}
            >
              Directions
              <ExternalLink className="size-3" />
            </a>
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}
