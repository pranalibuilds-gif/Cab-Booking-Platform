export const API_URL = (
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"
).replace(/\/$/, "");

export const WS_URL = (
  process.env.NEXT_PUBLIC_WS_URL ??
  API_URL.replace(/^http/, "ws")
).replace(/\/$/, "");

export const STRIPE_PUBLISHABLE_KEY =
  process.env.NEXT_PUBLIC_STRIPE_PUBLISHABLE_KEY ?? "";
