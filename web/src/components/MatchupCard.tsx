/**
 * This week's matchup on My Team (#490): the categories the manager projects to win, lose or split
 * against one opponent. It leads with the call (#817): the count, the swing category, and the open
 * days to stream into. An ESPN league starts from the score so far: by category, or a points
 * league's fantasy points (#877).
 */
import { CATEGORY_LABELS, CATEGORY_WORDS, fmt } from '../lib/format';
import type { League } from '../lib/data';
import type { LeagueSetup } from '../lib/fantasy-league';
import { readLine, type ScoreRead } from '../lib/game-state';
import { closeBand, FPTS, isRatio, matchupCall, soFarResult, soFarValue, swingCategory, type WeekMatchup } from '../lib/matchup';
import { type StreamMove, streamTargets } from '../lib/matchup-streams';
import { pickupsPath } from '../lib/pickups-url';
import { href } from '../lib/site';
import { Signed, Td, Th, Unvalidated } from './ui';

/** Where the week's totals start: ESPN's score so far, or the projection alone and why. */
export type MatchupBasis = { live: true; projectedOnly: string[]; read?: ScoreRead } | { live: false; reason: 'not-espn' | 'no-score' | 'stale' };

/** A count of games left, to a tenth when a game under way counts for its minutes left. */
const gamesLeft = (n: number) => fmt(n, Number.isInteger(Math.round(n * 10) / 10) ? 0 : 1); // def: tenths

const DAY = new Intl.DateTimeFormat('en-US', { weekday: 'short', timeZone: 'UTC' });
const dayName = (iso: string) => DAY.format(new Date(`${iso}T12:00:00Z`));
const word = (cat: string) => CATEGORY_WORDS[cat] ?? CATEGORY_LABELS[cat] ?? cat;
const link = 'font-medium text-accent underline-offset-4 hover:underline';

/**
 * Why the week projects from the games left alone, in a line; nothing when it starts from the
 * score. An ESPN league syncs itself; a Yahoo league's score comes with the bookmark (#874).
 */
function basisNote(basis: MatchupBasis | null, host: 'espn' | 'yahoo' | undefined): string | null {
  if (!basis) return null;
  const from = host === 'yahoo' ? 'Yahoo' : 'ESPN';
  if (basis.live) {
    if (!basis.projectedOnly.length) return null;
    const cats = basis.projectedOnly.map((c) => CATEGORY_LABELS[c] ?? c).join(' and ');
    return basis.projectedOnly.length === 1
      ? `${cats} projects from the games left only: ${from} gave the score so far without it, or without the shots behind it.`
      : `${cats} project from the games left only: ${from} gave the score so far without them, or without the shots behind them.`;
  }
  if (basis.reason === 'not-espn') return 'The week projects from the games left: an ESPN import, or the Yahoo bookmark on the League page, brings the score so far.';
  if (host === 'yahoo') {
    return basis.reason === 'stale'
      ? "The score so far is from the Yahoo bookmark's last run, not today's: run it again on the League page to start from today's score."
      : "Yahoo's matchup page gave no score for this matchup, so the week projects from the games left.";
  }
  if (basis.reason === 'stale') return 'The score so far waits on a sync with ESPN today; until then the week projects from the games left.';
  return 'ESPN has no score for this matchup yet, so the week projects from the games left.';
}

/** Which day's lineup "as set" is: the day the host's page showed, else the moment the host was read. */
function lineupDay(day: string | undefined, syncedAt?: number): string {
  if (day) {
    const d = new Date(`${day}T12:00:00Z`);
    return `the lineup of ${d.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' })}`;
  }
  const t = syncedAt === undefined ? null : new Date(syncedAt);
  if (!t || Number.isNaN(t.getTime())) return 'the lineup as of the last sync';
  return `the lineup as of ${t.toLocaleString('en-US', { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZone: 'America/New_York' })} ET`;
}

/**
 * Games left this week, said two ways when the host's lineups are known (#1022): the best lineup
 * each roster can field (every healthy player who fits a slot starts each day; out, doubtful and
 * inactive players start none, on both sides), which the projection uses, and the lineups as each
 * manager had them set when the host was read, kept for the rest of the week, which is what Yahoo
 * counts as games remaining.
 */
