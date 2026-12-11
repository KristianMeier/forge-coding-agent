import { useEffect, useState } from "react";

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return (res.status === 204 ? undefined : await res.json()) as T;
}

const cache = new Map<string, unknown>();

/** Recordings and code never change while the page is open, so keep them. */
export function useGet<T>(path: string): { data?: T; failed: boolean } {
  const [state, setState] = useState<{ path: string; data?: T; failed: boolean }>({ path, failed: false });
  useEffect(() => {
    if (cache.has(path)) return;
    let live = true;
    request<T>(path).then(
      (data) => {
        cache.set(path, data);
        if (live) setState({ path, data, failed: false });
      },
      () => live && setState({ path, failed: true }),
    );
    return () => {
      live = false;
    };
  }, [path]);
  const cached = cache.get(path) as T | undefined;
  if (cached !== undefined) return { data: cached, failed: false };
  return { failed: state.path === path && state.failed };
}
