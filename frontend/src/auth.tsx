import { type ReactNode, createContext, useCallback, useContext, useEffect, useState } from "react";
import { ApiError, api } from "./api";
import type { User } from "./types";

interface Auth {
  user: User | null;
  /** True until we know whether there's a session. */
  checking: boolean;
  signIn: (email: string, password: string) => Promise<void>;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<Auth | null>(null);

export function useAuth(): Auth {
  return useContext(AuthContext)!;
}

/** For pages that are only reachable when signed in. */
export function useUser(): User {
  return useAuth().user!;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [checking, setChecking] = useState(true);

  useEffect(() => {
    api
      .get<User>("/auth/me")
      .then(setUser)
      .catch((error) => {
        if (!(error instanceof ApiError)) throw error;
      })
      .finally(() => setChecking(false));
    const ended = () => setUser(null);
    window.addEventListener("session-ended", ended);
    return () => window.removeEventListener("session-ended", ended);
  }, []);

  const signIn = useCallback(async (email: string, password: string) => {
    setUser(await api.post<User>("/auth/login", { email, password }));
  }, []);
  const signOut = useCallback(async () => {
    await api.post("/auth/logout");
    setUser(null);
  }, []);

  return <AuthContext value={{ user, checking, signIn, signOut }}>{children}</AuthContext>;
}
