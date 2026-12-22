/** Contextual logging for recoverable / expected failures instead of silent catches. */
export function logIgnored(scope: string, error: unknown): void {
  if (typeof console === "undefined") return;
  console.debug(`[entelechy] ignored error (${scope})`, error);
}
