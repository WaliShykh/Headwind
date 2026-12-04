// Forwards Open-Meteo forecast requests from a Cloudflare egress IP.
// Render's shared outbound IPs are rate-limited by Open-Meteo's per-IP free
// quota before Headwind makes a call; point OPEN_METEO_URL here instead.
// Only GET /v1/forecast is forwarded, to a fixed host, so this is not an open proxy.
const UPSTREAM = "https://api.open-meteo.com";

export default {
  async fetch(request) {
    const url = new URL(request.url);
    if (request.method !== "GET" || url.pathname !== "/v1/forecast") {
      return new Response("Not found", { status: 404 });
    }
    const upstream = await fetch(`${UPSTREAM}/v1/forecast${url.search}`, {
      headers: { accept: "application/json" },
    });
    return new Response(upstream.body, {
      status: upstream.status,
      headers: { "content-type": upstream.headers.get("content-type") ?? "application/json" },
    });
  },
};
