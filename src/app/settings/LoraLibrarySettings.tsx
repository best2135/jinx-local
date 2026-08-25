"use client";

import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import type { ImageLoraInfo } from "@/lib/api";

function LoraRow({ item, onSaved }: { item: ImageLoraInfo; onSaved: (item: ImageLoraInfo) => void }) {
  const [label, setLabel] = useState(item.label);
  const [family, setFamily] = useState(item.family);
  const [triggers, setTriggers] = useState(item.trigger_words.join(", "));
  const [strength, setStrength] = useState(String(item.default_strength));
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function save() {
    setPending(true);
    setMessage(null);
    try {
      const response = await fetch("/api/loras", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          id: item.id,
          label,
          family,
          trigger_words: triggers.split(",").map((value) => value.trim()).filter(Boolean),
          default_strength: Number(strength),
        }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error ?? "couldn’t save LoRA metadata");
      onSaved(data as ImageLoraInfo);
      setMessage("Saved");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "couldn’t save LoRA metadata");
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="grid gap-4 border-b py-5 last:border-b-0 lg:grid-cols-[minmax(0,1fr)_11rem_7rem_auto] lg:items-end">
      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <Label htmlFor={`lora-label-${item.id}`}>Library name</Label>
          <Badge variant={item.installed ? "secondary" : "outline"}>{item.installed ? "installed" : "file missing"}</Badge>
        </div>
        <Input id={`lora-label-${item.id}`} value={label} maxLength={120} onChange={(event) => setLabel(event.target.value)} />
        <Input value={triggers} maxLength={800} onChange={(event) => setTriggers(event.target.value)} aria-label={`${label} trigger words`} placeholder="trigger words, comma separated" />
      </div>
      <div className="space-y-2">
        <Label>Training family</Label>
        <Select value={family} onValueChange={(value) => setFamily(value as ImageLoraInfo["family"])}>
          <SelectTrigger><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="unconfigured">Not configured</SelectItem>
            <SelectItem value="sdxl">SDXL</SelectItem>
            <SelectItem value="illustrious">Illustrious</SelectItem>
            <SelectItem value="flux">Flux</SelectItem>
          </SelectContent>
        </Select>
      </div>
      <div className="space-y-2">
        <Label htmlFor={`lora-strength-${item.id}`}>Strength</Label>
        <Input id={`lora-strength-${item.id}`} type="number" min={-2} max={2} step={0.05} value={strength} onChange={(event) => setStrength(event.target.value)} />
      </div>
      <div className="flex items-center gap-3">
        <Button type="button" variant="outline" disabled={pending || !item.installed} onClick={() => void save()}>
          {pending ? "Saving…" : "Save"}
        </Button>
        {message && <span role="status" className="text-xs text-muted-foreground">{message}</span>}
      </div>
    </div>
  );
}

export function LoraLibrarySettings({ initialLoras }: { initialLoras: ImageLoraInfo[] }) {
  const [loras, setLoras] = useState(initialLoras);

  return (
    <div className="mt-10">
      <div className="flex flex-wrap items-end justify-between gap-3 border-b pb-3">
        <div>
          <h4 className="text-base font-semibold">Image LoRA library</h4>
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
            Files placed in ComfyUI’s models/loras folder appear here automatically. Set the training family before using a newly discovered LoRA.
          </p>
        </div>
        <Badge variant="secondary" className="font-mono text-xs">{loras.filter((item) => item.installed).length} installed</Badge>
      </div>
      <div className="rounded-xl border px-5">
        {loras.map((item) => (
          <LoraRow
            key={`${item.id}:${item.updated_at}`}
            item={item}
            onSaved={(updated) => setLoras((current) => current.map((entry) => entry.id === updated.id ? updated : entry))}
          />
        ))}
        {loras.length === 0 && (
          <p className="py-5 text-sm text-muted-foreground">No image LoRA files were found.</p>
        )}
      </div>
    </div>
  );
}
