import { useEffect, useState } from "react";
import { useParams, useSearchParams } from "react-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../lib/api";
import { Button, Spinner, Toggle } from "../../components/ui";
import { LoyaltyCardView } from "../../components/LoyaltyCard";

export function CustomerCard() {
  const { serial } = useParams();
  const [params] = useSearchParams();
  const k = params.get("k") || "";
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["card", serial], queryFn: () => api<any>(`/public/cards/${serial}?k=${encodeURIComponent(k)}`), retry: false, refetchInterval: 20_000 });
  const [prefsOpen, setPrefsOpen] = useState(false);
  if (q.isLoading) return <Spinner />;
  if (!q.data) return <div className="p-10 text-center text-slate-600">Tarjeta no encontrada.</div>;
  const c = q.data;
  const b = c.business;
  async function setConsent(ch: string, v: boolean) {
    await api(`/public/cards/${serial}/consents?k=${encodeURIComponent(k)}`, { body: { [ch]: v } });
    qc.invalidateQueries({ queryKey: ["card", serial] });
  }
  return (
    <div className="min-h-screen bg-cream-50">
      <div className="mx-auto max-w-md px-4 py-8">
        {params.get("nueva") && <div className="mb-4 rounded-xl bg-emerald-50 p-3 text-center text-sm text-emerald-800">¡Listo! Ya tienes tu tarjeta. Guárdala en tu móvil.</div>}
        <div className="flex justify-center">
          <LoyaltyCardView businessName={b.name} programName={c.program.name} logoUrl={b.logo_url} primary={b.primary_color} secondary={b.secondary_color} text={b.text_color}
            type={c.program.type} stampsRequired={c.program.stamps_required} stamps={c.stamps_balance} points={c.points_balance}
            customerName={c.customer.name} rewardText={c.available_rewards[0]?.name || c.program.reward_description} rewardsAvailable={c.available_rewards.length} />
        </div>
        {c.status !== "active" ? (
          <p className="mt-6 rounded-xl bg-slate-100 p-4 text-center text-sm text-slate-600">Esta tarjeta ya no está activa.</p>
        ) : (
          <>
            <div className="mt-6 rounded-2xl border border-slate-200 bg-white p-5 text-center shadow-sm">
              <img src={`/api/v1/public/cards/${serial}/qr.png?k=${encodeURIComponent(k)}&v=${c.version}`} alt="Tu código QR" className="mx-auto size-56" />
              <p className="mt-2 text-sm text-slate-600">Enseña este código en {b.name} para sumar {c.program.type === "stamps" ? "sellos" : "puntos"}.</p>
              {c.stamps_remaining != null && c.stamps_remaining > 0 && <p className="mt-1 text-xs text-slate-400">Te faltan {c.stamps_remaining} para tu recompensa</p>}
            </div>
            <div className="mt-4 grid gap-2">
              {c.wallet.apple.available ? (
                <a href={c.wallet.apple.url}><Button size="lg" className="w-full bg-black hover:bg-black/85"> Añadir a Apple Wallet</Button></a>
              ) : <Button size="lg" variant="secondary" disabled className="w-full">Apple Wallet: próximamente</Button>}
              {c.wallet.google.available ? (
                <a href={c.wallet.google.url} target="_blank" rel="noreferrer"><Button size="lg" variant="secondary" className="w-full">Guardar en Google Wallet</Button></a>
              ) : <Button size="lg" variant="secondary" disabled className="w-full">Google Wallet: próximamente</Button>}
            </div>
          </>
        )}
        {c.available_rewards.length > 0 && (
          <div className="mt-4 rounded-2xl border border-plum-100 bg-plum-50 p-4 text-sm text-plum-700">
            🎁 Tienes {c.available_rewards.length === 1 ? "una recompensa" : `${c.available_rewards.length} recompensas`}: {c.available_rewards.map((r: any) => r.name).join(", ")}. Pídela en tu próxima visita.
          </div>
        )}
        <button onClick={() => setPrefsOpen(!prefsOpen)} className="mt-6 w-full text-center text-xs text-slate-500 underline">Preferencias de comunicación</button>
        {prefsOpen && (
          <div className="mt-3 space-y-3 rounded-2xl border border-slate-200 bg-white p-4">
            {(["email", "sms", "whatsapp"] as const).map((ch) => (
              <Toggle key={ch} checked={c.consents[ch]} onChange={(v) => setConsent(ch, v)} label={{ email: "Email", sms: "SMS", whatsapp: "WhatsApp" }[ch]} description="Ofertas y novedades del establecimiento" />
            ))}
          </div>
        )}
        {c.program.terms && <p className="mt-6 whitespace-pre-line text-center text-xs text-slate-400">{c.program.terms}</p>}
      </div>
    </div>
  );
}

export function Unsubscribe() {
  const [params] = useSearchParams();
  const [state, setState] = useState<"idle" | "done" | "error">("idle");
  const [info, setInfo] = useState<{ business?: string; channel?: string }>({});
  useEffect(() => {
    api<any>("/public/unsubscribe", { body: { c: params.get("c"), ch: params.get("ch"), t: params.get("t") } })
      .then((r) => { setInfo(r); setState("done"); })
      .catch(() => setState("error"));
  }, [params]);
  return (
    <div className="flex min-h-screen items-center justify-center bg-cream-50 p-6">
      <div className="max-w-sm rounded-2xl border border-slate-200 bg-white p-6 text-center shadow-sm">
        {state === "idle" && <Spinner label="Procesando…" />}
        {state === "done" && <><h1 className="text-lg font-semibold text-navy-900">Baja confirmada</h1><p className="mt-2 text-sm text-slate-600">No recibirás más comunicaciones comerciales{info.business ? ` de ${info.business}` : ""} por este canal.</p></>}
        {state === "error" && <><h1 className="text-lg font-semibold text-navy-900">Enlace no válido</h1><p className="mt-2 text-sm text-slate-600">Contacta con el establecimiento para darte de baja.</p></>}
      </div>
    </div>
  );
}
