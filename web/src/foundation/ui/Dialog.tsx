import * as RadixDialog from "@radix-ui/react-dialog";
import { useRef, useState, type ReactNode } from "react";

export interface DialogProps {
  title: string;
  onClose: () => void;
  children: ReactNode;
  /** An extra class on the box, for a wider or animated look. */
  className?: string;
  /** For something shown only once (backup codes): a click outside does nothing. */
  stayOpen?: boolean;
}

/**
 * A modal box on the Radix dialog primitive: focus moves in and is trapped, Escape closes it,
 * the page behind is hidden from assistive technology and cannot scroll, and focus returns afterwards.
 * A click on the backdrop closes it too, unless something has been typed in it (it would be lost) or `stayOpen`.
 */
export function Dialog({ title, onClose, children, className, stayOpen }: DialogProps) {
  const typed = useRef(false);
  // Radix returns focus only to its own trigger; callers mount this on demand, so remember who had focus.
  const [before] = useState(() => document.activeElement as HTMLElement | null);
  return (
    <RadixDialog.Root open onOpenChange={(open) => !open && onClose()}>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className="av-dialog-backdrop">
          <RadixDialog.Content
            aria-modal="true"
            onCloseAutoFocus={(e) => {
              e.preventDefault();
              before?.focus();
            }}
            className={className ? `av-dialog ${className}` : "av-dialog"}
            aria-describedby={undefined}
            onInput={() => {
              typed.current = true;
            }}
            onInteractOutside={(e) => {
              if (stayOpen || typed.current) e.preventDefault();
            }}
          >
            <RadixDialog.Title asChild>
              <h2>{title}</h2>
            </RadixDialog.Title>
            {children}
          </RadixDialog.Content>
        </RadixDialog.Overlay>
      </RadixDialog.Portal>
    </RadixDialog.Root>
  );
}
