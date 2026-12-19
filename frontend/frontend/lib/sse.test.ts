import { describe, expect, it } from "vitest";
import { parseSseFrame, splitSseFrames } from "./sse";

describe("splitSseFrames", () => {
  it("splits multiple complete frames and keeps the leftover", () => {
    const { frames, rest } = splitSseFrames(
      'data: {"type":"delta","content":"a"}\n\ndata: {"type":"done"}\n\ndata: {"type"',
    );
    expect(frames).toEqual(['data: {"type":"delta","content":"a"}', 'data: {"type":"done"}']);
    expect(rest).toBe('data: {"type"');
  });

  it("keeps an incomplete frame in the buffer across chunks", () => {
    const first = splitSseFrames('data: {"type":"del');
    expect(first.frames).toEqual([]);
    expect(first.rest).toBe('data: {"type":"del');
    const second = splitSseFrames(first.rest + 'ta","content":"你好"}\n\n');
    expect(second.frames).toHaveLength(1);
    expect(second.rest).toBe("");
  });

  it("returns empty result for empty input", () => {
    expect(splitSseFrames("")).toEqual({ frames: [], rest: "" });
  });
});

describe("parseSseFrame", () => {
  it("parses the data line", () => {
    expect(parseSseFrame('data: {"type":"delta","content":"hi"}')).toEqual({
      type: "delta",
      content: "hi",
    });
  });

  it("ignores frames without data line and invalid JSON", () => {
    expect(parseSseFrame(": keep-alive")).toBeNull();
    expect(parseSseFrame("data: not-json")).toBeNull();
    expect(parseSseFrame("data: ")).toBeNull();
  });
});
