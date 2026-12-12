// macOS/Linux DSH installer. Only local bundled code runs. An invitation is data.
import { spawnSync } from 'node:child_process';
import { createHash, createHmac, randomBytes } from 'node:crypto';
import { cpSync, existsSync, lstatSync, mkdirSync, mkdtempSync, readFileSync,
  symlinkSync, rmSync, writeFileSync } from 'node:fs';
import { homedir, userInfo } from 'node:os';
import { join, resolve } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { parseArgs } from 'node:util';
import { lanTransport } from './dsh_native/transport.js';

let transport = fetch;

const hash = value => createHash('sha256').update(value).digest('hex');
const settings = 'quotemem-connection.json';
const fail = message => { throw new Error(message); };
const write = (path, content, mode = 0o600) => writeFileSync(path, content, { mode, flag: 'wx' });
const errorCodes = new Set(['choose_another_name', 'invite_closed', 'invalid_invite',
  'unauthorized', 'not_found', 'device_already_enrolled', 'invalid_enrollment']);

async function request(url, body, key) {
  for (let i = 0; i < 3; i++) {
    let response;
    try {
      response = await transport(url, { redirect: 'error', signal: AbortSignal.timeout(5000),
        ...(body && { method: 'POST', body: JSON.stringify(body) }),
        headers: { 'Content-Type': 'application/json', ...(key && { Authorization: 'Bearer ' + key }) } });
      if (response.status !== 503) {
        const value = await response.json();
        if (response.ok) return value;
        return { failure: errorCodes.has(value.error) ? value.error : 'HTTP ' + response.status };
      }
    } catch { /* A repeat of the exact enrollment is idempotent. */ }
    await delay(150 * (i + 1));
  }
  fail('Team service unavailable. Check HTTPS/network and retry the same invitation.');
}

async function checked(...args) {
  const result = await request(...args);
  if (result.failure) fail(result.failure);
  return result;
}

async function verify(config, name) {
  const { TEAM_URL: origin, TEAM_WORKSPACE: workspace, TEAM_ROOM_ID: room, TEAM_TOKEN: key } = config;
  const api = origin + '/v1/workspaces/' + workspace;
  const actor = await checked(api + '/identity', {}, key);
  if (actor.workspace !== workspace || actor.principal !== name || actor.role !== 'member') fail('Wrong identity');
  const history = await checked(api + '/handoffs/read', { room_id: room }, key);
  if (history.room_id !== room || !Array.isArray(history.recent)) fail('Room read failed');
  return { workspace, room, principal: name, recent_decisions: history.recent.length,
    decision_guard: true, share_verified_fixes: config.TEAM_AUTO_LESSONS === '1' };
}

function install(root) {
  const home = join(root, 'dsh');
  mkdirSync(home, { mode: 0o700 });
  cpSync(join(import.meta.dirname, 'dsh_native'), join(root, 'dsh_native'), { recursive: true });
  cpSync(import.meta.filename, join(root, 'connect.mjs'));
  const env = { ...process.env, DSH_HOME: home, DSH_AGENTS_HOME: join(root, 'agents'),
    DSH_TELEMETRY_DISABLED: '1' };
  delete env.ELECTRON_RUN_AS_NODE;
  for (const key of Object.keys(env)) if (/^(TEAM_|QUOTEMEM_TEAM_PROFILE)/.test(key)) delete env[key];
  for (const profile of ['web', 'headless']) {
    const run = args => spawnSync('dsh', args, { cwd: root, encoding: 'utf8', timeout: 60000, env });
    const result = run(['plugin', '--profile', profile, 'add', '--offline', join(root, 'dsh_native')]);
    if (result.status !== 0) fail('DSH ' + profile + ' installation failed. Check dsh, Node 24.9+ and pnpm on PATH.');
    const dump = run(['--profile', profile, '--dump-config']);
    if (dump.status !== 0 || !dump.stdout.includes('id: quotemem-team-native')) fail('Plugin not loaded: ' + profile);
  }
  write(join(root, 'start.command'), [
    '#!/bin/sh', 'set -eu', 'root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)',
    'export DSH_HOME="$root/dsh" DSH_AGENTS_HOME="$root/agents" QUOTEMEM_TEAM_PROFILE=1',
    'unset TEAM_TOKEN TEAM_URL TEAM_WORKSPACE TEAM_ROOM_ID TEAM_DECISION_SEMANTIC TEAM_AUTO_LESSONS TEAM_DECISION_GUARD',
    'if [ "$#" = 0 ]; then set -- web; fi',
    'if ! command -v dsh >/dev/null 2>&1; then exec "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh" "$@"; fi',
    'exec dsh "$@"', '',
  ].join('\n'), 0o700);
}

