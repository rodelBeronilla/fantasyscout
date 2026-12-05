// Runs inside workerd via @cloudflare/vitest-plugin, with the real assets binding
// (web/dist must be built first) and an isolated R2 bucket per test.
import { env, SELF } from 'cloudflare:test';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { contentRange, parseRange, SECURITY_HEADERS } from '../src/index';
import { DOCS_CSP, headersFile, IMMUTABLE, STATIC_HEADERS } from '../src/policy';
import { ciReaderKey, sessionCookie } from '../src/owner';
import { accountCookie } from '../src/account';

const ORIGIN = 'https://fantasyscout.example';
/** CI's reader key, derived from the Yahoo client secret in the test bindings (vitest.config.ts). */
let OWNER: Record<string, string> = {};
beforeAll(async () => {
  OWNER = { authorization: `Bearer ${await ciReaderKey('test-client-secret')}` };
});

describe('parseRange', () => {
  it('parses the single-range forms DuckDB-WASM sends', () => {
    expect(parseRange('bytes=10-19')).toEqual({ offset: 10, length: 10 });
    expect(parseRange('bytes=10-')).toEqual({ offset: 10 });
    expect(parseRange('bytes=-8')).toEqual({ suffix: 8 });
  });

  it('ignores absent, malformed, inverted, empty and multi-range values', () => {
    expect(parseRange(null)).toBeUndefined();
    expect(parseRange('bytes=-')).toBeUndefined();
    expect(parseRange('bytes=-0')).toBeUndefined();
    expect(parseRange('bytes=20-10')).toBeUndefined();
    expect(parseRange('bytes=0-1,5-6')).toBeUndefined();
    expect(parseRange('items=0-1')).toBeUndefined();
  });

  it('clamps the served window to the object size', () => {
    expect(contentRange({ offset: 90, length: 50 }, 100)).toEqual({ start: 90, end: 99 });
    expect(contentRange({ suffix: 500 }, 100)).toEqual({ start: 0, end: 99 });
    expect(contentRange({ offset: 5 }, 100)).toEqual({ start: 5, end: 99 });
  });
});

