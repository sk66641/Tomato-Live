import type { Session } from "@supabase/supabase-js";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  ArrowRight,
  Bike,
  ShieldCheck,
  ShoppingBag,
  Store,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import {
  API_BASE_URL,
  ApiError,
  apiRequest,
  authHeaders,
  describeError,
} from "./client";
import { supabase } from "./supabase";
import type {
  EvaluationParticipant,
  OrderOut,
  RiderProfile,
  Workspace,
  WorkspaceApplication,
} from "./types";

interface CurrentUser {
  id: string;
  role: "customer" | "restaurant" | "rider" | "admin";
  roles: Workspace[];
  evaluation_access?: boolean;
  evaluation_workspace_ids?: Record<Workspace, string>;
}

interface Restaurant {
  id: string;
  name: string;
  lat: number;
  lng: number;
  is_active: boolean;
}

interface MenuItem {
  id: string;
  restaurant_id: string;
  name: string;
  description: string | null;
  price: number;
  is_available: boolean;
}

const WORKSPACE_STORAGE_KEY = "tomato-live-workspace";
const WORKSPACES: Workspace[] = ["customer", "restaurant", "rider", "admin"];

function readWorkspace(): Workspace | null {
  const queryWorkspace = new URLSearchParams(window.location.search).get("workspace");
  if (queryWorkspace && WORKSPACES.includes(queryWorkspace as Workspace)) {
    return queryWorkspace as Workspace;
  }
  try {
    const storedWorkspace = sessionStorage.getItem(WORKSPACE_STORAGE_KEY);
    return storedWorkspace && WORKSPACES.includes(storedWorkspace as Workspace)
      ? (storedWorkspace as Workspace)
      : null;
  } catch {
    return null;
  }
}

function writeWorkspace(workspace: Workspace | null, replace = false) {
  const url = new URL(window.location.href);
  if (workspace) {
    url.searchParams.set("workspace", workspace);
  } else {
    url.searchParams.delete("workspace");
  }
  window.history[replace ? "replaceState" : "pushState"]({}, "", url);
  try {
    if (workspace) {
      sessionStorage.setItem(WORKSPACE_STORAGE_KEY, workspace);
    } else {
      sessionStorage.removeItem(WORKSPACE_STORAGE_KEY);
    }
  } catch {
    // URL state still supports direct navigation when session storage is unavailable.
  }
}

