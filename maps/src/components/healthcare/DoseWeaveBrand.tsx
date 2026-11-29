import { cn } from "@/lib/utils";
import { useId } from "react";

interface DoseWeaveBrandProps {
  compact?: boolean;
  className?: string;
}

/**
 * Transparent vector DoseWeave monogram that inherits and harmonizes directly with
 * the navbar background in both light and dark modes (zero rectangular PNG box).
 */
export function DoseWeaveMark({ className }: { className?: string }) {
  const uid = useId().replace(/:/g, "");
  const gradMain = `dw-grad-main-${uid}`;
  const gradHighlight = `dw-grad-hi-${uid}`;

  return (
    <svg
      viewBox="0 0 64 64"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      role="img"
      aria-label="DoseWeave logo"
      className={cn("size-8 shrink-0", className)}
    >
      <defs>
        <linearGradient id={gradMain} x1="6" y1="10" x2="58" y2="54" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="currentColor" stopOpacity="0.92" />
          <stop offset="55%" stopColor="currentColor" stopOpacity="0.62" />
          <stop offset="100%" stopColor="currentColor" stopOpacity="0.88" />
        </linearGradient>
        <linearGradient
          id={gradHighlight}
          x1="10"
          y1="14"
          x2="54"
          y2="46"
          gradientUnits="userSpaceOnUse"
        >
          <stop offset="0%" stopColor="#94a3b8" stopOpacity="0.95" />
          <stop offset="50%" stopColor="#e2e8f0" stopOpacity="0.95" />
          <stop offset="100%" stopColor="#64748b" stopOpacity="0.9" />
        </linearGradient>
      </defs>

      {/* Outer beveled DoseWeave D ribbon */}
      <path
        d="M8 14.5H36.5C49.5 14.5 56 20.8 56 30.2C56 36.8 52.4 42.1 45.8 45.8L20.5 53.5L26.2 44.8L41.8 39.8C45.8 38.2 47.8 34.7 47.8 30.4C47.8 25.1 43.9 22 36.2 22H14.5L8 14.5Z"
        fill={`url(#${gradMain})`}
      />
      {/* Left stem & inner cut */}
      <path
        d="M14.5 24.5H27.5L23.5 31.2H20.2V42.4L14.5 51.2V24.5Z"
        fill={`url(#${gradHighlight})`}
      />
      {/* Diagonal metallic weave slash */}
      <path
        d="M27.8 34.8L52.2 21.8C54.6 24.2 55.9 27.1 55.9 30.5L24.2 48.2L27.8 34.8Z"
        fill={`url(#${gradHighlight})`}
        fillOpacity="0.72"
      />
    </svg>
  );
}

export function DoseWeaveBrand({ compact = false, className }: DoseWeaveBrandProps) {
  return (
    <div className={cn("flex items-center gap-2.5", className)}>
      <DoseWeaveMark className="size-8 text-foreground" />
      <div className="min-w-0">
        <div className="flex items-center gap-1.5">
          <span className="truncate font-semibold tracking-tight text-foreground text-sm sm:text-base">
            DoseWeave
          </span>
          <span className="inline-flex items-center rounded-md bg-foreground/10 px-1.5 py-0.5 font-medium text-[10px] tracking-wide text-foreground uppercase">
            Maps
          </span>
        </div>
        {!compact && (
          <p className="truncate text-xs text-muted-foreground">
            Real-time Healthcare Locator · OpenStreetMap
          </p>
        )}
      </div>
    </div>
  );
}
