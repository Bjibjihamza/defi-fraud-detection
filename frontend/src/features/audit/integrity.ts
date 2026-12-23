/** Pure byte, digest and text helpers. Nothing here reserializes evidence before hashing. */

export const MAX_EVIDENCE = 64 * 1024;

export async function sha256(bytes: Uint8Array<ArrayBuffer>): Promise<string> {
  if (!globalThis.crypto?.subtle) throw new Error('This browser can hash only on localhost or HTTPS.');
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
  return `0x${Array.from(digest, (byte) => byte.toString(16).padStart(2, '0')).join('')}`;
}

export function digestBits(digest: string): number[] {
  if (!/^0x[0-9a-f]{64}$/i.test(digest)) throw new Error('A SHA-256 digest has 64 hexadecimal characters.');
  return Array.from(digest.slice(2)).flatMap((character) => {
    const value = Number.parseInt(character, 16);
    return [value >> 3 & 1, value >> 2 & 1, value >> 1 & 1, value & 1];
  });
}

export function compareDigests(first: string, second: string) {
  const other = digestBits(second);
  const differs = digestBits(first).map((bit, index) => bit !== other[index]);
  const distance = differs.filter(Boolean).length;
  return { differs, distance, percent: distance / 256 * 100, equal: distance === 0 };
}

export function compareBytes(first: Uint8Array, second: Uint8Array) {
  const shortest = Math.min(first.length, second.length);
  let start = 0;
  while (start < shortest && first[start] === second[start]) start += 1;
  let tail = 0;
  while (tail < shortest - start && first[first.length - 1 - tail] === second[second.length - 1 - tail]) tail += 1;
  return {
    equal: first.length === second.length && start === first.length,
    start, firstEnd: first.length - tail, secondEnd: second.length - tail,
  };
}

/** Text only when encoding it again gives exactly these bytes. A text box also turns CR into LF. */
export function editableText(bytes: Uint8Array): string | null {
  try {
    const text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
    return text.includes('\r') ? null : text;
  } catch {
    return null;
  }
}

/** Adds display whitespace around the original tokens, so 99.0 stays 99.0. */
export function formatJson(text: string): string | null {
  try { JSON.parse(text); } catch { return null; }
  let depth = 0;
  const line = () => `\n${'  '.repeat(depth)}`;
  const tokens = text.match(/"(?:[^"\\]|\\.)*"|[{}[\],:]|[^\s{}[\],:"]+/g) ?? [];
  return tokens.map((token, index) => {
    if (token === '{' || token === '[') {
      if (tokens[index + 1] === '}' || tokens[index + 1] === ']') return token;
      depth += 1;
      return token + line();
    }
    if (token === '}' || token === ']') {
      if (tokens[index - 1] === '{' || tokens[index - 1] === '[') return token;
      depth -= 1;
      return line() + token;
    }
    return token === ',' ? token + line() : token === ':' ? ': ' : token;
  }).join('');
}

export interface Field { path: string; value: string }
export function jsonFields(text: string): Field[] | null {
  let root: unknown;
  try { root = JSON.parse(text); } catch { return null; }
  const fields: Field[] = [];
  const visit = (value: unknown, path: string) => {
    if (typeof value === 'object' && value !== null && Object.keys(value).length) {
      for (const [key, child] of Object.entries(value)) visit(child, path ? `${path}.${key}` : key);
    } else fields.push({ path: path || '(document)', value: JSON.stringify(value) });
  };
  visit(root, '');
  return fields;
}

export function changedFields(first: string, second: string) {
  const [before, after] = [jsonFields(first), jsonFields(second)];
  if (!before || !after) return null;
  const old = new Map(before.map(({ path, value }) => [path, value]));
  const now = new Map(after.map(({ path, value }) => [path, value]));
  return [...new Set([...old.keys(), ...now.keys()])].filter((path) => old.get(path) !== now.get(path))
    .map((path) => ({ path, before: old.get(path) ?? null, after: now.get(path) ?? null }));
}

export const EDITABLE = {
  amount_raw: 'Amount (raw units)', risk_score: 'Risk score', severity: 'Severity', operation: 'Operation',
  model_version: 'Model version', detected_at: 'Detection time',
} as const;
export type EditableField = keyof typeof EDITABLE;

const literal = (field: EditableField) =>
  new RegExp(`("${field}"\\s*:\\s*)("(?:[^"\\\\]|\\\\.)*"|-?[0-9][0-9.eE+-]*)`);

export function readField(text: string, field: EditableField): string | null {
  const found = literal(field).exec(text)?.[2];
  if (found === undefined) return null;
  if (!found.startsWith('"')) return found;
  try { return JSON.parse(found) as string; } catch { return null; }
}

/** Replaces one value in place and leaves every other character untouched. */
export function writeField(text: string, field: EditableField, value: string): string | null {
  const found = literal(field).exec(text);
  if (!found) return null;
  if (!found[2].startsWith('"') && !/^-?(0|[1-9]\d*)(\.\d+)?$/.test(value)) return null;
  return text.replace(literal(field), (_match, name: string) => name + (found[2].startsWith('"') ? JSON.stringify(value) : value));
}

export const nextDigit = (value: string) =>
  value.replace(/\d/, (digit) => String(Number(digit) % 9 + 1));