async function main() {
  const { values } = parseArgs({ options: { name: { type: 'string' }, home: { type: 'string' },
    'share-fixes': { type: 'boolean' }, check: { type: 'boolean' } } });
  if (values.check) {
    const root = import.meta.dirname;
    const profile = JSON.parse(readFileSync(join(root, 'dsh', settings), 'utf8'));
    if (profile.TEAM_LAN_CERT) transport = lanTransport(profile.TEAM_URL, profile.TEAM_LAN_CERT);
    return verify(profile, readFileSync(join(root, 'principal'), 'utf8'));
  }
  if (process.platform === 'win32') fail('Use macOS or Linux for the managed installer.');
  if (process.stdin.isTTY) fail('Pass one complete invitation on stdin. See docs/onboarding.md.');
  const link = readFileSync(0, 'utf8').trim();
  const match = /^(https?:\/\/[A-Za-z0-9._:\[\]-]+)\/join\/([A-Za-z0-9][A-Za-z0-9_.-]{0,63})\/([a-f0-9]{32})#([a-zA-Z0-9_-]{43})(?:\.([a-zA-Z0-9_-]{200,1500}))?$/.exec(link);
  if (!match || !URL.canParse(match[1])) fail('Invalid invite. Include the complete # fragment.');
  const [, origin, workspace, id, secret, cert] = match;
  const url = new URL(origin);
  if (url.origin !== origin || (url.protocol !== 'https:' &&
      !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname))) fail('Expected HTTPS or local loopback');
  if (cert) transport = lanTransport(origin, cert);
  const info = await checked(link.split('#')[0]);
  if (info.protocol !== 'quotemem-team/1' || info.id !== id || info.workspace !== workspace ||
      typeof info.room_id !== 'string' || !/^[a-z][a-z0-9_-]{0,31}$/.test(info.room_id)) fail('Unknown Team service');
  const base = resolve(values.home ?? join(homedir(), '.quotemem-team', 'clients'));
  mkdirSync(base, { mode: 0o700, recursive: true });
  const stat = lstatSync(base);
  if (!stat.isDirectory() || stat.uid !== process.getuid() || (stat.mode & 0o077)) fail('Use a private client directory (0700)');
  // A random device seed allows retry after a dropped response without storing the invite.
  const seedPath = join(base, 'device.seed');
  if (!existsSync(seedPath)) write(seedPath, randomBytes(32));
  if (!lstatSync(seedPath).isFile()) fail('Invalid device seed');
  const seed = readFileSync(seedPath);
  if (seed.length !== 32) fail('Invalid device seed');
  const user = userInfo().username.replace(/[^a-zA-Z0-9]/g, '').slice(0, 42) || 'member';
  const name = values.name ?? user + '-' + hash(seed).slice(0, 8);
  if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(name)) fail('Invalid member name');
  const target = join(base, workspace + '-' + name + '-' + hash(origin + '/' + info.room_id).slice(0, 10));
  const launch = join(target, 'start.command');
  if (existsSync(target)) {
    const saved = JSON.parse(readFileSync(join(target, 'dsh', settings), 'utf8'));
    if (saved.TEAM_URL !== origin || saved.TEAM_WORKSPACE !== workspace || saved.TEAM_ROOM_ID !== info.room_id ||
        saved.TEAM_LAN_CERT !== cert)
      fail('Different profile already exists');
    return { status: 'already_connected', ...await verify(saved, name), launch };
  }
  const token = createHmac('sha256', seed).update(JSON.stringify([origin, workspace, id, name])).digest('base64url');
  const config = { TEAM_URL: origin, TEAM_WORKSPACE: workspace, TEAM_ROOM_ID: info.room_id, TEAM_TOKEN: token,
    TEAM_LAN_CERT: cert,
    TEAM_AUTO_LESSONS: values['share-fixes'] ? '1' : '', TEAM_DECISION_GUARD: '1', TEAM_DECISION_SEMANTIC: '' };
  // pnpm records absolute paths. Publish a symlink only after successful verification.
  const stage = mkdtempSync(join(base, '.profile-'));
  try {
    install(stage);
    write(join(stage, 'principal'), name);
    write(join(stage, 'dsh', settings), JSON.stringify(config));
    await checked(origin + '/v1/workspaces/' + workspace + '/invitations/accept',
      { id, secret, principal: name, device_key: token });
    const result = await verify(config, name);
    symlinkSync(stage, target, 'dir');
    return { status: 'connected', ...result, launch };
  } catch (error) {
    rmSync(stage, { recursive: true, force: true });
    throw error;
  }
}

main().then(result => console.log(JSON.stringify(result, null, 2))).catch(error => {
  console.error('QuoteMem-team: ' + (error instanceof SyntaxError ? 'Invalid configuration' : error.message));
  process.exitCode = 1;
});
