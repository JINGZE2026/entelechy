/**
 * Incremental Server-Sent Events parser.
 * Handles CRLF/LF/CR line endings, multi-line `data:` payloads, `id:` fields,
 * comment/heartbeat lines, and frames split arbitrarily across chunks.
 */
export class SseParser {
  private buffer = "";
  private dataLines: string[] = [];
  private lastEventId: string | null = null;

  feed(chunk: string, onEvent: (data: string, id: string | null) => void): void {
    this.buffer += chunk;
    let idx: number;
    while ((idx = this.buffer.search(/\r\n|\n|\r/)) >= 0) {
      const ch = this.buffer[idx];
      // A trailing CR may be the first half of a CRLF split across chunks.
      if (ch === "\r" && idx === this.buffer.length - 1) break;
      const line = this.buffer.slice(0, idx);
      const sepLen = ch === "\r" && this.buffer[idx + 1] === "\n" ? 2 : 1;
      this.buffer = this.buffer.slice(idx + sepLen);
      this.processLine(line, onEvent);
    }
  }

  flush(onEvent: (data: string, id: string | null) => void): void {
    if (this.buffer.length > 0) {
      this.processLine(this.buffer, onEvent);
      this.buffer = "";
    }
    this.dispatch(onEvent);
  }

  private processLine(line: string, onEvent: (data: string, id: string | null) => void): void {
    if (line === "") {
      this.dispatch(onEvent);
      return;
    }
    if (line.startsWith(":")) return;
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "data") {
      this.dataLines.push(value);
    } else if (field === "id") {
      this.lastEventId = value;
    }
  }

  private dispatch(onEvent: (data: string, id: string | null) => void): void {
    if (this.dataLines.length === 0) return;
    const payload = this.dataLines.join("\n");
    this.dataLines = [];
    if (payload) onEvent(payload, this.lastEventId);
  }
}
