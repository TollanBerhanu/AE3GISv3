/** Hand text to the browser as a file. */
export function saveFile(name: string, text: string, type: string): void {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

/** A name that is safe in a file's: everything unusual becomes "_". */
export const fileName = (name: string) => name.replace(/[^\w.-]+/g, '_');
