import { useEffect, useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import QrScanner from "qr-scanner";
import { Camera, CameraOff, Gift, Minus, Plus, Search, Stamp, X } from "lucide-react";
import { ApiError, api, newIdempotencyKey } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { fmtDate, fmtMoney, relative } from "../../lib/format";
import { Badge, Button, Card, ErrorBox, Field, Input, PageHeader, useToast } from "../../components/ui";

type CardSummary = {
  card_id: string; serial: string; status: string;
  customer: { id: string; name: string | null; visits_count: number; last_visit_at: string | null };
  program: { id: string; name: string; type: string; stamps_required: number | null; spend_goal_cents: number | null };
  stamps_balance: number; points_balance: number; spend_total_cents: number; stamps_remaining: number | null;
  available_rewards: { id: string; name: string; expires_at: string | null }[];
  affordable_rewards: { id: string; name: string; cost: number }[];
  expires_at: string | null;
};

export function Scanner() {
  const { can } = useAuth();
  const toast = useToast();
  const video = useRef<HTMLVideoElement>(null);
  const scanner = useRef<QrScanner | null>(null);
  const busy = useRef(false);
  const [camOn, setCamOn] = useState(false);
  const [camError, setCamError] = useState<string | null>(null);
  const [card, setCard] = useState<CardSummary | null>(null);
  const [q, setQ] = useState("");
  const [results, setResults] = useState<CardSummary[] | null>(null);
  const [qty, setQty] = useState(1);
  const [amount, setAmount] = useState("");
  // one idempotency key per intended operation: a double tap or a retry never doubles the stamps
  const [opKey, setOpKey] = useState(newIdempotencyKey());

  const identify = useMutation({
    mutationFn: (payload: string) => api<CardSummary>("/scan/identify", { body: { payload } }),
    onSuccess: (c) => { setCard(c); setResults(null); setOpKey(newIdempotencyKey()); stopCam(); },
    onError: (e) => toast.error(e),
    onSettled: () => { setTimeout(() => (busy.current = false), 1200); },
  });

  function stopCam() {
    scanner.current?.stop();
    setCamOn(false);
  }
  async function startCam() {
    setCamError(null);
    if (!video.current) return;
    if (!scanner.current) {
      scanner.current = new QrScanner(video.current, (r) => {
        if (busy.current) return;
        busy.current = true;
        identify.mutate(r.data);
      }, { highlightScanRegion: true, highlightCodeOutline: true, preferredCamera: "environment", maxScansPerSecond: 4 });
    }
    try {
      await scanner.current.start();
      setCamOn(true);
    } catch {
      setCamError("No se pudo acceder a la cámara. Revisa los permisos del navegador (requiere HTTPS) o busca al cliente manualmente.");
    }
  }
  useEffect(() => () => { scanner.current?.destroy(); scanner.current = null; }, []);

  async function search(e: React.FormEvent) {
    e.preventDefault();
    if (q.trim().length < 2) return;
    try { setResults(await api<CardSummary[]>(`/cards/search?q=${encodeURIComponent(q.trim())}`)); }
    catch (err) { toast.error(err); }
  }

  const op = useMutation({
    mutationFn: ({ path, body }: { path: string; body: unknown }) => api(path, { body, headers: { "Idempotency-Key": opKey } }),
    onSuccess: (r: any) => {
      setCard(r.card);
      setOpKey(newIdempotencyKey());
      setQty(1);
      setAmount("");
      if (r.replayed) toast.ok("Operación ya registrada (no se ha duplicado)");
      else if (r.redeemed) toast.ok(`Recompensa canjeada: ${r.redeemed.name}`);
      else if (r.unlocked_rewards.length) toast.ok(`¡Recompensa desbloqueada! ${r.unlocked_rewards.map((u: any) => u.name).join(", ")}`);
      else toast.ok("Operación registrada");
    },
    onError: (e) => {
      // validation errors (cooldown, limits) keep the same key so a fixed retry is still deduplicated server-side
      if (!(e instanceof ApiError) || e.status >= 500) setOpKey(newIdempotencyKey());
    },
  });

  const stampLike = card && (card.program.type === "stamps" || card.program.type === "visits");
  const total = card?.program.stamps_required || 0;

  return (
    <>
      <PageHeader title="Escanear tarjeta" description="Escanea el QR personal del cliente o búscalo por nombre, teléfono o email. Todas las operaciones se validan en el servidor." />
      <div className="grid gap-6 lg:grid-cols-[minmax(0,420px)_1fr]">
        <div className="space-y-4">
          <Card padded={false}>
            <div className="relative aspect-square overflow-hidden rounded-t-xl bg-navy-950">
              <video ref={video} className="size-full object-cover" muted playsInline />
              {!camOn && (
                <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 p-6 text-center text-steel-200">
                  <Camera className="size-10 opacity-60" />
                  <p className="text-sm">Activa la cámara y apunta al QR de la tarjeta del cliente.</p>
                </div>
              )}
            </div>
            <div className="p-4">
              {camOn ? <Button variant="secondary" className="w-full" icon={<CameraOff className="size-4" />} onClick={stopCam}>Detener cámara</Button>
                : <Button className="w-full" size="lg" icon={<Camera className="size-4" />} onClick={startCam}>Activar cámara</Button>}
              {camError && <p className="mt-2 text-xs text-red-700">{camError}</p>}
            </div>
          </Card>
          <Card title="Búsqueda manual">
            <form onSubmit={search} className="flex gap-2">
              <Input placeholder="Nombre, teléfono, email o nº de tarjeta" value={q} onChange={(e) => setQ(e.target.value)} />
              <Button type="submit" variant="secondary" icon={<Search className="size-4" />}>Buscar</Button>
            </form>
            {results && (
              <ul className="mt-3 divide-y divide-slate-100">
                {results.length === 0 && <li className="py-3 text-sm text-slate-500">Sin resultados.</li>}
                {results.map((r) => (
                  <li key={r.card_id}>
                    <button className="flex w-full items-center justify-between py-2.5 text-left hover:bg-cream-50" onClick={() => { setCard(r); setResults(null); setOpKey(newIdempotencyKey()); }}>
                      <span className="text-sm font-medium text-slate-800">{r.customer.name || "Sin nombre"}</span>
                      <span className="font-mono text-xs text-slate-500">{r.serial}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>

        <div>
          {!card ? (
            <Card><p className="py-20 text-center text-sm text-slate-500">Escanea o busca una tarjeta para ver el saldo y operar.</p></Card>
          ) : (
            <Card title={<span className="flex items-center gap-2">{card.customer.name || "Cliente"} {card.status !== "active" && <Badge tone="red">{card.status}</Badge>}</span>}
              action={<button className="rounded-md p-1 text-slate-400 hover:bg-slate-100" onClick={() => setCard(null)} aria-label="Cerrar"><X className="size-4" /></button>}>
              <div className="flex flex-wrap gap-x-6 gap-y-1 text-xs text-slate-500">
                <span>Tarjeta <span className="font-mono">{card.serial}</span></span>
                <span>{card.customer.visits_count} visitas</span>
                <span>Última: {relative(card.customer.last_visit_at)}</span>
                {card.expires_at && <span>Caduca {fmtDate(card.expires_at)}</span>}
              </div>

              <div className="mt-5 rounded-xl bg-cream-50 p-5">
                <div className="text-xs font-medium uppercase tracking-wider text-slate-500">{card.program.name}</div>
                {stampLike ? (
                  <>
                    <div className="mt-1 font-display text-4xl font-semibold text-navy-900 tabular-nums">{card.stamps_balance}<span className="text-xl text-slate-400"> / {total}</span></div>
                    <div className="mt-3 grid grid-cols-10 gap-1.5">
                      {Array.from({ length: total }).map((_, i) => <div key={i} className={`aspect-square rounded-full ${i < card.stamps_balance ? "bg-plum-600" : "border-2 border-slate-200"}`} />)}
                    </div>
                    <p className="mt-2 text-sm text-slate-600">{card.stamps_remaining === 0 ? "Tarjeta completa" : `Faltan ${card.stamps_remaining} para la recompensa`}</p>
                  </>
                ) : card.program.type === "goal" ? (
                  <div className="mt-1 font-display text-4xl font-semibold text-navy-900">{fmtMoney(card.spend_total_cents)}<span className="text-xl text-slate-400"> / {fmtMoney(card.program.spend_goal_cents)}</span></div>
                ) : (
                  <div className="mt-1 font-display text-4xl font-semibold text-navy-900 tabular-nums">{card.points_balance}<span className="text-lg text-slate-400"> puntos</span></div>
                )}
              </div>

              {card.status === "active" && (
                <div className="mt-5 space-y-5">
                  {stampLike && can("stamps.add") && (
                    <div className="flex items-end gap-3">
                      <Field label="Sellos">
                        <div className="flex items-center gap-1">
                          <Button variant="secondary" size="lg" className="w-12 px-0" onClick={() => setQty(Math.max(1, qty - 1))} aria-label="Menos"><Minus className="size-5" strokeWidth={2.5} /></Button>
                          <div className="w-12 text-center text-xl font-semibold tabular-nums">{qty}</div>
                          <Button variant="secondary" size="lg" className="w-12 px-0" onClick={() => setQty(Math.min(100, qty + 1))} aria-label="Más"><Plus className="size-5" strokeWidth={2.5} /></Button>
                        </div>
                      </Field>
                      <Button size="lg" className="flex-1" icon={<Stamp className="size-4" />} loading={op.isPending}
                        onClick={() => op.mutate({ path: `/cards/${card.card_id}/stamps`, body: { quantity: qty } })}>
                        Añadir {qty} {qty === 1 ? "sello" : "sellos"}
                      </Button>
                    </div>
                  )}
                  {!stampLike && can("points.add") && (
                    <div className="flex items-end gap-3">
                      {card.program.type !== "points" && (
                        <Field label="Importe de la compra (€)">
                          <Input type="number" step="0.01" min="0.01" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} className="h-12 text-lg" />
                        </Field>
                      )}
                      <Button size="lg" className="flex-1" icon={<Plus className="size-4" />} loading={op.isPending}
                        disabled={card.program.type !== "points" && !(Number(amount) > 0)}
                        onClick={() => op.mutate({ path: `/cards/${card.card_id}/points`, body: card.program.type === "points" ? {} : { amount_cents: Math.round(Number(amount) * 100) } })}>
                        {card.program.type === "points" ? "Registrar visita" : "Registrar compra"}
                      </Button>
                    </div>
                  )}

                  {can("rewards.redeem") && (card.available_rewards.length > 0 || card.affordable_rewards.length > 0) && (
                    <div>
                      <h3 className="mb-2 text-sm font-semibold text-slate-900">Recompensas disponibles</h3>
                      <ul className="space-y-2">
                        {card.available_rewards.map((r) => (
                          <li key={r.id} className="flex items-center justify-between gap-3 rounded-lg border border-plum-100 bg-plum-50 p-3">
                            <span className="flex items-center gap-2 text-sm font-medium text-plum-700"><Gift className="size-4" /> {r.name}{r.expires_at && <span className="text-xs font-normal text-slate-500">· caduca {fmtDate(r.expires_at)}</span>}</span>
                            <Button size="sm" loading={op.isPending} onClick={() => op.mutate({ path: `/cards/${card.card_id}/redeem`, body: { redemption_id: r.id } })}>Canjear</Button>
                          </li>
                        ))}
                        {card.affordable_rewards.map((r) => (
                          <li key={r.id} className="flex items-center justify-between gap-3 rounded-lg border border-slate-200 p-3">
                            <span className="text-sm font-medium text-slate-800">{r.name} <span className="text-xs text-slate-500">· {r.cost} puntos</span></span>
                            <Button size="sm" variant="secondary" loading={op.isPending} onClick={() => op.mutate({ path: `/cards/${card.card_id}/redeem`, body: { reward_id: r.id } })}>Canjear</Button>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                  <ErrorBox error={op.error} />
                </div>
              )}
            </Card>
          )}
        </div>
      </div>
    </>
  );
}
