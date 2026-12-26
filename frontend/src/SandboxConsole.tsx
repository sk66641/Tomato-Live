import {
  Activity,
  ArrowDownRight,
  ArrowRight,
  Bike,
  Check,
  ChefHat,
  ChevronDown,
  CircleHelp,
  Clock3,
  Command,
  CreditCard,
  ExternalLink,
  Gauge,
  LayoutDashboard,
  LoaderCircle,
  LogOut,
  MapPin,
  Moon,
  PackageCheck,
  PanelLeft,
  Radio,
  RefreshCw,
  Send,
  ShieldCheck,
  ShoppingBag,
  Signal,
  Sparkles,
  Sun,
  Truck,
  Wifi,
  WifiOff,
  X,
} from "lucide-react";
import {
  AnimatePresence,
  motion,
} from "framer-motion";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type Dispatch,
  type ReactNode,
  type SetStateAction,
} from "react";
import { useQuery } from "@tanstack/react-query";
import { MapCanvas } from "./MapCanvas";
import {
  API_BASE_URL,
  apiRequest,
  authHeaders,
  describeError,
  type NetworkLogger,
} from "./client";
import type {
  Actor,
  LocalOrder,
  Location,
  NetworkEntry,
  Offer,
  OrderOut,
  OrderPayload,
  Sandbox,
  Workspace as AccountWorkspace,
} from "./types";
import { ORDER_STATUSES } from "./types";
import { useOrderTracking } from "./useOrderTracking";

type Workspace = "tower" | "orders" | "kitchen" | "rider";
type Theme = "dark" | "light";
type RiderTelemetry = { location: Location; heartbeatAt: number };
type DrawerMode = "order" | "support" | null;

interface ActorsResponse {
  riders: Array<{ id: string; token: string; capacity: number }>;
  restaurants: Array<{ id: string; token: string }>;
  customers: Array<{ id: string; token: string }>;
}

interface SurgeResponse {
  cell: string;
  demand: number;
  supply: number;
  surge_multiplier: number;
}

interface RestaurantLocation {
  id: string;
  lat: number;
  lng: number;
}

interface SupportResponse {
  answer: string;
  order_id: string;
  status: string;
  eta_seconds: number | null;
  rider_location: Location | null;
  delay_reason: string;
}

const STORAGE_KEY = "tomato-live-console-v1";
const DEFAULT_CENTER: [number, number] = [37.7749, -122.4194];
const WEBHOOK_SECRET = import.meta.env.DEV
  ? (import.meta.env.VITE_WEBHOOK_SECRET ?? "whsec_aiopen_r2_test")
  : "";

const NAV_ITEMS: Array<{
  id: Workspace;
  label: string;
  icon: typeof LayoutDashboard;
}> = [
  { id: "tower", label: "Control Tower", icon: LayoutDashboard },
  { id: "orders", label: "Order & Tracking", icon: ShoppingBag },
  { id: "kitchen", label: "Kitchen Display", icon: ChefHat },
  { id: "rider", label: "Rider Console", icon: Bike },
];

function readStored<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch (error) {
    console.error(`Unable to restore ${key} from local storage`, error);
    return fallback;
  }
}

function makeKey() {
  return crypto.randomUUID();
}

function statusClass(status: string) {
  if (["DELIVERED", "PAID"].includes(status)) return "badge badge--green";
  if (["ACCEPTED", "READY", "PREPARING"].includes(status)) return "badge badge--amber";
  if (["CANCELLED", "EXPIRED", "OFFLINE"].includes(status)) return "badge badge--red";
  if (["PICKED_UP", "BATCHED"].includes(status)) return "badge badge--blue";
  return "badge";
}

function money(value: number) {
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
  }).format(value);
}

function duration(seconds: number | null | undefined) {
  if (seconds == null) return "—";
  const minutes = Math.floor(seconds / 60);
  return minutes ? `${minutes}m ${seconds % 60}s` : `${seconds}s`;
}

function actorShort(actor?: Actor | null) {
  return actor ? actor.id.slice(0, 8).toUpperCase() : "NO ACTOR";
}

function actorAuthHeaders(actor: Actor) {
  return authHeaders(actor.token, actor.authWorkspace);
}

function Button({
  children,
  variant = "secondary",
  className = "",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "quiet" | "danger";
}) {
  return (
    <button className={`btn btn--${variant} ${className}`} {...props}>
      {children}
    </button>
  );
}

function SectionHeading({
  eyebrow,
  title,
  detail,
  action,
}: {
  eyebrow: string;
  title: string;
  detail?: string;
  action?: ReactNode;
}) {
  return (
    <div className="section-heading">
      <div>
        <div className="eyebrow">{eyebrow}</div>
        <h1>{title}</h1>
        {detail && <p>{detail}</p>}
      </div>
      {action}
    </div>
  );
}

export interface SandboxConsoleProps {
  evaluationSession?: {
    accessToken: string;
    workspaceIds: Record<AccountWorkspace, string>;
  };
  onSignOut?: () => void;
}

