#!/usr/bin/env node
// Offline verification only. Synthetic labels stay in this process's memory.
// Usage: node outputs/rp-research-cycle-20260907/verify_human_review.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const crypto = require('node:crypto');

const directory = __dirname;
const readJson = name => JSON.parse(fs.readFileSync(path.join(directory, name), 'utf8'));
const html = fs.readFileSync(path.join(directory, 'human-review.html'), 'utf8');
const scripts = [...html.matchAll(/<script([^>]*)>([\s\S]*?)<\/script>/g)];
const embedded = scripts.find(match => match[1].includes('id="data"'))[2];
const code = scripts.find(match => !match[1].includes('id="data"'))[2];
const pairs = readJson('blind-review.json');
const expectedHash = '99bfe4f063af3e39bb0ca366f454299493b0096a0a046c6a06c5bfc726c34a00';
// Match the Python runner's JSON encoding for this strings/arrays/objects/null dataset.
function canonical(value) {
  if (Array.isArray(value)) return '[' + value.map(canonical).join(', ') + ']';
  if (value !== null && typeof value === 'object') {
    return '{' + Object.keys(value).sort().map(key => JSON.stringify(key) + ': ' + canonical(value[key])).join(', ') + '}';
  }
  return JSON.stringify(value);
}
const digest = value => crypto.createHash('sha256').update(canonical(value)).digest('hex');
assert.equal(digest(pairs), expectedHash);
assert.deepEqual(JSON.parse(embedded), pairs);
assert.equal(pairs.length, 80);
assert.equal(new Set(pairs.map(pair => pair.pairId)).size, 80);
assert.ok(pairs.every(pair => pair.humanLabels === null));

// Recheck exact A/B provenance without executing any repository/provider code.
const items = new Map(readJson('dataset-items.json').map(item => [item.id, item]));
const unblinding = readJson('private-unblinding.json');
const results = Object.fromEntries(['baseline', 'situated_plain', 'situated_linguistic'].map(arm => [
  arm,
  new Map(fs.readFileSync(path.join(directory, arm + '-results.jsonl'), 'utf8').trim().split('\n').map(line => {
    const row = JSON.parse(line);
    return [row.itemId, row];
  })),
]));
for (const pair of pairs) {
  const mapping = unblinding[pair.pairId];
  for (const side of ['A', 'B']) {
    const arm = mapping[side];
    const row = results[arm].get(mapping.itemId);
    const messages = items.get(mapping.itemId).input.messagesByArm[arm];
    assert.equal(row.errorType, undefined);
    assert.equal(pair.responses[side], row.text);
    assert.equal(row.text, row.completion.text);
    assert.equal(row.requestHash, digest(messages));
    const system = messages.filter(message => message.role === 'system').map(message => message.content).join('\n');
    const start = system.indexOf('[PARTNER]');
    assert.equal(pair.input.characterAndScene, system.slice(start, system.indexOf('[TIME_AUTHORITY]', start)).trim());
    assert.deepEqual(pair.input.conversation, messages.filter(message => message.role !== 'system'));
  }
}

const legacyKey = 'spoken-rp-review-v1-' + expectedHash;
const reviewerKey = reviewer => legacyKey + ':reviewer:' + encodeURIComponent(reviewer);
const firstPair = pairs[0].pairId;
const secondPair = pairs[1].pairId;
const syntheticRow = {pairId: firstPair, reviewerId: 'legacy-rater', choice: 'B', spokenA: 1, spokenB: null, reason: 'Synthetic legacy answer'};
const storage = new Map([[legacyKey, JSON.stringify({[firstPair]: syntheticRow})]]);

function app(store = storage, options = {}) {
  let lastBlob = null;
  let lastFilename = null;
  const alerts = [];
  const reads = [];
  const writes = [];
  const elements = {};
  for (const id of ['data', 'reviewer', 'activate', 'reviewerStatus', 'choice', 'scoreA', 'scoreB', 'reason', 'progress', 'context', 'conversation', 'a', 'b', 'prev', 'next', 'export']) {
    elements[id] = {
      value: '', textContent: id === 'data' ? embedded : '', disabled: false,
      handlers: {}, addEventListener(event, handler) { this.handlers[event] = handler; },
    };
  }
  const sandbox = {
    document: {
      getElementById: id => elements[id],
      createElement: () => ({click() { lastFilename = this.download; }}),
    },
    localStorage: {
      getItem(key) { reads.push(key); return store.get(key); },
      setItem(key, value) {
        if (options.failStorage) throw new Error('Synthetic storage failure');
        writes.push(key); store.set(key, value);
      },
    },
    URL: {createObjectURL(blob) { lastBlob = blob; return 'blob:offline-test'; }, revokeObjectURL() {}},
    Blob, Date, alert: text => alerts.push(text),
  };
  vm.createContext(sandbox);
  vm.runInContext(code, sandbox, {filename: 'human-review.html:inline-script'});
  return {
    elements, alerts, reads, writes,
    activate(reviewer) { elements.reviewer.value = reviewer; elements.activate.onclick(); },
    set(field, value) { elements[field].value = value; elements[field].handlers.input?.(); },
    async export() {
      lastBlob = null;
      elements.export.onclick();
      return lastBlob ? {body: JSON.parse(await lastBlob.text()), filename: lastFilename} : null;
    },
  };
}

