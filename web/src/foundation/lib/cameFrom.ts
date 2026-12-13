// The screen a person was on before this one, for a staff bug report. Paths only, held in memory.
let current = "";
let before = "";
const NOT_A_SCREEN = ["/", "/sign-in"];

/** Called by the app on every move. */
export function notePath(path: string) {
  if (path === current) return;
  before = current;
  current = path;
}

/** The path they came to `here` from, or "" when there is none (a console opened directly). */
export function cameFrom(here: string): string {
  const path = current === here ? before : current;
  return NOT_A_SCREEN.includes(path) ? "" : path;
}