export function SandboxConsole({
  evaluationSession,
  onSignOut,
}: SandboxConsoleProps) {
  const [sandbox, setSandbox] = useState<Sandbox | null>(() =>
    evaluationSession ? null : readStored(`${STORAGE_KEY}:sandbox`, null),
  );
  const [orders, setOrders] = useState<LocalOrder[]>(() =>
    evaluationSession ? [] : readStored(`${STORAGE_KEY}:orders`, []),
  );
  const [riderTelemetry, setRiderTelemetry] = useState<
    Record<string, RiderTelemetry>
  >(() => readStored(`${STORAGE_KEY}:telemetry`, {}));
  const [workspace, setWorkspace] = useState<Workspace>("tower");
  const [navExpanded, setNavExpanded] = useState(false);
  const [theme, setTheme] = useState<Theme>("dark");
  const [selectedActorKey, setSelectedActorKey] = useState("");
  const [selectedRiderId, setSelectedRiderId] = useState("");
  const [selectedOrderId, setSelectedOrderId] = useState("");
  const [drawer, setDrawer] = useState<DrawerMode>(null);
  const [networkOpen, setNetworkOpen] = useState(false);
  const [network, setNetwork] = useState<NetworkEntry[]>([]);
  const [notice, setNotice] = useState("");
  const [now, setNow] = useState(Date.now());
  const [isInitializing, setIsInitializing] = useState(false);
  const [isCreatingOrder, setIsCreatingOrder] = useState(false);
  const [isPostingStatus, setIsPostingStatus] = useState(false);
  const [isPostingWebhook, setIsPostingWebhook] = useState(false);
  const [isAskingSupport, setIsAskingSupport] = useState(false);
  const [isAcceptingOffer, setIsAcceptingOffer] = useState("");
  const [autoPing, setAutoPing] = useState(false);
  const [supportQuestion, setSupportQuestion] = useState("");
  const [supportAnswer, setSupportAnswer] = useState<SupportResponse | null>(null);
  const [paymentEvents, setPaymentEvents] = useState<Record<string, string>>({});
  const [offerFirstSeen, setOfferFirstSeen] = useState<Record<string, number>>({});
  const [orderKey, setOrderKey] = useState<string>(makeKey);
  const initializedEvaluationCustomer = useRef("");
  const [form, setForm] = useState({
    restaurantId: "",
    total: "24.50",
    pickupLat: String(DEFAULT_CENTER[0] + 0.004),
    pickupLng: String(DEFAULT_CENTER[1] + 0.002),
    dropoffLat: String(DEFAULT_CENTER[0] - 0.008),
    dropoffLng: String(DEFAULT_CENTER[1] - 0.006),
  });
  const [sandboxForm, setSandboxForm] = useState({
    riders: 3,
    restaurants: 2,
    customers: 2,
    capacity: 2,
    lat: DEFAULT_CENTER[0],
    lng: DEFAULT_CENTER[1],
  });
  const accessToken = evaluationSession?.accessToken;
  const workspaceIds = evaluationSession?.workspaceIds;
  const isSignedIn = Boolean(evaluationSession);

  const logNetwork = useCallback<NetworkLogger>((entry) => {
    setNetwork((current) => [entry, ...current].slice(0, 80));
  }, []);

  useEffect(() => {
    if (!isSignedIn) {
      localStorage.setItem(`${STORAGE_KEY}:sandbox`, JSON.stringify(sandbox));
    }
  }, [isSignedIn, sandbox]);
  useEffect(() => {
    if (!isSignedIn) {
      localStorage.setItem(`${STORAGE_KEY}:orders`, JSON.stringify(orders));
    }
  }, [isSignedIn, orders]);
  useEffect(() => {
    localStorage.setItem(`${STORAGE_KEY}:telemetry`, JSON.stringify(riderTelemetry));
  }, [riderTelemetry]);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const actors = useMemo(
    () => [
      ...(sandbox?.customers ?? []).map((actor) => ({
        ...actor,
        ...(accessToken ? { token: accessToken, authWorkspace: "customer" as const } : {}),
        role: "customer" as const,
      })),
      ...(sandbox?.restaurants ?? []).map((actor) => ({
        ...actor,
        ...(accessToken ? { token: accessToken, authWorkspace: "restaurant" as const } : {}),
        role: "restaurant" as const,
      })),
      ...(sandbox?.riders ?? []).map((actor) => ({
        ...actor,
        ...(accessToken ? { token: accessToken, authWorkspace: "rider" as const } : {}),
        role: "rider" as const,
      })),
    ],
    [accessToken, sandbox],
  );
  const activeActor =
    actors.find((actor) => `${actor.role}:${actor.id}` === selectedActorKey) ??
    actors[0] ??
    null;
  const customers = actors.filter((actor) => actor.role === "customer");
  const restaurants = actors.filter((actor) => actor.role === "restaurant");
  const riders = actors.filter((actor) => actor.role === "rider");
  const activeCustomer =
    (activeActor?.role === "customer" ? activeActor : customers[0]) ?? null;
  const activeRestaurant =
    (activeActor?.role === "restaurant" ? activeActor : restaurants[0]) ?? null;
  const activeRider =
    riders.find((rider) => rider.id === selectedRiderId) ?? riders[0] ?? null;
  const selectedOrder = orders.find(({ order }) => order.id === selectedOrderId) ?? null;
  const orderForDrawer = selectedOrder;
  const center = sandbox?.center ?? DEFAULT_CENTER;

  const healthQuery = useQuery({
    queryKey: ["health"],
    queryFn: () => apiRequest<{ status: string }>("/health", {}, logNetwork),
    refetchInterval: 10000,
    retry: false,
  });
  const surgeQuery = useQuery({
    queryKey: ["surge", center[0], center[1]],
    queryFn: () =>
      apiRequest<SurgeResponse>(
        `/api/zones/surge?lat=${center[0]}&lng=${center[1]}`,
        {},
        logNetwork,
      ),
    refetchInterval: 15000,
    retry: false,
  });
  const offersQuery = useQuery({
    queryKey: ["offers", activeRider?.id, activeRider?.token],
    enabled: Boolean(activeRider),
    queryFn: () =>
      apiRequest<{ offers: Offer[] }>(
        `/api/riders/${encodeURIComponent(activeRider!.id)}/offers`,
        { headers: actorAuthHeaders(activeRider!) },
        logNetwork,
      ),
    refetchInterval: 5000,
    retry: false,
  });

  useEffect(() => {
    for (const offer of offersQuery.data?.offers ?? []) {
      setOfferFirstSeen((current) =>
        current[offer.offer_id]
          ? current
          : { ...current, [offer.offer_id]: Date.now() },
      );
    }
  }, [offersQuery.data]);

  const trackingOrder = selectedOrder;
  const applyTracking = useCallback(
    (update: {
      status?: string;
      eta_seconds?: number | null;
      rider_id?: string;
      rider_location?: Location | null;
    }) => {
      if (!selectedOrderId) return;
      setOrders((current) =>
        current.map((entry) =>
          entry.order.id === selectedOrderId
            ? {
                ...entry,
                order: {
                  ...entry.order,
                  ...(update.status ? { status: update.status } : {}),
                  ...(update.eta_seconds !== undefined
                    ? { eta_seconds: update.eta_seconds }
                    : {}),
                  ...(update.rider_id ? { rider_id: update.rider_id } : {}),
                  ...(update.rider_location !== undefined
                    ? { rider_location: update.rider_location }
                    : {}),
                  updated_at: new Date().toISOString(),
                },
              }
            : entry,
        ),
      );
    },
    [selectedOrderId],
  );
  const tracking = useOrderTracking(
    trackingOrder?.order.id,
    trackingOrder?.customer.token,
    applyTracking,
    logNetwork,
    trackingOrder?.customer.authWorkspace,
  );

  const riderMarkers = useMemo(
    () =>
      riders.flatMap((rider) => {
        const telemetry = riderTelemetry[rider.id];
        if (!telemetry) return [];
        const assigned = orders.filter(
          ({ order }) =>
            order.rider_id === rider.id &&
            ["READY", "PICKED_UP"].includes(order.status),
        ).length;
        return [
          {
            actorId: rider.id,
            location: telemetry.location,
            assigned,
            online: now - telemetry.heartbeatAt < 60000,
          },
        ];
      }),
    [now, orders, riderTelemetry, riders],
  );
  const availableRiders = riderMarkers.filter(
    (rider) => rider.online && rider.assigned === 0,
  ).length;
  const batchedRoutes = riderMarkers.filter((rider) => rider.assigned > 1).length;
  const peakSurge = Math.max(
    surgeQuery.data?.surge_multiplier ?? 1,
    ...orders.map(({ order }) => order.surge_multiplier),
  );
  const mapSelectOrder = (entry: LocalOrder) => {
    setSelectedOrderId(entry.order.id);
    setDrawer("order");
  };

  const initializeSandbox = useCallback(async () => {
    setIsInitializing(true);
    setNotice("");
    try {
      if (isSignedIn) {
        if (!accessToken || !workspaceIds) {
          throw new Error("The signed-in workspace session is incomplete.");
        }
        const restaurantId = workspaceIds.restaurant;
        const riderId = workspaceIds.rider;
        const customerId = workspaceIds.customer;
        const availableRestaurants = await apiRequest<RestaurantLocation[]>(
          "/restaurants",
          { headers: authHeaders(accessToken, "customer") },
          logNetwork,
        );
        const restaurant = availableRestaurants.find(
          (item) => item.id === restaurantId,
        );
        if (!restaurant) {
          throw new Error("The assigned restaurant workspace is not available.");
        }

        const nextSandbox: Sandbox = {
          riders: [
            {
              id: riderId,
              token: accessToken,
              role: "rider",
              authWorkspace: "rider",
              capacity: 2,
            },
          ],
          restaurants: [
            {
              id: restaurantId,
              token: accessToken,
              role: "restaurant",
              authWorkspace: "restaurant",
            },
          ],
          customers: [
            {
              id: customerId,
              token: accessToken,
              role: "customer",
              authWorkspace: "customer",
            },
          ],
          center: [restaurant.lat, restaurant.lng],
        };
        const riderLocation = {
          lat: restaurant.lat + 0.0012,
          lng: restaurant.lng + 0.0014,
        };
        await apiRequest<void>(
          `/api/riders/${encodeURIComponent(riderId)}/location`,
          {
            method: "POST",
            headers: authHeaders(accessToken, "rider"),
            body: JSON.stringify(riderLocation),
          },
          logNetwork,
        );
        setSandbox(nextSandbox);
        setOrders([]);
        setPaymentEvents({});
        setSelectedActorKey(`customer:${customerId}`);
        setSelectedRiderId(riderId);
        setRiderTelemetry({
          [riderId]: { location: riderLocation, heartbeatAt: Date.now() },
        });
        setForm((current) => ({
          ...current,
          restaurantId,
          pickupLat: String(restaurant.lat),
          pickupLng: String(restaurant.lng),
          dropoffLat: String(restaurant.lat - 0.008),
          dropoffLng: String(restaurant.lng - 0.006),
        }));
        setNotice("Live operations data loaded.");
        return;
      }

      const near = { lat: sandboxForm.lat, lng: sandboxForm.lng };
      const result = await apiRequest<ActorsResponse>(
        "/api/eval/actors",
        {
          method: "POST",
          body: JSON.stringify({
            riders: sandboxForm.riders,
            restaurants: sandboxForm.restaurants,
            customers: sandboxForm.customers,
            rider_capacity: sandboxForm.capacity,
            near,
          }),
        },
        logNetwork,
      );
      const nextSandbox: Sandbox = {
        riders: result.riders.map((actor) => ({
          ...actor,
          role: "rider",
        })),
        restaurants: result.restaurants.map((actor) => ({
          ...actor,
          role: "restaurant",
        })),
        customers: result.customers.map((actor) => ({
          ...actor,
          role: "customer",
        })),
        center: [near.lat, near.lng],
      };
      setSandbox(nextSandbox);
      setOrders([]);
      setPaymentEvents({});
      setSelectedActorKey(
        nextSandbox.customers[0]
          ? `customer:${nextSandbox.customers[0].id}`
          : nextSandbox.restaurants[0]
            ? `restaurant:${nextSandbox.restaurants[0].id}`
            : nextSandbox.riders[0]
              ? `rider:${nextSandbox.riders[0].id}`
              : "",
      );
      setSelectedRiderId(nextSandbox.riders[0]?.id ?? "");
      setForm((current) => ({
        ...current,
        restaurantId: nextSandbox.restaurants[0]?.id ?? "",
        pickupLat: String(near.lat + 0.004),
        pickupLng: String(near.lng + 0.002),
        dropoffLat: String(near.lat - 0.008),
        dropoffLng: String(near.lng - 0.006),
      }));
      setRiderTelemetry(
        Object.fromEntries(
          nextSandbox.riders.map((rider, index) => [
            rider.id,
            {
              location: {
                lat: near.lat + index * 0.0012,
                lng: near.lng + index * 0.0014,
              },
              heartbeatAt: Date.now(),
            },
          ]),
        ),
      );
      const pingResults = await Promise.allSettled(
        nextSandbox.riders.map((rider, index) =>
          apiRequest<void>(
            `/api/riders/${encodeURIComponent(rider.id)}/location`,
            {
              method: "POST",
              headers: actorAuthHeaders(rider),
              body: JSON.stringify({
                lat: near.lat + index * 0.0012,
                lng: near.lng + index * 0.0014,
              }),
            },
            logNetwork,
          ),
        ),
      );
      const failedPings = pingResults.filter((item) => item.status === "rejected");
      setNotice(
        failedPings.length
          ? `Sandbox created; ${failedPings.length} rider location ping(s) failed. Check Network Inspector.`
          : "Live sandbox initialized.",
      );
    } catch (error) {
      setNotice(describeError(error));
    } finally {
      setIsInitializing(false);
    }
  }, [accessToken, isSignedIn, logNetwork, sandboxForm, workspaceIds]);

  useEffect(() => {
    const customerId = workspaceIds?.customer;
    if (
      !customerId ||
      initializedEvaluationCustomer.current === customerId
    ) {
      return;
    }
    initializedEvaluationCustomer.current = customerId;
    void initializeSandbox();
  }, [initializeSandbox, workspaceIds?.customer]);

  function makeOrderPayload(): OrderPayload {
    return {
      restaurant_id: form.restaurantId,
      total: Number(form.total),
      pickup_lat: Number(form.pickupLat),
      pickup_lng: Number(form.pickupLng),
      dropoff_lat: Number(form.dropoffLat),
      dropoff_lng: Number(form.dropoffLng),
    };
  }

  async function submitOrder(
    actor: Actor | null = activeCustomer,
    payload = makeOrderPayload(),
    key: string = orderKey,
  ) {
    if (!actor) {
      setNotice("Create a customer actor before placing an order.");
      return;
    }
    if (!payload.restaurant_id) {
      setNotice("Initialize the sandbox and select a restaurant first.");
      return;
    }
    const restaurant = restaurants.find(
      (item) => item.id === payload.restaurant_id,
    );
    if (!restaurant) {
      setNotice("The selected restaurant actor is unavailable in this sandbox.");
      return;
    }
    setIsCreatingOrder(true);
    setNotice("");
    try {
      const result = await apiRequest<OrderOut>(
        "/api/orders",
        {
          method: "POST",
          headers: {
            ...actorAuthHeaders(actor),
            "Idempotency-Key": key,
          },
          body: JSON.stringify(payload),
        },
        logNetwork,
      );
      setOrders((current) => {
        const existing = current.find(({ order }) => order.id === result.id);
        if (existing) {
          return current.map((entry) =>
            entry.order.id === result.id ? { ...entry, order: result } : entry,
          );
        }
        return [
          {
            order: result,
            payload,
            customer: actor,
            restaurant,
            idempotencyKey: key,
          },
          ...current,
        ];
      });
      setSelectedOrderId(result.id);
      setNotice(
        `Order ${result.id.slice(0, 8)} created · ${result.status} · ${result.payment_status}`,
      );
    } catch (error) {
      setNotice(describeError(error));
    } finally {
      setIsCreatingOrder(false);
    }
  }

  async function postOrderStatus(entry: LocalOrder, status: string) {
    const actor =
      status === "PICKED_UP" || status === "DELIVERED"
        ? riders.find((rider) => rider.id === entry.order.rider_id)
        : status === "CANCELLED" && activeActor?.role === "customer"
          ? entry.customer
          : entry.restaurant;
    if (!actor) {
      setNotice("The required customer, restaurant, or assigned rider actor is not available.");
      return;
    }
    setIsPostingStatus(true);
    setNotice("");
    try {
      const result = await apiRequest<OrderOut>(
        `/api/orders/${encodeURIComponent(entry.order.id)}/status`,
        {
          method: "POST",
          headers: actorAuthHeaders(actor),
          body: JSON.stringify({ status }),
        },
        logNetwork,
      );
      setOrders((current) =>
        current.map((item) =>
          item.order.id === result.id ? { ...item, order: result } : item,
        ),
      );
      setNotice(
        status === "READY"
          ? "Order marked ready. Queued for async dispatch."
          : `Order status updated to ${status}.`,
      );
    } catch (error) {
      setNotice(describeError(error));
    } finally {
      setIsPostingStatus(false);
    }
  }

  async function signedWebhook(entry: LocalOrder, mode: "valid" | "forged" | "replay") {
    if (evaluationSession) {
      if (mode === "forged") {
        setNotice("External webhook testing is not available in the signed-in workspace.");
        return;
      }
      setIsPostingWebhook(true);
      setNotice("");
      try {
        await apiRequest<{ simulated: boolean }>(
          "/api/payments/orders",
          {
            method: "POST",
            headers: actorAuthHeaders(entry.customer),
            body: JSON.stringify({ order_id: entry.order.id }),
          },
          logNetwork,
        );
        await apiRequest<{ paid: boolean; simulated: boolean }>(
          "/api/payments/evaluation/complete",
          {
            method: "POST",
            headers: actorAuthHeaders(entry.customer),
            body: JSON.stringify({ order_id: entry.order.id }),
          },
          logNetwork,
        );
        if (mode === "valid") {
          setPaymentEvents((current) => ({
            ...current,
            [entry.order.id]: `evaluation_${entry.order.id}`,
          }));
        }
        await refreshOrder(entry);
        setNotice(
          mode === "replay"
            ? "Simulated payment replayed safely."
            : "Simulated checkout completed. The order is paid.",
        );
      } catch (error) {
        setNotice(describeError(error));
      } finally {
        setIsPostingWebhook(false);
      }
      return;
    }
    if (!WEBHOOK_SECRET) {
      setNotice("Webhook signature testing is available in development only.");
      return;
    }
    const eventId =
      mode === "replay"
        ? paymentEvents[entry.order.id]
        : mode === "valid"
          ? `evt_${makeKey()}`
          : `evt_forged_${makeKey()}`;
    if (!eventId) {
      setNotice("Send a valid payment event first, then replay that event ID.");
      return;
    }
    const rawBody = JSON.stringify({
      id: eventId,
      type: "payment.succeeded",
      data: { order_id: entry.order.id, amount: entry.order.total },
    });
    const timestamp = Math.floor(Date.now() / 1000);
    setIsPostingWebhook(true);
    setNotice("");
    try {
      const signature =
        mode === "forged"
          ? `t=${timestamp},v1=${"0".repeat(64)}`
          : await createWebhookSignature(rawBody, timestamp, WEBHOOK_SECRET);
      const result = await apiRequest<{ received: boolean; applied: boolean }>(
        "/api/payments/webhook",
        {
          method: "POST",
          headers: { "X-Signature": signature },
          body: rawBody,
        },
        logNetwork,
      );
      if (mode === "valid") {
        setPaymentEvents((current) => ({ ...current, [entry.order.id]: eventId }));
      }
      if (result.applied) {
        await refreshOrder(entry);
      }
      setNotice(
        result.applied
          ? "Signed payment accepted. Backend marked the order PAID."
          : "Webhook received; this event ID was already processed (idempotent replay).",
      );
    } catch (error) {
      setNotice(describeError(error));
    } finally {
      setIsPostingWebhook(false);
    }
  }

  async function refreshOrder(entry: LocalOrder) {
    try {
      const result = await apiRequest<OrderOut>(
        `/api/orders/${encodeURIComponent(entry.order.id)}`,
        { headers: actorAuthHeaders(entry.customer) },
        logNetwork,
      );
      setOrders((current) =>
        current.map((item) =>
          item.order.id === result.id ? { ...item, order: result } : item,
        ),
      );
    } catch (error) {
      setNotice(`Order refresh failed: ${describeError(error)}`);
    }
  }

  async function acceptOffer(offer: Offer) {
    if (!activeRider) return;
    setIsAcceptingOffer(offer.offer_id);
    setNotice("");
    try {
      await apiRequest<{ offer_id: string; order_id: string }>(
        `/api/riders/${encodeURIComponent(activeRider.id)}/offers/${encodeURIComponent(offer.offer_id)}/accept`,
        {
          method: "POST",
          headers: actorAuthHeaders(activeRider),
        },
        logNetwork,
      );
      const local = orders.find(({ order }) => order.id === offer.order_id);
      if (local) {
        const fresh = await apiRequest<OrderOut>(
          `/api/orders/${encodeURIComponent(offer.order_id)}`,
          { headers: actorAuthHeaders(local.customer) },
          logNetwork,
        );
        setOrders((current) =>
          current.map((entry) =>
            entry.order.id === fresh.id
              ? { ...entry, order: fresh, rider: activeRider }
              : entry,
          ),
        );
      }
      setNotice("Offer accepted by the backend.");
    } catch (error) {
      setNotice(describeError(error));
      void offersQuery.refetch();
    } finally {
      setIsAcceptingOffer("");
    }
  }

  const pingRider = useCallback(
    async (rider: Actor) => {
      const current =
        riderTelemetry[rider.id]?.location ?? {
          lat: center[0],
          lng: center[1],
        };
      const assigned = orders.find(
        ({ order }) =>
          order.rider_id === rider.id &&
          ["READY", "PICKED_UP"].includes(order.status),
      );
      const target = assigned
        ? assigned.order.status === "PICKED_UP"
          ? {
              lat: assigned.payload.dropoff_lat,
              lng: assigned.payload.dropoff_lng,
            }
          : {
              lat: assigned.payload.pickup_lat,
              lng: assigned.payload.pickup_lng,
            }
        : { lat: current.lat + 0.001, lng: current.lng + 0.0007 };
      const next = {
        lat: current.lat + (target.lat - current.lat) * 0.15,
        lng: current.lng + (target.lng - current.lng) * 0.15,
      };
      await apiRequest<void>(
        `/api/riders/${encodeURIComponent(rider.id)}/location`,
        {
          method: "POST",
          headers: actorAuthHeaders(rider),
          body: JSON.stringify(next),
        },
        logNetwork,
      );
      setRiderTelemetry((value) => ({
        ...value,
        [rider.id]: { location: next, heartbeatAt: Date.now() },
      }));
    },
    [center, logNetwork, orders, riderTelemetry],
  );

  useEffect(() => {
    if (!autoPing || !activeRider) return;
    let active = true;
    const send = async () => {
      try {
        if (active) await pingRider(activeRider);
      } catch (error) {
        setNotice(describeError(error));
      }
    };
    void send();
    const timer = window.setInterval(() => void send(), 5000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [activeRider, autoPing, pingRider]);

  async function askSupport(question: string) {
    if (!selectedOrder) return;
    setSupportQuestion(question);
    setIsAskingSupport(true);
    setSupportAnswer(null);
    try {
      const result = await apiRequest<SupportResponse>(
        "/api/support/ask",
        {
          method: "POST",
          headers: actorAuthHeaders(selectedOrder.customer),
          body: JSON.stringify({
            order_id: selectedOrder.order.id,
            question,
          }),
        },
        logNetwork,
      );
      setSupportAnswer(result);
      setOrders((current) =>
        current.map((item) =>
          item.order.id === result.order_id
            ? {
                ...item,
                order: {
                  ...item.order,
                  status: result.status,
                  eta_seconds: result.eta_seconds,
                  delay_reason: result.delay_reason,
                  rider_location: result.rider_location,
                },
              }
            : item,
        ),
      );
    } catch (error) {
      setNotice(describeError(error));
    } finally {
      setIsAskingSupport(false);
    }
  }

  function showOrder(orderId: string, mode: DrawerMode = "order") {
    setSelectedOrderId(orderId);
    setDrawer(mode);
    setSupportAnswer(null);
  }

  const title =
    NAV_ITEMS.find((item) => item.id === workspace)?.label ?? "Control Tower";
  const healthOnline =
    healthQuery.data?.status === "ok" && !healthQuery.isError;
  const currentOffers = offersQuery.data?.offers ?? [];

  return (
    <div className={`app-shell ${navExpanded ? "app-shell--expanded" : ""}`}>
      <aside className="nav-rail">
        <div className="brand-mark" title="Tomato Live">
          <span className="brand-orbit"><span /></span>
          {navExpanded && <strong>Tomato Live</strong>}
        </div>
        <div className="nav-group">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                className={`nav-item ${workspace === item.id ? "is-active" : ""}`}
                title={item.label}
                aria-label={item.label}
                onClick={() => setWorkspace(item.id)}
              >
                <Icon size={19} strokeWidth={1.8} />
                <span>{item.label}</span>
              </button>
            );
          })}
        </div>
        <div className="nav-spacer" />
        <div className="rail-bottom">
          <button
            className="nav-item"
            title={navExpanded ? "Collapse navigation" : "Expand navigation"}
            aria-label={navExpanded ? "Collapse navigation" : "Expand navigation"}
            onClick={() => setNavExpanded((value) => !value)}
          >
            <PanelLeft size={18} />
            <span>{navExpanded ? "Collapse" : "Expand"}</span>
          </button>
          <button
            className="nav-item"
            title={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
            aria-label="Toggle color theme"
            onClick={() => setTheme((value) => (value === "dark" ? "light" : "dark"))}
          >
            {theme === "dark" ? <Sun size={18} /> : <Moon size={18} />}
          </button>
          <div className="profile-dot">{activeActor?.role.slice(0, 1).toUpperCase() ?? "T"}</div>
        </div>
      </aside>

      <main className="main-column">
        <header className="topbar">
          <div className="topbar-title">
            <div className="workspace-crumb">TOMATO LIVE <span>/</span></div>
            <strong>{title}</strong>
          </div>
          <div className="topbar-right">
            <label className="actor-select-wrap" title={isSignedIn ? "Switch active role" : "Switch active sandbox actor"}>
              <span className={`role-dot role-dot--${activeActor?.role ?? "none"}`} />
              <select
                aria-label="Active actor and role"
                value={activeActor ? `${activeActor.role}:${activeActor.id}` : ""}
                onChange={(event) => setSelectedActorKey(event.target.value)}
              >
                {!actors.length && <option value="">No sandbox actors</option>}
                {actors.map((actor) => (
                  <option key={`${actor.role}:${actor.id}`} value={`${actor.role}:${actor.id}`}>
                    {actor.role} · {actorShort(actor)}
                  </option>
                ))}
              </select>
              <ChevronDown size={13} />
            </label>
            <span className={`health-pill ${healthOnline ? "is-online" : "is-offline"}`}>
              <span className="health-dot" />
              {healthQuery.isLoading ? "CONNECTING" : healthOnline ? "BACKEND LIVE" : "BACKEND OFFLINE"}
            </span>
            <span className="surge-pill">
              <Activity size={13} />
              <span>{surgeQuery.data?.surge_multiplier?.toFixed(2) ?? "—"}× SURGE</span>
            </span>
            <Button
              variant={isSignedIn ? "secondary" : "primary"}
              className="init-button"
              onClick={() => void initializeSandbox()}
              disabled={isInitializing}
            >
              {isInitializing ? <LoaderCircle className="spin" size={15} /> : isSignedIn ? <RefreshCw size={15} /> : <Radio size={15} />}
              <span>{isInitializing ? "Loading" : isSignedIn ? "Refresh data" : "Initialize Live Sandbox"}</span>
            </Button>
            {isSignedIn && onSignOut && (
              <Button variant="quiet" onClick={onSignOut}>
                <LogOut size={15} />
                <span>Sign out</span>
              </Button>
            )}
          </div>
        </header>

        <section className={`workspace workspace--${workspace}`}>
          {workspace === "tower" && (
            <ControlTower
              center={center}
              theme={theme}
              focusOrderId={selectedOrderId}
              surgeCell={surgeQuery.data?.cell}
              riders={riderMarkers}
              sandbox={sandbox}
              orders={orders}
              availableRiders={availableRiders}
              batchedRoutes={batchedRoutes}
              peakSurge={peakSurge}
              onSelectOrder={mapSelectOrder}
              onInspect={(entry) => showOrder(entry.order.id)}
              sandboxForm={sandboxForm}
              setSandboxForm={setSandboxForm}
              onInitialize={() => void initializeSandbox()}
              isInitializing={isInitializing}
              signedIn={isSignedIn}
            />
          )}
          {workspace === "orders" && (
            <OrderWorkspace
              sandbox={sandbox}
              orders={orders}
              form={form}
              setForm={setForm}
              theme={theme}
              orderKey={orderKey}
              selectedOrder={selectedOrder}
              tracking={tracking}
              selectedOrderId={selectedOrderId}
              setSelectedOrderId={setSelectedOrderId}
              onCreate={() => void submitOrder()}
              onNewKey={() => setOrderKey(makeKey())}
              onIdempotencyReplay={() =>
                selectedOrder &&
                void submitOrder(
                  selectedOrder.customer,
                  selectedOrder.payload,
                  selectedOrder.idempotencyKey,
                )
              }
              onIdempotencyConflict={() => {
                if (!selectedOrder) return;
                void submitOrder(
                  selectedOrder.customer,
                  { ...selectedOrder.payload, total: selectedOrder.payload.total + 0.01 },
                  selectedOrder.idempotencyKey,
                );
              }}
              isCreating={isCreatingOrder}
              onPay={(mode) => selectedOrder && void signedWebhook(selectedOrder, mode)}
              isPostingWebhook={isPostingWebhook}
              replayAvailable={Boolean(selectedOrder && paymentEvents[selectedOrder.order.id])}
              supportOpen={() => selectedOrder && showOrder(selectedOrder.order.id, "support")}
              onInspect={(entry) => showOrder(entry.order.id)}
              onRefresh={(entry) => void refreshOrder(entry)}
            />
          )}
          {workspace === "kitchen" && (
            <KitchenWorkspace
              orders={orders.filter(
                ({ order }) => Boolean(activeRestaurant && order.restaurant_id === activeRestaurant.id),
              )}
              actor={activeRestaurant}
              isPosting={isPostingStatus}
              onStatus={(entry, status) => void postOrderStatus(entry, status)}
              onInspect={(entry) => showOrder(entry.order.id)}
            />
          )}
          {workspace === "rider" && (
            <RiderWorkspace
              riders={riders}
              activeRider={activeRider}
              onSelectRider={setSelectedRiderId}
              telemetry={riderTelemetry}
              now={now}
              offers={currentOffers}
              offerLoading={offersQuery.isFetching}
              offersError={offersQuery.isError ? describeError(offersQuery.error) : ""}
              onRefreshOffers={() => void offersQuery.refetch()}
              onAcceptOffer={(offer) => void acceptOffer(offer)}
              acceptingOffer={isAcceptingOffer}
              firstSeen={offerFirstSeen}
              autoPing={autoPing}
              onToggleAutoPing={() => setAutoPing((value) => !value)}
              orders={orders}
              onStatus={(entry, status) => void postOrderStatus(entry, status)}
              isPosting={isPostingStatus}
            />
          )}
        </section>

        <footer className="statusbar">
          <div className="statusbar-left">
            <span className="statusbar-led" />
            <span>{isSignedIn ? "LIVE OPERATIONS" : "LOCAL SANDBOX"}</span>
            <span className="status-separator">·</span>
            <span>{API_BASE_URL}</span>
          </div>
          <button
            className={`inspector-toggle ${networkOpen ? "is-open" : ""}`}
            onClick={() => setNetworkOpen((value) => !value)}
          >
            <Activity size={13} />
            Network Inspector
            <span className="network-count">{network.length}</span>
            <ChevronDown size={13} className={networkOpen ? "rotate" : ""} />
          </button>
          <span className="statusbar-right">
            {sandbox
              ? isSignedIn
                ? `${actors.length} workspaces available`
                : `${actors.length} sandbox actors`
              : isSignedIn
                ? "Loading workspace data"
                : "No sandbox initialized"}
          </span>
        </footer>
      </main>

      <AnimatePresence>
        {networkOpen && (
          <NetworkInspector
            entries={network}
            onClose={() => setNetworkOpen(false)}
            onClear={() => setNetwork([])}
          />
        )}
      </AnimatePresence>
      <AnimatePresence>
        {drawer && orderForDrawer && (
          <OrderDrawer
            mode={drawer}
            entry={orderForDrawer}
            theme={theme}
            center={center}
            riders={riderMarkers}
            sandbox={sandbox}
            allOrders={orders}
            tracking={tracking}
            supportQuestion={supportQuestion}
            setSupportQuestion={setSupportQuestion}
            supportAnswer={supportAnswer}
            isAskingSupport={isAskingSupport}
            onAsk={askSupport}
            onClose={() => setDrawer(null)}
            onSupport={() => setDrawer("support")}
            onStatus={(status) => void postOrderStatus(orderForDrawer, status)}
          />
        )}
      </AnimatePresence>
      <AnimatePresence>
        {notice && (
          <motion.div
            className={`toast ${/CONFLICT|ERROR|NOT_FOUND|UNAUTHORIZED|PAYMENT_REQUIRED|INVALID_TRANSITION|RATE_LIMITED|OFFER_EXPIRED|RIDER_AT_CAPACITY|ORDER_ALREADY_ASSIGNED/.test(notice) ? "toast--error" : ""}`}
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 8 }}
          >
            <span>{notice}</span>
            <button aria-label="Dismiss notification" onClick={() => setNotice("")}>
              <X size={15} />
            </button>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function ControlTower({
  center,
  theme,
  focusOrderId,
  surgeCell,
  riders,
  sandbox,
  orders,
  availableRiders,
  batchedRoutes,
  peakSurge,
  onSelectOrder,
  onInspect,
  sandboxForm,
  setSandboxForm,
  onInitialize,
  isInitializing,
  signedIn,
}: {
  center: [number, number];
  theme: Theme;
  focusOrderId: string;
  surgeCell?: string;
  riders: Array<{ actorId: string; location: Location; assigned: number; online: boolean }>;
  sandbox: Sandbox | null;
  orders: LocalOrder[];
  availableRiders: number;
  batchedRoutes: number;
  peakSurge: number;
  onSelectOrder: (entry: LocalOrder) => void;
  onInspect: (entry: LocalOrder) => void;
  sandboxForm: {
    riders: number;
    restaurants: number;
    customers: number;
    capacity: number;
    lat: number;
    lng: number;
  };
  setSandboxForm: Dispatch<SetStateAction<{
    riders: number;
    restaurants: number;
    customers: number;
    capacity: number;
    lat: number;
    lng: number;
  }>>;
  onInitialize: () => void;
  isInitializing: boolean;
  signedIn: boolean;
}) {
  const activeOrders = orders.filter(
    ({ order }) => !["DELIVERED", "CANCELLED"].includes(order.status),
  );
  return (
    <div className="tower-layout">
      <div className="map-stage">
        <MapCanvas
          center={center}
          theme={theme}
          riders={riders}
          sandbox={sandbox}
          orders={orders}
          focusOrderId={focusOrderId}
          surgeCell={surgeCell}
          onSelectOrder={onSelectOrder}
        />
        <div className="map-kpis hud-panel">
          <Kpi label="Active orders" value={String(activeOrders.length).padStart(2, "0")} icon={<ShoppingBag size={15} />} />
          <Kpi label="Available riders" value={String(availableRiders).padStart(2, "0")} icon={<Bike size={15} />} />
          <Kpi label="Batched routes" value={String(batchedRoutes).padStart(2, "0")} icon={<Truck size={15} />} />
          <Kpi label="Peak surge" value={`${peakSurge.toFixed(2)}×`} icon={<Activity size={15} />} tone="amber" />
        </div>
        <div className="map-attribution-note hud-panel">
          <MapPin size={13} /> {center[0].toFixed(4)}, {center[1].toFixed(4)}
        </div>
        {!sandbox && (
          <div className="map-empty hud-panel">
            <div className="empty-icon"><Command size={20} /></div>
            <div className="eyebrow">{isInitializing ? "LOADING LIVE DATA" : "WAITING FOR LIVE DATA"}</div>
            <h2>{signedIn ? "Live operations are loading" : "Initialize the operations view"}</h2>
            <p>{signedIn ? "The map will appear as soon as the backend data is available." : "Markers appear after actors and locations are created through the backend API."}</p>
            {!signedIn && (
              <div className="sandbox-quick-form">
                <label>Riders<input type="number" min={0} max={500} value={sandboxForm.riders} onChange={(event) => setSandboxForm((value) => ({ ...value, riders: Number(event.target.value) }))} /></label>
                <label>Restaurants<input type="number" min={0} max={200} value={sandboxForm.restaurants} onChange={(event) => setSandboxForm((value) => ({ ...value, restaurants: Number(event.target.value) }))} /></label>
                <label>Customers<input type="number" min={0} max={1000} value={sandboxForm.customers} onChange={(event) => setSandboxForm((value) => ({ ...value, customers: Number(event.target.value) }))} /></label>
                <label>Capacity<input type="number" min={1} max={10} value={sandboxForm.capacity} onChange={(event) => setSandboxForm((value) => ({ ...value, capacity: Number(event.target.value) }))} /></label>
                <label>Center latitude<input className="mono" type="number" min={-90} max={90} step="0.0001" value={sandboxForm.lat} onChange={(event) => setSandboxForm((value) => ({ ...value, lat: Number(event.target.value) }))} /></label>
                <label>Center longitude<input className="mono" type="number" min={-180} max={180} step="0.0001" value={sandboxForm.lng} onChange={(event) => setSandboxForm((value) => ({ ...value, lng: Number(event.target.value) }))} /></label>
              </div>
            )}
            <Button variant="primary" onClick={onInitialize} disabled={isInitializing}>
              {isInitializing ? <LoaderCircle className="spin" size={15} /> : <Radio size={15} />}
              {signedIn ? "Retry loading data" : "Initialize live operations"}
            </Button>
          </div>
        )}
        {sandbox && riders.length === 0 && (
          <div className="map-empty map-empty--compact hud-panel">
            <div className="eyebrow">NO RIDER TELEMETRY</div>
            <p>Riders created by the sandbox will appear after their first location ping.</p>
          </div>
        )}
      </div>
      <aside className="tower-panel">
        <div className="panel-heading">
          <div>
            <div className="eyebrow">OPERATIONS FEED</div>
            <h2>Live orders <span className="count-chip">{activeOrders.length}</span></h2>
          </div>
          <span className="live-tag"><span /> LIVE</span>
        </div>
        {!sandbox && (
          <div className="contract-note">
            <CircleHelp size={15} />
            <span>The API has no global order-list endpoint. This panel shows orders created in this browser session.</span>
          </div>
        )}
        <div className="order-list">
          {activeOrders.length === 0 ? (
            <div className="list-empty">
              <PackageCheck size={22} />
              <span>No active orders</span>
              <small>Create an order in Order &amp; Tracking.</small>
            </div>
          ) : (
            activeOrders.map((entry) => (
              <button
                className="order-row"
                key={entry.order.id}
                onClick={() => onInspect(entry)}
              >
                <div className="order-row-top">
                  <span className="mono order-id">{entry.order.id.slice(0, 8).toUpperCase()}</span>
                  <span className={statusClass(entry.order.status)}>{entry.order.status.replace("_", " ")}</span>
                </div>
                <div className="order-row-mid">
                  <span>{money(entry.order.total)}</span>
                  <span className="mono eta-cell"><Clock3 size={12} /> {duration(entry.order.eta_seconds)}</span>
                </div>
                <div className="order-row-bottom">
                  <span>{entry.order.rider_id ? `Rider ${entry.order.rider_id.slice(0, 8)}` : "Unassigned"}</span>
                  <span className={statusClass(entry.order.payment_status)}>{entry.order.payment_status}</span>
                </div>
                {entry.order.delay_reason && entry.order.delay_reason !== "ON_TIME" && (
                  <div className="delay-line"><ArrowDownRight size={12} /> {entry.order.delay_reason}</div>
                )}
              </button>
            ))
          )}
        </div>
        <div className="panel-footer">
          <span><span className="legend-dot legend-dot--rider" /> Rider</span>
          <span><span className="legend-dot legend-dot--restaurant" /> Pickup</span>
          <span><span className="legend-dot legend-dot--customer" /> Drop-off</span>
        </div>
      </aside>
    </div>
  );
}

function Kpi({
  label,
  value,
  icon,
  tone,
}: {
  label: string;
  value: string;
  icon: ReactNode;
  tone?: "amber";
}) {
  return (
    <div className={`kpi ${tone ? `kpi--${tone}` : ""}`}>
      <div className="kpi-top">{icon}<span>{label}</span></div>
      <strong className="mono">{value}</strong>
    </div>
  );
}

function OrderWorkspace({
  sandbox,
  orders,
  form,
  setForm,
  theme,
  orderKey,
  selectedOrder,
  tracking,
  selectedOrderId,
  setSelectedOrderId,
  onCreate,
  onNewKey,
  onIdempotencyReplay,
  onIdempotencyConflict,
  isCreating,
  onPay,
  isPostingWebhook,
  replayAvailable,
  supportOpen,
  onInspect,
  onRefresh,
}: {
  sandbox: Sandbox | null;
  orders: LocalOrder[];
  form: {
    restaurantId: string;
    total: string;
    pickupLat: string;
    pickupLng: string;
    dropoffLat: string;
    dropoffLng: string;
  };
  setForm: Dispatch<SetStateAction<typeof form>>;
  theme: Theme;
  orderKey: string;
  selectedOrder: LocalOrder | null;
  tracking: ReturnType<typeof useOrderTracking>;
  selectedOrderId: string;
  setSelectedOrderId: (id: string) => void;
  onCreate: () => void;
  onNewKey: () => void;
  onIdempotencyReplay: () => void;
  onIdempotencyConflict: () => void;
  isCreating: boolean;
  onPay: (mode: "valid" | "forged" | "replay") => void;
  isPostingWebhook: boolean;
  replayAvailable: boolean;
  supportOpen: () => void;
  onInspect: (entry: LocalOrder) => void;
  onRefresh: (entry: LocalOrder) => void;
}) {
  const [idempotencyTest, setIdempotencyTest] = useState(false);
  const restaurantActors = sandbox?.restaurants ?? [];
  const payAvailable = Boolean(selectedOrder && selectedOrder.order.payment_status !== "PAID");
  const isBatched =
    Boolean(selectedOrder?.order.rider_id) &&
    orders.filter(
      ({ order }) =>
        order.rider_id === selectedOrder?.order.rider_id &&
        ["READY", "PICKED_UP"].includes(order.status),
    ).length > 1;
  return (
    <div className="page-scroll">
      <div className="page-content">
        <SectionHeading
          eyebrow="CUSTOMER WORKSPACE"
          title="Order & live tracking"
          detail="Place a real order, test idempotency, and follow backend-published events."
          action={
            <div className="order-picker">
              <span className="eyebrow">INSPECT ORDER</span>
              <select
                value={selectedOrderId}
                onChange={(event) => setSelectedOrderId(event.target.value)}
                aria-label="Select order to inspect"
              >
                <option value="">Choose an order</option>
                {orders.map(({ order }) => (
                  <option key={order.id} value={order.id}>
                    {order.id.slice(0, 8).toUpperCase()} · {order.status}
                  </option>
                ))}
              </select>
            </div>
          }
        />
        <div className="order-workspace-grid">
          <div className="stack-column">
            <div className="card">
              <div className="card-heading">
                <div className="card-icon card-icon--tomato"><ShoppingBag size={17} /></div>
                <div><h2>Compose order</h2><p>POST /api/orders</p></div>
                <span className="method-chip method-chip--post">POST</span>
              </div>
              {!sandbox && <div className="inline-notice"><CircleHelp size={15} /> Initialize the live sandbox to create a real order.</div>}
              <div className="form-grid">
                <label className="field field--wide">
                  <span>Restaurant</span>
                  <select
                    value={form.restaurantId}
                    onChange={(event) => setForm((value) => ({ ...value, restaurantId: event.target.value }))}
                    disabled={!restaurantActors.length}
                  >
                    <option value="">Select a sandbox restaurant</option>
                    {restaurantActors.map((actor) => (
                      <option key={actor.id} value={actor.id}>Restaurant · {actorShort(actor)}</option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span>Order total · USD</span>
                  <div className="input-prefix"><span>$</span><input type="number" min="0.01" step="0.01" value={form.total} onChange={(event) => setForm((value) => ({ ...value, total: event.target.value }))} /></div>
                </label>
                <div className="field field--wide">
                  <span>Pickup coordinates</span>
                  <div className="coordinate-fields">
                    <input className="mono" type="number" step="0.000001" aria-label="Pickup latitude" value={form.pickupLat} onChange={(event) => setForm((value) => ({ ...value, pickupLat: event.target.value }))} />
                    <input className="mono" type="number" step="0.000001" aria-label="Pickup longitude" value={form.pickupLng} onChange={(event) => setForm((value) => ({ ...value, pickupLng: event.target.value }))} />
                  </div>
                </div>
                <div className="field field--wide">
                  <span>Drop-off coordinates</span>
                  <div className="coordinate-fields">
                    <input className="mono" type="number" step="0.000001" aria-label="Drop-off latitude" value={form.dropoffLat} onChange={(event) => setForm((value) => ({ ...value, dropoffLat: event.target.value }))} />
                    <input className="mono" type="number" step="0.000001" aria-label="Drop-off longitude" value={form.dropoffLng} onChange={(event) => setForm((value) => ({ ...value, dropoffLng: event.target.value }))} />
                  </div>
                </div>
              </div>
              <div className="idempotency-row">
                <div>
                  <div className="eyebrow">IDEMPOTENCY KEY</div>
                  <code className="mono">{orderKey}</code>
                </div>
                <Button variant="quiet" className="icon-btn" title="Generate new idempotency key" onClick={onNewKey}><RefreshCw size={14} /></Button>
              </div>
              <div className="card-actions">
                <Button variant="primary" onClick={onCreate} disabled={isCreating || !sandbox}>
                  {isCreating ? <LoaderCircle className="spin" size={15} /> : <ArrowRight size={15} />}
                  Create order
                </Button>
                <label className="toggle-label">
                  <input type="checkbox" checked={idempotencyTest} onChange={(event) => setIdempotencyTest(event.target.checked)} />
                  <span className="toggle-ui" />
                  Idempotency test
                </label>
              </div>
              {idempotencyTest && (
                <div className="test-actions">
                  <Button variant="secondary" onClick={onIdempotencyReplay} disabled={!selectedOrder}>Replay same payload</Button>
                  <Button variant="quiet" onClick={onIdempotencyConflict} disabled={!selectedOrder}>Change payload · expect 409</Button>
                </div>
              )}
            </div>

            <div className="card">
              <div className="card-heading">
                <div className="card-icon card-icon--green"><CreditCard size={17} /></div>
                <div><h2>Payment webhook</h2><p>POST /api/payments/webhook · signed raw body</p></div>
                <span className="method-chip method-chip--post">HMAC</span>
              </div>
              {!import.meta.env.DEV && (
                <div className="inline-notice inline-notice--amber"><ShieldCheck size={15} /> Browser signing is disabled in production builds. Payment providers must sign webhooks server-side.</div>
              )}
              {import.meta.env.DEV && (
                <div className="inline-notice inline-notice--amber"><ShieldCheck size={15} /> Local evaluation only. A Vite-exposed secret is public; never use this flow in production.</div>
              )}
              <div className="webhook-target">
                <div><span className="eyebrow">TARGET EVENT</span><code>payment.succeeded</code></div>
                <div><span className="eyebrow">ORDER PAYMENT</span><span className={statusClass(selectedOrder?.order.payment_status ?? "PENDING")}>{selectedOrder?.order.payment_status ?? "SELECT ORDER"}</span></div>
              </div>
              <div className="webhook-actions">
                <Button variant="primary" onClick={() => onPay("valid")} disabled={!selectedOrder || !payAvailable || isPostingWebhook || !import.meta.env.DEV}>
                  {isPostingWebhook ? <LoaderCircle className="spin" size={14} /> : <ShieldCheck size={14} />} Pay order · valid
                </Button>
                <Button variant="secondary" onClick={() => onPay("forged")} disabled={!selectedOrder || isPostingWebhook || !import.meta.env.DEV}>
                  Test forged signature
                </Button>
                <Button variant="quiet" onClick={() => onPay("replay")} disabled={!selectedOrder || !replayAvailable || isPostingWebhook || !import.meta.env.DEV}>
                  Replay same event
                </Button>
              </div>
            </div>
          </div>

          <div className="stack-column">
            <div className="card tracking-card">
              <div className="card-heading">
                <div className="card-icon card-icon--blue"><MapPin size={17} /></div>
                <div><h2>Live order tracking</h2><p>GET /api/orders/:id/track · Server-Sent Events</p></div>
                <span className={`live-tag ${selectedOrder ? "live-tag--active" : ""}`}><span /> {selectedOrder ? "LIVE" : "STANDBY"}</span>
              </div>
              {selectedOrder ? (
                <>
                  <div className="tracking-map">
                    <MapCanvas
                      center={[
                        selectedOrder.payload.pickup_lat,
                        selectedOrder.payload.pickup_lng,
                      ]}
                      theme={theme}
                      riders={
                        (tracking.snapshot.rider_location ?? selectedOrder.order.rider_location)
                          ? [{
                              actorId: selectedOrder.order.rider_id ?? "assigned-rider",
                              location: {
                                lat: Number((tracking.snapshot.rider_location ?? selectedOrder.order.rider_location)!.lat),
                                lng: Number((tracking.snapshot.rider_location ?? selectedOrder.order.rider_location)!.lng),
                              },
                              assigned: 1,
                              online: true,
                            }]
                          : []
                      }
                      sandbox={null}
                      orders={[selectedOrder]}
                      focusOrderId={selectedOrder.order.id}
                      showSurge={false}
                    />
                    <div className="tracking-hud">
                      <div><span className="eyebrow">LIVE ETA</span><strong className="mono">{duration(tracking.snapshot.eta_seconds ?? selectedOrder.order.eta_seconds)}</strong></div>
                      <div><span className="eyebrow">ORDER STATUS</span><span className={statusClass(tracking.snapshot.status ?? selectedOrder.order.status)}>{(tracking.snapshot.status ?? selectedOrder.order.status).replace("_", " ")}</span></div>
                      <span className={`connection-pill connection-pill--${tracking.connection}`}><span />{tracking.connection}</span>
                    </div>
                  </div>
                  <StatusStepper status={tracking.snapshot.status ?? selectedOrder.order.status} />
                  <div className="tracking-info-row">
                    <span><span className="eyebrow">ORDER</span><code className="mono">{selectedOrder.order.id.slice(0, 12).toUpperCase()}</code></span>
                    <span><span className="eyebrow">SURGE</span><span className="mono">{selectedOrder.order.surge_multiplier.toFixed(2)}×</span></span>
                    {isBatched && <span><span className="eyebrow">ROUTE</span><span className="badge badge--blue">BATCHED</span></span>}
                    <span><span className="eyebrow">PAYMENT</span><span className={statusClass(selectedOrder.order.payment_status)}>{selectedOrder.order.payment_status}</span></span>
                  </div>
                  <div className="card-actions tracking-actions">
                    <Button variant="secondary" onClick={() => onInspect(selectedOrder)}><ExternalLink size={14} /> Inspect order</Button>
                    <Button variant="quiet" onClick={supportOpen}><Sparkles size={14} /> AI Support</Button>
                    <Button variant="quiet" className="icon-btn" title="Refresh order from API" onClick={() => onRefresh(selectedOrder)}><RefreshCw size={14} /></Button>
                  </div>
                </>
              ) : (
                <div className="tracking-empty">
                  <div className="empty-icon"><Radio size={19} /></div>
                  <strong>Select or create an order</strong>
                  <span>The tracker opens the backend SSE stream for a real order.</span>
                </div>
              )}
            </div>

            {selectedOrder && (
              <div className="card grounded-preview">
                <div className="grounded-icon"><Sparkles size={15} /></div>
                <div>
                  <div className="eyebrow">GROUNDED OPS SUPPORT</div>
                  <p>{selectedOrder.order.delay_reason ?? "Ask a question to classify current delivery delay."}</p>
                </div>
                <Button variant="quiet" onClick={supportOpen}>Open <ArrowRight size={13} /></Button>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function StatusStepper({ status }: { status: string }) {
  const activeIndex = ORDER_STATUSES.indexOf(status as (typeof ORDER_STATUSES)[number]);
  return (
    <div className="stepper">
      {ORDER_STATUSES.map((step, index) => (
        <div className={`step ${index <= activeIndex ? "is-complete" : ""} ${index === activeIndex ? "is-current" : ""}`} key={step}>
          <span className="step-dot">{index < activeIndex ? <Check size={11} /> : index + 1}</span>
          <span>{step.replace("_", " ")}</span>
        </div>
      ))}
    </div>
  );
}

function KitchenWorkspace({
  orders,
  actor,
  isPosting,
  onStatus,
  onInspect,
}: {
  orders: LocalOrder[];
  actor: Actor | null;
  isPosting: boolean;
  onStatus: (entry: LocalOrder, status: string) => void;
  onInspect: (entry: LocalOrder) => void;
}) {
  const columns = [
    { title: "Placed", statuses: ["PLACED"], tone: "tomato" },
    { title: "Accepted / preparing", statuses: ["ACCEPTED"], tone: "amber" },
    { title: "Ready for pickup", statuses: ["READY"], tone: "blue" },
  ];
  const inTransit = orders.filter(({ order }) => order.status === "PICKED_UP");
  return (
    <div className="page-scroll">
      <div className="page-content kitchen-page">
        <SectionHeading
          eyebrow="RESTAURANT WORKSPACE"
          title="Kitchen display"
          detail={actor ? `Signed in as restaurant ${actorShort(actor)} · status transitions are enforced by the API.` : "Initialize a sandbox and select a restaurant actor to operate orders."}
          action={<span className="queue-summary"><span className="live-dot" /> {orders.length} orders in queue</span>}
        />
        <div className="kanban">
          {columns.map((column) => {
            const columnOrders = orders.filter(({ order }) => column.statuses.includes(order.status));
            return (
              <section className="kanban-column" key={column.title}>
                <div className={`kanban-title kanban-title--${column.tone}`}>
                  <span className="kanban-dot" />
                  <h2>{column.title}</h2>
                  <span className="count-chip">{columnOrders.length}</span>
                </div>
                {inTransit.length > 0 && (
                  <section className="in-transit-section">
                    <div className="in-transit-heading"><Truck size={15} /><h2>Out for delivery</h2><span className="count-chip">{inTransit.length}</span></div>
                    <div className="in-transit-list">
                      {inTransit.map((entry) => (
                        <article className="in-transit-order" key={entry.order.id}>
                          <div><code className="mono">{entry.order.id.slice(0, 10).toUpperCase()}</code><span className={statusClass(entry.order.status)}>PICKED UP</span></div>
                          <Button variant="quiet" onClick={() => onStatus(entry, "CANCELLED")} disabled={isPosting || !actor}>Attempt cancel</Button>
                          <span className="payment-required-note">Cancellation after pickup is rejected by the backend state machine.</span>
                        </article>
                      ))}
                    </div>
                  </section>
                )}
                <div className="kanban-cards">
                  {columnOrders.map((entry) => (
                    <article className="kitchen-order" key={entry.order.id}>
                      <div className="kitchen-order-top">
                        <code className="mono">{entry.order.id.slice(0, 8).toUpperCase()}</code>
                        <button className="icon-button" aria-label="Inspect order" onClick={() => onInspect(entry)}><ExternalLink size={14} /></button>
                      </div>
                      <div className="kitchen-order-total">{money(entry.order.total)}</div>
                      <div className="kitchen-metadata">
                        <span><Clock3 size={13} /> {new Date(entry.order.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>
                        <span className={statusClass(entry.order.payment_status)}>{entry.order.payment_status}</span>
                      </div>
                      <div className="kitchen-route">
                        <span><span className="route-point route-point--pickup" /> Pickup <code>{entry.payload.pickup_lat.toFixed(3)}, {entry.payload.pickup_lng.toFixed(3)}</code></span>
                        <span><span className="route-point route-point--dropoff" /> Drop-off <code>{entry.payload.dropoff_lat.toFixed(3)}, {entry.payload.dropoff_lng.toFixed(3)}</code></span>
                      </div>
                      <div className="kitchen-actions">
                        {entry.order.status === "PLACED" && (
                          <Button variant="primary" className="full-button" onClick={() => onStatus(entry, "ACCEPTED")} disabled={isPosting || !actor}>
                            <Check size={14} /> Accept order
                          </Button>
                        )}
                        {entry.order.status === "ACCEPTED" && (
                          <Button variant="primary" className="full-button" onClick={() => onStatus(entry, "READY")} disabled={isPosting || !actor}>
                            <PackageCheck size={14} /> Mark ready
                          </Button>
                        )}
                        {entry.order.status === "READY" && (
                          <div className="dispatch-queued"><Radio size={13} /> Queued for async dispatch</div>
                        )}
                        {["PLACED", "ACCEPTED", "READY"].includes(entry.order.status) && (
                          <Button variant="quiet" className="cancel-button" onClick={() => onStatus(entry, "CANCELLED")} disabled={isPosting || !actor}>Cancel order</Button>
                        )}
                        {entry.order.status === "ACCEPTED" && entry.order.payment_status !== "PAID" && (
                          <span className="payment-required-note"><ShieldCheck size={12} /> This order is not paid. Accepting it will return PAYMENT_REQUIRED.</span>
                        )}
                      </div>
                    </article>
                  ))}
                  {columnOrders.length === 0 && <div className="kanban-empty">No orders in this stage</div>}
                </div>
              </section>
            );
          })}
        </div>
        <div className="contract-footnote"><CircleHelp size={14} /> The backend has no order collection endpoint. This board contains only orders created in this browser and saved locally.</div>
      </div>
    </div>
  );
}

function RiderWorkspace({
  riders,
  activeRider,
  onSelectRider,
  telemetry,
  now,
  offers,
  offerLoading,
  offersError,
  onRefreshOffers,
  onAcceptOffer,
  acceptingOffer,
  firstSeen,
  autoPing,
  onToggleAutoPing,
  orders,
  onStatus,
  isPosting,
}: {
  riders: Actor[];
  activeRider: Actor | null;
  onSelectRider: (id: string) => void;
  telemetry: Record<string, RiderTelemetry>;
  now: number;
  offers: Offer[];
  offerLoading: boolean;
  offersError: string;
  onRefreshOffers: () => void;
  onAcceptOffer: (offer: Offer) => void;
  acceptingOffer: string;
  firstSeen: Record<string, number>;
  autoPing: boolean;
  onToggleAutoPing: () => void;
  orders: LocalOrder[];
  onStatus: (entry: LocalOrder, status: string) => void;
  isPosting: boolean;
}) {
  const riderLocation = activeRider ? telemetry[activeRider.id] : undefined;
  const heartbeatRemaining = riderLocation
    ? Math.max(0, Math.ceil((60000 - (now - riderLocation.heartbeatAt)) / 1000))
    : 0;
  const capacity = activeRider?.capacity ?? 1;
  const assignedOrders = orders.filter(
    ({ order }) =>
      order.rider_id === activeRider?.id &&
      ["READY", "PICKED_UP"].includes(order.status),
  );
  const activeCount = assignedOrders.length;
  const capacityPercent = Math.min(100, (activeCount / capacity) * 100);
  const trips = orders.filter(({ order }) => order.rider_id === activeRider?.id);
  return (
    <div className="page-scroll">
      <div className="page-content rider-page">
        <SectionHeading
          eyebrow="RIDER WORKSPACE"
          title="Rider console"
          detail="Offer acceptance and location writes go directly to the rider endpoints."
          action={
            <div className="rider-picker">
              <Bike size={15} />
              <select value={activeRider?.id ?? ""} onChange={(event) => onSelectRider(event.target.value)} aria-label="Select rider">
                {!riders.length && <option value="">No riders available</option>}
                {riders.map((rider) => <option key={rider.id} value={rider.id}>Rider · {actorShort(rider)}</option>)}
              </select>
              <ChevronDown size={13} />
            </div>
          }
        />
        {activeRider ? (
          <>
            <div className="rider-overview-grid">
              <div className="card rider-identity">
                <div className="rider-avatar"><Bike size={21} /></div>
                <div className="rider-identity-main">
                  <span className="eyebrow">ACTIVE RIDER</span>
                  <strong>{actorShort(activeRider)}</strong>
                  <code className="mono">{activeRider.id}</code>
                </div>
                <span className={`availability ${heartbeatRemaining > 0 ? "is-online" : "is-offline"}`}>
                  <span /> {heartbeatRemaining > 0 ? "ONLINE" : "OFFLINE"}
                </span>
              </div>
              <div className="card capacity-card">
                <div className="mini-card-heading"><Gauge size={15} /><span>CAPACITY</span></div>
                <div className="capacity-value"><strong className="mono">{activeCount}</strong><span> / {capacity}</span></div>
                <div className="capacity-track"><span style={{ width: `${capacityPercent}%` }} /></div>
                <small>Observed assigned orders · API enforces capacity on accept</small>
              </div>
              <div className="card heartbeat-card">
                <div className="mini-card-heading"><Signal size={15} /><span>HEARTBEAT TTL</span></div>
                <div className="heartbeat-display">
                  <ProgressRing value={heartbeatRemaining / 60} color={heartbeatRemaining > 0 ? "#10b981" : "#ef4444"} />
                  <div><strong className="mono">{String(heartbeatRemaining).padStart(2, "0")}<small>s</small></strong><span>until offline</span></div>
                </div>
                <small>Redis alive key expires after 60 seconds.</small>
              </div>
            </div>

            <div className="rider-console-grid">
              <section className="card offers-card">
                <div className="card-heading">
                  <div className="card-icon card-icon--amber"><Radio size={17} /></div>
                  <div><h2>Incoming offers</h2><p>GET /api/riders/:id/offers · polls every 5s</p></div>
                  <button className="icon-button" title="Refresh offers" onClick={onRefreshOffers}><RefreshCw size={14} className={offerLoading ? "spin" : ""} /></button>
                </div>
                {offersError && <div className="inline-notice inline-notice--error"><CircleHelp size={14} /> {offersError}</div>}
                {offers.length ? (
                  <div className="offer-list">
                    {offers.map((offer) => {
                      const age = Math.max(0, Math.floor((now - (firstSeen[offer.offer_id] ?? now)) / 1000));
                      const remaining = Math.max(0, 30 - age);
                      return (
                        <article className="offer-card" key={offer.offer_id}>
                          <div className="offer-ring"><ProgressRing value={remaining / 30} color={remaining > 8 ? "#f59e0b" : "#ef4444"} /><span className="mono">{remaining}</span></div>
                          <div className="offer-details">
                            <span className="eyebrow">DISPATCH OFFER</span>
                            <code className="mono">{offer.offer_id.slice(0, 12).toUpperCase()}</code>
                            <span className="offer-order">Order <code>{offer.order_id.slice(0, 12).toUpperCase()}</code></span>
                          </div>
                          <Button variant="primary" onClick={() => onAcceptOffer(offer)} disabled={acceptingOffer === offer.offer_id}>
                            {acceptingOffer === offer.offer_id ? <LoaderCircle className="spin" size={14} /> : <Check size={14} />} Accept
                          </Button>
                        </article>
                      );
                    })}
                    <div className="contract-footnote"><Clock3 size={13} /> Countdown starts when this browser first sees an offer; expiry time is not included in the backend response. The backend decides whether acceptance is still valid.</div>
                  </div>
                ) : (
                  <div className="offers-empty">
                    <div className="empty-icon"><Radio size={19} /></div>
                    <strong>{offersError ? "Offers unavailable" : "No pending offers"}</strong>
                    <span>Offers are dispatched after a paid order is marked READY and the worker processes the queue.</span>
                  </div>
                )}
              </section>
              <section className="card telemetry-card">
                <div className="card-heading">
                  <div className="card-icon card-icon--blue"><Activity size={17} /></div>
                  <div><h2>Telemetry controls</h2><p>POST /api/riders/:id/location</p></div>
                  <span className={`telemetry-state ${autoPing ? "is-on" : ""}`}><span /> {autoPing ? "PINGING" : "PAUSED"}</span>
                </div>
                <div className="telemetry-coordinate">
                  <MapPin size={14} />
                  <span className="eyebrow">CURRENT LOCATION</span>
                  <code className="mono">{riderLocation ? `${riderLocation.location.lat.toFixed(5)}, ${riderLocation.location.lng.toFixed(5)}` : "No location ping yet"}</code>
                </div>
                <Button variant={autoPing ? "danger" : "primary"} className="full-button" onClick={onToggleAutoPing}>
                  {autoPing ? <WifiOff size={15} /> : <Wifi size={15} />}
                  {autoPing ? "Go silent · test 60s offline" : "Auto-ping every 5s"}
                </Button>
                <p className="telemetry-helper">
                  {autoPing
                    ? "Pings refresh the backend 60s alive key and smoothly move this rider toward an assigned trip."
                    : heartbeatRemaining > 0
                      ? "Auto-ping is paused. The rider remains online until the last heartbeat expires."
                      : "Rider is offline. Resume pings to restore the backend alive key."}
                </p>
              </section>
            </div>

            <section className="card trips-card">
              <div className="card-heading">
                <div className="card-icon card-icon--tomato"><Truck size={17} /></div>
                <div><h2>Assigned trips</h2><p>Order transitions are validated by the backend state machine.</p></div>
              </div>
              {trips.length ? (
                <div className="trip-list">
                  {trips.map((entry) => (
                    <div className="trip-row" key={entry.order.id}>
                      <div className="trip-id"><code className="mono">{entry.order.id.slice(0, 10).toUpperCase()}</code><span className={statusClass(entry.order.status)}>{entry.order.status.replace("_", " ")}</span></div>
                      <div className="trip-route"><span><MapPin size={13} /> {entry.payload.pickup_lat.toFixed(3)}, {entry.payload.pickup_lng.toFixed(3)}</span><ArrowRight size={14} /><span><MapPin size={13} /> {entry.payload.dropoff_lat.toFixed(3)}, {entry.payload.dropoff_lng.toFixed(3)}</span></div>
                      <div className="trip-actions">
                        {entry.order.status === "READY" && <Button variant="secondary" onClick={() => onStatus(entry, "PICKED_UP")} disabled={isPosting}>Confirm pickup</Button>}
                        {entry.order.status === "PICKED_UP" && <Button variant="primary" onClick={() => onStatus(entry, "DELIVERED")} disabled={isPosting}>Complete delivery</Button>}
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="trip-empty">No orders assigned to this rider yet.</div>
              )}
            </section>
          </>
        ) : (
          <div className="page-empty card">
            <div className="empty-icon"><Bike size={20} /></div>
            <h2>No rider actor</h2>
            <p>Initialize a live sandbox to create rider IDs and tokens from the backend.</p>
          </div>
        )}
        <div className="contract-footnote"><CircleHelp size={14} /> Rider capacity is returned at actor creation. Active count is derived from orders available in this browser; backend capacity checks remain authoritative.</div>
      </div>
    </div>
  );
}

function ProgressRing({ value, color }: { value: number; color: string }) {
  const radius = 17;
  const circumference = 2 * Math.PI * radius;
  const normalized = Math.min(1, Math.max(0, value));
  return (
    <svg className="progress-ring" viewBox="0 0 42 42" aria-hidden="true">
      <circle className="progress-track" cx="21" cy="21" r={radius} />
      <circle
        className="progress-value"
        cx="21"
        cy="21"
        r={radius}
        stroke={color}
        strokeDasharray={circumference}
        strokeDashoffset={circumference * (1 - normalized)}
      />
    </svg>
  );
}

function OrderDrawer({
  mode,
  entry,
  theme,
  center,
  riders,
  sandbox,
  allOrders,
  tracking,
  supportQuestion,
  setSupportQuestion,
  supportAnswer,
  isAskingSupport,
  onAsk,
  onClose,
  onSupport,
  onStatus,
}: {
  mode: DrawerMode;
  entry: LocalOrder;
  theme: Theme;
  center: [number, number];
  riders: Array<{ actorId: string; location: Location; assigned: number; online: boolean }>;
  sandbox: Sandbox | null;
  allOrders: LocalOrder[];
  tracking: ReturnType<typeof useOrderTracking>;
  supportQuestion: string;
  setSupportQuestion: (value: string) => void;
  supportAnswer: SupportResponse | null;
  isAskingSupport: boolean;
  onAsk: (question: string) => void;
  onClose: () => void;
  onSupport: () => void;
  onStatus: (status: string) => void;
}) {
  const currentStatus = tracking.snapshot.status ?? entry.order.status;
  const liveRiderLocation =
    tracking.snapshot.rider_location ?? entry.order.rider_location;
  const supportMode = mode === "support";
  return (
    <motion.div className="drawer-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
      <motion.aside
        className="side-drawer"
        initial={{ x: 520 }}
        animate={{ x: 0 }}
        exit={{ x: 520 }}
        transition={{ duration: 0.2, ease: "easeOut" }}
        onClick={(event) => event.stopPropagation()}
      >
        <div className="drawer-header">
          <div>
            <div className="eyebrow">{supportMode ? "GROUNDED ASSISTANCE" : "ORDER INSPECTOR"}</div>
            <h2>{supportMode ? "AI Support" : "Order details"}</h2>
          </div>
          <button className="icon-button" aria-label="Close drawer" onClick={onClose}><X size={18} /></button>
        </div>
        {supportMode ? (
          <div className="drawer-scroll support-drawer-content">
            <div className="support-order-context">
              <div><span className="eyebrow">ORDER</span><code className="mono">{entry.order.id.slice(0, 12).toUpperCase()}</code></div>
              <div><span className="eyebrow">LIVE STATE</span><span className={statusClass(currentStatus)}>{currentStatus}</span></div>
              <div><span className="eyebrow">ETA</span><code className="mono">{duration(tracking.snapshot.eta_seconds ?? entry.order.eta_seconds)}</code></div>
            </div>
            <div className="support-chips">
              <button onClick={() => { setSupportQuestion("Where is my order?"); onAsk("Where is my order?"); }}>Where is my order?</button>
              <button onClick={() => { setSupportQuestion("Why is it late?"); onAsk("Why is it late?"); }}>Why is it late?</button>
            </div>
            <form className="support-form" onSubmit={(event) => { event.preventDefault(); if (supportQuestion.trim()) onAsk(supportQuestion.trim()); }}>
              <textarea value={supportQuestion} onChange={(event) => setSupportQuestion(event.target.value)} placeholder="Ask about this order…" rows={3} />
              <Button variant="primary" type="submit" disabled={isAskingSupport || !supportQuestion.trim()}>
                {isAskingSupport ? <LoaderCircle className="spin" size={14} /> : <Send size={14} />} Ask support
              </Button>
            </form>
            {isAskingSupport && <div className="support-loading"><LoaderCircle className="spin" size={16} /> Checking live order facts…</div>}
            {supportAnswer && (
              <motion.div className="support-answer" initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }}>
                <div className="answer-heading"><Sparkles size={15} /><span>BACKEND-GROUNDED ANSWER</span></div>
                <p>{supportAnswer.answer}</p>
                <div className="grounded-ops-card">
                  <div className="eyebrow">GROUNDED OPS CARD</div>
                  <div><span>Status</span><span className={statusClass(supportAnswer.status)}>{supportAnswer.status}</span></div>
                  <div><span>ETA</span><code className="mono">{duration(supportAnswer.eta_seconds)}</code></div>
                  <div><span>Delay classification</span><code className="mono">{supportAnswer.delay_reason}</code></div>
                  {supportAnswer.rider_location && <div><span>Rider coordinates</span><code className="mono">{Number(supportAnswer.rider_location.lat).toFixed(5)}, {Number(supportAnswer.rider_location.lng).toFixed(5)}</code></div>}
                </div>
              </motion.div>
            )}
            <div className="contract-footnote"><CircleHelp size={13} /> This answer and classification come from POST /api/support/ask. When no AI provider is configured, the backend uses deterministic order facts.</div>
          </div>
        ) : (
          <div className="drawer-scroll">
            <div className="drawer-map">
              <MapCanvas
                center={liveRiderLocation ? [Number(liveRiderLocation.lat), Number(liveRiderLocation.lng)] : center}
                theme={theme}
                riders={
                  liveRiderLocation
                    ? [{
                        actorId: entry.order.rider_id ?? "assigned-rider",
                        location: { lat: Number(liveRiderLocation.lat), lng: Number(liveRiderLocation.lng) },
                        assigned: 1,
                        online: true,
                      }]
                    : riders.filter((item) => item.actorId === entry.order.rider_id)
                }
                sandbox={sandbox}
                orders={allOrders}
                focusOrderId={entry.order.id}
                showSurge={false}
              />
              <span className={`connection-pill connection-pill--${tracking.connection}`}><span />{tracking.connection}</span>
            </div>
            <div className="drawer-order-title">
              <div><span className="eyebrow">ORDER ID</span><code className="mono">{entry.order.id}</code></div>
              <span className={statusClass(currentStatus)}>{currentStatus.replace("_", " ")}</span>
            </div>
            <div className="detail-grid">
              <Detail label="Total" value={money(entry.order.total)} />
              <Detail label="Payment" value={entry.order.payment_status} badge />
              <Detail label="ETA" value={duration(tracking.snapshot.eta_seconds ?? entry.order.eta_seconds)} mono />
              <Detail label="Surge" value={`${entry.order.surge_multiplier.toFixed(2)}×`} mono />
              <Detail label="Customer" value={actorShort(entry.customer)} mono />
              <Detail label="Rider" value={entry.order.rider_id?.slice(0, 8) ?? "Unassigned"} mono />
            </div>
            <div className="detail-block">
              <div className="eyebrow">LIVE STATUS</div>
              <StatusStepper status={currentStatus} />
            </div>
            <div className="detail-block">
              <div className="eyebrow">OPERATIONS CLASSIFICATION</div>
              <div className="classification-row">
                <span>Delay reason</span>
                {entry.order.delay_reason
                  ? <span className={statusClass(entry.order.delay_reason === "ON_TIME" ? "PAID" : "PREPARING")}>{entry.order.delay_reason}</span>
                  : <span className="text-muted">Not classified yet</span>}
              </div>
            </div>
            {["PLACED", "ACCEPTED", "READY"].includes(currentStatus) && (
              <div className="drawer-actions">
                {currentStatus === "PLACED" && <Button variant="primary" className="full-button" onClick={() => onStatus("ACCEPTED")}><Check size={14} /> Accept order</Button>}
                {currentStatus === "ACCEPTED" && <Button variant="primary" className="full-button" onClick={() => onStatus("READY")}><PackageCheck size={14} /> Mark ready</Button>}
                <Button variant="quiet" className="full-button" onClick={() => onStatus("CANCELLED")}>Cancel order</Button>
              </div>
            )}
            {currentStatus === "READY" && <div className="dispatch-queued"><Radio size={13} /> Queued for async dispatch</div>}
            {currentStatus === "PICKED_UP" && (
              <Button variant="quiet" className="full-button drawer-actions" onClick={() => onStatus("CANCELLED")}>Attempt cancellation after pickup</Button>
            )}
            <Button variant="secondary" className="full-button drawer-support-button" onClick={onSupport}><Sparkles size={14} /> Open AI Support</Button>
          </div>
        )}
      </motion.aside>
    </motion.div>
  );
}

function Detail({
  label,
  value,
  badge,
  mono,
}: {
  label: string;
  value: string;
  badge?: boolean;
  mono?: boolean;
}) {
  return (
    <div className="detail-item">
      <span className="eyebrow">{label}</span>
      {badge ? <span className={statusClass(value)}>{value}</span> : <strong className={mono ? "mono" : ""}>{value}</strong>}
    </div>
  );
}

function NetworkInspector({
  entries,
  onClose,
  onClear,
}: {
  entries: NetworkEntry[];
  onClose: () => void;
  onClear: () => void;
}) {
  return (
    <motion.section
      className="network-drawer"
      initial={{ y: 420, opacity: 0 }}
      animate={{ y: 0, opacity: 1 }}
      exit={{ y: 420, opacity: 0 }}
      transition={{ duration: 0.2, ease: "easeOut" }}
    >
      <div className="network-header">
        <div><Activity size={15} /><strong>Network Inspector</strong><span>{entries.length} requests</span></div>
        <div className="network-header-actions">
          <Button variant="quiet" onClick={onClear}>Clear</Button>
          <button className="icon-button" aria-label="Close inspector" onClick={onClose}><X size={16} /></button>
        </div>
      </div>
      <div className="network-table-wrap">
        <table className="network-table">
          <thead><tr><th>TIME</th><th>METHOD</th><th>REQUEST</th><th>STATUS</th><th>LATENCY</th><th>BACKEND ERROR</th></tr></thead>
          <tbody>
            {entries.map((entry) => (
              <tr key={entry.id}>
                <td className="mono">{new Date(entry.createdAt).toLocaleTimeString()}</td>
                <td><span className={`method-chip method-chip--${entry.method.toLowerCase()}`}>{entry.method}</span></td>
                <td className="mono network-path">{entry.path}</td>
                <td><span className={`http-code ${typeof entry.status === "number" && entry.status >= 400 ? "is-error" : ""}`}>{entry.status}</span></td>
                <td className="mono">{entry.latency} ms</td>
                <td>{entry.error ? <span className="network-error"><code>{entry.error}</code> {entry.message}</span> : <span className="text-muted">—</span>}</td>
              </tr>
            ))}
            {!entries.length && <tr><td colSpan={6} className="network-empty">No requests captured yet.</td></tr>}
          </tbody>
        </table>
      </div>
    </motion.section>
  );
}

async function createWebhookSignature(rawBody: string, timestamp: number, secret: string) {
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const digest = await crypto.subtle.sign(
    "HMAC",
    key,
    new TextEncoder().encode(`${timestamp}.${rawBody}`),
  );
  const hex = Array.from(new Uint8Array(digest), (byte) =>
    byte.toString(16).padStart(2, "0"),
  ).join("");
  return `t=${timestamp},v1=${hex}`;
}

