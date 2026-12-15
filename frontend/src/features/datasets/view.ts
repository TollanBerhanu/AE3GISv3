// Presentation helpers shared by the Datasets panel and the recording view.

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

/** A build's labels in priority order; the last is the default (muted). */
export function buildLabels(result: unknown): { order: string[]; defaultLabel?: string } {
  const labels = (result as { labels?: string[] } | null | undefined)?.labels ?? [];
  return { order: labels, defaultLabel: labels.at(-1) };
}