interface RazorpayOrder {
  key_id: string;
  order_id: string;
  amount: number;
  currency: "INR";
  evaluation_access?: boolean;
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
  const [selectedWorkspace, setSelectedWorkspace] = useState<Workspace | null>(
    readWorkspace,
  );
  const [authMode, setAuthMode] = useState<"signin" | "signup">("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [notice, setNotice] = useState("");
  const [applicationBusy, setApplicationBusy] = useState(false);
  const [restaurantApplicationForm, setRestaurantApplicationForm] = useState({
    name: "",
    lat: "",
    lng: "",
  });
  const [restaurantProfileForm, setRestaurantProfileForm] = useState({
    name: "",
    lat: "",
    lng: "",
  });
  const [vehicleType, setVehicleType] = useState("");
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
  const [menuDrafts, setMenuDrafts] = useState<
    Record<string, { name: string; description: string; price: string }>
  >({});
  const [priceDrafts, setPriceDrafts] = useState<Record<string, string>>({});
  const [newRider, setNewRider] = useState({ id: "", capacity: "1" });
  const refreshedApplications = useRef(new Set<string>());

  useEffect(() => {
    if (!supabase) {
      setSessionLoading(false);
      return;
    }

    let active = true;
    const {
      data: { subscription },
    } = supabase.auth.onAuthStateChange((event, nextSession) => {
      if (event === "SIGNED_IN" || event === "SIGNED_OUT") {
        setSelectedWorkspace(null);
        writeWorkspace(null, true);
      }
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

  useEffect(() => {
    const handlePopState = () => setSelectedWorkspace(readWorkspace());
    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, []);

  function chooseWorkspace(workspace: Workspace | null) {
    setSelectedWorkspace(workspace);
    writeWorkspace(workspace);
    setNotice("");
  }

  const token = session?.access_token ?? "";
  const userQuery = useQuery({
    queryKey: ["current-user", token],
    enabled: Boolean(token),
    queryFn: () =>
      apiRequest<CurrentUser>("/api/me", { headers: authHeaders(token) }),
    retry: false,
  });
  const user = userQuery.data;
  const activeUserId =
    user?.evaluation_access && selectedWorkspace
      ? user.evaluation_workspace_ids?.[selectedWorkspace] ?? user.id
      : user?.id;
  const applicationsQuery = useQuery({
    queryKey: ["workspace-applications", token],
    enabled: Boolean(user && !user.evaluation_access),
    refetchInterval: 10000,
    queryFn: () =>
      apiRequest<WorkspaceApplication[]>("/api/workspace-applications/mine", {
        headers: authHeaders(token, "customer"),
      }),
  });
  const applications = applicationsQuery.data ?? [];
  const adminApplicationsQuery = useQuery({
    queryKey: ["admin-workspace-applications", token],
    enabled: Boolean(user && !user.evaluation_access && selectedWorkspace === "admin"),
    queryFn: () =>
      apiRequest<WorkspaceApplication[]>("/api/admin/workspace-applications", {
        headers: authHeaders(token, "admin"),
      }),
  });
  const restaurantsQuery = useQuery({
    queryKey: ["restaurants", selectedWorkspace],
    enabled: Boolean(user),
    queryFn: () =>
      apiRequest<Restaurant[]>("/restaurants", {
        headers: authHeaders(token, selectedWorkspace ?? undefined),
      }),
  });
  const restaurants = restaurantsQuery.data ?? [];
  const ownedRestaurant = restaurants.find((item) => item.id === activeUserId);
  const selectedRestaurant = restaurants.find((item) => item.id === restaurantId);
  const menuQuery = useQuery({
    queryKey: ["menu", restaurantId, selectedWorkspace],
    enabled: Boolean(
      user && restaurantId && (selectedWorkspace === "customer" || selectedWorkspace === "admin"),
    ),
    queryFn: () =>
      apiRequest<MenuItem[]>(
        selectedWorkspace === "admin"
          ? `/api/admin/restaurants/${encodeURIComponent(restaurantId)}/menu`
          : `/restaurants/${encodeURIComponent(restaurantId)}/menu`,
        selectedWorkspace === "admin"
          ? { headers: authHeaders(token, "admin") }
          : {},
      ),
  });
  const ordersQuery = useQuery({
    queryKey: ["orders", token, selectedWorkspace],
    enabled: Boolean(user && selectedWorkspace),
    queryFn: () =>
      apiRequest<OrderOut[]>("/api/orders", {
        headers: authHeaders(token, selectedWorkspace ?? undefined),
      }),
    refetchInterval: 5000,
  });
  const ownedMenuQuery = useQuery({
    queryKey: ["owned-menu", token, activeUserId],
    enabled: Boolean(user && activeUserId && selectedWorkspace === "restaurant"),
    queryFn: () =>
      apiRequest<MenuItem[]>(
        `/restaurants/${encodeURIComponent(activeUserId!)}/menu`,
        { headers: authHeaders(token, "restaurant") },
      ),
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
    queryKey: ["rider-offers", token, activeUserId],
    enabled: selectedWorkspace === "rider" && Boolean(user && activeUserId),
    queryFn: () =>
      apiRequest<{ offers: Array<{ offer_id: string; order_id: string }> }>(
        `/api/riders/${encodeURIComponent(activeUserId!)}/offers`,
        { headers: authHeaders(token, "rider") },
      ),
    refetchInterval: 5000,
  });
  const evaluationParticipantsQuery = useQuery({
    queryKey: ["evaluation-users", token],
    enabled: Boolean(user?.evaluation_access && selectedWorkspace === "admin"),
    queryFn: () =>
      apiRequest<EvaluationParticipant[]>("/api/admin/evaluation-participants", {
        headers: authHeaders(token, "admin"),
      }),
  });
  const evaluationRidersQuery = useQuery({
    queryKey: ["evaluation-riders", token],
    enabled: Boolean(user?.evaluation_access && selectedWorkspace === "admin"),
    queryFn: () =>
      apiRequest<RiderProfile[]>("/api/admin/riders", {
        headers: authHeaders(token, "admin"),
      }),
  });

  useEffect(() => {
    if (!ownedRestaurant) return;
    setRestaurantProfileForm({
      name: ownedRestaurant.name,
      lat: String(ownedRestaurant.lat),
      lng: String(ownedRestaurant.lng),
    });
  }, [ownedRestaurant]);

  useEffect(() => {
    if (!supabase || !user || !applicationsQuery.data) return;
    const approvedApplication = applicationsQuery.data.find(
      (application) =>
        application.status === "approved" &&
        !user.roles.includes(application.workspace),
    );
    if (!approvedApplication) return;
    const refreshKey = `${user.id}:${approvedApplication.workspace}`;
    if (refreshedApplications.current.has(refreshKey)) return;
    void supabase.auth
      .refreshSession()
      .then(({ data, error }) => {
        if (error) {
          setNotice(error.message);
          return;
        }
        if (!data.session) {
          setNotice("Approved access could not be refreshed. Sign in again to continue.");
          return;
        }
        refreshedApplications.current.add(refreshKey);
        setSession(data.session);
      })
      .catch((error: unknown) => setNotice(describeError(error)));
  }, [applicationsQuery.data, user]);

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
            "Check your email to confirm your account, then sign in to choose a workspace.",
          );
        } else {
          setNotice(
            "Account created. Check your email to confirm your address, then sign in to choose a workspace.",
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

  async function submitRestaurantApplication(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setApplicationBusy(true);
    setNotice("");
    try {
      await apiRequest<WorkspaceApplication>(
        "/api/workspace-applications/restaurant",
        {
          method: "POST",
          headers: authHeaders(token, "customer"),
          body: JSON.stringify({
            restaurant_name: restaurantApplicationForm.name,
            lat: Number(restaurantApplicationForm.lat),
            lng: Number(restaurantApplicationForm.lng),
          }),
        },
      );
      await queryClient.invalidateQueries({
        queryKey: ["workspace-applications", token],
      });
      setNotice("Restaurant application submitted for review.");
    } catch (error) {
      setNotice(describeError(error));
    } finally {
      setApplicationBusy(false);
    }
  }

  async function submitRiderApplication(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setApplicationBusy(true);
    setNotice("");
    try {
      await apiRequest<WorkspaceApplication>(
        "/api/workspace-applications/rider",
        {
          method: "POST",
          headers: authHeaders(token, "customer"),
          body: JSON.stringify({ vehicle_type: vehicleType }),
        },
      );
      await queryClient.invalidateQueries({
        queryKey: ["workspace-applications", token],
      });
      setNotice("Delivery partner application submitted for review.");
    } catch (error) {
      setNotice(describeError(error));
    } finally {
      setApplicationBusy(false);
    }
  }

  async function reviewWorkspaceApplication(
    application: WorkspaceApplication,
    decision: "approved" | "rejected",
  ) {
    try {
      await apiRequest<WorkspaceApplication>(
        `/api/admin/workspace-applications/${encodeURIComponent(application.id)}/review`,
        {
          method: "POST",
          headers: authHeaders(token, "admin"),
          body: JSON.stringify({ decision }),
        },
      );
      await queryClient.invalidateQueries({
        queryKey: ["admin-workspace-applications", token],
      });
      setNotice(`Application ${decision}.`);
    } catch (error) {
      setNotice(describeError(error));
    }
  }

  async function createOwnerMenuItem(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!user || !activeUserId) return;
    try {
      await apiRequest(
        `/restaurants/${encodeURIComponent(activeUserId)}/menu`,
        {
          method: "POST",
          headers: authHeaders(token, "restaurant"),
          body: JSON.stringify({
            name: newMenuItem.name,
            description: newMenuItem.description || null,
            price: newMenuItem.price,
          }),
        },
      );
      setNewMenuItem({ name: "", description: "", price: "" });
      await queryClient.invalidateQueries({ queryKey: ["owned-menu", token, activeUserId] });
      setNotice("Menu item added.");
    } catch (error) {
      setNotice(describeError(error));
    }
  }

  async function updateOwnerMenuItem(item: MenuItem, changes: Partial<MenuItem>) {
    if (!user || !activeUserId) return;
    try {
      await apiRequest(
        `/restaurants/${encodeURIComponent(activeUserId)}/menu/${encodeURIComponent(item.id)}`,
        {
          method: "PATCH",
          headers: authHeaders(token, "restaurant"),
          body: JSON.stringify(changes),
        },
      );
      await queryClient.invalidateQueries({ queryKey: ["owned-menu", token, activeUserId] });
    } catch (error) {
      setNotice(describeError(error));
    }
  }

  async function deleteOwnerMenuItem(item: MenuItem) {
    if (!activeUserId) return;
    try {
      await apiRequest(
        `/restaurants/${encodeURIComponent(activeUserId)}/menu/${encodeURIComponent(item.id)}`,
        {
          method: "DELETE",
          headers: authHeaders(token, "restaurant"),
        },
      );
      await queryClient.invalidateQueries({
        queryKey: ["owned-menu", token, activeUserId],
      });
      setNotice("Menu item deleted. Existing order history is preserved.");
    } catch (error) {
      setNotice(describeError(error));
    }
  }

  async function updateOwnerRestaurantProfile(
    event: FormEvent<HTMLFormElement>,
  ) {
    event.preventDefault();
    if (!user || !activeUserId) return;
    try {
      await apiRequest(
        `/restaurants/${encodeURIComponent(activeUserId)}`,
        {
          method: "PATCH",
          headers: authHeaders(token, "restaurant"),
          body: JSON.stringify({
            name: restaurantProfileForm.name,
            lat: Number(restaurantProfileForm.lat),
            lng: Number(restaurantProfileForm.lng),
          }),
        },
      );
      await queryClient.invalidateQueries({ queryKey: ["restaurants"] });
      setNotice("Restaurant profile updated.");
    } catch (error) {
      setNotice(describeError(error));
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
            ...authHeaders(session.access_token, "customer"),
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
        headers: authHeaders(currentSession.access_token, "customer"),
        body: JSON.stringify({ order_id: order.id }),
      },
    );
    if (user?.evaluation_access) {
      await apiRequest<{ paid: boolean; simulated: boolean }>(
        "/api/payments/evaluation/complete",
        {
          method: "POST",
          headers: authHeaders(currentSession.access_token, "customer"),
          body: JSON.stringify({ order_id: order.id }),
        },
      );
      await queryClient.invalidateQueries({ queryKey: ["orders"] });
      setNotice("Evaluation payment complete — no real payment was taken.");
      return;
    }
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
          headers: authHeaders(token, selectedWorkspace ?? undefined),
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
    if (!user || !activeUserId) return;
    try {
      await apiRequest(
        `/api/riders/${encodeURIComponent(activeUserId)}/offers/${encodeURIComponent(offerId)}/accept`,
        { method: "POST", headers: authHeaders(token, "rider") },
      );
      await queryClient.invalidateQueries({ queryKey: ["orders"] });
      setNotice("Delivery offer accepted.");
    } catch (error) {
      setNotice(describeError(error));
    }
  }

  async function updateLocation() {
    if (!user || !activeUserId || !navigator.geolocation) {
      setNotice("Location access is not available in this browser.");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      async ({ coords }) => {
        try {
          await apiRequest(
            `/api/riders/${encodeURIComponent(activeUserId)}/location`,
            {
              method: "POST",
              headers: authHeaders(token, "rider"),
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
          headers: authHeaders(token, "admin"),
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
          headers: authHeaders(token, "admin"),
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
          headers: authHeaders(token, "admin"),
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

  async function deleteAdminMenuItem(item: MenuItem) {
    try {
      await apiRequest(`/api/admin/menu/${encodeURIComponent(item.id)}`, {
        method: "DELETE",
        headers: authHeaders(token, "admin"),
      });
      await queryClient.invalidateQueries({ queryKey: ["menu", restaurantId] });
      setNotice("Menu item deleted. Existing order history is preserved.");
    } catch (error) {
      setNotice(describeError(error));
    }
  }

  async function setEvaluationParticipantActive(evaluationParticipant: EvaluationParticipant) {
    try {
      await apiRequest<EvaluationParticipant>(
        `/api/admin/evaluation-participants/${encodeURIComponent(evaluationParticipant.id)}`,
        {
          method: "PATCH",
          headers: authHeaders(token, "admin"),
          body: JSON.stringify({ is_active: !evaluationParticipant.is_active }),
        },
      );
      await queryClient.invalidateQueries({ queryKey: ["evaluation-users", token] });
      setNotice(
        evaluationParticipant.is_active
          ? "Evaluation account disabled."
          : "Evaluation account re-enabled.",
      );
    } catch (error) {
      setNotice(describeError(error));
    }
  }

  async function setRestaurantActive(restaurant: Restaurant) {
    try {
      await apiRequest(
        `/api/admin/restaurants/${encodeURIComponent(restaurant.id)}`,
        {
          method: "PATCH",
          headers: authHeaders(token, "admin"),
          body: JSON.stringify({ is_active: !restaurant.is_active }),
        },
      );
      await queryClient.invalidateQueries({ queryKey: ["restaurants"] });
      setNotice(
        restaurant.is_active
          ? "Evaluation restaurant deactivated."
          : "Evaluation restaurant activated.",
      );
    } catch (error) {
      setNotice(describeError(error));
    }
  }

  async function setEvaluationRiderActive(rider: RiderProfile) {
    try {
      await apiRequest(
        `/api/admin/riders/${encodeURIComponent(rider.id)}`,
        {
          method: "PATCH",
          headers: authHeaders(token, "admin"),
          body: JSON.stringify({ is_active: !rider.is_active }),
        },
      );
      await queryClient.invalidateQueries({ queryKey: ["evaluation-riders", token] });
      setNotice(rider.is_active ? "Evaluation delivery partner disabled." : "Evaluation delivery partner enabled.");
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
          headers: authHeaders(token, "admin"),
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
          <h1>{roleMissing ? "Account access needs attention" : "Unable to verify account"}</h1>
          <p>{roleMissing
            ? "The account has an unsupported server-assigned workspace role. Contact an administrator."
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

  if (!selectedWorkspace) {
    const workspaceCards: Array<{
      workspace: Workspace;
      title: string;
      description: string;
      icon: typeof ShoppingBag;
    }> = [
      {
        workspace: "customer",
        title: "Customer",
        description: "Browse restaurants, explore menus, place orders and track deliveries.",
        icon: ShoppingBag,
      },
      {
        workspace: "restaurant",
        title: "Restaurant",
        description: "Manage your restaurant profile, menus, incoming orders and operations.",
        icon: Store,
      },
      {
        workspace: "rider",
        title: "Delivery Partner",
        description: "View available deliveries, accept orders and update delivery status.",
        icon: Bike,
      },
      ...(user.evaluation_access || user.roles.includes("admin")
        ? [{
            workspace: "admin" as const,
            title: "Administrator",
            description: "Review users, restaurants, orders and delivery operations.",
            icon: ShieldCheck,
          }]
        : []),
    ];
    return (
      <main className="workspace-picker-shell">
        <section className="workspace-picker">
          <div className="eyebrow">TOMATO LIVE</div>
          <h1>Welcome to Tomato Live!</h1>
          <p>Choose a workspace to continue. You can switch at any time without signing out.</p>
          <div className="workspace-card-grid">
            {workspaceCards.map(({ workspace, title, description, icon: Icon }) => {
              const application = workspace === "admin"
                ? undefined
                : applications.find((item) => item.workspace === workspace);
              const approved = user.roles.includes(workspace);
              let action = "Apply for access";
              if (approved) {
                action = "Open workspace";
              } else if (
                workspace !== "customer" &&
                applicationsQuery.isLoading &&
                !applicationsQuery.data
              ) {
                action = "Checking application status…";
              } else if (
                workspace !== "customer" &&
                applicationsQuery.isError &&
                !applicationsQuery.data
              ) {
                action = "Application status unavailable";
              } else if (application?.status === "pending") {
                action = "Application pending";
              } else if (application?.status === "approved") {
                action = "Approval complete";
              } else if (application?.status === "rejected") {
                action = "Review and resubmit";
              }
              return (
                <button
                  className={`workspace-choice${approved || workspace === "customer" ? " workspace-choice--available" : ""}`}
                  key={workspace}
                  type="button"
                  onClick={() => chooseWorkspace(workspace)}
                >
                  <Icon aria-hidden="true" size={26} />
                  <span className="workspace-choice__title">{title}</span>
                  <span className="workspace-choice__description">{description}</span>
                  <span className="workspace-choice__action">
                    {action}<ArrowRight aria-hidden="true" size={16} />
                  </span>
                </button>
              );
            })}
          </div>
          {applicationsQuery.isError && !applicationsQuery.data && (
            <p className="production-error" role="alert">
              Could not load application status: {describeError(applicationsQuery.error)}{" "}
              <button
                className="production-link"
                type="button"
                onClick={() => void applicationsQuery.refetch()}
              >
                Retry
              </button>
            </p>
          )}
          {notice && <p className="production-notice" role="status">{notice}</p>}
        </section>
      </main>
    );
  }

  if (!user.roles.includes(selectedWorkspace)) {
    const backButton = (
      <button
        className="btn btn--secondary"
        type="button"
        onClick={() => chooseWorkspace(null)}
      >
        <ArrowLeft aria-hidden="true" size={16} /> Switch workspace
      </button>
    );
    if (selectedWorkspace === "admin") {
      return (
        <main className="production-auth">
          <section className="production-card production-auth-card">
            <h1>Administrator access required</h1>
            <p>This workspace is restricted to approved administrators.</p>
            {backButton}
          </section>
        </main>
      );
    }
    if (applicationsQuery.isLoading && !applicationsQuery.data) {
      return (
        <main className="production-auth">
          <section className="production-card production-auth-card">
            <div className="eyebrow">WORKSPACE ACCESS</div>
            <h1>Checking your application</h1>
            <p>We’re checking whether you have a pending or approved application.</p>
            {backButton}
          </section>
        </main>
      );
    }
    if (applicationsQuery.isError && !applicationsQuery.data) {
      return (
        <main className="production-auth">
          <section className="production-card production-auth-card">
            <div className="eyebrow">WORKSPACE ACCESS</div>
            <h1>Could not check application status</h1>
            <p className="production-error" role="alert">
              {describeError(applicationsQuery.error)}
            </p>
            <button
              className="btn btn--primary"
              type="button"
              onClick={() => void applicationsQuery.refetch()}
            >
              Retry
            </button>
            {backButton}
          </section>
        </main>
      );
    }
    const application = applications.find(
      (item) => item.workspace === selectedWorkspace,
    );
    return (
      <main className="production-auth">
        <section className="production-card production-auth-card">
          <div className="eyebrow">WORKSPACE ACCESS</div>
          <h1>
            {application?.status === "pending"
              ? "Application pending"
              : application?.status === "approved"
                ? "Refreshing approved access"
                : application?.status === "rejected"
                  ? "Application needs changes"
                  : selectedWorkspace === "restaurant"
                    ? "Register your restaurant"
                    : "Apply as a delivery partner"}
          </h1>
          {application?.status === "pending" ? (
            <p>Your application is with our team. You can return to Customer workspace while it is reviewed.</p>
          ) : application?.status === "approved" ? (
            <p>Your application is approved. Updating your workspace permissions; this should only take a moment.</p>
          ) : (
            <p>
              {selectedWorkspace === "restaurant"
                ? "Submit your restaurant details. An administrator will review and associate the restaurant with your account."
                : "Tell us what vehicle you will use. An administrator must approve your delivery partner account before you can access deliveries."}
            </p>
          )}
          {application?.review_notes && (
            <p className="production-notice">Review note: {application.review_notes}</p>
          )}
          {!application || application.status === "rejected" ? (
            selectedWorkspace === "restaurant" ? (
              <form className="production-form" onSubmit={submitRestaurantApplication}>
                <label>
                  Restaurant name
                  <input
                    required
                    maxLength={200}
                    value={restaurantApplicationForm.name}
                    onChange={(event) =>
                      setRestaurantApplicationForm((value) => ({
                        ...value,
                        name: event.target.value,
                      }))
                    }
                  />
                </label>
                <div className="production-grid">
                  <label>
                    Latitude
                    <input
                      required
                      type="number"
                      min={-90}
                      max={90}
                      step="any"
                      value={restaurantApplicationForm.lat}
                      onChange={(event) =>
                        setRestaurantApplicationForm((value) => ({
                          ...value,
                          lat: event.target.value,
                        }))
                      }
                    />
                  </label>
                  <label>
                    Longitude
                    <input
                      required
                      type="number"
                      min={-180}
                      max={180}
                      step="any"
                      value={restaurantApplicationForm.lng}
                      onChange={(event) =>
                        setRestaurantApplicationForm((value) => ({
                          ...value,
                          lng: event.target.value,
                        }))
                      }
                    />
                  </label>
                </div>
                <button className="btn btn--primary" disabled={applicationBusy}>
                  {applicationBusy ? "Submitting…" : "Submit restaurant application"}
                </button>
              </form>
            ) : (
              <form className="production-form" onSubmit={submitRiderApplication}>
                <label>
                  Vehicle type
                  <select
                    required
                    value={vehicleType}
                    onChange={(event) => setVehicleType(event.target.value)}
                  >
                    <option value="">Choose a vehicle</option>
                    <option value="Bicycle">Bicycle</option>
                    <option value="Motorcycle">Motorcycle</option>
                    <option value="Car">Car</option>
                  </select>
                </label>
                <button className="btn btn--primary" disabled={applicationBusy}>
                  {applicationBusy ? "Submitting…" : "Submit delivery partner application"}
                </button>
              </form>
            )
          ) : null}
          {notice && <p className="production-notice" role="status">{notice}</p>}
          {backButton}
        </section>
      </main>
    );
  }

  if (selectedWorkspace === "admin" && adminApplicationsQuery.isLoading) {
    return <main className="production-shell"><p>Loading administrator tools…</p></main>;
  }
  if (selectedWorkspace === "admin" && user.evaluation_access && evaluationParticipantsQuery.isLoading) {
    return <main className="production-shell"><p>Loading evaluation administration…</p></main>;
  }

  const orders = ordersQuery.data ?? [];
  const customerOrders = selectedWorkspace === "customer";
  const activeRiderOrders = orders.filter(
    (order) => !["DELIVERED", "CANCELLED"].includes(order.status),
  );
  const completedRiderOrders = orders.filter((order) =>
    ["DELIVERED", "CANCELLED"].includes(order.status),
  );
  const paidOrderTotal = orders
    .filter((order) => order.payment_status === "PAID")
    .reduce((total, order) => total + order.total, 0);
  const workspaceTitle = {
    customer: "Customer",
    restaurant: "Restaurant",
    rider: "Delivery Partner",
    admin: "Administrator",
  }[selectedWorkspace];

  return (
    <main className="production-shell">
      <header className="production-header">
        <div>
          <div className="eyebrow">TOMATO LIVE</div>
          <h1>{workspaceTitle} workspace</h1>
          <p>{session.user.email} · {activeUserId}</p>
        </div>
        <div className="production-actions">
          <button
            className="btn btn--secondary"
            onClick={() => chooseWorkspace(null)}
          >
            Switch Workspace
          </button>
          <button className="btn btn--secondary" onClick={() => void signOut()}>
            Sign out
          </button>
        </div>
      </header>

      {notice && <p className="production-notice" role="status">{notice}</p>}
      {user.evaluation_access && (
        <p className="evaluation-mode-banner" role="status">
          OPEN EVALUATION · Isolated data · Simulated payments · No real deliveries
        </p>
      )}

      {customerOrders && (
        <section className="production-card">
          <h2>Place an order</h2>
          {user.evaluation_access && (
            <p className="evaluation-info">
              Seeded evaluation restaurants and menus. Checkout is simulated and never charges money.
            </p>
          )}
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

      {selectedWorkspace === "restaurant" && (
        <>
          <section className="production-card">
            <h2>Restaurant dashboard</h2>
            <div className="evaluation-metrics">
              <div><small>Incoming</small><strong>{orders.filter((order) => order.status === "PLACED").length}</strong></div>
              <div><small>In preparation</small><strong>{orders.filter((order) => ["ACCEPTED", "READY"].includes(order.status)).length}</strong></div>
              <div><small>Paid order total</small><strong>{currency(paidOrderTotal)}</strong></div>
            </div>
          </section>
          <section className="production-card">
            <h2>Restaurant profile</h2>
            <form className="production-form" onSubmit={updateOwnerRestaurantProfile}>
              <label>
                Restaurant name
                <input
                  required
                  value={restaurantProfileForm.name}
                  onChange={(event) =>
                    setRestaurantProfileForm((value) => ({
                      ...value,
                      name: event.target.value,
                    }))
                  }
                />
              </label>
              <div className="production-grid">
                <label>
                  Latitude
                  <input
                    required
                    type="number"
                    min={-90}
                    max={90}
                    step="any"
                    value={restaurantProfileForm.lat}
                    onChange={(event) =>
                      setRestaurantProfileForm((value) => ({
                        ...value,
                        lat: event.target.value,
                      }))
                    }
                  />
                </label>
                <label>
                  Longitude
                  <input
                    required
                    type="number"
                    min={-180}
                    max={180}
                    step="any"
                    value={restaurantProfileForm.lng}
                    onChange={(event) =>
                      setRestaurantProfileForm((value) => ({
                        ...value,
                        lng: event.target.value,
                      }))
                    }
                  />
                </label>
              </div>
              <button className="btn btn--primary">Save profile</button>
            </form>
          </section>
          <section className="production-card">
            <h2>Menu</h2>
            {ownedMenuQuery.isLoading && <p>Loading your menu…</p>}
            {(ownedMenuQuery.data ?? []).map((item) => (
              <div className="production-row" key={item.id}>
                <input
                  aria-label={`Name for ${item.name}`}
                  value={menuDrafts[item.id]?.name ?? item.name}
                  onChange={(event) =>
                    setMenuDrafts((drafts) => ({
                      ...drafts,
                      [item.id]: {
                        name: event.target.value,
                        description: drafts[item.id]?.description ?? item.description ?? "",
                        price: drafts[item.id]?.price ?? String(item.price),
                      },
                    }))
                  }
                />
                <input
                  aria-label={`Price for ${item.name}`}
                  type="number"
                  min="0.01"
                  step="0.01"
                  value={menuDrafts[item.id]?.price ?? String(item.price)}
                  onChange={(event) =>
                    setMenuDrafts((drafts) => ({
                      ...drafts,
                      [item.id]: {
                        name: drafts[item.id]?.name ?? item.name,
                        description: drafts[item.id]?.description ?? item.description ?? "",
                        price: event.target.value,
                      },
                    }))
                  }
                />
                <input
                  aria-label={`Description for ${item.name}`}
                  value={menuDrafts[item.id]?.description ?? item.description ?? ""}
                  onChange={(event) =>
                    setMenuDrafts((drafts) => ({
                      ...drafts,
                      [item.id]: {
                        name: drafts[item.id]?.name ?? item.name,
                        description: event.target.value,
                        price: drafts[item.id]?.price ?? String(item.price),
                      },
                    }))
                  }
                />
                <button
                  className="btn btn--secondary"
                  onClick={() =>
                    void updateOwnerMenuItem(item, {
                      name: menuDrafts[item.id]?.name ?? item.name,
                      description: menuDrafts[item.id]?.description ?? item.description,
                      price: Number(menuDrafts[item.id]?.price ?? item.price),
                    })
                  }
                >
                  Save
                </button>
                <button
                  className="btn btn--secondary"
                  onClick={() =>
                    void updateOwnerMenuItem(item, {
                      is_available: !item.is_available,
                    })
                  }
                >
                  {item.is_available ? "Hide" : "Publish"}
                </button>
                <button
                  className="btn btn--danger"
                  onClick={() => void deleteOwnerMenuItem(item)}
                >
                  Delete
                </button>
              </div>
            ))}
            <form className="production-form" onSubmit={createOwnerMenuItem}>
              <label>
                Item name
                <input
                  required
                  value={newMenuItem.name}
                  onChange={(event) =>
                    setNewMenuItem((value) => ({
                      ...value,
                      name: event.target.value,
                    }))
                  }
                />
              </label>
              <label>
                Description
                <input
                  value={newMenuItem.description}
                  onChange={(event) =>
                    setNewMenuItem((value) => ({
                      ...value,
                      description: event.target.value,
                    }))
                  }
                />
              </label>
              <label>
                Price (INR)
                <input
                  required
                  type="number"
                  min="0.01"
                  step="0.01"
                  value={newMenuItem.price}
                  onChange={(event) =>
                    setNewMenuItem((value) => ({
                      ...value,
                      price: event.target.value,
                    }))
                  }
                />
              </label>
              <button className="btn btn--primary">Add menu item</button>
            </form>
          </section>
          <section className="production-card">
            <h2>Restaurant orders</h2>
            <OrderList
              orders={orders}
              onStatus={updateOrderStatus}
              actions={(order) =>
                order.status === "PLACED" && order.payment_status === "PAID"
                  ? [["ACCEPTED", "Accept"], ["CANCELLED", "Reject"]]
                  : order.status === "ACCEPTED"
                    ? [["READY", "Mark ready"]]
                    : []
              }
            />
          </section>
        </>
      )}

      {selectedWorkspace === "rider" && (
        <>
          <section className="production-card">
            <h2>Delivery dashboard</h2>
            <div className="evaluation-metrics">
              <div><small>Active deliveries</small><strong>{activeRiderOrders.length}</strong></div>
              <div><small>Completed deliveries</small><strong>{completedRiderOrders.length}</strong></div>
              <div><small>Available offers</small><strong>{riderOffersQuery.data?.offers.length ?? 0}</strong></div>
            </div>
          </section>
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
              orders={activeRiderOrders}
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
          <section className="production-card">
            <h2>Delivery history</h2>
            <OrderList
              orders={completedRiderOrders}
              onStatus={updateOrderStatus}
              actions={() => []}
            />
          </section>
        </>
      )}

      {selectedWorkspace === "admin" && (
        <>
          {user.evaluation_access && (
            <section className="production-card">
              <h2>Evaluation administration overview</h2>
              <div className="evaluation-metrics">
                <div><small>Evaluation users</small><strong>{evaluationParticipantsQuery.data?.length ?? 0}</strong></div>
                <div><small>Restaurants</small><strong>{restaurants.length}</strong></div>
                <div><small>Orders</small><strong>{orders.length}</strong></div>
                <div><small>Paid evaluation total</small><strong>{currency(paidOrderTotal)}</strong></div>
              </div>
            </section>
          )}
          {user.evaluation_access && (
            <section className="production-card">
              <h2>Evaluation users</h2>
              <p>Participants are anonymized and stored only in the isolated evaluation database.</p>
              {evaluationParticipantsQuery.isError && (
                <p className="production-error" role="alert">
                  {describeError(evaluationParticipantsQuery.error)}
                </p>
              )}
              {(evaluationParticipantsQuery.data ?? []).map((evaluationParticipant) => (
                <div className="production-row" key={evaluationParticipant.id}>
                  <div>
                    <strong>{evaluationParticipant.display_name}</strong>
                    <small>
                      Joined {new Date(evaluationParticipant.created_at).toLocaleDateString()} ·{" "}
                      {evaluationParticipant.is_active ? "Active" : "Disabled"}
                    </small>
                  </div>
                  <button
                    className={evaluationParticipant.is_active ? "btn btn--danger" : "btn btn--secondary"}
                    onClick={() => void setEvaluationParticipantActive(evaluationParticipant)}
                  >
                    {evaluationParticipant.is_active ? "Disable evaluation access" : "Re-enable"}
                  </button>
                </div>
              ))}
            </section>
          )}
          {!user.evaluation_access && (
            <section className="production-card">
              <h2>Workspace applications</h2>
              {(adminApplicationsQuery.data ?? []).length === 0 ? (
                <p>No workspace applications yet.</p>
              ) : (
                (adminApplicationsQuery.data ?? []).map((application) => (
                  <div className="production-row" key={application.id}>
                    <div>
                      <strong>
                        {application.workspace === "restaurant"
                          ? application.restaurant_name
                          : `${application.vehicle_type} delivery partner`}
                      </strong>
                      <small>
                        {application.workspace} · {application.status} · User{" "}
                        {application.user_id}
                      </small>
                      {application.review_notes && (
                        <small>Review note: {application.review_notes}</small>
                      )}
                    </div>
                    {application.status === "pending" && (
                      <div className="production-actions">
                        <button
                          className="btn btn--primary"
                          onClick={() =>
                            void reviewWorkspaceApplication(application, "approved")
                          }
                        >
                          Approve
                        </button>
                        <button
                          className="btn btn--secondary"
                          onClick={() =>
                            void reviewWorkspaceApplication(application, "rejected")
                          }
                        >
                          Reject
                        </button>
                      </div>
                    )}
                  </div>
                ))
              )}
            </section>
          )}
          {user.evaluation_access && (
            <section className="production-card">
              <h2>Evaluation orders and deliveries</h2>
              <OrderList
                orders={orders}
                onStatus={updateOrderStatus}
                actions={() => []}
              />
            </section>
          )}
          <section className="production-card">
            <h2>{user.evaluation_access ? "Manage restaurants" : "Add restaurant"}</h2>
            {!user.evaluation_access && (
              <p>Restaurant ID must be the Supabase user UUID assigned the restaurant role.</p>
            )}
            {user.evaluation_access && restaurants.map((restaurant) => (
              <div className="production-row" key={restaurant.id}>
                <span>{restaurant.name} · {restaurant.is_active ? "Active" : "Inactive"}</span>
                <button
                  className="btn btn--secondary"
                  onClick={() => void setRestaurantActive(restaurant)}
                >
                  {restaurant.is_active ? "Deactivate" : "Activate"}
                </button>
              </div>
            ))}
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
                <button
                  className="btn btn--danger"
                  onClick={() => void deleteAdminMenuItem(item)}
                >
                  Delete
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
            <h2>{user.evaluation_access ? "Delivery partners" : "Provision rider"}</h2>
            {!user.evaluation_access && (
              <p>Rider ID must be the Supabase user UUID assigned the rider role.</p>
            )}
            {user.evaluation_access && (evaluationRidersQuery.data ?? []).map((rider) => (
              <div className="production-row" key={rider.id}>
                <span>
                  {rider.id} · capacity {rider.capacity} · {rider.active_order_count} active ·{" "}
                  {rider.is_active ? "Enabled" : "Disabled"}
                </span>
                <button
                  className="btn btn--secondary"
                  disabled={!rider.is_active && rider.active_order_count > 0}
                  onClick={() => void setEvaluationRiderActive(rider)}
                >
                  {rider.is_active ? "Disable" : "Enable"}
                </button>
              </div>
            ))}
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
            {order.is_evaluation && <small className="evaluation-order-label">Evaluation TRANSACTION · no money charged</small>}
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