function GamesLeft({ mine, theirs, them, asSet, host, day, syncedAt }: { mine: number; theirs: number; them: string; asSet: { mine: number; theirs: number } | null; host: 'espn' | 'yahoo' | undefined; day?: string; syncedAt?: number }) {
  return (
    <p className="mt-1 text-sm" data-testid="matchup-games">
      Games left this week{asSet ? ', best lineup' : ''}: you {gamesLeft(mine)}, {them} {gamesLeft(theirs)}.
      {asSet && (
        <>
          {' '}
          As set on {host === 'espn' ? 'ESPN' : 'Yahoo'} ({lineupDay(day, syncedAt)}): you {gamesLeft(asSet.mine)}, {them} {gamesLeft(asSet.theirs)}.
        </>
      )}
      <span className="block text-xs text-muted" data-testid="matchup-games-note">
        {asSet
          ? `Best lineup: every healthy player who fits a slot starts each day; out, doubtful and inactive players count no games, on both sides. As set: the lineups each manager had set on the day named, kept for every remaining day of the week (a lineup changed on a later day is not seen), with the same players out. The projection uses the best lineup.`
          : 'Each lineup is the best its roster can field: every healthy player who fits a slot starts each day; out, doubtful and inactive players count no games, on both sides.'}
      </span>
    </p>
  );
}

/** "Add Jones, drop Lee: flips steals, 2 games on your open days", with every stream one click down (#818). */
function StreamLine({ stream, league, nameOf, pickups }: { stream: StreamMove; league: League; nameOf: (id: string) => string; pickups: string }) {
  const player = (id: string) => (
    <a href={href(`/p/${league}/${id}/`)} className="font-medium underline-offset-4 hover:underline">
      {nameOf(id)}
    </a>
  );
  const words = (cats: string[]) => cats.map(word).join(' and ');
  const games = `${stream.games} ${stream.games === 1 ? 'game' : 'games'} on your open days`;
  return (
    <p className="mt-1 text-sm" data-testid="matchup-stream-move">
      Add {player(stream.add)}
      {stream.drop ? <>, drop {player(stream.drop)}</> : null}:{' '}
      {stream.flips.length ? (
        <strong data-testid="matchup-flips">flips {words(stream.flips)}</strong>
      ) : (
        <span>
          best for {words(stream.targets.slice(0, 2))}, short of flipping {stream.targets.length === 1 ? 'it' : 'one'} alone
        </span>
      )}
      , {games}.{' '}
      <a href={pickups} className="text-accent underline underline-offset-4" data-testid="matchup-streams-link">
        Every stream for them →
      </a>
    </p>
  );
}

/**
 * The matchup card's stream calls alone (#818), for the owner preview (#1056): the swing
 * category's link to the open days' pickups, and the stream that flips it, with its drop.
 */
export function StreamCalls({ match, league, openDays, stream, nameOf }: { match: WeekMatchup; league: League; openDays: string[]; stream: StreamMove | null; nameOf: (id: string) => string }) {
  const swing = swingCategory(match);
  const pickups = href(pickupsPath(league, { week: true, open: openDays, need: streamTargets(match) }));
  return (
    <div className="min-w-0 rounded-lg border border-line bg-card p-3" data-testid="matchup-streams">
      {swing && (
        <p className="text-base font-medium">
          <a href={pickups} className={link} data-testid="matchup-stream">
            Stream {word(swing)} {openDays.map(dayName).join('/')} →
          </a>
        </p>
      )}
      {stream && <StreamLine stream={stream} league={league} nameOf={nameOf} pickups={pickups} />}
    </div>
  );
}

