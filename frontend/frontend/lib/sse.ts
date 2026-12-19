// SSE 帧切分与解析（纯函数，便于单测）：
// 后端事件格式是 `data: {json}\n\n`；网络分块可能把一帧拆开，也可能一次给多帧。

export type SseSplit = { frames: string[]; rest: string };

/** 从缓冲区切出所有完整帧（以 \n\n 结尾），返回剩余未完成的部分。 */
export function splitSseFrames(buffer: string): SseSplit {
  const frames: string[] = [];
  let rest = buffer;
  let idx = rest.indexOf("\n\n");
  while (idx >= 0) {
    frames.push(rest.slice(0, idx));
    rest = rest.slice(idx + 2);
    idx = rest.indexOf("\n\n");
  }
  return { frames, rest };
}

/** 解析一帧：取 data: 行并 JSON.parse；没有 data 行或 JSON 不合法时返回 null（忽略该帧）。 */
export function parseSseFrame<T = unknown>(frame: string): T | null {
  const dataLine = frame.split("\n").find((line) => line.startsWith("data:"));
  if (!dataLine) return null;
  try {
    return JSON.parse(dataLine.slice(5).trim()) as T;
  } catch {
    return null;
  }
}
