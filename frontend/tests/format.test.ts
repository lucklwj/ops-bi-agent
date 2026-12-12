import { describe, expect, it } from "vitest";
import { escapeHtml, formatPeriod, formatPeriodFull } from "@/lib/format";
import { markdownCell } from "@/features/workbench/export";

describe("formatPeriod", () => {
  it("formats month periods", () => {
    expect(formatPeriod("2011-12-01 00:00:00", "month", true)).toBe("12月");
    expect(formatPeriod("2011-12-01 00:00:00", "month", false)).toBe("11-12");
  });

  it("keeps day and week granularity", () => {
    expect(formatPeriod("2011-12-09 00:00:00", "day", true)).toBe("12/9");
    expect(formatPeriod("2011-12-09 00:00:00", "week", true)).toBe("12/9");
    expect(formatPeriod("2011-12-09 00:00:00", "day", false)).toBe("11/12/9");
  });

  it("formats quarter and year", () => {
    expect(formatPeriod("2011-11-01 00:00:00", "quarter", true)).toBe("2011 Q4");
    expect(formatPeriod("2011-01-01 00:00:00", "year", true)).toBe("2011");
  });

  it("passes non-date categories through", () => {
    expect(formatPeriod("英国", "month", true)).toBe("英国");
  });
});

describe("formatPeriodFull", () => {
  it("keeps the full date for tooltips", () => {
    expect(formatPeriodFull("2011-12-09 00:00:00", "day")).toBe("2011-12-09");
    expect(formatPeriodFull("2011-12-01 00:00:00", "month")).toBe("2011-12");
    expect(formatPeriodFull("2011-11-01 00:00:00", "quarter")).toBe("2011 Q4");
  });
});

describe("escapeHtml", () => {
  it("escapes chart label injection", () => {
    expect(escapeHtml('<img src=x onerror="alert(1)">')).toBe(
      "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;",
    );
  });
});

describe("markdownCell", () => {
  it("escapes pipes and newlines in export tables", () => {
    expect(markdownCell("a|b\nc")).toBe("a\\|b c");
    expect(markdownCell("x\\y")).toBe("x\\\\y");
    expect(markdownCell(null)).toBe("");
  });
});
