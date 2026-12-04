"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import { useRouter } from "next/navigation";
import { api, clearTokens, getAccessToken } from "@/lib/api";
import type { User, UserRole } from "@/lib/types";

type AuthContextValue = {
  user: User | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<User>;
  register: (input: {
    email: string;
    password: string;
    full_name: string;
    phone: string;
    role: UserRole;
  }) => Promise<User>;
  logout: () => void;
};

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const router = useRouter();

  const logout = useCallback(() => {
    api.logout();
    setUser(null);
    router.replace("/login");
  }, [router]);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const expired = () => {
      clearTokens();
      setUser(null);
      router.replace("/login");
    };
    window.addEventListener("auth:expired", expired);
    if (!getAccessToken()) timer = setTimeout(() => setLoading(false), 0);
    else {
      api
        .me()
        .then(setUser)
        .catch(() => {
          clearTokens();
          setUser(null);
        })
        .finally(() => setLoading(false));
    }
    return () => {
      if (timer) clearTimeout(timer);
      window.removeEventListener("auth:expired", expired);
    };
  }, [router]);

  const login = useCallback(async (email: string, password: string) => {
    await api.login(email, password);
    const currentUser = await api.me();
    setUser(currentUser);
    return currentUser;
  }, []);

  const register = useCallback(
    async (input: {
      email: string;
      password: string;
      full_name: string;
      phone: string;
      role: UserRole;
    }) => {
      await api.register(input);
      return login(input.email, input.password);
    },
    [login],
  );

  const value = useMemo(
    () => ({ user, loading, login, register, logout }),
    [user, loading, login, register, logout],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used within AuthProvider");
  return context;
}
