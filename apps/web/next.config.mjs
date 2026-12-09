const target = process.env.DEVFLOW_INTERNAL_API_URL;
export default {
  poweredByHeader: false,
  async rewrites() {
    if (!target) return [];
    return [
      { source: "/api/:path*", destination: `${target}/api/:path*` },
      { source: "/health", destination: `${target}/health` },
      { source: "/health/:path*", destination: `${target}/health/:path*` },
    ];
  },
};
