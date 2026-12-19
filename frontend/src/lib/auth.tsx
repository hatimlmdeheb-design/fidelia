import { createContext, useContext, useEffect, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./api";

export type Me = {
  id: string;
  email: string;
  full_name: string;
  is_superadmin: boolean;
  active_tenant_id: string | null;
  support_tenant_id: string | null;
  tenants: { tenant_id: string; name: string; role: string; role_name: string }[];
  permissions: string[];
};

type Ctx = { me: Me | null | undefined; loading: boolean; refresh: () => Promise<unknown>; can: (p: string) => boolean; inBusiness: boolean };
const AuthCtx = createContext<Ctx>({ me: undefined, loading: true, refresh: async () => {}, can: () => false, inBusiness: false });

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["me"],
    queryFn: () => api<Me>("/auth/me").catch((e) => (e.status === 401 ? null : Promise.reject(e))),
    staleTime: 60_000,
    retry: false,
  });
  useEffect(() => {
    const h = () => qc.setQueryData(["me"], null);
    window.addEventListener("fid:unauthorized", h);
    return () => window.removeEventListener("fid:unauthorized", h);
  }, [qc]);
  const me = q.data;
  const value: Ctx = {
    me,
    loading: q.isLoading,
    refresh: () => qc.invalidateQueries(),
    can: (p) => !!me?.permissions.includes(p),
    inBusiness: !!(me && (me.support_tenant_id || (!me.is_superadmin && me.active_tenant_id))),
  };
  return <AuthCtx.Provider value={value}>{children}</AuthCtx.Provider>;
}
export const useAuth = () => useContext(AuthCtx);
