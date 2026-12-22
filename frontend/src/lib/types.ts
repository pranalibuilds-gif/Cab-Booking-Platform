export type UserRole = "RIDER" | "DRIVER";

export type User = {
  id: string;
  email: string;
  full_name: string;
  phone: string;
  role: UserRole;
  is_active: boolean;
  rating_avg: number;
  rating_count: number;
  created_at: string;
};

export type RideStatus =
  | "PENDING_PAYMENT"
  | "REQUESTED"
  | "ACCEPTED"
  | "DRIVER_ARRIVED"
  | "IN_PROGRESS"
  | "COMPLETED"
  | "CANCELLED";

export type RouteGeometry = {
  type: "LineString";
  coordinates: [number, number][];
};

export type Ride = {
  id: string;
  rider_id: string;
  driver_id: string | null;
  pickup_lat: number;
  pickup_lng: number;
  pickup_address: string;
  dropoff_lat: number;
  dropoff_lng: number;
  dropoff_address: string;
  status: RideStatus;
  estimated_distance_km: number;
  estimated_duration_mins: number;
  estimated_fare: string | number;
  final_fare: string | number | null;
  route_geometry?: RouteGeometry | null;
  payment_status?: string | null;
  cancelled_by: string | null;
  cancellation_reason: string | null;
  requested_at: string;
  accepted_at: string | null;
  arrived_at: string | null;
  started_at: string | null;
  completed_at: string | null;
  cancelled_at: string | null;
};

export type RideBooking = Ride & {
  payment_intent_id: string;
  client_secret: string;
  payment_status: string;
};

export type RideEstimate = {
  estimated_distance_km: number;
  estimated_duration_mins: number;
  estimated_fare: string | number;
  currency: string;
  route_geometry: RouteGeometry;
};

export type DriverProfile = {
  id: string;
  user_id: string;
  vehicle_make: string;
  vehicle_model: string;
  vehicle_color: string;
  license_plate: string;
  is_verified: boolean;
  is_online: boolean;
  updated_at: string;
};

export type PaymentSummary = {
  ride_id: string;
  amount: string | number;
  currency: string;
  status: string;
  created_at: string;
  updated_at: string;
};

export type Review = {
  id: string;
  ride_id: string;
  reviewer_id: string;
  reviewee_id: string;
  rating: number;
  comment: string | null;
  created_at: string;
};

export type EventEnvelope<T = Record<string, unknown>> = {
  type: string;
  timestamp: string;
  event_id?: string;
  payload: T;
};

export type Coordinate = { lat: number; lng: number };

export type TokenPair = {
  access_token: string;
  refresh_token: string;
  token_type: string;
};
