import type { Session } from "@supabase/supabase-js";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import {
  API_BASE_URL,
  ApiError,
  apiRequest,
  authHeaders,
  describeError,
} from "./client";
import { supabase } from "./supabase";
import type { OrderOut } from "./types";

interface CurrentUser {
  id: string;
  role: "customer" | "restaurant" | "rider" | "admin";
}

interface Restaurant {
  id: string;
  name: string;
  lat: number;
  lng: number;
}

interface MenuItem {
  id: string;
  restaurant_id: string;
  name: string;
  description: string | null;
  price: number;
  is_available: boolean;
}

interface RazorpayOrder {
  key_id: string;
  order_id: string;
  amount: number;
  currency: "INR";
}

interface RazorpayCheckoutResult {
  razorpay_payment_id: string;
  razorpay_order_id: string;
  razorpay_signature: string;
}

interface RazorpayOptions {
  key: string;
  amount: number;
  currency: string;
  name: string;
  description: string;
  order_id: string;
  prefill: { email: string };
  handler: (result: RazorpayCheckoutResult) => void;
  modal: { ondismiss: () => void };
}

declare global {
  interface Window {
    Razorpay?: new (options: RazorpayOptions) => { open: () => void };
  }
}

async function loadRazorpay(): Promise<void> {
  if (window.Razorpay) return;
  await new Promise<void>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = "https://checkout.razorpay.com/v1/checkout.js";
    script.onload = () => resolve();
    script.onerror = () => reject(new Error("Unable to load Razorpay Checkout"));
    document.head.appendChild(script);
  });
  if (!window.Razorpay) {
    throw new Error("Razorpay Checkout did not initialize");
  }
}

function currency(value: number): string {
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
  }).format(value);
}

