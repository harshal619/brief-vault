import { createContext, useCallback, useContext, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { token } from "../api/client";
import { auth as authApi } from "../api/endpoints";

interface AuthValue {
  isAuthenticated: boolean;
  signIn: (email: string, password: string) => Promise<void>;
  register: (body: {
    firm_name: string;
    full_name: string;
    email: string;
    password: string;
  }) => Promise<void>;
  /** Mark the session authenticated from a token already in storage.
   *  Used by the invitation accept screen, which gets its token from a
   *  path that is neither sign-in nor registration. */
  adopt: () => void;
  signOut: () => void;
}

const Ctx = createContext<AuthValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [authed, setAuthed] = useState(() => Boolean(token.get()));

  const signIn = useCallback(async (email: string, password: string) => {
    const res = await authApi.login(email, password);
    token.set(res.access_token);
    setAuthed(true);
  }, []);

  const register = useCallback(
    async (body: {
      firm_name: string;
      full_name: string;
      email: string;
      password: string;
    }) => {
      // Registration returns a usable token, so a new firm lands straight
      // in the app rather than being bounced to a sign-in form.
      const res = await authApi.register(body);
      token.set(res.access_token);
      setAuthed(true);
    },
    [],
  );

  const adopt = useCallback(() => setAuthed(Boolean(token.get())), []);

  const signOut = useCallback(() => {
    // Local only. There is no revocation endpoint, so a token that has
    // already leaked stays valid until it expires.
    token.clear();
    setAuthed(false);
  }, []);

  const value = useMemo(
    () => ({ isAuthenticated: authed, signIn, register, adopt, signOut }),
    [authed, signIn, register, adopt, signOut],
  );

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth must be used inside AuthProvider");
  return v;
}
