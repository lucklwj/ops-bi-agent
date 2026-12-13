import { describe, expect, it } from "vitest";
import { safeNextPath } from "@/lib/auth";

describe("safeNextPath", () => {
  it("allows only same-origin absolute paths", () => {
    expect(safeNextPath("/workbench?x=1")).toBe("/workbench?x=1");
    expect(safeNextPath("/login")).toBe("/login");
  });

  it("rejects protocol-relative and encoded redirects", () => {
    expect(safeNextPath("//evil.example")).toBeNull();
    expect(safeNextPath("/\\evil.example")).toBeNull();
    expect(safeNextPath("%2F%2Fevil.example")).toBeNull();
    expect(safeNextPath("https://evil.example")).toBeNull();
    expect(safeNextPath("")).toBeNull();
  });
});
