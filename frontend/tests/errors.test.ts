import { describe, expect, it } from "vitest";
import { AppError, errorFromResponse, normalizeError } from "@/lib/api/errors";

function jsonResponse(body: unknown, status: number): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("errorFromResponse", () => {
  it("keeps backend code and message from the shared envelope", async () => {
    const error = await errorFromResponse(jsonResponse({ error: { code: "NOT_FOUND", message: "会话不存在" } }, 404));
    expect(error.code).toBe("NOT_FOUND");
    expect(error.userMessage).toBe("会话不存在");
    expect(error.retryable).toBe(false);
    expect(error.status).toBe(404);
  });

  it("marks 5xx as retryable", async () => {
    const error = await errorFromResponse(jsonResponse({ error: { code: "INTERNAL", message: "服务内部错误" } }, 500));
    expect(error.retryable).toBe(true);
  });

  it("falls back to status text when the body is not JSON", async () => {
    const error = await errorFromResponse(new Response("oops", { status: 422 }));
    expect(error.code).toBe("HTTP_422");
    expect(error.userMessage).toContain("参数校验");
  });
});

describe("normalizeError", () => {
  it("returns the same AppError unchanged", () => {
    const original = new AppError({ code: "X", message: "m" });
    expect(normalizeError(original)).toBe(original);
  });

  it("maps AbortError to a non-retryable stop message", () => {
    const error = normalizeError(new DOMException("aborted", "AbortError"));
    expect(error.code).toBe("ABORTED");
    expect(error.userMessage).toBe("已停止等待");
    expect(error.retryable).toBe(false);
  });

  it("maps network failures to a retryable message", () => {
    const error = normalizeError(new TypeError("Failed to fetch"));
    expect(error.code).toBe("NETWORK");
    expect(error.retryable).toBe(true);
  });
});
