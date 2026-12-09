#!/usr/bin/env node
'use strict';

const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');

const REVIEW_SCHEMA_VERSION = 'gold-human-review-export-v1';
const ACTIONS = new Set(['APPROVE', 'CORRECTION_REQUESTED', 'NEEDS_CONFIRMATION', 'HOLD']);
const VERDICTS = new Set(['', 'ELIGIBLE', 'NOT_ELIGIBLE', 'NEEDS_CHECK']);
const TYPES = new Set(['NOTICE', 'CONDITION', 'SECTION', 'JUDGMENT', 'POLICY']);
const REVIEW_STEPS = new Set(['SOURCE', 'CONDITION', 'LOGIC', 'PROFILE', 'COMPLETENESS']);

function sha256(bytes) {
  return crypto.createHash('sha256').update(bytes).digest('hex');
}

function canonical(value) {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (value && typeof value === 'object') {
    return `{${Object.keys(value).sort().map(k => `${JSON.stringify(k)}:${canonical(value[k])}`).join(',')}}`;
  }
  return JSON.stringify(value);
}

function parseCsv(text) {
  const rows = [];
  let row = [], cell = '', quoted = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (quoted && ch === '"' && text[i + 1] === '"') { cell += '"'; i++; }
    else if (ch === '"') quoted = !quoted;
    else if (ch === ',' && !quoted) { row.push(cell); cell = ''; }
    else if ((ch === '\n' || ch === '\r') && !quoted) {
      if (ch === '\r' && text[i + 1] === '\n') i++;
      row.push(cell); rows.push(row); row = []; cell = '';
    } else cell += ch;
  }
  if (cell.length || row.length) { row.push(cell); rows.push(row); }
  return rows;
}

function loadContext({ rootDir, manifestPath } = {}) {
  const root = rootDir || path.resolve(__dirname, '../..');
  const reviewDir = path.dirname(manifestPath || path.join(__dirname, 'review_manifest.json'));
  const manifest = JSON.parse(fs.readFileSync(manifestPath || path.join(reviewDir, 'review_manifest.json'), 'utf8'));
  const errors = [];
  for (const [rel, expected] of Object.entries(manifest.source_hashes || {})) {
    const file = path.resolve(root, rel);
    if (!fs.existsSync(file)) errors.push(`Missing fixed input: ${rel}`);
    else if (sha256(fs.readFileSync(file)) !== expected) errors.push(`Fixed input SHA-256 mismatch: ${rel}`);
  }
  const packets = {};
  for (const [name, expected] of Object.entries(manifest.packet_sha256 || {})) {
    const file = path.join(reviewDir, 'notice_review_packets', name);
    if (!fs.existsSync(file)) { errors.push(`Missing packet: ${name}`); continue; }
    if (sha256(fs.readFileSync(file)) !== expected) errors.push(`Packet SHA-256 mismatch: ${name}`);
    else packets[name] = JSON.parse(fs.readFileSync(file, 'utf8'));
  }
  const digestInput = {
    manifest_version: manifest.schema,
    counts: manifest.counts,
    source_hashes: manifest.source_hashes,
    packet_sha256: manifest.packet_sha256
  };
  const manifestSha256 = sha256(Buffer.from(canonical(digestInput), 'utf8'));
  const byNotice = new Map();
  const policyTargets = new Set();
  for (const packet of Object.values(packets)) {
    const n = packet.notice.notice_id;
    const targets = { NOTICE: new Set([n]), CONDITION: new Set(), SECTION: new Set(), JUDGMENT: new Set(), POLICY: new Set() };
    packet.completeness_checklist?.items?.forEach((_, i) => targets.NOTICE.add(`${n}::checklist::${i}`));
    for (const x of packet.conditions || []) targets.CONDITION.add(x.condition.condition_id);
    for (const x of packet.section_logic_reviews || []) targets.SECTION.add(x.candidate.section_id);
    for (const x of packet.profile_verdict_candidates || []) targets.JUDGMENT.add(x.v2_profile_candidate.judgment_id);
    byNotice.set(n, targets);
  }
  const policyFile = path.join(reviewDir, 'team_policy_decision_sheet.csv');
  if (fs.existsSync(policyFile)) {
    const rows = parseCsv(fs.readFileSync(policyFile, 'utf8'));
    const headers = rows.shift() || [];
    const noticeCol = headers.indexOf('notice_id'), conditionCol = headers.indexOf('condition_id');
    if (noticeCol >= 0 && conditionCol >= 0) for (const row of rows) {
      const n = row[noticeCol], id = row[conditionCol];
      if (byNotice.has(n) && id) { byNotice.get(n).POLICY.add(id); policyTargets.add(`${n}|${id}`); }
    }
  }
  const declared = manifest.review_export || {};
  if (declared.review_schema_version !== REVIEW_SCHEMA_VERSION) errors.push('Manifest review schema version is missing or unsupported');
  if (declared.manifest_version !== manifest.schema) errors.push('Manifest version declaration mismatch');
  if (declared.manifest_sha256 !== manifestSha256) errors.push('Manifest input SHA-256 declaration mismatch');
  return { rootDir: root, reviewDir, manifest, manifestVersion: manifest.schema, manifestSha256, byNotice, policyTargets, integrityErrors: errors };
}