export function Matchup({
  setup,
  match,
  basis,
  points,
  league,
  openDays,
  stream = null,
  nameOf = (id) => id,
  onOpponent,
  asSet = null,
  headingId = 'matchup-h',
}: {
  setup: LeagueSetup;
  match: WeekMatchup | null;
  basis: MatchupBasis | null;
  points: boolean;
  league: League;
  /** The days the manager's lineup has a slot open, to stream into. */
  openDays: string[];
  /** The best stream for the close and losing categories, with its drop (#818). */
  stream?: StreamMove | null;
  /** Games left with the lineups as each manager had set them on the host when it was read (#1022); null when not known. */
  asSet?: { mine: number; theirs: number } | null;
  nameOf?: (id: string) => string;
  onOpponent: (team: number | null) => void;
  /** The heading's id: a second card on the page, the owner preview's (#1056), takes its own. */
  headingId?: string;
}) {
  const them = setup.opponent === null ? null : (setup.names[setup.opponent] ?? `Team ${setup.opponent + 1}`);
  const show = (cat: string, v: number) => (isRatio(cat) ? `${fmt(v * 100, 1)}%` : fmt(v, 0));
  const tone = (r: WeekMatchup['cats'][number]['result']) => (r === 'win' ? 'text-good' : r === 'loss' ? 'text-bad' : 'text-muted');
  const swing = match && !points ? swingCategory(match) : null;
  const note = basisNote(basis, setup.source?.host);
  const live = !!basis?.live;
  // a points league's score so far, as the sync read it (#877)
  const scores = setup.source?.scores;
  const pointsOf = (team: number | null) => (team === null ? undefined : scores?.[team]?.totals[FPTS]);
  const [mineSoFar, theirsSoFar] = [pointsOf(setup.mine), pointsOf(setup.opponent)];
  const soFar = points && live && mineSoFar !== undefined && theirsSoFar !== undefined ? [mineSoFar, theirsSoFar] : null;
  // the score so far by category beside the projected final (#1022): only while it is this week's
  const mineScore = setup.source?.scores?.[setup.mine];
  const theirScore = setup.opponent === null ? undefined : setup.source?.scores?.[setup.opponent];
  const now =
    match && !points && live && mineScore && theirScore
      ? new Map(
          match.cats.flatMap((r) => {
            const a = soFarValue(mineScore, r.cat);
            const b = soFarValue(theirScore, r.cat);
            return a === null || b === null ? [] : [[r.cat, { mine: a, theirs: b, result: soFarResult(r.cat, a, b) }] as const];
          }),
        )
      : null;
  const tally = (results: string[]) => {
    const n = (r: string) => results.filter((x) => x === r).length;
    return { won: n('win'), lost: n('loss'), even: n('tie') + n('close') };
  };
  const nowTally = now ? tally([...now.values()].map((v) => v.result)) : null;
  const finalTally = match ? tally(match.cats.map((r) => r.result)) : null;
  const count = (t: { won: number; lost: number; even: number }) => `${t.won}–${t.lost}${t.even ? `–${t.even}` : ''}`;
  // Pickups for the open days, with the close and losing categories as need chips (#818)
  const pickups = href(pickupsPath(league, { week: true, open: openDays, need: match && !points ? streamTargets(match) : [] }));
  return (
    <section className="rounded-lg border border-line bg-card p-3" aria-labelledby={headingId} data-testid="matchup">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id={headingId} className="label-caps">
          {/* each category's chance of being won passed its out-of-sample check (ADR 0026) */}
          This week&apos;s matchup
        </h2>
        <label className="flex items-center gap-2 text-sm">
          <span className="text-muted">Opponent</span>
          <select
            value={setup.opponent ?? ''}
            onChange={(e) => onOpponent(e.target.value === '' ? null : Number(e.target.value))}
            className="rounded border border-line bg-bg px-2 py-1 text-sm"
            aria-label="This week's opponent"
          >
            <option value="">Choose a team</option>
            {setup.names.map((name, t) =>
              t === setup.mine ? null : (
                <option key={t} value={t}>
                  {name}
                </option>
              ),
            )}
          </select>
        </label>
      </div>
      {!match || them === null ? (
        <p className="mt-1 text-sm text-muted" data-testid="matchup-summary">
          Pick the team you face this week to see the categories you project to win and lose: each roster&apos;s projected line over the games
          left this fantasy week (Monday to Sunday).
        </p>
      ) : points ? (
        <>
          <p className="mt-1 text-sm" data-testid="matchup-summary">
            {soFar ? (
              <>
                From the score so far, {fmt(soFar[0], 0)} to {fmt(soFar[1], 0)}, plus the games each lineup starts, you project{' '}
              </>
            ) : (
              'You project '
            )}
            <strong>{fmt(match.mine.fpts, 0)} fantasy points</strong> to {them}&apos;s {fmt(match.theirs.fpts, 0)} this week.
          </p>
          <GamesLeft mine={match.mine.games} theirs={match.theirs.games} them={them} asSet={asSet} host={setup.source?.host} day={setup.source?.slotsDate} syncedAt={setup.source?.syncedAt} />
          {basis?.live && basis.read && (
            <p className="mt-1 text-xs text-muted" data-testid="matchup-read">
              {readLine(basis.read, setup.source?.host)}
            </p>
          )}
          {note && (
            <p className="mt-1 text-xs text-muted" data-testid="matchup-basis">
              {note}
            </p>
          )}
        </>
      ) : (
        <>
          <p className="mt-1 text-base font-medium" data-testid="matchup-call">
            {matchupCall(match, word)}.
            {swing && openDays.length > 0 && (
              <>
                {' '}
                <a href={pickups} className={link} data-testid="matchup-stream">
                  Stream {word(swing)} {openDays.map(dayName).join('/')} →
                </a>
              </>
            )}
          </p>
          {stream && openDays.length > 0 && <StreamLine stream={stream} league={league} nameOf={nameOf} pickups={pickups} />}
          <p className="mt-1 text-sm" data-testid="matchup-summary">
            {live ? 'From the score so far plus the games each lineup starts, you' : 'You'} project to{' '}
            <strong>
              win {match.wins} of {match.cats.length} categories
            </strong>{' '}
            against {them}, lose {match.losses}
            {match.close ? (
              <>
                , with {match.close} too close to call (a {closeBand(league)} chance)
                <Unvalidated issue={902} what="The too-close band" />
              </>
            ) : (
              ''
            )}
            .
          </p>
          <GamesLeft mine={match.mine.games} theirs={match.theirs.games} them={them} asSet={asSet} host={setup.source?.host} day={setup.source?.slotsDate} syncedAt={setup.source?.syncedAt} />
          {basis?.live && basis.read && (
            <p className="mt-1 text-xs text-muted" data-testid="matchup-read">
              {readLine(basis.read, setup.source?.host)}
            </p>
          )}
          {note && (
            <p className="mt-1 text-xs text-muted" data-testid="matchup-basis">
              {note}
            </p>
          )}
          {finalTally && (
            <p className="mt-2 text-sm" data-testid="matchup-tally">
              {nowTally && (
                <>
                  <span className="text-muted">Score so far:</span> <strong>{count(nowTally)}</strong>
                  {' · '}
                </>
              )}
              <span className="text-muted">Projected final:</span> <strong>{count(finalTally)}</strong>
              <span className="text-xs text-muted"> (categories you win, lose{finalTally.even || nowTally?.even ? ' and tie' : ''})</span>
            </p>
          )}
          <div className="table-scroll mt-2 overflow-auto" tabIndex={0} role="region" aria-label="Matchup, category by category">
            <table className="w-full text-sm" data-testid="matchup-table">
              <thead>
                {now && (
                  <tr>
                    <Th pin="first">{''}</Th>
                    <Th right colSpan={2}>
                      So far
                    </Th>
                    <Th right colSpan={2}>
                      Projected final
                    </Th>
                    <Th>{''}</Th>
                    <Th>{''}</Th>
                  </tr>
                )}
                <tr>
                  <Th pin="first">Category</Th>
                  {now && <Th right>You</Th>}
                  {now && <Th right>{them}</Th>}
                  <Th right>{now ? 'You' : 'You, projected'}</Th>
                  <Th right>{now ? them : `${them}, projected`}</Th>
                  <Th right>Edge</Th>
                  <Th>{''}</Th>
                </tr>
              </thead>
              <tbody>
                {match.cats.map((r) => (
                  <tr key={r.cat} className="border-t border-line" data-testid="matchup-row">
                    {/* the category stays beside its numbers while they scroll sideways on a phone (#1075) */}
                    <Td pin="first">
                      {CATEGORY_LABELS[r.cat] ?? r.cat}
                      {r.cat === swing && <span className="ml-1 text-xs text-muted">swing</span>}
                    </Td>
                    {now && <Td right>{now.get(r.cat) ? show(r.cat, now.get(r.cat)!.mine) : '–'}</Td>}
                    {now && <Td right>{now.get(r.cat) ? show(r.cat, now.get(r.cat)!.theirs) : '–'}</Td>}
                    <Td right>{show(r.cat, r.mine)}</Td>
                    <Td right>{show(r.cat, r.theirs)}</Td>
                    <Td right>
                      <Signed value={isRatio(r.cat) ? r.edge * 100 : r.edge} digits={isRatio(r.cat) ? 1 : 0} />
                    </Td>
                    <Td>
                      <span className={`text-xs font-semibold uppercase ${tone(r.result)}`}>{r.result}</span>
                    </Td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
