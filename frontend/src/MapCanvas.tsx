import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import {
  MapContainer,
  Marker,
  Polyline,
  Polygon,
  TileLayer,
  Tooltip,
  useMap,
} from "react-leaflet";
import L from "leaflet";
import type { LocalOrder, Location, Sandbox } from "./types";

interface RiderMarker {
  actorId: string;
  location: Location;
  assigned: number;
  online: boolean;
}

interface MapCanvasProps {
  center: [number, number];
  theme: "dark" | "light";
  riders: RiderMarker[];
  sandbox: Sandbox | null;
  orders: LocalOrder[];
  focusOrderId?: string;
  surgeCell?: string;
  onSelectOrder?: (order: LocalOrder) => void;
  showSurge?: boolean;
}

const icon = (
  kind: "rider" | "restaurant" | "customer",
  assigned = false,
  online = true,
  batched = false,
) =>
  L.divIcon({
    className: `map-marker map-marker--${kind}${assigned ? " is-assigned" : ""}${online ? "" : " is-offline"}${batched ? " is-batched" : ""}`,
    html:
      kind === "rider"
        ? '<span class="rider-puck"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2 20 20l-8-4-8 4 8-18Z"/></svg></span>'
        : kind === "restaurant"
          ? '<span class="place-pin place-pin--restaurant"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3v7m4-7v7M8 3v18m8-18v18m0-18c-2 2-3 5-3 8h6c0-3-1-6-3-8Z"/></svg></span>'
          : '<span class="place-pin place-pin--customer"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 1 1 16 0Z"/><circle cx="12" cy="10" r="2.5"/></svg></span>',
    iconSize: kind === "rider" ? [36, 36] : [32, 38],
    iconAnchor: kind === "rider" ? [18, 18] : [16, 34],
  });

function FlyTo({ center }: { center: [number, number] }) {
  const map = useMap();
  const [latitude, longitude] = center;
  useEffect(() => {
    map.flyTo([latitude, longitude], Math.max(map.getZoom(), 12), { duration: 0.6 });
  }, [latitude, longitude, map]);
  return null;
}

function useInterpolatedRiders(riders: RiderMarker[]) {
  const [positions, setPositions] = useState<Record<string, Location>>({});
  const positionsRef = useRef(positions);
  positionsRef.current = positions;

  const targetSignature = riders
    .map(({ actorId, location }) => `${actorId}:${location.lat}:${location.lng}`)
    .join("|");
  useEffect(() => {
    if (!riders.length) {
      setPositions({});
      return;
    }
    const starts = { ...positionsRef.current };
    const targets = Object.fromEntries(
      riders.map(({ actorId, location }) => [actorId, location]),
    ) as Record<string, Location>;
    const startTime = performance.now();
    let frame = 0;
    const animate = (now: number) => {
      const progress = Math.min(1, (now - startTime) / 4800);
      setPositions((current) => {
        const next = { ...current };
        for (const [id, target] of Object.entries(targets)) {
          const from = starts[id] ?? target;
          next[id] = {
            lat: from.lat + (target.lat - from.lat) * progress,
            lng: from.lng + (target.lng - from.lng) * progress,
          };
        }
        return next;
      });
      if (progress < 1) frame = requestAnimationFrame(animate);
    };
    frame = requestAnimationFrame(animate);
    return () => cancelAnimationFrame(frame);
  }, [targetSignature]);

  return positions;
}

