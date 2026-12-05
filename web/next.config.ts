import type { NextConfig } from "next";

// The browser talks only to this Next server; /api/* is proxied to the
// FastAPI backend on loopback, so the API needs no CORS.
const API_URL = process.env.CLIPSTUDIO_API_URL ?? "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  devIndicators: false,
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_URL}/:path*` }];
  },
};

export default nextConfig;
