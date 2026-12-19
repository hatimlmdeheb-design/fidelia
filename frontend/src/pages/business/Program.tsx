import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Gift, Plus, Sparkles } from "lucide-react";
import { AIAssistant } from "../../components/AIAssistant";
import { api } from "../../lib/api";
import { Badge, Button, Card, ColorInput, ErrorBox, Field, Input, Modal, PageHeader, Select, Spinner, Textarea, Toggle, useToast } from "../../components/ui";
import { LoyaltyCardView } from "../../components/LoyaltyCard";
import { ProgramFields, type ProgramDraft } from "../../components/ProgramFields";

export function Program() {
  const qc = useQueryClient();
  const toast = useToast();
  const biz = useQuery({ queryKey: ["business"], queryFn: () => api("/business") });
  const programs = useQuery({ queryKey: ["programs"], queryFn: () => api<any[]>("/business/programs") });
  const p0 = programs.data?.[0];
  const [draft, setDraft] = useState<ProgramDraft | null>(null);
  const [active, setActive] = useState(true);
  const [colors, setColors] = useState({ primary_color: "#0D1B2B", secondary_color: "#833A57", text_color: "#FFFFFF" });
  const [reward, setReward] = useState<any | null>(null);
  const [aiOpen, setAiOpen] = useState(false);

  useEffect(() => {
    if (p0) {
      const { id, business_id, rewards, design, allow_multiple_cards, is_active, ...rest } = p0;
      setDraft({ ...rest, terms: rest.terms || "", reward_description: rest.reward_description || "" });
      setActive(is_active);
    }
  }, [p0]);
  useEffect(() => {
    if (biz.data) setColors({ primary_color: biz.data.primary_color, secondary_color: biz.data.secondary_color, text_color: biz.data.text_color });
  }, [biz.data]);

  const save = useMutation({
    mutationFn: async () => {
      const { type, ...rest } = draft!;
      await api(`/business/programs/${p0.id}`, { method: "PATCH", body: { ...rest, terms: rest.terms || null, reward_description: rest.reward_description || null, is_active: active } });
      await api("/business", { method: "PATCH", body: colors });
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["programs"] }); qc.invalidateQueries({ queryKey: ["business"] }); toast.ok("Programa guardado. Las tarjetas y pases se actualizan automáticamente."); },
  });

  if (programs.isLoading || biz.isLoading || !draft) return programs.error ? <ErrorBox error={programs.error} /> : <Spinner />;
  const b = biz.data;
  return (
    <>
      <PageHeader title="Programa y tarjeta" description="Reglas de acumulación, recompensas y diseño. Los saldos existentes se conservan al cambiar las reglas."
        actions={<><Button variant="secondary" icon={<Sparkles className="size-4" />} onClick={() => setAiOpen(true)}>Asistente IA</Button><Button loading={save.isPending} onClick={() => save.mutate()}>Guardar cambios</Button></>} />
      <div className="grid gap-6 lg:grid-cols-[1fr_360px]">
        <div className="space-y-6">
          <Card title="Reglas del programa" action={<Toggle checked={active} onChange={setActive} label={active ? "Activo" : "Desactivado"} />}>
            <ProgramFields value={draft} onChange={setDraft} typeLocked />
          </Card>
          <Card title="Diseño de la tarjeta">
            <div className="grid gap-4 sm:grid-cols-3">
              <Field label="Color principal"><ColorInput value={colors.primary_color} onChange={(v) => setColors({ ...colors, primary_color: v })} /></Field>
              <Field label="Color de acento"><ColorInput value={colors.secondary_color} onChange={(v) => setColors({ ...colors, secondary_color: v })} /></Field>
              <Field label="Color del texto"><ColorInput value={colors.text_color} onChange={(v) => setColors({ ...colors, text_color: v })} /></Field>
            </div>
            <p className="mt-3 text-xs text-slate-500">El logotipo y la imagen de cabecera se cambian en Ajustes del negocio.</p>
          </Card>
          <Card title="Recompensas" action={<Button size="sm" variant="secondary" icon={<Plus className="size-3.5" />} onClick={() => setReward({ name: "", description: "", cost: draft.stamps_required || 100, kind: "standard", is_active: true })}>Añadir</Button>}>
            {(draft.type === "stamps" || draft.type === "visits") && <p className="mb-3 text-sm text-slate-600">En programas de sellos, la recompensa principal es la indicada arriba («{draft.reward_description || "—"}»). Aquí puedes añadir recompensas de cumpleaños o bienvenida.</p>}
            {!p0.rewards.length ? <p className="text-sm text-slate-500">Sin recompensas adicionales.</p> : (
              <ul className="divide-y divide-slate-100">
                {p0.rewards.map((r: any) => (
                  <li key={r.id} className="flex items-center justify-between gap-3 py-2.5">
                    <div className="flex items-center gap-3">
                      <Gift className="size-4 text-plum-600" />
                      <div>
                        <div className="text-sm font-medium text-slate-800">{r.name} {!r.is_active && <Badge>Inactiva</Badge>}</div>
                        <div className="text-xs text-slate-500">{r.cost} {draft.type === "points" || draft.type === "spend" ? "puntos" : "sellos"} · {{ standard: "Estándar", birthday: "Cumpleaños", welcome: "Bienvenida" }[r.kind as string]}</div>
                      </div>
                    </div>
                    <Button size="sm" variant="ghost" onClick={() => setReward(r)}>Editar</Button>
                  </li>
                ))}
              </ul>
            )}
          </Card>
          <ErrorBox error={save.error} />
        </div>
        <aside className="lg:sticky lg:top-6 lg:self-start">
          <div className="mb-2 text-xs font-medium uppercase tracking-wider text-slate-500">Vista previa</div>
          <LoyaltyCardView businessName={b.name} programName={draft.name} logoUrl={b.logo_url} primary={colors.primary_color} secondary={colors.secondary_color} text={colors.text_color}
            type={draft.type} stampsRequired={draft.stamps_required} stamps={Math.min(3, (draft.stamps_required || 1) - 1)} points={120} rewardText={draft.reward_description} customerName="Nombre del cliente" />
        </aside>
      </div>
      <AIAssistant open={aiOpen} onClose={() => setAiOpen(false)} mode="business" initial={{ name: b.name, sector: b.sector || "", city: b.city || "", description: b.description || "" }}
        onApplied={() => { qc.invalidateQueries(); toast.ok("Propuesta aplicada. Revisa y ajusta lo que quieras."); }} />
      {reward && <RewardEditor reward={reward} programId={p0.id} onClose={() => setReward(null)} />}
    </>
  );
}

