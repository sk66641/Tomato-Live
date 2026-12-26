import type { ErrorEnvelope, NetworkEntry, Workspace } from "./types";

const configuredApiBaseUrl = import.meta.env.VITE_API_BASE_URL;
if (
  import.meta.env.PROD &&
  (!configuredApiBaseUrl ||
    (!configuredApiBaseUrl.startsWith("https://") &&
      configuredApiBaseUrl !== "/"))
) {
  throw new Error(
    "Set VITE_API_BASE_URL to an HTTPS API URL (or / for same-origin API routing) before building for production.",
  );
}

export const API_BASE_URL = (configuredApiBaseUrl ?? "http://localhost:8000").replace(
  /\/+$/,
  "",
);

export type NetworkLogger = (entry: NetworkEntry) => void;

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  log?: NetworkLogger,
): Promise<T> {
  const started = performance.now();
  const method = options.method ?? "GET";
  try {
    const response = await fetch(`${API_BASE_URL}${path}`, {
      ...options,
      headers: {
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...options.headers,
      },
    });
    const text = await response.text();
    const body: unknown = text ? JSON.parse(text) : undefined;
    const error = isErrorEnvelope(body) ? body.error : undefined;
    log?.({
      id: crypto.randomUUID(),
      method,
      path,
      status: response.status,
      latency: Math.round(performance.now() - started),
      ...(error ? { error: error.code, message: error.message } : {}),
      createdAt: Date.now(),
    });
    if (!response.ok) {
      throw new ApiError(
        response.status,
        error?.code ?? "HTTP_ERROR",
        error?.message ?? response.statusText,
      );
    }
    return body as T;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    const message = error instanceof Error ? error.message : "Network request failed";
    log?.({
      id: crypto.randomUUID(),
      method,
      path,
      status: "NETWORK ERROR",
      latency: Math.round(performance.now() - started),
      error: "NETWORK_ERROR",
      message,
      createdAt: Date.now(),
    });
    throw new ApiError(0, "NETWORK_ERROR", message);
  }
}

function isErrorEnvelope(value: unknown): value is ErrorEnvelope {
  if (typeof value !== "object" || value === null || !("error" in value)) {
    return false;
  }
  const error = value.error;
  return (
    typeof error === "object" &&
    error !== null &&
    "code" in error &&
    typeof error.code === "string" &&
    "message" in error &&
    typeof error.message === "string"
  );
}

export function authHeaders(
  token: string,
  workspace?: Workspace,
): HeadersInit {
  return {
    Authorization: `Bearer ${token}`,
    ...(workspace ? { "X-Tomato-Workspace": workspace } : {}),
  };
}

export function describeError(error: unknown): string {
  if (error instanceof ApiError) return `${error.code}: ${error.message}`;
  return error instanceof Error ? error.message : "Unexpected error";
}
