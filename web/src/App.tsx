import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { RouterProvider, navigate, useRouter } from "./router";
import { clearStoredToken, getStoredToken, me as fetchMe } from "./api";
import type { User } from "./types";
import LandingPage from "./pages/LandingPage";
import AuthPage from "./pages/AuthPage";
import DashboardPage from "./pages/DashboardPage";
import AdminPage from "./pages/AdminPage";
import { LoaderCircle } from "lucide-react";

type AuthContextValue = {
  user: User | null;
  loading: boolean;
  setUser: (user: User | null) => void;
  refresh: () => Promise<void>;
  logout: () => void;
};

const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuthContext(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuthContext must be used inside <AuthProvider>");
  return ctx;
}

function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUserState] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    const token = getStoredToken();
    if (!token) {
      setUserState(null);
      setLoading(false);
      return;
    }
    try {
      const data = await fetchMe();
      if (data.authenticated && data.user) {
        setUserState(data.user);
      } else {
        clearStoredToken();
        setUserState(null);
      }
    } catch {
      clearStoredToken();
      setUserState(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const setUser = useCallback((next: User | null) => setUserState(next), []);

  const logout = useCallback(() => {
    clearStoredToken();
    setUserState(null);
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({ user, loading, setUser, refresh, logout }),
    [user, loading, setUser, refresh, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

function AuthSplash() {
  return (
    <div className="loading-screen">
      <div className="brand-mark"><LoaderCircle className="spin" size={22} /></div>
      <div className="loading-line"><span /></div>
      <p>正在恢复登录状态…</p>
    </div>
  );
}

function RouteSwitch() {
  const { path } = useRouter();
  const { user, loading, setUser, refresh } = useAuthContext();

  if (loading) return <AuthSplash />;

  if (path.startsWith("/dashboard")) {
    if (!user) {
      queueMicrotask(() => navigate("/login"));
      return <AuthSplash />;
    }
    return <DashboardPage />;
  }

  if (path.startsWith("/admin")) {
    if (!user) {
      queueMicrotask(() => navigate("/login"));
      return <AuthSplash />;
    }
    if (!user.is_admin) {
      queueMicrotask(() => navigate("/dashboard"));
      return null;
    }
    return <AdminPage />;
  }

  if (path === "/login") {
    if (user) {
      queueMicrotask(() => navigate("/dashboard"));
      return null;
    }
    return (
      <AuthPage
        mode="login"
        onAuthenticated={async (u) => {
          setUser(u);
          await refresh();
          navigate("/dashboard");
        }}
      />
    );
  }

  if (path === "/register") {
    if (user) {
      queueMicrotask(() => navigate("/dashboard"));
      return null;
    }
    return (
      <AuthPage
        mode="register"
        onAuthenticated={async (u) => {
          setUser(u);
          await refresh();
          navigate("/dashboard");
        }}
      />
    );
  }

  if (path === "/" || path === "") {
    if (user) {
      queueMicrotask(() => navigate("/dashboard"));
      return null;
    }
    return <LandingPage />;
  }

  queueMicrotask(() => navigate("/"));
  return null;
}

export default function App(): ReactNode {
  return (
    <AuthProvider>
      <RouterProvider>
        <RouteSwitch />
      </RouterProvider>
    </AuthProvider>
  );
}