function RewardEditor({ reward, programId, onClose }: { reward: any; programId: string; onClose: () => void }) {
  const qc = useQueryClient();
  const [r, setR] = useState({ name: reward.name, description: reward.description || "", cost: reward.cost, kind: reward.kind, is_active: reward.is_active });
  const save = useMutation({
    mutationFn: () => {
      const body = { ...r, description: r.description || null };
      return reward.id ? api(`/business/rewards/${reward.id}`, { method: "PUT", body }) : api(`/business/programs/${programId}/rewards`, { body });
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["programs"] }); onClose(); },
  });
  return (
    <Modal open onClose={onClose} title={reward.id ? "Editar recompensa" : "Nueva recompensa"} footer={<><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button loading={save.isPending} onClick={() => save.mutate()}>Guardar</Button></>}>
      <div className="space-y-3">
        <Field label="Nombre" required><Input value={r.name} onChange={(e) => setR({ ...r, name: e.target.value })} /></Field>
        <Field label="Descripción"><Textarea value={r.description} onChange={(e) => setR({ ...r, description: e.target.value })} /></Field>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Coste (puntos o sellos)"><Input type="number" min={1} value={r.cost} onChange={(e) => setR({ ...r, cost: Number(e.target.value) })} /></Field>
          <Field label="Tipo"><Select value={r.kind} onChange={(e) => setR({ ...r, kind: e.target.value })}><option value="standard">Estándar</option><option value="birthday">Cumpleaños</option><option value="welcome">Bienvenida</option></Select></Field>
        </div>
        <Toggle checked={r.is_active} onChange={(v) => setR({ ...r, is_active: v })} label="Activa" />
        <ErrorBox error={save.error} />
      </div>
    </Modal>
  );
}
