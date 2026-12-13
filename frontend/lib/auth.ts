/** Only allow same-origin absolute paths; reject //evil.com and protocol-relative forms. */
export function safeNextPath(value: string | null | undefined): string | null {
  if (!value) return null;
  let decoded: string;
  try {
    decoded = decodeURIComponent(value);
  } catch {
    return null;
  }
  if (!decoded.startsWith("/") || decoded.startsWith("//") || decoded.startsWith("/\\")) {
    return null;
  }
  if (decoded.includes("\r") || decoded.includes("\n")) return null;
  return decoded;
}