export default function ProductionApp() {
  const queryClient = useQueryClient();
  const [session, setSession] = useState<Session | null>(null);
  const [sessionLoading, setSessionLoading] = useState(true);
  const [authBusy, setAuthBusy] = useState(false);
  const [authMode, setAuthMode] = useState<"signin" | "signup">("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [notice, setNotice] = useState("");
  const [restaurantId, setRestaurantId] = useState("");
  const [quantities, setQuantities] = useState<Record<string, number>>({});
  const [dropoffLat, setDropoffLat] = useState("");
  const [dropoffLng, setDropoffLng] = useState("");
  const [busyOrder, setBusyOrder] = useState(false);
  const [newRestaurant, setNewRestaurant] = useState({
    id: "",
    name: "",
    lat: "",
    lng: "",
  });
  const [newMenuItem, setNewMenuItem] = useState({
    name: "",
    description: "",
    price: "",
  });
  const [priceDrafts, setPriceDrafts] = useState<Record<string, string>>({});
  const [newRider, setNewRider] = useState({ id: "", capacity: "1" });

  useEffect(() => {
    if (!supabase) {
      setSessionLoading(false);
      return;
    }

    let active = true;
    const {
      data: { subscription },
    } = supabase.auth.onAuthStateChange((_event, nextSession) => {
      setSession(nextSession);
      setNotice("");
      void queryClient.invalidateQueries();
    });
    void supabase.auth
      .getSession()
      .then(({ data, error }) => {
        if (!active) return;
        if (error) setNotice(error.message);
        setSession(data.session);
      })
      .catch((error: unknown) => {
        if (active) setNotice(describeError(error));
      })
      .finally(() => {
        if (active) setSessionLoading(false);
      });

    return () => {
      active = false;
      subscription.unsubscribe();
    };
  }, [queryClient]);

  const token = session?.access_token ?? "";
  const userQuery = useQuery({
    queryKey: ["current-user", token],
    enabled: Boolean(token),
    queryFn: () =>
      apiRequest<CurrentUser>("/api/me", { headers: authHeaders(token) }),
    retry: false,
  });
  const user = userQuery.data;
  const restaurantsQuery = useQuery({
    queryKey: ["restaurants"],
    enabled: Boolean(user),
    queryFn: () => apiRequest<Restaurant[]>("/api/restaurants"),
  });
  const restaurants = restaurantsQuery.data ?? [];
  const selectedRestaurant = restaurants.find((item) => item.id === restaurantId);
  const menuQuery = useQuery({
    queryKey: ["menu", restaurantId, user?.role],
    enabled: Boolean(user && restaurantId),
    queryFn: () =>
      apiRequest<MenuItem[]>(
        user?.role === "admin"
          ? `/api/admin/restaurants/${encodeURIComponent(restaurantId)}/menu`
          : `/api/restaurants/${encodeURIComponent(restaurantId)}/menu`,
        user?.role === "admin" ? { headers: authHeaders(token) } : {},
      ),
  });
  const ordersQuery = useQuery({
    queryKey: ["orders", token],
    enabled: Boolean(user),
    queryFn: () =>
      apiRequest<OrderOut[]>("/api/orders", { headers: authHeaders(token) }),
    refetchInterval: 5000,
  });
  const menuItems = menuQuery.data ?? [];
  const cartTotal = useMemo(
    () =>
      menuItems.reduce(
        (total, item) => total + item.price * (quantities[item.id] ?? 0),
        0,
      ),
    [menuItems, quantities],
  );

  const riderOffersQuery = useQuery({
    queryKey: ["rider-offers", token, user?.id],
    enabled: user?.role === "rider",
    queryFn: () =>
      apiRequest<{ offers: Array<{ offer_id: string; order_id: string }> }>(
        `/api/riders/${encodeURIComponent(user!.id)}/offers`,
        { headers: authHeaders(token) },
      ),
    refetchInterval: 5000,
  });

  async function submitAuth(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!supabase) {
      setNotice("Set the Supabase URL and anon key in the frontend environment.");
      return;
    }
    setAuthBusy(true);
    setNotice("");
    try {
      if (authMode === "signin") {
        const { error } = await supabase.auth.signInWithPassword({ email, password });
        if (error) throw error;
      } else {
        const { data, error } = await supabase.auth.signUp({ email, password });
        if (error) throw error;
        if (!data.session) {
          setNotice(
            "Check your email to confirm the account. An administrator must assign your app role before you can use the service.",
          );
        } else {
          setNotice(
            "Account created. An administrator must assign your app role before you can use the service.",
          );
        }
      }
    } catch (error) {
      setNotice(describeError(error));
    } finally {
      setAuthBusy(false);
    }
  }

  async function signInWithGoogle() {
    if (!supabase) {
      setNotice("Set the Supabase URL and anon key in the frontend environment.");
      return;
    }
    setAuthBusy(true);
    setNotice("");
    try {
      const { error } = await supabase.auth.signInWithOAuth({
        provider: "google",
        options: { redirectTo: window.location.origin },
      });
      if (error) throw error;
    } catch (error) {
      setNotice(describeError(error));
      setAuthBusy(false);
    }
  }

  async function signOut() {
    if (!supabase) return;
    const { error } = await supabase.auth.signOut();
    if (error) setNotice(error.message);
  }

  async function placeOrder(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!user || !session || !selectedRestaurant) return;
    const items = menuItems
      .filter((item) => (quantities[item.id] ?? 0) > 0)
      .map((item) => ({
        menu_item_id: item.id,
        quantity: quantities[item.id],
      }));
    if (!items.length) {
      setNotice("Choose at least one menu item.");
      return;
    }
    const lat = Number(dropoffLat);
    const lng = Number(dropoffLng);
    if (!Number.isFinite(lat) || lat < -90 || lat > 90) {
      setNotice("Enter a valid delivery latitude.");
      return;
    }
    if (!Number.isFinite(lng) || lng < -180 || lng > 180) {
      setNotice("Enter a valid delivery longitude.");
      return;
    }

    setBusyOrder(true);
    setNotice("");
    try {
      const order = await apiRequest<OrderOut>(
        "/api/orders",
        {
          method: "POST",
          headers: {
            ...authHeaders(session.access_token),
            "Idempotency-Key": crypto.randomUUID(),
          },
          body: JSON.stringify({
            restaurant_id: selectedRestaurant.id,
            items,
            pickup_lat: selectedRestaurant.lat,
            pickup_lng: selectedRestaurant.lng,
            dropoff_lat: lat,
            dropoff_lng: lng,
          }),
        },
      );
      await queryClient.invalidateQueries({ queryKey: ["orders"] });
      await startPayment(order, session);
    } catch (error) {
      setNotice(describeError(error));
    } finally {
      setBusyOrder(false);
    }
  }

  async function startPayment(order: OrderOut, currentSession: Session) {
    const providerOrder = await apiRequest<RazorpayOrder>(
      "/api/payments/orders",
      {
        method: "POST",
        headers: authHeaders(currentSession.access_token),
        body: JSON.stringify({ order_id: order.id }),
      },
    );
    await loadRazorpay();
    const Checkout = window.Razorpay;
    if (!Checkout) throw new Error("Razorpay Checkout is unavailable");
    new Checkout({
      key: providerOrder.key_id,
      amount: providerOrder.amount,
      currency: providerOrder.currency,
      name: "Tomato Live",
      description: `Order ${order.id.slice(0, 8)}`,
      order_id: providerOrder.order_id,
      prefill: { email: currentSession.user.email ?? "" },
      handler: () => {
        setNotice("Payment submitted. The order will update after Razorpay confirms it.");
        void queryClient.invalidateQueries({ queryKey: ["orders"] });
      },
      modal: {
        ondismiss: () => setNotice("Checkout closed. You can retry payment from your orders."),
      },
    }).open();
  }

  async function updateOrderStatus(orderId: string, status: string) {
    try {
      await apiRequest(
        `/api/orders/${encodeURIComponent(orderId)}/status`,
        {
          method: "POST",
          headers: authHeaders(token),
          body: JSON.stringify({ status }),
        },
      );
      await queryClient.invalidateQueries({ queryKey: ["orders"] });
      setNotice(`Order updated to ${status}.`);
    } catch (error) {
      setNotice(describeError(error));
    }
  }

  async function acceptOffer(offerId: string) {
    if (!user) return;
    try {
      await apiRequest(
        `/api/riders/${encodeURIComponent(user.id)}/offers/${encodeURIComponent(offerId)}/accept`,
        { method: "POST", headers: authHeaders(token) },
      );
      await queryClient.invalidateQueries({ queryKey: ["orders"] });
      setNotice("Delivery offer accepted.");
    } catch (error) {
      setNotice(describeError(error));
    }
  }

  async function updateLocation() {
    if (!user || !navigator.geolocation) {
      setNotice("Location access is not available in this browser.");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      async ({ coords }) => {
        try {
          await apiRequest(
            `/api/riders/${encodeURIComponent(user.id)}/location`,
            {
              method: "POST",
              headers: authHeaders(token),
              body: JSON.stringify({ lat: coords.latitude, lng: coords.longitude }),
            },
          );
          setNotice("Rider location updated.");
        } catch (error) {
          setNotice(describeError(error));
        }
      },
      (error) => setNotice(error.message),
      { enableHighAccuracy: true, timeout: 10000 },
    );
  }

  async function createRestaurant(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      await apiRequest(
        "/api/admin/restaurants",
        {
          method: "POST",
          headers: authHeaders(token),
          body: JSON.stringify({
            id: newRestaurant.id,
            name: newRestaurant.name,
            lat: Number(newRestaurant.lat),
            lng: Number(newRestaurant.lng),
          }),
        },
      );
      await queryClient.invalidateQueries({ queryKey: ["restaurants"] });
      setNewRestaurant({ id: "", name: "", lat: "", lng: "" });
      setNotice("Restaurant added.");
    } catch (error) {
      setNotice(describeError(error));
    }
  }

  async function createMenuItem(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!restaurantId) return;
    try {
      await apiRequest(
        `/api/admin/restaurants/${encodeURIComponent(restaurantId)}/menu`,
        {
          method: "POST",
          headers: authHeaders(token),
          body: JSON.stringify({
            ...newMenuItem,
            price: newMenuItem.price,
          }),
        },
      );
      await queryClient.invalidateQueries({ queryKey: ["menu", restaurantId] });
      setNewMenuItem({ name: "", description: "", price: "" });
      setNotice("Menu item added.");
    } catch (error) {
      setNotice(describeError(error));
    }
  }

  async function updateMenuItem(item: MenuItem, changes: Partial<MenuItem>) {
    try {
      await apiRequest(
        `/api/admin/menu/${encodeURIComponent(item.id)}`,
        {
          method: "PATCH",
          headers: authHeaders(token),
          body: JSON.stringify(changes),
        },
      );
      await queryClient.invalidateQueries({ queryKey: ["menu", restaurantId] });
      setPriceDrafts((current) => {
        const next = { ...current };
        delete next[item.id];
        return next;
      });
      setNotice("Menu item updated.");
    } catch (error) {
      setNotice(describeError(error));
    }
  }

  async function createRider(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      await apiRequest(
        "/api/admin/riders",
        {
          method: "POST",
          headers: authHeaders(token),
          body: JSON.stringify({
            id: newRider.id,
            capacity: Number(newRider.capacity),
          }),
        },
      );
      setNewRider({ id: "", capacity: "1" });
      setNotice("Rider profile added.");
    } catch (error) {
      setNotice(describeError(error));
    }
  }

  if (sessionLoading) {
    return <main className="production-shell"><p>Loading your session…</p></main>;
  }

  if (!session) {
    return (
      <main className="production-auth">
        <form className="production-card production-auth-card" onSubmit={submitAuth}>
          <div className="eyebrow">TOMATO LIVE</div>
          <h1>{authMode === "signin" ? "Sign in" : "Create account"}</h1>
          <p>Use your Tomato Live account to access your orders and operations.</p>
          <button
            className="btn btn--secondary"
            type="button"
            disabled={authBusy}
            onClick={() => void signInWithGoogle()}
          >
            {authBusy ? "Please wait…" : "Continue with Google"}
          </button>
          <label>
            Email
            <input
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(event) => setEmail(event.target.value)}
            />
          </label>
          <label>
            Password
            <input
              type="password"
              autoComplete={authMode === "signin" ? "current-password" : "new-password"}
              minLength={8}
              required
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
          </label>
          <button className="btn btn--primary" disabled={authBusy}>
            {authBusy ? "Please wait…" : authMode === "signin" ? "Sign in" : "Sign up"}
          </button>
          <button
            className="production-link"
            type="button"
            onClick={() => {
              setAuthMode((mode) => (mode === "signin" ? "signup" : "signin"));
              setNotice("");
            }}
          >
            {authMode === "signin" ? "Create an account" : "Already have an account? Sign in"}
          </button>
          {notice && <p className="production-notice" role="status">{notice}</p>}
        </form>
      </main>
    );
  }

  if (userQuery.isLoading) {
    return <main className="production-shell"><p>Verifying your account…</p></main>;
  }

  if (!user) {
    const roleMissing =
      userQuery.error instanceof ApiError && userQuery.error.status === 403;
    const tokenRejected =
      userQuery.error instanceof ApiError && userQuery.error.status === 401;
    return (
      <main className="production-auth">
        <section className="production-card production-auth-card">
          <div className="eyebrow">ACCOUNT SETUP</div>
          <h1>{roleMissing ? "Role assignment required" : "Unable to verify account"}</h1>
          <p>{roleMissing
            ? "Ask an administrator to set app_metadata.tomato_role to customer, restaurant, rider, or admin, then sign in again."
            : tokenRejected
              ? "The API rejected this session token. Verify that the backend SUPABASE_URL matches the project used by the frontend, then sign out and sign in again."
            : "The API could not verify this Supabase session. Check your connection or sign in again."}</p>
          {userQuery.error && <p className="production-error">{describeError(userQuery.error)}</p>}
          <button className="btn btn--secondary" onClick={() => void signOut()}>
            Sign out
          </button>
        </section>
      </main>
    );
  }

  const orders = ordersQuery.data ?? [];
  const customerOrders = user.role === "customer";

  return (
    <main className="production-shell">
      <header className="production-header">
        <div>
          <div className="eyebrow">TOMATO LIVE</div>
          <h1>{user.role[0].toUpperCase() + user.role.slice(1)} workspace</h1>
          <p>{session.user.email} · {user.id}</p>
        </div>
        <button className="btn btn--secondary" onClick={() => void signOut()}>
          Sign out
        </button>
      </header>

      {notice && <p className="production-notice" role="status">{notice}</p>}

      {customerOrders && (
        <section className="production-card">
          <h2>Place an order</h2>
          <form className="production-form" onSubmit={placeOrder}>
            <label>
              Restaurant
              <select
                required
                value={restaurantId}
                onChange={(event) => {
                  setRestaurantId(event.target.value);
                  setQuantities({});
                }}
              >
                <option value="">Choose a restaurant</option>
                {restaurants.map((restaurant) => (
                  <option key={restaurant.id} value={restaurant.id}>{restaurant.name}</option>
                ))}
              </select>
            </label>
            {menuQuery.isLoading && <p>Loading menu…</p>}
            {menuItems.map((item) => (
              <label className="production-menu-item" key={item.id}>
                <span>
                  <strong>{item.name}</strong>
                  {item.description && <small>{item.description}</small>}
                  <small>{currency(item.price)}</small>
                </span>
                <input
                  type="number"
                  aria-label={`Quantity for ${item.name}`}
                  min={0}
                  max={50}
                  value={quantities[item.id] ?? 0}
                  onChange={(event) =>
                    setQuantities((current) => ({
                      ...current,
                      [item.id]: Number(event.target.value),
                    }))
                  }
                />
              </label>
            ))}
            <div className="production-grid">
              <label>Dropoff latitude<input required type="number" step="any" value={dropoffLat} onChange={(event) => setDropoffLat(event.target.value)} /></label>
              <label>Dropoff longitude<input required type="number" step="any" value={dropoffLng} onChange={(event) => setDropoffLng(event.target.value)} /></label>
            </div>
            <div className="production-total">
              <span>Estimated total (server calculates final charge)</span>
              <strong>{currency(cartTotal)}</strong>
            </div>
            <button className="btn btn--primary" disabled={busyOrder || !selectedRestaurant || !menuItems.length || cartTotal <= 0}>
              {busyOrder ? "Starting checkout…" : "Place order and pay"}
            </button>
          </form>
        </section>
      )}

      {user.role === "restaurant" && (
        <section className="production-card">
          <h2>Restaurant orders</h2>
          <OrderList
            orders={orders}
            onStatus={updateOrderStatus}
            actions={(order) =>
              order.status === "PLACED" && order.payment_status === "PAID"
                ? [["ACCEPTED", "Accept"]]
                : order.status === "ACCEPTED"
                  ? [["READY", "Mark ready"]]
                  : []
            }
          />
        </section>
      )}

      {user.role === "rider" && (
        <>
          <section className="production-card">
            <h2>Rider actions</h2>
            <button className="btn btn--secondary" onClick={() => updateLocation()}>
              Update my location
            </button>
            <h3>Delivery offers</h3>
            {(riderOffersQuery.data?.offers ?? []).map((offer) => (
              <div className="production-row" key={offer.offer_id}>
                <span>Order {offer.order_id}</span>
                <button className="btn btn--primary" onClick={() => void acceptOffer(offer.offer_id)}>Accept</button>
              </div>
            ))}
          </section>
          <section className="production-card">
            <h2>Assigned orders</h2>
            <OrderList
              orders={orders}
              onStatus={updateOrderStatus}
              actions={(order) =>
                order.status === "READY"
                  ? [["PICKED_UP", "Mark picked up"]]
                  : order.status === "PICKED_UP"
                    ? [["DELIVERED", "Mark delivered"]]
                    : []
              }
            />
          </section>
        </>
      )}

      {user.role === "admin" && (
        <>
          <section className="production-card">
            <h2>Add restaurant</h2>
            <p>Restaurant ID must be the Supabase user UUID assigned the restaurant role.</p>
            <form className="production-form" onSubmit={createRestaurant}>
              <label>Restaurant user ID<input required value={newRestaurant.id} onChange={(event) => setNewRestaurant((value) => ({ ...value, id: event.target.value }))} /></label>
              <label>Name<input required value={newRestaurant.name} onChange={(event) => setNewRestaurant((value) => ({ ...value, name: event.target.value }))} /></label>
              <div className="production-grid">
                <label>Latitude<input required type="number" step="any" value={newRestaurant.lat} onChange={(event) => setNewRestaurant((value) => ({ ...value, lat: event.target.value }))} /></label>
                <label>Longitude<input required type="number" step="any" value={newRestaurant.lng} onChange={(event) => setNewRestaurant((value) => ({ ...value, lng: event.target.value }))} /></label>
              </div>
              <button className="btn btn--primary">Add restaurant</button>
            </form>
          </section>
          <section className="production-card">
            <h2>Manage menu prices</h2>
            <label>
              Restaurant
              <select value={restaurantId} onChange={(event) => setRestaurantId(event.target.value)}>
                <option value="">Choose a restaurant</option>
                {restaurants.map((restaurant) => (
                  <option key={restaurant.id} value={restaurant.id}>{restaurant.name}</option>
                ))}
              </select>
            </label>
            {menuItems.map((item) => (
              <div className="production-row" key={item.id}>
                <span>{item.name} · {currency(item.price)}</span>
                <input
                  aria-label={`Price for ${item.name}`}
                  type="number"
                  min="0.01"
                  step="0.01"
                  value={priceDrafts[item.id] ?? String(item.price)}
                  onChange={(event) =>
                    setPriceDrafts((current) => ({
                      ...current,
                      [item.id]: event.target.value,
                    }))
                  }
                />
                <button
                  className="btn btn--secondary"
                  onClick={() =>
                    void updateMenuItem(item, {
                      price: Number(priceDrafts[item.id] ?? item.price),
                    })
                  }
                >
                  Save price
                </button>
                <button
                  className="btn btn--secondary"
                  onClick={() => void updateMenuItem(item, { is_available: !item.is_available })}
                >
                  {item.is_available ? "Hide" : "Publish"}
                </button>
              </div>
            ))}
            {restaurantId && (
              <form className="production-form" onSubmit={createMenuItem}>
                <label>Item name<input required value={newMenuItem.name} onChange={(event) => setNewMenuItem((value) => ({ ...value, name: event.target.value }))} /></label>
                <label>Description<input value={newMenuItem.description} onChange={(event) => setNewMenuItem((value) => ({ ...value, description: event.target.value }))} /></label>
                <label>Price (INR)<input required type="number" min="0.01" step="0.01" value={newMenuItem.price} onChange={(event) => setNewMenuItem((value) => ({ ...value, price: event.target.value }))} /></label>
                <button className="btn btn--primary">Add menu item</button>
              </form>
            )}
          </section>
          <section className="production-card">
            <h2>Provision rider</h2>
            <p>Rider ID must be the Supabase user UUID assigned the rider role.</p>
            <form className="production-form" onSubmit={createRider}>
              <label>Rider user ID<input required value={newRider.id} onChange={(event) => setNewRider((value) => ({ ...value, id: event.target.value }))} /></label>
              <label>Order capacity<input required type="number" min="1" max="10" value={newRider.capacity} onChange={(event) => setNewRider((value) => ({ ...value, capacity: event.target.value }))} /></label>
              <button className="btn btn--primary">Add rider</button>
            </form>
          </section>
        </>
      )}

      {customerOrders && (
        <section className="production-card">
          <h2>Your orders</h2>
          <OrderList
            orders={orders}
            onStatus={updateOrderStatus}
            actions={(order) => {
              const actions: Array<[string, string]> = [];
              if (order.payment_status !== "PAID" && order.status === "PLACED") {
                actions.push(["PAY", "Pay now"]);
              }
              if (order.status === "PLACED") actions.push(["CANCELLED", "Cancel"]);
              return actions;
            }}
            onPay={(order) => {
              if (session) void startPayment(order, session).catch((error) => setNotice(describeError(error)));
            }}
          />
        </section>
      )}

      <footer className="production-footer">API: {API_BASE_URL}</footer>
    </main>
  );
}

function OrderList({
  orders,
  onStatus,
  actions,
  onPay,
}: {
  orders: OrderOut[];
  onStatus: (orderId: string, status: string) => void;
  actions: (order: OrderOut) => Array<[string, string]>;
  onPay?: (order: OrderOut) => void;
}) {
  if (!orders.length) return <p>No orders yet.</p>;
  return (
    <div className="production-order-list">
      {orders.map((order) => (
        <article className="production-order" key={order.id}>
          <div>
            <strong>Order {order.id.slice(0, 8)}</strong>
            <span>{order.status} · {order.payment_status} · {currency(order.total)}</span>
            <small>{new Date(order.created_at).toLocaleString()}</small>
          </div>
          <div className="production-actions">
            {actions(order).map(([status, label]) => (
              <button
                className="btn btn--secondary"
                key={status}
                onClick={() => status === "PAY" ? onPay?.(order) : onStatus(order.id, status)}
              >
                {label}
              </button>
            ))}
          </div>
        </article>
      ))}
    </div>
  );
}
