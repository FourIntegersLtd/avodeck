import type { ReactNode } from "react";

/** The bar that holds a screen's main button, fixed to the bottom so it is never scrolled away. */
export function BottomBar({ children }: { children: ReactNode }) {
  return <div className="av-bottom-bar">{children}</div>;
}
