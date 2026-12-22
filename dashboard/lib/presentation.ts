/** Limit display text, not machine-readable evidence or backend search. */
export const DISPLAY_TEXT_LIMIT = 1024;
export function displayText(value: string): string {
  return value.length > DISPLAY_TEXT_LIMIT ? value.slice(0, DISPLAY_TEXT_LIMIT) + "… [truncated]" : value;
}