describe('routing', () => {
  it('allows the scripts and style Astro inlines, by hash', async () => {
    const res = await SELF.fetch(`${ORIGIN}/`);
    const csp = res.headers.get('content-security-policy') ?? '';
    const html = await res.text();
    const inline = [...html.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script\b[^>]*>/gi)].filter(
      (m) => !/\ssrc=/.test(m[0].slice(0, m[0].indexOf('>') + 1)) && m[1]!.trim(),
    );
    expect(inline.length).toBeGreaterThan(0);
    for (const m of inline) {
      const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(m[1]!));
      const b64 = btoa(String.fromCharCode(...new Uint8Array(digest)));
      expect(csp).toContain(`'sha256-${b64}'`);
    }
    expect(csp).not.toContain('unsafe-inline');
    expect(csp).toContain('https://extensions.duckdb.org');
  });

  it('serves the home page with security headers', async () => {
    const res = await SELF.fetch(`${ORIGIN}/`);
    expect(res.status).toBe(200);
    expect(res.headers.get('content-type')).toContain('text/html');
    expect(res.headers.get('content-security-policy')).toContain("'wasm-unsafe-eval'");
    expect(res.headers.get('content-security-policy')).toContain('frame-src https://public.tableau.com');
    expect(res.headers.get('strict-transport-security')).toContain('max-age=');
    expect(res.headers.get('x-content-type-options')).toBe('nosniff');
    expect(await res.text()).toContain('FantasyScout');
  });

  it('names the player in the shell when the current build has the player file', async () => {
    // the suite's R2 state is shared and the data tests seed latest.json as build 'test' before each of
    // theirs; these two seed the same pointer and add to that build, so nothing leaks between tests
    await env.DATA.put('latest.json', JSON.stringify({ build_id: 'test' }), { httpMetadata: { contentType: 'application/json' } });
    await env.DATA.put('builds/test/players/wnba/1628932.json', JSON.stringify({ name: "A'ja Wilson", team: { team_id: '1611661319', abbreviation: 'LVA', name: 'Aces' }, position: 'F' }));
    const res = await SELF.fetch(`${ORIGIN}/p/wnba/1628932/`);
    expect(res.status).toBe(200);
    const html = await res.text();
    expect(html).toContain("<title>A'ja Wilson · LVA, F · WNBA · FantasyScout</title>");
    expect(html).toContain(`property="og:title" content="A'ja Wilson · LVA, F · WNBA · FantasyScout"`);
    expect(html).toContain('name="description" content="A&#39;ja Wilson: season line'.replace('&#39;', "'"));
    expect(html).toContain(`rel="canonical" href="${ORIGIN}/p/wnba/1628932/"`);
    // a player the build does not have keeps the plain shell, answered 404 (#410)
    const other = await SELF.fetch(`${ORIGIN}/p/wnba/999999999/`);
    expect(other.status).toBe(404);
    expect(await other.text()).toContain('<title>Player · FantasyScout</title>');
  });

  it('keeps a named player page at the edge for a minute, with none of the shell\'s validators (#443, #409)', async () => {
    await env.DATA.put('latest.json', JSON.stringify({ build_id: 'test' }), { httpMetadata: { contentType: 'application/json' } });
    await env.DATA.put('builds/test/players/nba/77.json', JSON.stringify({ name: 'Edge Player', team: { abbreviation: 'BOS' }, position: 'G' }));
    const url = `${ORIGIN}/p/nba/77/`;
    try {
      const first = await SELF.fetch(url);
      expect(await first.text()).toContain('<title>Edge Player · BOS, G · NBA · FantasyScout</title>');
      expect(first.headers.get('etag')).toBeNull();
      expect(first.headers.get('last-modified')).toBeNull();
      expect(first.headers.get('cache-control')).toBe('public, max-age=0, must-revalidate');
      expect(first.headers.get('content-security-policy')).toContain("default-src 'self'");
      // the edge copy lands once the response is out
      for (let i = 0; i < 50 && !(await caches.default.match(new Request(url))); i++) await new Promise((r) => setTimeout(r, 20));
      expect(await caches.default.match(new Request(url))).toBeTruthy();
      expect(await caches.default.match(new Request(`${ORIGIN}/__edge/current-build`))).toBeTruthy();
      // with the file gone from R2, the repeat view still comes from the edge
      await env.DATA.delete('builds/test/players/nba/77.json');
      const second = await SELF.fetch(url);
      expect(await second.text()).toContain('Edge Player');
      expect(second.headers.get('cache-control')).toBe('public, max-age=0, must-revalidate');
      // the shell's validator no longer answers 304 for a named page
      await env.DATA.put('builds/test/players/nba/78.json', JSON.stringify({ name: 'Second Player' }));
      const shellTag = (await SELF.fetch(`${ORIGIN}/p/`)).headers.get('etag') ?? '"shell"';
      const conditional = await SELF.fetch(`${ORIGIN}/p/nba/78/`, { headers: { 'if-none-match': shellTag } });
      expect(conditional.status).toBe(200);
      expect(await conditional.text()).toContain('Second Player');
    } finally {
      await caches.default.delete(new Request(url));
      await caches.default.delete(new Request(`${ORIGIN}/p/nba/78/`));
      await caches.default.delete(new Request(`${ORIGIN}/__edge/current-build`));
    }
  });

  it('serves a sitemap of the current build\'s players', async () => {
    await env.DATA.put('latest.json', JSON.stringify({ build_id: 'test' }), { httpMetadata: { contentType: 'application/json' } });
    await env.DATA.put('builds/test/players/wnba/1.json', '{}');
    await env.DATA.put('builds/test/players/nba/2.json', '{}');
    await env.DATA.put('builds/test/players/index.json', '{}');
    const res = await SELF.fetch(`${ORIGIN}/sitemap-players.xml`);
    expect(res.status).toBe(200);
    expect(res.headers.get('content-type')).toContain('application/xml');
    expect(res.headers.get('cache-control')).toBe('public, max-age=3600');
    const xml = await res.text();
    expect(xml).toContain(`<loc>${ORIGIN}/p/wnba/1/</loc>`);
    expect(xml).toContain(`<loc>${ORIGIN}/p/nba/2/</loc>`);
    expect(xml).not.toContain('index');
    // The edge keeps it for the hour (#444): with listing broken, the second request still answers.
    const key = new Request(`${ORIGIN}/sitemap-players.xml`);
    for (let i = 0; i < 50 && !(await caches.default.match(key)); i++) await new Promise((r) => setTimeout(r, 20));
    const spy = vi.spyOn(env.DATA, 'list').mockRejectedValue(new Error('r2 down'));
    try {
      const again = await SELF.fetch(`${ORIGIN}/sitemap-players.xml`);
      expect(again.status).toBe(200);
      expect(await again.text()).toContain(`<loc>${ORIGIN}/p/nba/2/</loc>`);
      expect(again.headers.get('x-content-type-options')).toBe('nosniff');
    } finally {
      spy.mockRestore();
      await caches.default.delete(key);
    }
  });

  it('serves the player page for a /p/{league}/{id}/ address the build has', async () => {
    await env.DATA.put('latest.json', JSON.stringify({ build_id: 'test' }), { httpMetadata: { contentType: 'application/json' } });
    await env.DATA.put('builds/test/players/wnba/1629476.json', JSON.stringify({ name: 'Some Player' }));
    const res = await SELF.fetch(`${ORIGIN}/p/wnba/1629476/`);
    expect(res.status).toBe(200);
    expect(res.headers.get('content-type')).toContain('text/html');
    expect(await res.text()).toContain('FantasyScout');
    const miss = await SELF.fetch(`${ORIGIN}/p/xyz/1/`);
    expect(miss.status).toBe(404);
  });

  it('gives the dbt docs their own policy and nothing else', async () => {
    const docs = await SELF.fetch(`${ORIGIN}/docs/manifest.json`);
    expect(docs.headers.get('content-security-policy')).toContain("'unsafe-eval'");
    for (const path of ['/', '/data/latest.json']) {
      const csp = (await SELF.fetch(`${ORIGIN}${path}`)).headers.get('content-security-policy') ?? '';
      expect(csp).not.toContain("'unsafe-inline'");
      expect(csp).not.toContain("'unsafe-eval'");
    }
  });

  it('serves rendered notebooks with a no-script policy', async () => {
    const res = await SELF.fetch(`${ORIGIN}/data/builds/b1/notebooks/01_shot_profiles.html`);
    expect(res.status).toBe(404); // not seeded; the policy is chosen by path
    expect(res.headers.get('content-security-policy')).toContain("default-src 'none'");
    expect(res.headers.get('content-security-policy')).toContain("style-src 'unsafe-inline'");
    const other = await SELF.fetch(`${ORIGIN}/data/builds/b1/health.json`);
    expect(other.headers.get('content-security-policy')).not.toContain("default-src 'none'");
    // the same notebook with its dot encoded is the same file, so the same policy (#408)
    const encoded = await SELF.fetch(`${ORIGIN}/data/builds/b1/notebooks/01_shot_profiles%2Ehtml`);
    expect(encoded.headers.get('content-security-policy')).toContain("default-src 'none'");
  });

  it('answers a /data/ path that does not decode with 400, not as a private table (#411)', async () => {
    for (const path of ['/data/%', '/data/builds/%E0%A4%A.parquet']) {
      const res = await SELF.fetch(`${ORIGIN}${path}`);
      expect(res.status, path).toBe(400);
      expect(res.headers.get('x-content-type-options')).toBe('nosniff');
    }
  });

  it('serves the 404 page for unknown paths', async () => {
    const res = await SELF.fetch(`${ORIGIN}/nope/`);
    expect(res.status).toBe(404);
    expect(res.headers.get('x-content-type-options')).toBe('nosniff');
    expect(await res.text()).toContain('No such page');
  });

  it('rejects write methods', async () => {
    const res = await SELF.fetch(`${ORIGIN}/`, { method: 'POST' });
    expect(res.status).toBe(405);
    expect(res.headers.get('allow')).toBe('GET, HEAD');
  });
});

