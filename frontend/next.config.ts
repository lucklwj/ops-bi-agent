import type { NextConfig } from "next";

const backend = (process.env.BACKEND_URL ?? "http://127.0.0.1:8000").replace(/\/$/, "");
const disableRewrites = process.env.NEXT_DISABLE_REWRITES === "1";
if (process.env.REQUIRE_BACKEND_URL === "1" && !process.env.BACKEND_URL) {
  throw new Error("BACKEND_URL 未配置：生产构建必须注入后端网关，或设置 NEXT_DISABLE_REWRITES=1 由网关分流");
}

const nextConfig: NextConfig = {
  output: "standalone",
  experimental: {
    // Next.js 16 的 /api rewrite 默认只透传前 10MB 请求体，大文件会被截断，
    // 后端随后解析失败并返回 500。上限覆盖后端 50MB 单文件限制并留足余量。
    proxyClientMaxBodySize: 128 * 1024 * 1024,
  },
  // Same-origin proxy keeps the browser on one origin and avoids CORS.
  async rewrites() {
    if (disableRewrites) return [];
    return [{ source: "/api/:path*", destination: `${backend}/api/:path*` }];
  },
};

export default nextConfig;
