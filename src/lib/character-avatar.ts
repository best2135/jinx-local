export function characterAvatarUrl(characterId: string, updatedAt?: string | null) {
  const base = `/api/characters/${encodeURIComponent(characterId)}/avatar`;
  return updatedAt ? `${base}?v=${encodeURIComponent(updatedAt)}` : base;
}