function validateExport(payload, context) {
  const errors = [...context.integrityErrors];
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return { valid: false, errors: ['Export must be a JSON object'] };
  if (payload.review_schema_version !== REVIEW_SCHEMA_VERSION) errors.push('Unsupported review_schema_version');
  if (payload.manifest_version !== context.manifestVersion) errors.push('manifest_version does not match current review manifest');
  if (payload.manifest_sha256 !== context.manifestSha256) errors.push('manifest_sha256 does not match fixed review inputs');
  if (!payload.export_timestamp || !Number.isFinite(Date.parse(payload.export_timestamp))) errors.push('export_timestamp is missing or invalid');
  if (!Array.isArray(payload.review_events)) errors.push('review_events must be an array');
  const seenIds = new Set(), fingerprints = new Set(), targetHistory = new Map();
  for (const [i, e] of (Array.isArray(payload.review_events) ? payload.review_events : []).entries()) {
    const at = `review_events[${i}]`;
    if (!e || typeof e !== 'object' || Array.isArray(e)) { errors.push(`${at} must be an object`); continue; }
    if (e.review_schema_version !== REVIEW_SCHEMA_VERSION || e.manifest_version !== context.manifestVersion || e.manifest_sha256 !== context.manifestSha256) errors.push(`${at} uses another or missing manifest version`);
    if (e.review_step != null && !REVIEW_STEPS.has(e.review_step)) errors.push(`${at}.review_step is not allowed`);
    if (!e.event_id || typeof e.event_id !== 'string') errors.push(`${at}.event_id is required`);
    else if (seenIds.has(e.event_id)) errors.push(`${at}.event_id is duplicated`);
    else seenIds.add(e.event_id);
    if (!e.reviewer_id || !String(e.reviewer_id).trim()) errors.push(`${at}.reviewer_id is required`);
    if (!e.evidence_and_reason || !String(e.evidence_and_reason).trim()) errors.push(`${at}.evidence_and_reason is required`);
    if (!ACTIONS.has(e.action)) errors.push(`${at}.action is not allowed`);
    if (!VERDICTS.has(e.independent_expected_verdict ?? '')) errors.push(`${at}.independent_expected_verdict is not allowed`);
    if (e.target_type === 'JUDGMENT' && !e.independent_expected_verdict) errors.push(`${at}.independent_expected_verdict is required for JUDGMENT`);
    if (!TYPES.has(e.target_type)) errors.push(`${at}.target_type is not allowed`);
    if (!e.target_id || !String(e.target_id).trim()) errors.push(`${at}.target_id is empty`);
    const targets = context.byNotice.get(e.notice_id);
    if (!targets) errors.push(`${at}.notice_id does not exist`);
    else if (TYPES.has(e.target_type) && e.target_id && !targets[e.target_type]?.has(e.target_id)) errors.push(`${at}.target_id does not exist on the selected notice or has the wrong target type`);
    if (e.target_type === 'POLICY' && !context.policyTargets.has(`${e.notice_id}|${e.target_id}`)) errors.push(`${at}.policy target is not registered for the selected notice`);
    if (!e.timestamp_utc || !Number.isFinite(Date.parse(e.timestamp_utc))) errors.push(`${at}.timestamp_utc is missing or invalid`);
    const targetKey = `${e.notice_id}|${e.review_step || 'LEGACY'}|${e.target_type}|${e.target_id}`;
    const history = targetHistory.get(targetKey) || [];
    const fingerprint = JSON.stringify([e.notice_id,e.review_step || 'LEGACY',e.target_type,e.target_id,e.action,e.independent_expected_verdict || '',e.reviewer_id,e.evidence_and_reason,e.requested_change || '']);
    if (fingerprints.has(fingerprint)) errors.push(`${at} duplicates an existing event; use a changed, explicitly linked revision`);
    fingerprints.add(fingerprint);
    if (history.length === 0) {
      if (e.revision_of_event_id != null || (e.revision_number != null && e.revision_number !== 1)) errors.push(`${at} has an invalid first revision link`);
    } else {
      const prev = history[history.length - 1];
      if (e.revision_of_event_id !== prev.event_id) errors.push(`${at} must link to the previous event for this target as a revision`);
      if (e.revision_number !== prev.revision_number + 1) errors.push(`${at}.revision_number is not sequential`);
    }
    history.push({ event_id: e.event_id, revision_number: e.revision_number ?? 1 });
    targetHistory.set(targetKey, history);
  }
  return { valid: errors.length === 0, errors, event_count: Array.isArray(payload.review_events) ? payload.review_events.length : 0, manifest_version: context.manifestVersion, manifest_sha256: context.manifestSha256 };
}

function main() {
  const file = process.argv[2];
  if (!file) { console.error('Usage: node review_export_validator.js <human_review_history.json>'); process.exit(2); }
  let context, payload;
  try { context = loadContext(); payload = JSON.parse(fs.readFileSync(path.resolve(file), 'utf8')); }
  catch (err) { console.error(JSON.stringify({ valid: false, errors: [err.message] }, null, 2)); process.exit(1); }
  const result = validateExport(payload, context);
  console.log(JSON.stringify(result, null, 2));
  if (!result.valid) process.exit(1);
}

module.exports = { REVIEW_SCHEMA_VERSION, canonical, parseCsv, loadContext, validateExport };
if (require.main === module) main();
