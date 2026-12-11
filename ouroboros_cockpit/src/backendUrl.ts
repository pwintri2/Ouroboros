const VPS_PUBLIC_PREFIX = "/Ouroboros";

function normalizeBackendBase(value: string): string {
  return (value || "").trim().replace(/\/+$/, "");
}

export function defaultBackendBase(): string {
  const configured = normalizeBackendBase(
    import.meta.env.VITE_BACKEND_URL ?? import.meta.env.TAURI_BACKEND_URL ?? "",
  );
  if (configured) return configured;
  if (typeof window !== "undefined" && window.location.pathname.startsWith(`${VPS_PUBLIC_PREFIX}/`)) {
    return VPS_PUBLIC_PREFIX;
  }
  return "http://localhost:8010";
}

export function backendBaseCandidates(backend: string): string[] {
  const candidates: string[] = [];
  const add = (value: string) => {
    const normalized = normalizeBackendBase(value);
    if (!candidates.includes(normalized)) candidates.push(normalized);
  };

  const clean = normalizeBackendBase(backend);
  add(clean);

  if (clean === VPS_PUBLIC_PREFIX || clean.endsWith(VPS_PUBLIC_PREFIX)) {
    add(clean.slice(0, -VPS_PUBLIC_PREFIX.length));
  }

  if (!clean && typeof window !== "undefined" && window.location.pathname.startsWith(`${VPS_PUBLIC_PREFIX}/`)) {
    add(VPS_PUBLIC_PREFIX);
  }

  return candidates;
}

export function backendUrl(base: string, path: string): string {
  const suffix = path.startsWith("/") ? path : `/${path}`;
  return `${normalizeBackendBase(base)}${suffix}`;
}
