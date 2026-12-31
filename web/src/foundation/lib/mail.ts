// The expert's own email program. Avodeck sends none of these words itself.
export const mail = {
  /** Opens a `mailto:` link (kept on an object so tests can watch it instead of leaving the page). */
  open(href: string): void {
    window.location.assign(href);
  },
};

export function mailtoLink(to: (string | null | undefined)[], subject: string, body: string): string {
  return `mailto:${to.filter(Boolean).join(",")}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
}
