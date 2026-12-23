/** P2-10: bounded rendering window for long chat transcripts. */
export function windowTurns<T>(turns: T[], limit: number): { visible: T[]; hidden: number } {
  const size = Math.max(1, Math.floor(limit || 1));
  if (turns.length <= size) return { visible: turns, hidden: 0 };
  return { visible: turns.slice(turns.length - size), hidden: turns.length - size };
}
