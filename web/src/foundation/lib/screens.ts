// Screen registry: slices register where their screens live, so Today's "needs you" items and
// buttons can open them without the foundation knowing any slice (architecture 8.4).
export interface ScreenTarget {
  caseId?: string | null;
  params?: Record<string, unknown>;
}

type PathBuilder = (target: { caseId: string; params: Record<string, unknown> }) => string;

const screens = new Map<string, PathBuilder>();

export function registerScreen(key: string, path: PathBuilder): void {
  screens.set(key, path);
}

export function hasScreen(key: string): boolean {
  return screens.has(key);
}

/** The address of a registered screen, or null when no slice has registered it yet. */
export function screenPath(key: string, target: ScreenTarget = {}): string | null {
  const build = screens.get(key);
  return build ? build({ caseId: target.caseId ?? "", params: target.params ?? {} }) : null;
}

/** The first of these screens that a slice has registered inside this case (its address starts with `/cases/<id>/`). */
export function firstScreenInCase(keys: string[] | undefined, caseId: string): string | null {
  const inside = `/cases/${caseId}/`;
  for (const key of keys ?? []) {
    const path = screenPath(key, { caseId });
    if (path?.startsWith(inside)) return path;
  }
  return null;
}

/** The server's "carry on" answer for a case (`carry_on` on the case and on Today's cards). */
export interface CarryOn {
  step: string;
  screens: string[];
}

/** Where "Carry on" goes: the first of the step's screens registered inside the case, else null. */
export function carryOnPath(carryOn: CarryOn | null | undefined, caseId: string): string | null {
  return firstScreenInCase(carryOn?.screens, caseId);
}

/** Forget every registered screen. Tests of the shell use it to prove the shell with no slice registered. */
export function resetScreens(): void {
  screens.clear();
}
