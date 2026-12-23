import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { test } from 'node:test';
import {
  changedFields, compareBytes, compareDigests, digestBits, editableText, formatJson, nextDigit, readField, sha256, writeField,
} from '../src/features/audit/integrity.ts';
import { sortOf, toQuery } from '../src/features/audit/query.ts';

const evidence = '{"alert_id":"0xab","amount_raw":"90000000000000000000","features":{"amount":90.0,"new":false},"risk_score":99.88505747126437,"severity":"CRITICAL","threshold":99.0}\n';
const encode = (text) => new TextEncoder().encode(text);
const nodeHash = (text) => `0x${createHash('sha256').update(text).digest('hex')}`;

test('digests match an independent SHA-256 implementation', async () => {
  assert.equal(await sha256(encode('')), '0xe3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855');
  assert.equal(await sha256(encode(evidence)), nodeHash(evidence));
});

test('Hamming distance is counted from both digests', () => {
  const zero = `0x${'0'.repeat(64)}`;
  assert.deepEqual(compareDigests(zero, zero).distance, 0);
  assert.equal(compareDigests(zero, zero).equal, true);
  assert.equal(compareDigests(zero, `0x${'f'.repeat(64)}`).distance, 256);
  assert.equal(compareDigests(zero, `0x${'0'.repeat(63)}1`).differs.indexOf(true), 255);
  for (let index = 0; index < 50; index += 1) {
    const [first, second] = [nodeHash(`a${index}`), nodeHash(`b${index}`)];
    const expected = (BigInt(first) ^ BigInt(second)).toString(2).replaceAll('0', '').length;
    assert.equal(compareDigests(first, second).distance, expected);
  }
  assert.throws(() => digestBits('0x12'));
});

test('a field edit changes only its own characters', () => {
  const amount = readField(evidence, 'amount_raw');
  const changed = writeField(evidence, 'amount_raw', nextDigit(amount));
  assert.equal(changed, evidence.replace('"90000', '"10000'));
  assert.deepEqual(changedFields(evidence, changed).map(({ path }) => path), ['amount_raw']);
  assert.equal(writeField(evidence, 'risk_score', '12.5'), evidence.replace('99.88505747126437', '12.5'));
  assert.equal(writeField(evidence, 'risk_score', 'high'), null);
  assert.ok(writeField(evidence, 'severity', 'a"$1\\').includes(String.raw`"severity":"a\"$1\\"`));
  assert.equal(writeField(evidence, 'operation', 'PAYMENT'), null);
});

test('whitespace changes bytes but no field', () => {
  const [original, spaced] = [encode(evidence), encode(`${evidence} `)];
  assert.deepEqual(changedFields(evidence, `${evidence} `), []);
  assert.equal(compareBytes(original, spaced).equal, false);
  assert.equal(compareBytes(original, original.slice()).equal, true);
  assert.deepEqual(compareBytes(encode('aXXb'), encode('aXb')), { equal: false, start: 2, firstEnd: 3, secondEnd: 2 });
  assert.equal(changedFields(evidence, '{broken'), null);
});

test('text that would not survive editing is not editable', () => {
  assert.equal(editableText(encode(evidence)), evidence);
  assert.equal(editableText(encode('\uFEFFa')), '\uFEFFa');
  assert.equal(editableText(encode('a\r\nb')), null);
  assert.equal(editableText(new Uint8Array([0xff, 0xfe])), null);
});

test('the formatted preview keeps every token', () => {
  const formatted = formatJson(evidence);
  assert.ok(formatted.includes('"threshold": 99.0'));
  assert.equal(formatJson('{"a":" {,:} ","b":[],"c":[1, 2]}'), '{\n  "a": " {,:} ",\n  "b": [],\n  "c": [\n    1,\n    2\n  ]\n}');
  assert.deepEqual(JSON.parse(formatted), JSON.parse(evidence));
  assert.equal(formatJson('{'), null);
});

test('proof filters combine into one server query', () => {
  const query = new URLSearchParams(toQuery(new URLSearchParams('page=2&digest=0xab&anchor=bad&state=CONFIRMED&operation=PAYMENT&operation=LOAN_REPAID&start=2026-12-21T10:00')));
  assert.equal(query.get('offset'), '25');
  assert.equal(query.get('digest'), '0xab');
  assert.equal(query.has('anchor_tx_hash'), false);
  assert.deepEqual(query.getAll('operation'), ['PAYMENT', 'LOAN_REPAID']);
  assert.equal(query.get('start'), '2026-12-21T10:00:00.000Z');
  assert.equal(sortOf(new URLSearchParams('sort=toString')).sort, 'confirmed');
});
