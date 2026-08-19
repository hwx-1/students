import { createContext, useCallback, useContext, useEffect, useState } from "react";

// 极简 hash 路由，避免引入 react-router-dom 依赖。

function parseHash(): string {
  const raw = window.location.hash.replace(/^#/, "") || "/";
  const clean = raw.startsWith("/") ? raw : `/${raw}`;
  const [pathname] = clean.split("?");
  return pathname || "/";
}

export function navigate(to: string): void {
  const target = to.startsWith("/") ? to : `/${to}`;
  if (parseHash() === target) return;
  window.location.hash = target;
}

type RouterContextValue = {
  path: string;
  navigate: (to: string) => void;
};

const RouterContext = createContext<RouterContextValue | null>(null);

export function RouterProvider({ children }: { children: React.ReactNode }) {
  const [path, setPath] = useState<string>(() => parseHash());

  useEffect(() => {
    const onHashChange = () => setPath(parseHash());
    window.addEventListener("hashchange", onHashChange);
    // 初始化时如果没有 hash，补一个 #/
    if (!window.location.hash) {
      window.history.replaceState(null, "", "#/");
    }
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  const handleNavigate = useCallback((to: string) => navigate(to), []);

  return (
    <RouterContext.Provider value={{ path, navigate: handleNavigate }}>
      {children}
    </RouterContext.Provider>
  );
}

export function useRouter(): RouterContextValue {
  const ctx = useContext(RouterContext);
  if (!ctx) throw new Error("useRouter must be used inside <RouterProvider>");
  return ctx;
}
