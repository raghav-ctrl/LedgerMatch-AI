import type { NextConfig } from "next";

const staticExport = process.env.LEDGERMATCH_STATIC_EXPORT === "1";

const nextConfig: NextConfig = {
  ...(staticExport ? { output: "export" as const } : {}),
  cacheComponents: !staticExport,
  partialPrefetching: !staticExport,
  env: {
    NEXT_PUBLIC_CLOUD_MODE: String(staticExport),
  },
  turbopack: {
    root: process.cwd(),
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
