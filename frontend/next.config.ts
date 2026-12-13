import type { NextConfig } from "next";

const backend = (process.env.BACKEND_URL ?? "http://127.0.0.1:8000").replace(/\/$/, "");
const disableRewrites = process.env.NEXT_DISABLE_REWRITES === "1";
if (process.env.REQUIRE_BACKEND_URL === "1" && !process.env.BACKEND_URL) {
  throw new Error("BACKEND_URL 未配置：生产构建必须注入后端网关，或设置 NEXT_DISABLE_REWRITES=1 由网关分流");
}

const nextConfig: NextConfig = {
  output: "standalone",
  // Same-origin proxy keeps the browser on one origin and avoids CORS.
  async rewrites() {
    if (disableRewrites) return [];
    return [{ source: "/api/:path*", destination: `${backend}/api/:path*` }];
  },
};

export default nextConfig;
