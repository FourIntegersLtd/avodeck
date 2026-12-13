// Saving a file the API sent and reading a chosen file's bytes: one copy for every screen.

const REVOKE_AFTER_MS = 40_000;

/** Saves a file the API sent (never a direct storage link, rule 4). Does nothing where the browser has no object addresses. */
export function saveBlob(blob: Blob, name: string): void {
  if (typeof URL.createObjectURL !== "function") return;
  const href = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = href;
  link.download = name;
  document.body.appendChild(link);
  try {
    link.click();
  } catch {
    // jsdom has no navigation; the browser saves the file
  }
  link.remove();
  // Let the browser start the save before the address goes (revoking at once can cancel it).
  setTimeout(() => URL.revokeObjectURL(href), REVOKE_AFTER_MS); // clock, not data: frees a downloaded file
}

/** A file's bytes (older test browsers have no `Blob.arrayBuffer`). */
export async function bytesOf(file: Blob): Promise<ArrayBuffer> {
  if (typeof file.arrayBuffer === "function") return file.arrayBuffer();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as ArrayBuffer);
    reader.onerror = () => reject(reader.error);
    reader.readAsArrayBuffer(file);
  });
}

/** A file's bytes in base64, without a `data:` prefix. */
export async function base64Of(file: Blob): Promise<string> {
  const bytes = new Uint8Array(await bytesOf(file));
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(binary);
}
