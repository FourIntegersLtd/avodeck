// Small 20px line icons for the reader toolbar, drawn in the current text colour (the foundation has no
// icon set yet; a shared one can replace this file later).
import type { ReactNode } from "react";

function Icon({ children, size = 20 }: { children: ReactNode; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      {children}
    </svg>
  );
}

export const TurnIcon = () => (
  <Icon>
    <path d="M21 12a9 9 0 1 1-3-6.7" />
    <path d="M21 3v6h-6" />
  </Icon>
);
export const ClipIcon = () => (
  <Icon>
    <path d="M6 3v13a2 2 0 0 0 2 2h13" />
    <path d="M3 6h13a2 2 0 0 1 2 2v13" />
  </Icon>
);
export const FindIcon = () => (
  <Icon>
    <circle cx="11" cy="11" r="6" />
    <path d="M20 20l-4.5-4.5" />
  </Icon>
);
export const ViewIcon = () => (
  <Icon>
    <path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z" />
    <circle cx="12" cy="12" r="3" />
  </Icon>
);
export const FullScreenIcon = ({ leave }: { leave?: boolean }) => (
  <Icon>
    <path d={leave ? "M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5" : "M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"} />
  </Icon>
);
export const ChevronIcon = ({ dir }: { dir: "left" | "right" | "down" | "up" }) => (
  <Icon>
    <path d={{ left: "M15 6l-6 6 6 6", right: "M9 6l6 6-6 6", down: "M6 9l6 6 6-6", up: "M6 15l6-6 6 6" }[dir]} />
  </Icon>
);
export const TickIcon = () => (
  <Icon>
    <path d="M5 12.5l4.5 4.5L19 7" />
  </Icon>
);
export const CloseIcon = () => (
  <Icon size={16}>
    <path d="M6 6l12 12M18 6L6 18" />
  </Icon>
);
export const EyeIcon = () => (
  <Icon size={32}>
    <path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z" />
    <circle cx="12" cy="12" r="3" />
  </Icon>
);
export const PencilIcon = () => (
  <Icon size={18}>
    <path d="M4 20l4-1 11-11-3-3L5 16l-1 4z" />
  </Icon>
);
export const DotsIcon = () => (
  <Icon>
    <circle cx="5" cy="12" r="1.2" />
    <circle cx="12" cy="12" r="1.2" />
    <circle cx="19" cy="12" r="1.2" />
  </Icon>
);
export const SlidersIcon = () => (
  <Icon>
    <path d="M4 7h10M18 7h2M4 17h2M10 17h10" />
    <circle cx="16" cy="7" r="2" />
    <circle cx="8" cy="17" r="2" />
  </Icon>
);

export const SidebarIcon = () => (
  <Icon>
    <rect x="3" y="4" width="18" height="16" rx="2" />
    <path d="M9 4v16" />
  </Icon>
);
export const TurnLeftIcon = () => (
  <Icon>
    <path d="M3 12a9 9 0 1 0 3-6.7" />
    <path d="M3 3v6h6" />
  </Icon>
);
export const UpsideDownIcon = () => (
  <Icon>
    <path d="M8 20V4M4 8l4-4 4 4M16 4v16M12 16l4 4 4-4" />
  </Icon>
);
export const UndoIcon = () => (
  <Icon>
    <path d="M9 14L4 9l5-5" />
    <path d="M4 9h10a6 6 0 0 1 0 12h-4" />
  </Icon>
);
export const FitWidthIcon = () => (
  <Icon>
    <path d="M3 4v16M21 4v16M7 12h10M10 9l-3 3 3 3M14 9l3 3-3 3" />
  </Icon>
);
export const WholePageIcon = () => (
  <Icon>
    <rect x="6" y="3" width="12" height="18" rx="1" />
    <path d="M9 8h6M9 12h6M9 16h4" />
  </Icon>
);
export const TwoPagesIcon = () => (
  <Icon>
    <rect x="3" y="4" width="8" height="16" rx="1" />
    <rect x="13" y="4" width="8" height="16" rx="1" />
  </Icon>
);
export const ClearerCopyIcon = () => (
  <Icon>
    <rect x="4" y="3" width="12" height="16" rx="1" />
    <path d="M18 14v7M14.5 17.5h7" />
  </Icon>
);
export const NotPatientIcon = () => (
  <Icon>
    <circle cx="10" cy="8" r="4" />
    <path d="M3 20a7 7 0 0 1 11-5M16 15l5 5M21 15l-5 5" />
  </Icon>
);
export const KeyboardIcon = () => (
  <Icon>
    <rect x="2" y="6" width="20" height="12" rx="2" />
    <path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M8 14h8" />
  </Icon>
);
