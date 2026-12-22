import { API_URL } from "@/lib/config";
import type {
  Coordinate,
  DriverProfile,
  PaymentSummary,
  Ride,
  RideBooking,
  RideEstimate,
  Review,
  TokenPair,
  User,
  UserRole,
} from "@/lib/types";

const TOKEN_KEY = "cab-booking.tokens";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

function readTokens(): TokenPair | null {
  if (typeof window === "undefined") return null;
  const raw = window.localStorage.getItem(TOKEN_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as TokenPair;
  } catch {
    window.localStorage.removeItem(TOKEN_KEY);
    return null;
  }
}

export function getAccessToken(): string | null {
  return readTokens()?.access_token ?? null;
}

export function saveTokens(tokens: TokenPair): void {
  window.localStorage.setItem(TOKEN_KEY, JSON.stringify(tokens));
}

export function clearTokens(): void {
  if (typeof window !== "undefined") {
    window.localStorage.removeItem(TOKEN_KEY);
  }
}

let refreshPromise: Promise<TokenPair | null> | null = null;

async function refreshTokens(): Promise<TokenPair | null> {
  const current = readTokens();
  if (!current?.refresh_token) return null;
  if (!refreshPromise) {
    refreshPromise = fetch(`${API_URL}/api/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: current.refresh_token }),
    })
      .then(async (response) => {
        if (!response.ok) return null;
        const tokens = (await response.json()) as TokenPair;
        saveTokens(tokens);
        return tokens;
      })
      .catch(() => null)
      .finally(() => {
        refreshPromise = null;
      });
  }
  return refreshPromise;
}

type RequestOptions = RequestInit & { auth?: boolean; retryAuth?: boolean };

async function request<T>(
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const { auth = true, retryAuth = true, ...init } = options;
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const tokens = readTokens();
  if (auth && tokens?.access_token) {
    headers.set("Authorization", `Bearer ${tokens.access_token}`);
  }
  const response = await fetch(`${API_URL}${path}`, {
    ...init,
    headers,
    cache: "no-store",
  });

  if (
    response.status === 401 &&
    auth &&
    retryAuth &&
    !["/api/auth/login", "/api/auth/register", "/api/auth/refresh"].includes(path)
  ) {
    const refreshed = await refreshTokens();
    if (refreshed) {
      return request<T>(path, { ...options, retryAuth: false });
    }
    clearTokens();
    if (typeof window !== "undefined") {
      window.dispatchEvent(new Event("auth:expired"));
    }
  }
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
      else if (Array.isArray(body.detail)) {
        detail = body.detail
          .map((item) =>
            typeof item === "object" && item !== null && "msg" in item
              ? String(item.msg)
              : String(item),
          )
          .join(", ");
      }
    } catch {
      detail = response.statusText || detail;
    }
    throw new ApiError(detail, response.status);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

const jsonBody = (body: unknown) => JSON.stringify(body);

export const api = {
  async login(email: string, password: string): Promise<TokenPair> {
    const tokens = await request<TokenPair>("/api/auth/login", {
      method: "POST",
      body: jsonBody({ email, password }),
      auth: false,
    });
    saveTokens(tokens);
    return tokens;
  },
  register(input: {
    email: string;
    password: string;
    full_name: string;
    phone: string;
    role: UserRole;
  }): Promise<User> {
    return request<User>("/api/auth/register", {
      method: "POST",
      body: jsonBody(input),
      auth: false,
    });
  },
  me: () => request<User>("/api/auth/me"),
  logout: clearTokens,
  estimate: (pickup: Coordinate, dropoff: Coordinate) =>
    request<RideEstimate>("/api/rides/estimate", {
      method: "POST",
      body: jsonBody({ pickup, dropoff }),
    }),
  bookRide: (input: {
    pickup: Coordinate;
    pickup_address: string;
    dropoff: Coordinate;
    dropoff_address: string;
  }) =>
    request<RideBooking>("/api/rides", {
      method: "POST",
      body: jsonBody(input),
    }),
  activeRide: () => request<Ride>("/api/rides/active"),
  rideHistory: () => request<Ride[]>("/api/rides/history?limit=100"),
  rideAction: (rideId: string, action: "accept" | "arrive" | "start" | "complete") =>
    request<Ride>(`/api/rides/${rideId}/${action}`, { method: "POST" }),
  cancelRide: (rideId: string, reason: string) =>
    request<Ride>(`/api/rides/${rideId}/cancel`, {
      method: "POST",
      body: jsonBody({ reason }),
    }),
  payment: (rideId: string) =>
    request<PaymentSummary>(`/api/rides/${rideId}/payment`),
  submitReview: (rideId: string, rating: number, comment: string) =>
    request<void>(`/api/rides/${rideId}/reviews`, {
      method: "POST",
      body: jsonBody({ rating, comment: comment || null }),
    }),
  myReview: (rideId: string) =>
    request<Review | null>(`/api/rides/${rideId}/reviews/me`),
  driverProfile: () => request<DriverProfile>("/api/drivers/profile/me"),
  createDriverProfile: (input: {
    vehicle_make: string;
    vehicle_model: string;
    vehicle_color: string;
    license_plate: string;
  }) =>
    request<DriverProfile>("/api/drivers/profile", {
      method: "POST",
      body: jsonBody(input),
    }),
  updateDriverProfile: (input: Partial<{
    vehicle_make: string;
    vehicle_model: string;
    vehicle_color: string;
    license_plate: string;
  }>) =>
    request<DriverProfile>("/api/drivers/profile/me", {
      method: "PATCH",
      body: jsonBody(input),
    }),
  setAvailability: (is_online: boolean, location: Coordinate) =>
    request<DriverProfile>("/api/drivers/availability", {
      method: "POST",
      body: jsonBody({
        is_online,
        ...(is_online ? { lat: location.lat, lng: location.lng } : {}),
      }),
    }),
};