describe('accounts (#684)', () => {
  const signedIn = async (guid = 'SOMEONE') => {
    const set = await accountCookie('test-client-secret', guid);
    return set.split(';')[0]!;
  };
  const put = (cookie: string, body: unknown, origin = ORIGIN) =>
    SELF.fetch(`${ORIGIN}/api/account/setup?league=nba`, {
      method: 'PUT',
      headers: { cookie, origin, 'content-type': 'application/json' },
      body: JSON.stringify(body),
    });

  it('says whether a browser is signed in', async () => {
    expect(await (await SELF.fetch(`${ORIGIN}/api/account/status`)).json()).toEqual({ configured: true, signedIn: false });
    const cookie = await signedIn();
    expect(await (await SELF.fetch(`${ORIGIN}/api/account/status`, { headers: { cookie } })).json()).toEqual({ configured: true, signedIn: true });
    // a tampered cookie signs in to nothing
    const forged = cookie.replace(/\.[\w-]+$/, '.forged');
    expect(await (await SELF.fetch(`${ORIGIN}/api/account/status`, { headers: { cookie: forged } })).json()).toEqual({ configured: true, signedIn: false });
  });

  it('saves and reads back a league setup per account, never across accounts', async () => {
    const me = await signedIn('ME');
    const other = await signedIn('OTHER');
    expect((await put(me, { setup: { teams: 12, punts: ['z_points'] }, savedAt: 5 })).status).toBe(200);
    expect(await (await SELF.fetch(`${ORIGIN}/api/account/setup?league=nba`, { headers: { cookie: me } })).json()).toEqual({
      setup: { teams: 12, punts: ['z_points'] },
      savedAt: 5,
    });
    expect(await (await SELF.fetch(`${ORIGIN}/api/account/setup?league=nba`, { headers: { cookie: other } })).json()).toEqual({ setup: null, savedAt: null });
    // the bucket holds the setup under the account's hashed id, not the Yahoo id
    const keys = (await env.DATA.list({ prefix: 'private/accounts/' })).objects.map((o) => o.key);
    expect(keys.length).toBe(1);
    expect(keys[0]).toMatch(/^private\/accounts\/[0-9a-f]{32}\/nba\.json$/);
    expect(keys[0]).not.toContain('ME');
    // and the public data route never serves it
    expect((await SELF.fetch(`${ORIGIN}/data/${keys[0]}`)).status).toBe(404);
    expect((await SELF.fetch(`${ORIGIN}/data/builds/../${keys[0]}`)).status).toBe(404);
  });

  it('refuses a write without a session, from another site, or that is not a setup', async () => {
    const me = await signedIn();
    expect((await put('', { setup: {}, savedAt: 1 })).status).toBe(401);
    expect((await put(me, { setup: { a: 1 }, savedAt: 1 }, 'https://evil.example')).status).toBe(403);
    expect((await put(me, { setup: [1], savedAt: 1 })).status).toBe(400);
    expect((await put(me, { setup: { a: 1 } })).status).toBe(400);
    expect((await SELF.fetch(`${ORIGIN}/api/account/setup?league=mlb`, { headers: { cookie: me } })).status).toBe(400);
    // other paths stay read-only
    expect((await SELF.fetch(`${ORIGIN}/data/latest.json`, { method: 'PUT', headers: { cookie: me, origin: ORIGIN } })).status).toBe(405);
  });

  it('deletes everything stored for the account and signs it out', async () => {
    const me = await signedIn('ME');
    await put(me, { setup: { teams: 10 }, savedAt: 1 });
    const res = await SELF.fetch(`${ORIGIN}/api/account`, { method: 'DELETE', headers: { cookie: me, origin: ORIGIN } });
    expect(res.status).toBe(200);
    expect(res.headers.get('set-cookie')).toContain('Max-Age=0');
    expect((await env.DATA.list({ prefix: 'private/accounts/' })).objects).toHaveLength(0);
  });
});

