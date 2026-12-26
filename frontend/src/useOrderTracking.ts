import { useEffect, useState } from "react";
import {
  API_BASE_URL,
  apiRequest,
  authHeaders,
  type NetworkLogger,
} from "./client";
import type { Location, OrderOut, Workspace } from "./types";

export interface TrackingState {
  status?: string;
  eta_seconds?: number | null;
  rider_id?: string;
  rider_location?: Location | null;
}

interface TrackingEnvelope extends TrackingState {
  event?: string;
}

export function useOrderTracking(
  orderId: string | undefined,
  token: string | undefined,
  onUpdate: (update: TrackingEnvelope) => void,
  log: NetworkLogger,
  workspace?: Workspace,
) {
  const [connection, setConnection] = useState<"connecting" | "live" | "reconnecting" | "idle">("idle");
  const [snapshot, setSnapshot] = useState<TrackingState>({});

  useEffect(() => {
    if (!orderId || !token) {
      setConnection("idle");
      setSnapshot({});
      return;
    }

    if (workspace) {
      let active = true;
      setConnection("connecting");
      const refresh = async () => {
        try {
          const order = await apiRequest<OrderOut>(
            `/api/orders/${encodeURIComponent(orderId)}`,
            { headers: authHeaders(token, workspace) },
            log,
          );
          if (!active) return;
          const update: TrackingEnvelope = {
            status: order.status,
            eta_seconds: order.eta_seconds,
            ...(order.rider_id ? { rider_id: order.rider_id } : {}),
            rider_location: order.rider_location
              ? {
                  lat: Number(order.rider_location.lat),
                  lng: Number(order.rider_location.lng),
                }
              : null,
          };
          setSnapshot((previous) => ({ ...previous, ...update }));
          onUpdate(update);
          setConnection("live");
        } catch {
          if (active) setConnection("reconnecting");
        }
      };
      void refresh();
      const timer = window.setInterval(() => void refresh(), 5000);
      return () => {
        active = false;
        window.clearInterval(timer);
      };
    }

    const url = new URL(
      `${API_BASE_URL}/api/orders/${encodeURIComponent(orderId)}/track`,
    );
    url.searchParams.set("token", token);
    if (workspace) url.searchParams.set("workspace", workspace);
    setConnection("connecting");
    const events = ["snapshot", "location_update", "status_update", "eta_update"];
    let source: EventSource | undefined;
    let retryTimer = 0;
    let stableTimer = 0;
    let backoff = 1000;
    let stopped = false;

    const record = (
      status: "SSE OPEN" | "SSE RETRY",
      started: number,
    ) =>
      log({
        id: crypto.randomUUID(),
        method: "SSE",
        path: `/api/orders/${encodeURIComponent(orderId)}/track`,
        status,
        latency: Math.round(performance.now() - started),
        createdAt: Date.now(),
      });

    const connect = () => {
      if (stopped) return;
      const started = performance.now();
      source = new EventSource(url);
      source.onopen = () => {
        setConnection("live");
        record("SSE OPEN", started);
        window.clearTimeout(stableTimer);
        stableTimer = window.setTimeout(() => {
          backoff = 1000;
        }, 10000);
      };
      source.onerror = () => {
        setConnection("reconnecting");
        record("SSE RETRY", started);
        source?.close();
        source = undefined;
        window.clearTimeout(stableTimer);
        retryTimer = window.setTimeout(connect, backoff);
        backoff = Math.min(backoff * 2, 30000);
      };

      for (const eventName of events) {
        const listener: EventListener = (event) => {
        const message = event as MessageEvent<string>;
        const update = JSON.parse(message.data) as TrackingEnvelope;
        setSnapshot((previous) => ({ ...previous, ...update }));
        onUpdate({ ...update, event: eventName });
        };
        source.addEventListener(eventName, listener);
      }
    };
    connect();

    return () => {
      stopped = true;
      window.clearTimeout(retryTimer);
      window.clearTimeout(stableTimer);
      source?.close();
    };
  }, [log, onUpdate, orderId, token, workspace]);

  return { connection, snapshot };
}
