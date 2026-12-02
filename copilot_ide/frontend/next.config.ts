import type { NextConfig } from "next";

const isStaticExport = process.env.ARCHON_STATIC_EXPORT === "1";

const nextConfig: NextConfig = {
  output: isStaticExport ? "export" : "standalone",
  trailingSlash: isStaticExport,
  images: isStaticExport ? { unoptimized: true } : undefined,
  reactCompiler: true,
  allowedDevOrigins: [
    "localhost",
    "localhost:3000",
    "127.0.0.1",
    "127.0.0.1:3000",
    "127.0.0.1:8420",
    "localhost:8420",
  ],
};

export default nextConfig;