export function MapCanvas({
  center,
  theme,
  riders,
  sandbox,
  orders,
  focusOrderId,
  surgeCell,
  onSelectOrder,
  showSurge = true,
}: MapCanvasProps) {
  const interpolated = useInterpolatedRiders(riders);
  const focused = useMemo(
    () => orders.find(({ order }) => order.id === focusOrderId),
    [focusOrderId, orders],
  );
  const activeOrders = orders.filter(
    ({ order }) => !["DELIVERED", "CANCELLED"].includes(order.status),
  );

  return (
    <MapContainer
      center={center}
      zoom={12}
      zoomControl={false}
      scrollWheelZoom
      className={`leaflet-map leaflet-map--${theme}`}
    >
      <FlyTo center={focused ? [focused.payload.pickup_lat, focused.payload.pickup_lng] : center} />
      <TileLayer
        attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
        url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
        subdomains="abc"
        maxZoom={20}
      />
      {showSurge && sandbox && surgeCell && (
        <Polygon
          positions={geohashPolygon(surgeCell)}
          pathOptions={{
            color: "#f59e0b",
            weight: 1,
            fillColor: "#f59e0b",
            fillOpacity: 0.055,
            dashArray: "5 8",
          }}
        >
          <Tooltip>Live surge cell · {surgeCell}</Tooltip>
        </Polygon>
      )}
      {sandbox?.restaurants.map((restaurant) => (
        <Marker
          key={restaurant.id}
          position={sandbox.center}
          icon={icon("restaurant")}
        >
          <Tooltip>Restaurant · {restaurant.id.slice(0, 8)}</Tooltip>
        </Marker>
      ))}
      {activeOrders.map((entry) => (
        <Fragment key={entry.order.id}>
          <Polyline
            positions={
              entry.order.rider_location
                ? [
                    [
                      Number(entry.order.rider_location.lat),
                      Number(entry.order.rider_location.lng),
                    ],
                    entry.order.status === "PICKED_UP"
                      ? [entry.payload.dropoff_lat, entry.payload.dropoff_lng]
                      : [entry.payload.pickup_lat, entry.payload.pickup_lng],
                  ]
                : [
                    [entry.payload.pickup_lat, entry.payload.pickup_lng],
                    [entry.payload.dropoff_lat, entry.payload.dropoff_lng],
                  ]
            }
            pathOptions={{
              color: entry.order.id === focusOrderId ? "#e5484d" : "#75a7ff",
              weight: entry.order.id === focusOrderId ? 3 : 2,
              opacity: 0.75,
              dashArray: "7 9",
            }}
            eventHandlers={{
              click: () => onSelectOrder?.(entry),
            }}
          />
          <Marker
            position={[entry.payload.pickup_lat, entry.payload.pickup_lng]}
            icon={icon("restaurant")}
            eventHandlers={{ click: () => onSelectOrder?.(entry) }}
          >
            <Tooltip>Pickup · {entry.order.id.slice(0, 8)}</Tooltip>
          </Marker>
          <Marker
            position={[entry.payload.dropoff_lat, entry.payload.dropoff_lng]}
            icon={icon("customer")}
            eventHandlers={{ click: () => onSelectOrder?.(entry) }}
          >
            <Tooltip>Drop-off · {entry.order.id.slice(0, 8)}</Tooltip>
          </Marker>
        </Fragment>
      ))}
      {riders.map((rider) => {
        const position = interpolated[rider.actorId] ?? rider.location;
        return (
          <Marker
            key={rider.actorId}
            position={[position.lat, position.lng]}
            icon={icon("rider", rider.assigned > 0, rider.online, rider.assigned > 1)}
          >
            <Tooltip>
              Rider · {rider.actorId.slice(0, 8)} ·{" "}
              {rider.online ? "online" : "offline"}
            </Tooltip>
          </Marker>
        );
      })}
    </MapContainer>
  );
}

function geohashPolygon(hash: string): [number, number][] {
  const alphabet = "0123456789bcdefghjkmnpqrstuvwxyz";
  const latitude: [number, number] = [-90, 90];
  const longitude: [number, number] = [-180, 180];
  let even = true;
  for (const character of hash) {
    const value = alphabet.indexOf(character);
    if (value < 0) return [];
    for (const mask of [16, 8, 4, 2, 1]) {
      const interval = even ? longitude : latitude;
      const middle = (interval[0] + interval[1]) / 2;
      if (value & mask) interval[0] = middle;
      else interval[1] = middle;
      even = !even;
    }
  }
  const [south, north] = latitude;
  const [west, east] = longitude;
  return [
    [south, west],
    [south, east],
    [north, east],
    [north, west],
  ];
}
