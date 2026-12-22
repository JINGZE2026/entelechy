import { describe, expect, it } from "vitest";
import { SseParser } from "./sse";

function collect(chunks: string[]) {
  const seen: Array<{ data: string; id: string | null }> = [];
  const parser = new SseParser();
  const onEvent = (data: string, id: string | null) => seen.push({ data, id });
  for (const chunk of chunks) parser.feed(chunk, onEvent);
  parser.flush(onEvent);
  return seen;
}

describe("SseParser", () => {
  it("parses frames split across arbitrary chunks", () => {
    expect(collect(['data: {"a":', '1}\n', '\ndata: {"b":2}\n\n'])).toEqual([
      { data: '{"a":1}', id: null },
      { data: '{"b":2}', id: null },
    ]);
  });

  it("supports CRLF endings and a trailing CR split across chunks", () => {
    expect(collect(["data: one\r", "\n\r", "\ndata: two\r\n\r\n"])).toEqual([
      { data: "one", id: null },
      { data: "two", id: null },
    ]);
  });

  it("joins multi-line data, ignores comments, and records id", () => {
    expect(collect([": keep-alive\nid: 42\ndata: line1\ndata: line2\n\n"])).toEqual([
      { data: "line1\nline2", id: "42" },
    ]);
  });

  it("flushes a trailing frame without a trailing blank line", () => {
    expect(collect(["data: tail"])).toEqual([{ data: "tail", id: null }]);
  });
});
