import { Field, Input, Select, Textarea, Toggle } from "./ui";

export type ProgramDraft = {
  name: string;
  type: string;
  stamps_required: number | null;
  points_per_visit: number | null;
  points_per_currency_unit: number | null;
  spend_goal_cents: number | null;
  reward_description: string;
  terms: string;
  welcome_stamps: number;
  welcome_points: number;
  card_expiry_days: number | null;
  reward_expiry_days: number | null;
  accumulation_rules: { cooldown_minutes: number; max_per_day: number | null; max_per_operation: number };
  redemption_rules: { carry_over_extra_stamps: boolean };
};

export const PROGRAM_TYPES: Record<string, { label: string; help: string }> = {
  stamps: { label: "Sellos", help: "Cada visita o compra suma un sello. Al completar la tarjeta se desbloquea la recompensa." },
  visits: { label: "Visitas", help: "Igual que sellos, contando visitas registradas." },
  points: { label: "Puntos por visita", help: "Cada visita suma puntos fijos; el cliente canjea recompensas por puntos." },
  spend: { label: "Puntos por gasto", help: "Se suman puntos según el importe gastado (€)." },
  goal: { label: "Objetivo de gasto", help: "Al alcanzar un gasto acumulado se desbloquea un descuento o regalo." },
};

export const defaultProgram = (): ProgramDraft => ({
  name: "Tarjeta de fidelidad",
  type: "stamps",
  stamps_required: 10,
  points_per_visit: null,
  points_per_currency_unit: null,
  spend_goal_cents: null,
  reward_description: "1 servicio gratis",
  terms: "",
  welcome_stamps: 0,
  welcome_points: 0,
  card_expiry_days: null,
  reward_expiry_days: 90,
  accumulation_rules: { cooldown_minutes: 5, max_per_day: null, max_per_operation: 5 },
  redemption_rules: { carry_over_extra_stamps: true },
});

const num = (v: string) => (v === "" ? null : Number(v));

export function ProgramFields({ value, onChange, typeLocked }: { value: ProgramDraft; onChange: (p: ProgramDraft) => void; typeLocked?: boolean }) {
  const set = <K extends keyof ProgramDraft>(k: K, v: ProgramDraft[K]) => onChange({ ...value, [k]: v });
  const stampLike = value.type === "stamps" || value.type === "visits";
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <Field label="Nombre del programa" required>
        <Input value={value.name} onChange={(e) => set("name", e.target.value)} maxLength={120} required />
      </Field>
      <Field label="Tipo de fidelización" hint={typeLocked ? "El tipo no se puede cambiar cuando ya hay tarjetas emitidas." : PROGRAM_TYPES[value.type]?.help}>
        <Select value={value.type} disabled={typeLocked} onChange={(e) => set("type", e.target.value)}>
          {Object.entries(PROGRAM_TYPES).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
        </Select>
      </Field>
      {stampLike && (
        <>
          <Field label={value.type === "visits" ? "Visitas para la recompensa" : "Sellos para la recompensa"} required>
            <Input type="number" min={1} max={100} value={value.stamps_required ?? ""} onChange={(e) => set("stamps_required", num(e.target.value))} />
          </Field>
          <Field label="Sellos de bienvenida" hint="Se conceden al registrarse.">
            <Input type="number" min={0} max={50} value={value.welcome_stamps} onChange={(e) => set("welcome_stamps", Number(e.target.value || 0))} />
          </Field>
        </>
      )}
      {value.type === "points" && (
        <Field label="Puntos por visita" required>
          <Input type="number" min={1} value={value.points_per_visit ?? ""} onChange={(e) => set("points_per_visit", num(e.target.value))} />
        </Field>
      )}
      {value.type === "spend" && (
        <Field label="Puntos por cada € gastado" required>
          <Input type="number" min={1} value={value.points_per_currency_unit ?? ""} onChange={(e) => set("points_per_currency_unit", num(e.target.value))} />
        </Field>
      )}
      {value.type === "goal" && (
        <Field label="Objetivo de gasto (€)" required>
          <Input type="number" min={1} step="0.01" value={value.spend_goal_cents != null ? value.spend_goal_cents / 100 : ""}
            onChange={(e) => set("spend_goal_cents", e.target.value === "" ? null : Math.round(Number(e.target.value) * 100))} />
        </Field>
      )}
      {(value.type === "points" || value.type === "spend") && (
        <Field label="Puntos de bienvenida">
          <Input type="number" min={0} value={value.welcome_points} onChange={(e) => set("welcome_points", Number(e.target.value || 0))} />
        </Field>
      )}
      <Field label="Recompensa" hint="Lo que el cliente ve en su tarjeta, p. ej. «1 corte gratis».">
        <Input value={value.reward_description} onChange={(e) => set("reward_description", e.target.value)} maxLength={250} />
      </Field>
      <Field label="Caducidad de recompensas (días)" hint="Vacío = no caducan.">
        <Input type="number" min={1} value={value.reward_expiry_days ?? ""} onChange={(e) => set("reward_expiry_days", num(e.target.value))} />
      </Field>
      <Field label="Tiempo mínimo entre sellos (min)" hint="Evita sellos duplicados por error o abuso.">
        <Input type="number" min={0} max={1440} value={value.accumulation_rules.cooldown_minutes}
          onChange={(e) => set("accumulation_rules", { ...value.accumulation_rules, cooldown_minutes: Number(e.target.value || 0) })} />
      </Field>
      <Field label="Máximo por día y tarjeta" hint="Vacío = sin límite.">
        <Input type="number" min={1} max={100} value={value.accumulation_rules.max_per_day ?? ""}
          onChange={(e) => set("accumulation_rules", { ...value.accumulation_rules, max_per_day: num(e.target.value) })} />
      </Field>
      <Field label="Máximo por operación">
        <Input type="number" min={1} max={100} value={value.accumulation_rules.max_per_operation}
          onChange={(e) => set("accumulation_rules", { ...value.accumulation_rules, max_per_operation: Number(e.target.value || 1) })} />
      </Field>
      <Field label="Caducidad de la tarjeta (días)" hint="Vacío = no caduca.">
        <Input type="number" min={1} value={value.card_expiry_days ?? ""} onChange={(e) => set("card_expiry_days", num(e.target.value))} />
      </Field>
      {stampLike && (
        <div className="sm:col-span-2">
          <Toggle checked={value.redemption_rules.carry_over_extra_stamps} onChange={(v) => set("redemption_rules", { carry_over_extra_stamps: v })}
            label="Conservar sellos sobrantes" description="Si se completan más sellos de los necesarios, los extra pasan a la siguiente tarjeta." />
        </div>
      )}
      <div className="sm:col-span-2">
        <Field label="Condiciones del programa" hint="Se muestran en la página de registro y en la tarjeta.">
          <Textarea value={value.terms} onChange={(e) => set("terms", e.target.value)} maxLength={5000} />
        </Field>
      </div>
    </div>
  );
}

/** Strip UI-only values and nulls that the API validates per type. */
export function programPayload(p: ProgramDraft) {
  return {
    ...p,
    terms: p.terms || null,
    reward_description: p.reward_description || null,
  };
}
