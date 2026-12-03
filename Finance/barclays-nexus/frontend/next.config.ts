import type { NextConfig } from "next";

// The browser talks only to this origin; /api and /health are proxied to the FastAPI backend so the
// httpOnly session cookie and CSRF cookie are first-party. NEXUS_API_URL is read when this config loads:
// at `next dev` start-up, or at `next build` for production (the rewrite is then fixed in the build output,
// which is why the Dockerfile takes it as a build argument).
const api = process.env.NEXUS_API_URL ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${api}/api/:path*` },
      { source: "/health/:path*", destination: `${api}/health/:path*` },
    ];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "no-referrer" },
        ],
      },
    ];
  },
};

export default nextConfig;