async function main() {
  const checks = [];
  const review = app();
  for (const id of ['choice', 'scoreA', 'scoreB', 'reason', 'export']) assert.equal(review.elements[id].disabled, true);
  assert.equal(await review.export(), null);
  assert.ok(review.alerts.length > 0);
  assert.equal(review.reads.length, 0);
  checks.push('No labels or storage load before explicit reviewer activation');

  review.activate('reviewer-A');
  assert.equal(review.elements.choice.value, '');
  assert.equal(review.elements.reason.value, '');
  assert.equal(review.reads.includes(legacyKey), false);
  review.set('choice', 'A');
  review.set('scoreA', '3');
  review.set('reason', 'Synthetic reason from reviewer A');
  const exportedA = await review.export();
  assert.equal(exportedA.body.reviewerId, 'reviewer-A');
  assert.equal(exportedA.body.labels.length, 1);
  assert.equal(exportedA.body.labels[0].reviewerId, 'reviewer-A');
  assert.equal(exportedA.body.reviewBundleHash, expectedHash);
  assert.ok(storage.has(reviewerKey('reviewer-A')));
  checks.push('Legacy shared storage ignored; A labels attributed to active reviewer');

  review.elements.reviewer.value = 'reviewer-B';
  const typedOnly = await review.export();
  assert.equal(typedOnly.body.reviewerId, 'reviewer-A');
  assert.ok(typedOnly.body.labels.every(row => row.reviewerId === 'reviewer-A'));
  assert.equal(storage.has(reviewerKey('reviewer-B')), false);
  checks.push('Typing another name without activation cannot reattribute exports');

  review.activate('reviewer-B');
  assert.equal(review.elements.choice.value, '');
  assert.equal(review.elements.scoreA.value, '');
  assert.equal(review.elements.reason.value, '');
  review.set('scoreA', '2');
  const partial = await review.export();
  assert.equal(partial.body.labels.length, 1);
  assert.equal(partial.body.labels[0].choice, null);
  assert.equal(partial.body.labels[0].spokenA, 2);
  assert.equal(partial.body.labels[0].spokenB, null);
  assert.equal(partial.body.labels[0].reviewerId, 'reviewer-B');
  review.elements.next.onclick();
  review.set('reason', 'Synthetic reason-only judgment by B');
  const reasonOnly = await review.export();
  assert.equal(reasonOnly.body.labels.length, 2);
  const second = reasonOnly.body.labels.find(row => row.pairId === secondPair);
  assert.equal(second.choice, null);
  assert.equal(second.spokenA, null);
  assert.equal(second.reason, 'Synthetic reason-only judgment by B');
  checks.push('Score-only and reason-only rows export without inventing preference labels');

  review.activate('reviewer-A');
  assert.equal(review.elements.choice.value, 'A');
  assert.equal(Number(review.elements.scoreA.value), 3);
  assert.equal(review.elements.reason.value, 'Synthetic reason from reviewer A');
  const restoredA = await review.export();
  assert.equal(restoredA.body.labels.length, 1);
  assert.ok(restoredA.body.labels.every(row => row.reviewerId === 'reviewer-A'));
  checks.push('Same app A to B to A restores isolated answers and attribution');

  const reload = app();
  assert.equal(reload.elements.export.disabled, true);
  reload.activate('reviewer-B');
  assert.equal(reload.elements.choice.value, '');
  assert.equal(Number(reload.elements.scoreA.value), 2);
  const reloadedB = await reload.export();
  assert.equal(reloadedB.body.labels.length, 2);
  assert.ok(reloadedB.body.labels.every(row => row.reviewerId === 'reviewer-B'));
  checks.push('Fresh same-browser app loads only explicitly activated reviewer B');

  const isolated = new Map(storage);
  const contaminated = JSON.parse(isolated.get(reviewerKey('reviewer-B')));
  contaminated[firstPair] = {...contaminated[firstPair], reviewerId: 'reviewer-A'};
  contaminated.unknown = {...syntheticRow, pairId: 'unknown', reviewerId: 'reviewer-B'};
  isolated.set(reviewerKey('reviewer-B'), JSON.stringify(contaminated));
  const rejected = app(isolated);
  rejected.activate('reviewer-B');
  const rejectedExport = await rejected.export();
  assert.equal(rejectedExport.body.labels.length, 1);
  assert.equal(rejectedExport.body.labels[0].pairId, secondPair);
  checks.push('Foreign reviewer and unknown-pair rows are rejected on load');

  const unavailable = app(new Map(), {failStorage: true});
  unavailable.activate('reviewer-storage-failure');
  unavailable.set('choice', 'UNSURE');
  assert.ok(unavailable.elements.reviewerStatus.textContent.includes('JSON'));
  assert.equal((await unavailable.export()).body.labels[0].choice, 'UNSURE');
  checks.push('Storage failure warns while keeping in-memory answers exportable');

  console.log(JSON.stringify({status: 'PASS', reviewBundleHash: expectedHash, exactProvenancePairs: pairs.length, checks, humanLabelsCreated: 0, networkCalls: 0, verificationMode: 'Node VM with synthetic in-memory DOM/storage/downloads'}, null, 2));
}
main().catch(error => { console.error(error); process.exitCode = 1; });
