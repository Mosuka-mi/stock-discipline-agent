import { describe, expect, it } from "vitest";
import {
  DEMO_PREFLIGHT_PRESETS,
  buildDemoReviewMarkdown,
  DEMO_CHECKUP_TRADES,
  evaluateDemoTrade,
} from "./demo-engine";

describe("demo-engine deterministic rules", () => {
  it("gives identical score for identical inputs and improves score when position slider drops", () => {
    const preset = DEMO_PREFLIGHT_PRESETS[0].input; // 30% position, chase_day_surge + chase_top + far_above_ma20 + over_position
    const highPos = evaluateDemoTrade(preset);
    const highPosAgain = evaluateDemoTrade(preset);
    expect(highPos).toEqual(highPosAgain);
    expect(highPos.score).toBe(45); // chase capped at 30 + position 25 = 55 penalty => 45
    expect(highPos.verdict).toBe("violation");

    const lowerPos = evaluateDemoTrade({ ...preset, positionPctAfter: 18 });
    expect(lowerPos.score).toBe(70); // chase capped at 30, position 0 => 70
    expect(lowerPos.verdict).toBe("risky");
    expect(lowerPos.nearMisses.some((n) => n.rule === "over_position")).toBe(true);
  });

  it("scores disciplined pullback trade as 100 ok", () => {
    const res = evaluateDemoTrade(DEMO_PREFLIGHT_PRESETS[1].input);
    expect(res.score).toBe(100);
    expect(res.verdict).toBe("ok");
    expect(res.hits).toHaveLength(0);
  });

  it("enforces violation guard even if score is >= 85", () => {
    const res = evaluateDemoTrade({
      ...DEMO_PREFLIGHT_PRESETS[1].input,
      dayChangePct: 6.2, // only 1 violation (-10 => score 90, but has violation => risky not ok)
    });
    expect(res.score).toBe(90);
    expect(res.verdict).toBe("risky");
  });

  it("builds verifiable markdown review card with policy and chain hashes", () => {
    const md = buildDemoReviewMarkdown(DEMO_CHECKUP_TRADES[8]);
    expect(md).toContain("贵州茅台");
    expect(md).toContain("VERIFIED");
    expect(md).toContain("sha256:");
  });
});
