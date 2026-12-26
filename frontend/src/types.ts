export type Role = "customer" | "restaurant" | "rider";
export type Workspace = Role | "admin";

export interface WorkspaceApplication {
  id: string;
  user_id: string;
  workspace: "restaurant" | "rider";
  status: "pending" | "approved" | "rejected";
  restaurant_name: string | null;
  restaurant_lat: number | null;
  restaurant_lng: number | null;
  vehicle_type: string | null;
  review_notes: string | null;
  reviewed_by: string | null;
  reviewed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface EvaluationParticipant {
  id: string;
  display_name: string;
  is_active: boolean;
  created_at: string;
  last_seen_at: string;
}

export interface RiderProfile {
  id: string;
  capacity: number;
  active_order_count: number;
  is_active: boolean;
}

export interface Actor {
  id: string;
  token: string;
  role: Role;
  authWorkspace?: Role;
  capacity?: number;
}

export interface Sandbox {
  riders: Actor[];
  restaurants: Actor[];
  customers: Actor[];
  center: [number, number];
}

export interface OrderPayload {
  restaurant_id: string;
  total: number;
  pickup_lat: number;
  pickup_lng: number;
  dropoff_lat: number;
  dropoff_lng: number;
}

export interface OrderOut {
  id: string;
  status: string;
  total: number;
  customer_id: string;
  restaurant_id: string;
  rider_id: string | null;
  payment_status: string;
  is_evaluation: boolean;
  eta_seconds: number | null;
  surge_multiplier: number;
  created_at: string;
  updated_at: string;
  delay_reason: string | null;
  rider_location?: { lat: string | number; lng: string | number } | null;
}

export interface LocalOrder {
  order: OrderOut;
  payload: OrderPayload;
  customer: Actor;
  restaurant: Actor;
  rider?: Actor;
  idempotencyKey: string;
}

export interface Location {
  lat: number;
  lng: number;
}

export interface Offer {
  offer_id: string;
  order_id: string;
}

export interface ErrorEnvelope {
  error: {
    code: string;
    message: string;
    details: unknown | null;
  };
}

export interface NetworkEntry {
  id: string;
  method: string;
  path: string;
  status: number | "SSE OPEN" | "SSE RETRY" | "NETWORK ERROR";
  latency: number;
  error?: string;
  message?: string;
  createdAt: number;
}

export const ORDER_STATUSES = [
  "PLACED",
  "ACCEPTED",
  "READY",
  "PICKED_UP",
  "DELIVERED",
] as const;
