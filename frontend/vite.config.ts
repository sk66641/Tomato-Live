import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "VITE_");
  if (mode === "production") {
    if (!isProductionApiBaseUrl(env.VITE_API_BASE_URL)) {
      throw new Error(
        "Set VITE_API_BASE_URL to an HTTPS API URL (or / for same-origin API routing) before building for production.",
      );
    }
    if (
      !isHttpsUrl(env.VITE_SUPABASE_URL) ||
      !env.VITE_SUPABASE_ANON_KEY
    ) {
      throw new Error(
        "Set VITE_SUPABASE_URL to an HTTPS Supabase project URL and provide VITE_SUPABASE_ANON_KEY before building for production.",
      );
    }
  }

  return {
    plugins: [react()],
    build: {
      rollupOptions: {
        output: {
          manualChunks(id) {
            if (!id.includes("node_modules")) return undefined;
            if (id.includes("leaflet") || id.includes("react-leaflet")) return "map";
            if (id.includes("framer-motion")) return "motion";
            if (id.includes("@tanstack/react-query")) return "query";
            if (id.includes("lucide-react")) return "icons";
            return "vendor";
          },
        },
      },
    },
    server: {
      host: "0.0.0.0",
      port: 5173,
      strictPort: true,
    },
  };
});

function isProductionApiBaseUrl(value: string): boolean {
  if (value === "/") return true;

  try {
    const url = new URL(value);
    return url.protocol === "https:" && Boolean(url.hostname);
  } catch {
    return false;
  }
}

function isHttpsUrl(value: string): boolean {
  try {
    const url = new URL(value);
    return url.protocol === "https:" && Boolean(url.hostname);
  } catch {
    return false;
  }
}
