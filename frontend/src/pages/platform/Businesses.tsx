import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router";
import { Building2, Plus, Search } from "lucide-react";
import { api } from "../../lib/api";
import { fmtDate, fmtNum } from "../../lib/format";
import { Badge, Button, Card, Empty, ErrorBox, Input, PageHeader, Pagination, Select, Spinner, Table, Td } from "../../components/ui";

export const TENANT_STATUS: Record<string, { label: string; tone: "green" | "amber" | "red" | "gray" }> = {
  active: { label: "Activo", tone: "green" },
  pending: { label: "Pendiente", tone: "amber" },
  suspended: { label: "Suspendido", tone: "red" },
  deleted: { label: "Eliminado", tone: "gray" },
};
export const SUB_STATUS: Record<string, string> = {
  trialing: "En prueba", active: "Activa", manual: "Manual", past_due: "Pago pendiente", canceled: "Cancelada",
  incomplete: "Incompleta", unpaid: "Impagada",
};

export function Businesses() {
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const nav = useNavigate();
  const params = new URLSearchParams({ page: String(page) });
  if (q.trim()) params.set("q", q.trim());
  if (status) params.set("status", status);
  const list = useQuery({ queryKey: ["platform", "businesses", q, status, page], queryFn: () => api(`/platform/businesses?${params}`) });

  return (
    <>
      <PageHeader title="Negocios" description="Todos los negocios de la plataforma."
        actions={<Link to="/admin/negocios/nuevo"><Button icon={<Plus className="size-4" />}>Crear nuevo negocio</Button></Link>} />
      <Card padded={false}>
        <div className="flex flex-col gap-2 border-b border-slate-100 p-4 sm:flex-row">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-3 size-4 text-slate-400" />
            <Input className="pl-9" placeholder="Buscar por nombre, ciudad o email" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} />
          </div>
          <Select className="sm:w-48" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
            <option value="">Todos los estados</option>
            {Object.entries(TENANT_STATUS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
          </Select>
        </div>
        {list.isLoading ? <Spinner /> : list.error ? <div className="p-4"><ErrorBox error={list.error} /></div> : !list.data.items.length ? (
          <Empty icon={<Building2 className="size-5" />} title="No hay negocios" description="Crea el primero: se generan su panel, tarjeta, QR y usuario administrador."
            action={<Link to="/admin/negocios/nuevo"><Button>Crear nuevo negocio</Button></Link>} />
        ) : (
          <>
            <Table head={["Negocio", "Estado", "Plan", "Suscripción", "Clientes", "Tarjetas", "Alta"]}>
              {list.data.items.map((b: any) => (
                <tr key={b.id} className="cursor-pointer hover:bg-cream-50" onClick={() => nav(`/admin/negocios/${b.id}`)}>
                  <Td>
                    <div className="flex items-center gap-3">
                      {b.logo_url ? <img src={b.logo_url} alt="" className="size-8 rounded-lg object-cover" /> : <div className="flex size-8 items-center justify-center rounded-lg bg-steel-100 text-xs font-semibold text-navy-900">{b.name.slice(0, 2).toUpperCase()}</div>}
                      <div>
                        <div className="font-medium text-slate-900">{b.name}</div>
                        <div className="text-xs text-slate-500">{[b.sector, b.city].filter(Boolean).join(" · ") || b.slug}</div>
                      </div>
                    </div>
                  </Td>
                  <Td><Badge tone={TENANT_STATUS[b.tenant_status]?.tone}>{TENANT_STATUS[b.tenant_status]?.label || b.tenant_status}</Badge></Td>
                  <Td className="capitalize">{b.plan_code || "—"}</Td>
                  <Td>{b.subscription_status ? SUB_STATUS[b.subscription_status] || b.subscription_status : "—"}</Td>
                  <Td className="tabular-nums">{fmtNum(b.customers)}</Td>
                  <Td className="tabular-nums">{fmtNum(b.cards)}</Td>
                  <Td>{fmtDate(b.created_at)}</Td>
                </tr>
              ))}
            </Table>
            <Pagination page={page} pageSize={list.data.page_size} total={list.data.total} onPage={setPage} />
          </>
        )}
      </Card>
    </>
  );
}