// The owner's private log of his own use (#1032). Every value below is made up.
describe("the owner's log (#1032)", () => {
  const LOG = `${ORIGIN}/api/owner/log`;
  const ownerCookie = async (guid = 'OWNERGUID') => `fs_owner=${await sessionCookie('test-client-secret', guid)}`;
  const post = (headers: Record<string, string>, body: unknown, origin = ORIGIN) =>
    SELF.fetch(LOG, {
      method: 'POST',
      headers: { origin, 'content-type': 'application/json', ...headers },
      body: typeof body === 'string' ? body : JSON.stringify(body),
    });
  const logged = async () => (await env.DATA.list({ prefix: 'private/owner-log/' })).objects.map((o) => o.key);
  // the bucket outlives a test here, so each starts with no log at all
  beforeEach(async () => {
    const keys = await logged();
    if (keys.length) await env.DATA.delete(keys);
  });
  const PAGE = { kind: 'page', path: '/league/' };
  const IMPORT = {
    kind: 'import',
    host: 'yahoo',
    mine: 0,
    time: 1_763_400_000_000,
    rosters: [['p1', 'p2'], ['p3']],
    slots: { p1: 'PG', p2: 'BN' },
    records: [{ wins: 3, losses: 1, ties: 0, seed: null }, null],
  };
  const CALL = { kind: 'call', date: '2026-11-17', call: 'start', subject: 'p1', value: 1.5, naive: 'bench', build: 'build-1' };

  it("refuses every method without the owner's cookie, and writes nothing", async () => {
    const someoneElse = await ownerCookie('SOMEONEELSE');
    const account = (await accountCookie('test-client-secret', 'OWNERGUID')).split(';')[0]!;
    const forged = (await ownerCookie()).replace(/\.[\w-]+$/, '.forged');
    // no cookie, another account's owner cookie, the owner's account cookie alone, a forged cookie, and CI's reader key
    for (const headers of [{}, { cookie: someoneElse }, { cookie: account }, { cookie: forged }, OWNER]) {
      expect((await post(headers, PAGE)).status).toBe(401);
      const get = await SELF.fetch(LOG, { headers });
      expect(get.status).toBe(401);
      expect(get.headers.get('cache-control')).toBe('private, no-store');
      expect((await SELF.fetch(LOG, { method: 'DELETE', headers: { ...headers, origin: ORIGIN } })).status).toBe(401);
    }
    expect(await logged()).toEqual([]);
  });

  it('appends each event to one file a day, under the private prefix the data route never serves', async () => {
    const cookie = await ownerCookie();
    for (const event of [PAGE, IMPORT, CALL]) {
      const res = await post({ cookie }, event);
      expect(res.status).toBe(200);
      expect(res.headers.get('cache-control')).toBe('private, no-store');
    }
    const keys = await logged();
    expect(keys).toHaveLength(1);
    expect(keys[0]).toMatch(/^private\/owner-log\/\d{4}-\d{2}-\d{2}\.jsonl$/);
    const lines = (await (await env.DATA.get(keys[0]!))!.text()).trim().split('\n').map((l) => JSON.parse(l) as Record<string, unknown>);
    expect(lines.map(({ at: _at, ...rest }) => rest)).toEqual([PAGE, IMPORT, CALL]);
    expect(lines.every((l) => typeof l['at'] === 'string')).toBe(true);
    // never through the public data route, however the path is written, the owner's cookie or not
    for (const path of [keys[0]!, encodeURIComponent(keys[0]!), `builds/../${keys[0]!}`, 'private/owner-log/']) {
      expect((await SELF.fetch(`${ORIGIN}/data/${path}`)).status, path).toBe(404);
      expect((await SELF.fetch(`${ORIGIN}/data/${path}`, { headers: { cookie } })).status, path).toBe(404);
    }
    expect((await SELF.fetch(`${ORIGIN}/data/${keys[0]!}`, { headers: OWNER })).status).toBe(404);
  });

  it('stores every event, or answers a failure, when ten arrive at once on an empty day', async () => {
    const cookie = await ownerCookie();
    const events = Array.from({ length: 10 }, (_, i) => ({ kind: 'page', path: `/p${i}/` }));
    const answers = await Promise.all(events.map((e) => post({ cookie }, e)));
    const stored = (await (await env.DATA.get((await logged())[0]!))!.text()).trim().split('\n').map((l) => (JSON.parse(l) as { path: string }).path);
    for (const [i, res] of answers.entries()) {
      if (res.status === 200) expect(stored).toContain(`/p${i}/`);
      else expect(res.status).toBe(503);
    }
    expect(answers.filter((r) => r.status === 200)).toHaveLength(stored.length);
    expect(stored).toHaveLength(10);
  });

  it('stores an event sent again under the same key once, and refuses a bad key', async () => {
    const cookie = await ownerCookie();
    const key = { 'idempotency-key': 'retry-key-0001' };
    expect((await post({ cookie, ...key }, PAGE)).status).toBe(200);
    expect((await post({ cookie, ...key }, PAGE)).status).toBe(200);
    expect((await (await env.DATA.get((await logged())[0]!))!.text()).trim().split('\n')).toHaveLength(1);
    expect((await post({ cookie, 'idempotency-key': 'x"y' }, PAGE)).status).toBe(400);
  });

  it('refuses anything but a page, import or call event in its shape, and writes nothing then', async () => {
    const cookie = await ownerCookie();
    for (const body of [
      { kind: 'note', text: 'x' },
      { ...PAGE, extra: 1 },
      { kind: 'page', path: 'league' },
      { ...IMPORT, host: 'sleeper' },
      { ...IMPORT, rosters: 'p1' },
      { ...IMPORT, records: [{ wins: -1, losses: 0, ties: 0, seed: null }] },
      { ...CALL, date: 'today' },
      { ...CALL, build: undefined },
      [PAGE],
      'not json',
    ]) {
      expect((await post({ cookie }, body)).status, JSON.stringify(body)).toBe(400);
    }
    expect((await post({ cookie }, { kind: 'page', path: `/${'x'.repeat(70_000)}` })).status).toBe(413);
    expect((await post({ cookie, 'content-type': 'text/plain' }, PAGE)).status).toBe(415);
    expect((await post({ cookie }, PAGE, 'https://evil.example')).status).toBe(403);
    expect((await SELF.fetch(LOG, { method: 'PUT', headers: { cookie, origin: ORIGIN } })).status).toBe(405);
    expect(await logged()).toEqual([]);
  });

  it('downloads every day, oldest first, as one file for the owner alone', async () => {
    await env.DATA.put('private/owner-log/2026-11-17.jsonl', '{"day":2}\n');
    await env.DATA.put('private/owner-log/2026-11-16.jsonl', '{"day":1}\n');
    const res = await SELF.fetch(LOG, { headers: { cookie: await ownerCookie() } });
    expect(res.status).toBe(200);
    expect(res.headers.get('cache-control')).toBe('private, no-store');
    expect(res.headers.get('content-disposition')).toMatch(/^attachment; filename="fantasyscout-owner-log-\d{4}-\d{2}-\d{2}\.jsonl"$/);
    expect(await res.text()).toBe('{"day":1}\n{"day":2}\n');
  });

  // the owner preview's calls (#1056): one batch a page view, each call once by its key
  const PREVIEW = { date: '2026-11-17', call: 'lineup', subject: 'p1 p2', value: '12 starts', naive: null, build: 'build-1', league: 'yahoo:99:1763400000000' };
  const batch = (calls: unknown[]) => ({ kind: 'calls', calls });
  const callsFile = async () => (await logged()).find((k) => k.endsWith('.calls.jsonl'));

  it("stores a batch of the preview's calls in one write, each once by its key, and answers call by call", async () => {
    const cookie = await ownerCookie();
    const calls = Array.from({ length: 30 }, (_, i) => ({ ...PREVIEW, subject: `p${i}` }));
    const res = await post({ cookie }, batch(calls));
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ results: calls.map(() => 'stored') });
    const key = await callsFile();
    expect(key).toMatch(/^private\/owner-log\/\d{4}-\d{2}-\d{2}\.calls\.jsonl$/);
    const lines = (await (await env.DATA.get(key!))!.text()).trim().split('\n').map((l) => JSON.parse(l) as Record<string, unknown>);
    expect(lines).toHaveLength(30);
    expect(lines.map(({ at: _at, ...rest }) => rest)).toEqual(calls.map((c) => ({ kind: 'call', ...c })));
    // the page again, or a second tab: nothing more; a call saying something new is stored; one out of its shape is refused
    const again = await post({ cookie }, batch([calls[0], { ...PREVIEW, subject: 'p0', value: '13 starts' }, { ...PREVIEW, value: '' }, { ...PREVIEW, league: undefined }]));
    expect(await again.json()).toEqual({ results: ['kept', 'stored', 'refused', 'refused'] });
    expect((await (await env.DATA.get(key!))!.text()).trim().split('\n')).toHaveLength(31);
    // the download holds them
    expect(await (await SELF.fetch(LOG, { headers: { cookie } })).text()).toContain('"subject":"p29"');
  });

  it('keeps every call when batches arrive together on an empty day', async () => {
    const cookie = await ownerCookie();
    const tabs = Array.from({ length: 5 }, (_, t) => batch([{ ...PREVIEW, subject: `tab${t}` }, { ...PREVIEW, subject: 'both' }]));
    const answers = await Promise.all(tabs.map(async (b) => (await post({ cookie }, b)).json() as Promise<{ results: string[] }>));
    const lines = (await (await env.DATA.get((await callsFile())!))!.text()).trim().split('\n').map((l) => JSON.parse(l) as Record<string, unknown>);
    expect(lines.map((l) => l['subject']).sort()).toEqual(['both', 'tab0', 'tab1', 'tab2', 'tab3', 'tab4']);
    // the call both sent is stored by one and kept by the rest
    expect(answers.map((a) => a.results[1]).filter((r) => r === 'stored')).toHaveLength(1);
  });

  it("refuses a batch past its limits, and writes nothing then", async () => {
    const cookie = await ownerCookie();
    expect((await post({ cookie }, batch([]))).status).toBe(400);
    expect((await post({ cookie }, batch(Array.from({ length: 61 }, (_, i) => ({ ...PREVIEW, subject: `p${i}` }))))).status).toBe(400);
    expect((await post({ cookie }, { kind: 'calls', calls: [PREVIEW], extra: 1 })).status).toBe(400);
    expect((await post({ cookie }, batch(Array.from({ length: 60 }, (_, i) => ({ ...PREVIEW, subject: `p${i}`, value: 'v'.repeat(1200) }))))).status).toBe(413);
    expect((await post({ cookie }, batch([PREVIEW]), 'https://evil.example')).status).toBe(403);
    expect((await post({}, batch([PREVIEW]))).status).toBe(401);
    expect(await logged()).toEqual([]);
  });

  it('deletes all of it, and nothing else', async () => {
    const cookie = await ownerCookie();
    await post({ cookie }, PAGE);
    await env.DATA.put('private/owner-log/2020-01-01.jsonl', '{}\n');
    await env.DATA.put('private/owner-log/2020-01-02.jsonl', '{}\n');
    await env.DATA.put('private/accounts/0123456789abcdef0123456789abcdef/nba.json', '{}');
    expect((await SELF.fetch(LOG, { method: 'DELETE', headers: { cookie, origin: 'https://evil.example' } })).status).toBe(403);
    expect(await logged()).toHaveLength(3);
    const res = await SELF.fetch(LOG, { method: 'DELETE', headers: { cookie, origin: ORIGIN } });
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ deleted: true, days: 3 });
    expect(await logged()).toEqual([]);
    expect(await (await SELF.fetch(LOG, { headers: { cookie } })).text()).toBe('');
    expect(await env.DATA.head('private/accounts/0123456789abcdef0123456789abcdef/nba.json')).not.toBeNull();
  });
});

