/**
 * Chat model tiers: which model serves the next turn.
 *
 * The server answers `/v1/models` with the tiers it can serve (`tiers`); a panel builds its
 * selector from that and sends the chosen tier with every chat request (`ark.tier`). `auto`
 * and `chat` always exist — `fast` / `deep` appear only when configured, so an unconfigured
 * vault degrades to a hidden selector and requests behave exactly as before.
 */

export type Tier = 'auto' | 'fast' | 'chat' | 'deep';

/** The tiers a request may name, in selector order; `auto` is the zero-pretense default. */
export const ALL_TIERS: Tier[] = ['auto', 'chat', 'fast', 'deep'];

export const TIER_LABELS: Record<Tier, string> = {
  auto: '自动',
  chat: '标准',
  fast: '快速',
  deep: '深度',
};

/** Whether the selector is worth showing: nothing to choose when only auto/chat serve. */
export function tierChoiceExists(tiers: Tier[]): boolean {
  return tiers.some((t) => t === 'fast' || t === 'deep');
}

/**
 * The served tiers from a `/v1/models` response, unknown names dropped, `auto` and `chat` kept.
 *
 * A server without tier metadata (older ark serve, a plain OpenAI-compatible host) yields the
 * default pair — the panel still works, it just never shows the selector.
 */
export function parseTiers(raw: unknown): Tier[] {
  const names: unknown[] = Array.isArray((raw as { tiers?: unknown[] })?.tiers)
    ? ((raw as { tiers: unknown[] }).tiers)
    : [];
  const known = ALL_TIERS.filter((tier) => names.includes(tier));
  for (const fallback of ['auto', 'chat'] as Tier[]) {
    if (!known.includes(fallback)) known.push(fallback);
  }
  return known;
}

/**
 * The tier selector as plain DOM: one `<select>`, options in `ALL_TIERS` order.
 *
 * The document comes in as a parameter (defaulting to the global one) so a test can hand it a
 * jsdom document, and no Obsidian import — the same guarantee as chatPanel: this can be
 * exercised against a real DOM in a test.
 */
export function createTierSelector(
  tiers: Tier[],
  current: Tier,
  onChange: (tier: Tier) => void,
  doc: Document = document,
): HTMLSelectElement {
  const select = doc.createElement('select');
  select.className = 'ark-tier-select';
  select.setAttribute('aria-label', '模型档位');
  select.setAttribute('title', '模型档位：自动=标准模型，快速/深度需在 ark.toml 配置');
  for (const tier of ALL_TIERS.filter((t) => tiers.includes(t))) {
    const option = doc.createElement('option');
    option.value = tier;
    option.textContent = TIER_LABELS[tier];
    select.appendChild(option);
  }
  if (![...select.options].some((o) => o.value === current)) current = 'auto';
  select.value = current;
  select.addEventListener('change', () => {
    onChange(select.value as Tier);
  });
  return select;
}
