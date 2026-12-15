// Presentation helpers shared by the Datasets panel and the recording view.

/** Theme tokens only: attack and benign read the same everywhere. */
export const LABEL_BAR: Record<string, string> = {
  attack: 'bg-danger',
  benign: 'bg-success',
  none: 'bg-fg-subtle/50',
  unlabeled: 'bg-fg-subtle/40',
  ambiguous: 'bg-warning',
};

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}