// The asset layer serves the pages and bundles without the Worker (#442): its _headers file must
// give them exactly what the Worker gives the paths it serves.
describe('the static-asset layer', () => {
  it('serves a page with the same headers the Worker sets', async () => {
    for (const path of ['/', '/streamers/', '/health/', '/nope/']) {
      const res = await SELF.fetch(`${ORIGIN}${path}`);
      expect(res.headers.get('content-security-policy'), path).toBe(SECURITY_HEADERS['content-security-policy']);
      for (const [name, value] of Object.entries(STATIC_HEADERS)) expect(res.headers.get(name), `${path} ${name}`).toBe(value);
    }
  });

  it('serves the content-hashed bundles for a year, and the pages for no time at all', async () => {
    const html = await (await SELF.fetch(`${ORIGIN}/`)).text();
    const bundle = html.match(/\/_astro\/[^"']+\.js/)?.[0];
    expect(bundle).toBeTruthy();
    const res = await SELF.fetch(`${ORIGIN}${bundle}`);
    expect(res.status).toBe(200);
    expect(res.headers.get('cache-control')).toBe(IMMUTABLE);
    expect(res.headers.get('x-content-type-options')).toBe('nosniff');
    expect((await SELF.fetch(`${ORIGIN}/`)).headers.get('cache-control') ?? '').not.toContain('immutable');
  });

  it('gives the docs their policy alone, not joined to the pages\' one', async () => {
    // CI's build has no dbt docs (the deploy adds them), so this is the 404 page under /docs/: the
    // rule follows the path either way.
    for (const path of ['/docs/', '/docs/manifest.json']) {
      expect((await SELF.fetch(`${ORIGIN}${path}`)).headers.get('content-security-policy'), path).toBe(DOCS_CSP);
    }
  });

  it('writes a _headers file Cloudflare accepts', () => {
    const file = headersFile({ scripts: ['sha256-a'], styles: ['sha256-b'] });
    expect(file.split('\n').filter((l) => /^\S/.test(l) && !l.startsWith('#'))).toEqual(['/*', '/docs/*', '/_astro/*']);
    expect(file).toContain("script-src 'self' 'wasm-unsafe-eval' https://static.cloudflareinsights.com 'sha256-a'");
    const many = { scripts: Array.from({ length: 40 }, (_, i) => `sha256-${'x'.repeat(43)}${i}`), styles: [] };
    expect(() => headersFile(many)).toThrow(/over Cloudflare's/);
  });
});

describe('data', () => {
  const body = new Uint8Array(100).map((_, i) => i);

  beforeEach(async () => {
    await env.DATA.put('latest.json', JSON.stringify({ build_id: 'test' }), {
      httpMetadata: { contentType: 'application/json' },
    });
    await env.DATA.put('builds.json', JSON.stringify([{ build_id: 'test' }]), {
      httpMetadata: { contentType: 'application/json' },
    });
    await env.DATA.put('build-1/fct_shot.parquet', body);
  });

  it('serves latest.json with a short cache', async () => {
    const res = await SELF.fetch(`${ORIGIN}/data/latest.json`);
    expect(res.status).toBe(200);
    expect(res.headers.get('cache-control')).toBe('public, max-age=60');
    expect(await res.json()).toEqual({ build_id: 'test' });
  });

  it('serves the notebook findings history with a short cache, since every build rewrites it', async () => {
    await env.DATA.put('notebooks/findings-history.json', '{"notebooks":{}}', { httpMetadata: { contentType: 'application/json' } });
    const res = await SELF.fetch(`${ORIGIN}/data/notebooks/findings-history.json`);
    expect(res.status).toBe(200);
    expect(res.headers.get('cache-control')).toBe('public, max-age=60');
  });

  it("serves the flagged players' notes with a short cache, since the notes workflow rewrites them daily (#823)", async () => {
    await env.DATA.put('notes/players/nba.json', '{"notes":{}}', { httpMetadata: { contentType: 'application/json' } });
    const res = await SELF.fetch(`${ORIGIN}/data/notes/players/nba.json`);
    expect(res.status).toBe(200);
    expect(res.headers.get('cache-control')).toBe('public, max-age=60');
  });

  it("never serves the dated copies of the notes' runs, kept for judging their calls (#951)", async () => {
    const key = 'private/notes/players/history/nba/2026-11-08T17-24-00Z.json';
    await env.DATA.put(key, '{"notes":{}}', { httpMetadata: { contentType: 'application/json' } });
    expect((await SELF.fetch(`${ORIGIN}/data/${key}`)).status).toBe(404);
    expect((await SELF.fetch(`${ORIGIN}/data/notes/players/history/nba/2026-11-08T17-24-00Z.json`)).status).toBe(404);
  });

  it('serves builds.json with a short cache too', async () => {
    const res = await SELF.fetch(`${ORIGIN}/data/builds.json`);
    expect(res.status).toBe(200);
    expect(res.headers.get('cache-control')).toBe('public, max-age=60');
    expect(await res.json()).toEqual([{ build_id: 'test' }]);
  });

  it("serves a build's index files and key list with the pointers' short cache, since the export rewrites them", async () => {
    for (const key of ['builds/b1/notebooks/index.json', 'builds/b1/tableau/index.json', 'builds/b1/keys.txt']) {
      await env.DATA.put(key, key.endsWith('.json') ? '{"files":[]}' : 'builds/b1/health.json');
      const res = await SELF.fetch(`${ORIGIN}/data/${key}`);
      expect(res.status, key).toBe(200);
      expect(res.headers.get('cache-control'), key).toBe('public, max-age=60');
    }
    // A notebook itself, or anything else under the build, stays immutable.
    await env.DATA.put('builds/b1/notebooks/01_board_backtest.html', '<html></html>');
    const page = await SELF.fetch(`${ORIGIN}/data/builds/b1/notebooks/01_board_backtest.html`);
    expect(page.headers.get('cache-control')).toBe('public, max-age=31536000, immutable');
  });

  it('serves a pointer from the edge cache with a minute of cache-control, whatever the cache stored', async () => {
    // The zone's browser cache TTL can rewrite a cached response's max-age; the Worker's rule wins.
    // The suite shares one edge cache, so the doctored entries are removed again at the end.
    const pointer = new Request(`${ORIGIN}/data/latest.json`);
    const file = new Request(`${ORIGIN}/data/builds/c0/board/nba.json`);
    try {
      await caches.default.put(
        pointer,
        new Response(JSON.stringify({ build_id: 'test' }), {
          headers: { 'content-type': 'application/json', 'cache-control': 'public, max-age=14400', etag: '"doctored"' },
        }),
      );
      const res = await SELF.fetch(pointer.url);
      expect(res.status).toBe(200);
      expect(res.headers.get('cache-control')).toBe('public, max-age=60');
      expect(await res.json()).toEqual({ build_id: 'test' });
      // an immutable build file keeps the year-long rule on a hit too
      await caches.default.put(
        file,
        new Response('[]', { headers: { 'content-type': 'application/json', 'cache-control': 'public, max-age=14400' } }),
      );
      const served = await SELF.fetch(file.url);
      expect(served.headers.get('cache-control')).toBe('public, max-age=31536000, immutable');
    } finally {
      await caches.default.delete(pointer);
      await caches.default.delete(file);
    }
  });

  it("serves the current build's board, streamers and schedule at a stable address, for a minute (#436)", async () => {
    await env.DATA.put('builds/test/board/nba.json', '[{"player_id":"7"}]', {
      httpMetadata: { contentType: 'application/json' },
    });
    const address = new Request(`${ORIGIN}/data/current/board/nba.json`);
    try {
      const res = await SELF.fetch(address);
      expect(res.status).toBe(200);
      expect(res.headers.get('cache-control')).toBe('public, max-age=60');
      expect(res.headers.get('x-build-id')).toBe('test');
      expect(await res.json()).toEqual([{ player_id: '7' }]);
      // the column-wise copy (#535) by the same rule
      await env.DATA.put('builds/test/board/nba.columns.json', '{"player_id":["7"]}', {
        httpMetadata: { contentType: 'application/json' },
      });
      const columns = await SELF.fetch(`${ORIGIN}/data/current/board/nba.columns.json`);
      expect(columns.status).toBe(200);
      expect(await columns.json()).toEqual({ player_id: ['7'] });
      await caches.default.delete(new Request(`${ORIGIN}/data/current/board/nba.columns.json`));
      // a file the build does not have, and anything but the page files, is not found here
      expect((await SELF.fetch(`${ORIGIN}/data/current/streamers/wnba.json`)).status).toBe(404);
      // the other files Streamers reads (#562)
      await env.DATA.put('builds/test/dim_team.json', '[]', { httpMetadata: { contentType: 'application/json' } });
      await env.DATA.put('builds/test/team_weeks/wnba.json', '[]', { httpMetadata: { contentType: 'application/json' } });
      await env.DATA.put('builds/test/minutes/wnba.json', '[]', { httpMetadata: { contentType: 'application/json' } });
      for (const path of ['current/dim_team.json', 'current/team_weeks/wnba.json', 'current/minutes/wnba.json']) {
        const res = await SELF.fetch(`${ORIGIN}/data/${path}`);
        expect(res.status, path).toBe(200);
        expect(res.headers.get('x-build-id')).toBe('test');
        await caches.default.delete(new Request(`${ORIGIN}/data/${path}`));
      }
      for (const path of ['current/board/xyz.json', 'current/players/wnba/1.json', 'current/fct_shot.parquet', 'current/dim_player.json', 'current/transactions/wnba.columns.json.x']) {
        expect((await SELF.fetch(`${ORIGIN}/data/${path}`)).status).not.toBe(200);
      }
    } finally {
      await caches.default.delete(address);
    }
  });

  it('answers a public build file from the edge cache the second time', async () => {
    await env.DATA.put('builds/c1/board/nba.json', '[{"player_id":"1"}]', {
      httpMetadata: { contentType: 'application/json' },
    });
    const first = await SELF.fetch(`${ORIGIN}/data/builds/c1/board/nba.json`);
    expect(first.status).toBe(200);
    await first.text();
    // R2 gone: the cached copy still answers.
    const spy = vi.spyOn(env.DATA, 'get').mockRejectedValue(new Error('r2 down'));
    try {
      const second = await SELF.fetch(`${ORIGIN}/data/builds/c1/board/nba.json`);
      expect(second.status).toBe(200);
      expect(await second.json()).toEqual([{ player_id: '1' }]);
      // A query string is the same file, from the same cache entry, not another R2 read (#445).
      const queried = await SELF.fetch(`${ORIGIN}/data/builds/c1/board/nba.json?v=1`);
      expect(queried.status).toBe(200);
      expect(await queried.json()).toEqual([{ player_id: '1' }]);
      // A range request, and a private table, bypass the cache and reach R2.
      const ranged = await SELF.fetch(`${ORIGIN}/data/builds/c1/board/nba.json`, { headers: { range: 'bytes=0-3' } });
      expect(ranged.status).not.toBe(200);
      await SELF.fetch(`${ORIGIN}/data/build-1/fct_shot.parquet`, { headers: OWNER });
    } finally {
      spy.mockRestore();
    }
    const priv = await SELF.fetch(`${ORIGIN}/data/build-1/fct_shot.parquet`, { headers: OWNER });
    expect(priv.status).toBe(200);
    expect(priv.headers.get('cache-control')).toContain('private');
  });


  it('answers an R2 failure with 503 and retry-after, not 416', async () => {
    const spy = vi.spyOn(env.DATA, 'get').mockRejectedValueOnce(new Error('r2 down'));
    try {
      const res = await SELF.fetch(`${ORIGIN}/data/builds/test/board/nba.json`);
      expect(res.status).toBe(503);
      expect(res.headers.get('retry-after')).toBe('30');
      expect(res.headers.get('cache-control')).toBe('no-store');
    } finally {
      spy.mockRestore();
    }
  });

  it('still answers 416 when a range was asked and R2 refused it', async () => {
    const spy = vi.spyOn(env.DATA, 'get').mockRejectedValueOnce(new Error('range not satisfiable'));
    try {
      const res = await SELF.fetch(`${ORIGIN}/data/build-1/fct_shot.parquet`, {
        headers: { ...OWNER, range: 'bytes=500-' },
      });
      expect(res.status).toBe(416);
    } finally {
      spy.mockRestore();
    }
  });

  it('answers HEAD with the headers and no body', async () => {
    const res = await SELF.fetch(`${ORIGIN}/data/build-1/fct_shot.parquet`, { method: 'HEAD', headers: OWNER });
    expect(res.status).toBe(200);
    expect(res.headers.get('content-length')).toBe('100');
    expect(res.headers.get('etag')).toBeTruthy();
    expect(await res.text()).toBe('');
  });

  it('a build that was pruned is simply not found', async () => {
    const res = await SELF.fetch(`${ORIGIN}/data/builds/gone/board/nba.json`);
    expect(res.status).toBe(404);
  });

  it('serves build files as immutable with a parquet content type', async () => {
    const res = await SELF.fetch(`${ORIGIN}/data/build-1/fct_shot.parquet`, { headers: OWNER });
    expect(res.status).toBe(200);
    expect(res.headers.get('cache-control')).toBe('private, max-age=31536000, immutable');
    expect(res.headers.get('content-type')).toBe('application/vnd.apache.parquet');
    expect(res.headers.get('content-length')).toBe('100');
    expect(res.headers.get('accept-ranges')).toBe('bytes');
  });

  it('honours Range requests for DuckDB-WASM', async () => {
    const res = await SELF.fetch(`${ORIGIN}/data/build-1/fct_shot.parquet`, {
      headers: { ...OWNER, range: 'bytes=10-19' },
    });
    expect(res.status).toBe(206);
    expect(res.headers.get('content-range')).toBe('bytes 10-19/100');
    expect(new Uint8Array(await res.arrayBuffer())).toEqual(body.slice(10, 20));
  });

  it('honours suffix Range requests (parquet footers)', async () => {
    const res = await SELF.fetch(`${ORIGIN}/data/build-1/fct_shot.parquet`, {
      headers: { ...OWNER, range: 'bytes=-8' },
    });
    expect(res.status).toBe(206);
    expect(res.headers.get('content-range')).toBe('bytes 92-99/100');
    expect(new Uint8Array(await res.arrayBuffer())).toEqual(body.slice(92));
  });

  it('answers conditional requests with 304', async () => {
    const first = await SELF.fetch(`${ORIGIN}/data/latest.json`);
    const etag = first.headers.get('etag');
    expect(etag).toBeTruthy();
    const res = await SELF.fetch(`${ORIGIN}/data/latest.json`, {
      headers: { 'if-none-match': etag as string },
    });
    expect(res.status).toBe(304);
  });

  it('returns 404 for missing objects and traversal attempts', async () => {
    expect((await SELF.fetch(`${ORIGIN}/data/missing.json`)).status).toBe(404);
    expect((await SELF.fetch(`${ORIGIN}/data/..%2Fsecret`)).status).toBe(404);
    expect((await SELF.fetch(`${ORIGIN}/data/`)).status).toBe(404);
  });
});

describe('the Yahoo league import', () => {
  it('answers through the Worker with the security headers, and stays parked until YAHOO_IMPORT is on', async () => {
    const res = await SELF.fetch(`${ORIGIN}/api/yahoo/status`);
    expect(res.status).toBe(200);
    expect(res.headers.get('cache-control')).toBe('no-store');
    expect(res.headers.get('x-frame-options')).toBe('DENY');
    expect(await res.json()).toEqual({ configured: true, live: false, connected: false });
    expect((await SELF.fetch(`${ORIGIN}/auth/yahoo/start`, { redirect: 'manual' })).status).toBe(404);
  });
});

describe('the private tables and the owner sign-in', () => {
  const body = new Uint8Array(16);
  const table = `${ORIGIN}/data/builds/b1/fct_event/wnba-2026.parquet`;
  beforeEach(async () => {
    await env.DATA.put('builds/b1/fct_event/wnba-2026.parquet', body);
    await env.DATA.put('builds/b1/board/wnba.json', '[]', { httpMetadata: { contentType: 'application/json' } });
  });

  it('keeps every Parquet table from anyone but the owner, however the name is written', async () => {
    for (const path of ['builds/b1/fct_event/wnba-2026.parquet', 'builds/b1/fct_event/wnba-2026.parque%74', 'builds/b1/fct_event/WNBA-2026.PARQUET']) {
      const res = await SELF.fetch(`${ORIGIN}/data/${path}`);
      expect(res.status, path).toBe(401);
      expect(res.headers.get('cache-control')).toBe('private, no-store');
    }
    expect((await SELF.fetch(table, { headers: { authorization: 'Bearer test-client-secret' } })).status).toBe(401);
    expect((await SELF.fetch(table, { headers: OWNER })).status).toBe(200);
  });

  it('keeps the JSON the pages read public', async () => {
    const res = await SELF.fetch(`${ORIGIN}/data/builds/b1/board/wnba.json`);
    expect(res.status).toBe(200);
    expect(res.headers.get('cache-control')).toBe('public, max-age=31536000, immutable');
  });

  it("opens the tables to the owner's session cookie, not another account's", async () => {
    const mine = `fs_owner=${await sessionCookie('test-client-secret', 'OWNERGUID')}`;
    const theirs = `fs_owner=${await sessionCookie('test-client-secret', 'SOMEONEELSE')}`;
    expect((await SELF.fetch(table, { headers: { cookie: mine } })).status).toBe(200);
    expect((await SELF.fetch(table, { headers: { cookie: theirs } })).status).toBe(401);
    expect(await (await SELF.fetch(`${ORIGIN}/api/owner/status`, { headers: { cookie: mine } })).json()).toEqual({ configured: true, owner: true });
    expect(await (await SELF.fetch(`${ORIGIN}/api/owner/status`)).json()).toEqual({ configured: true, owner: false });
  });

  it("starts the owner's sign-in at Yahoo, though the league import is parked", async () => {
    const res = await SELF.fetch(`${ORIGIN}/auth/owner/start`, { redirect: 'manual' });
    expect(res.status).toBe(302);
    const auth = new URL(res.headers.get('location')!);
    expect(auth.origin + auth.pathname).toBe('https://api.login.yahoo.com/oauth2/request_auth');
    expect(auth.searchParams.get('redirect_uri')).toBe(`${ORIGIN}/auth/yahoo/callback`);
    expect(res.headers.get('set-cookie')).toMatch(/^fs_owner_state=owner-[\w-]+; Path=\/; HttpOnly; Secure; SameSite=Lax; Max-Age=600$/);
    // Without the owner's state, the callback belongs to the parked import.
    expect((await SELF.fetch(`${ORIGIN}/auth/yahoo/callback?code=c&state=s`, { redirect: 'manual' })).status).toBe(404);
    const out = await SELF.fetch(`${ORIGIN}/auth/owner/logout`, { redirect: 'manual' });
    expect(out.headers.get('set-cookie')).toContain('Max-Age=0');
    expect((await SELF.fetch(`${ORIGIN}/data/latest.json`, { method: 'POST' })).status).toBe(405);
  });
});
