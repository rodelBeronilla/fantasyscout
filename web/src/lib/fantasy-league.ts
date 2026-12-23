/**
 * The manager's own league (settings, teams and rosters), kept in this browser per league.
 * Storage can be missing or blocked, so every read and write is guarded and the defaults
 * (the league the published values assume) apply.
 */
import { useCallback, useEffect, useState } from 'react';
import { normalizeSlots, type Slots } from './lineup';

import { accountStatus, loadSaved, saveSoon } from './account';
import type { League } from './data';
import { CATEGORIES } from './format';
import type { GamesRead } from './game-state';
import type { LeagueWeek } from './league-weeks';
import { stopWhy, type WeeksStopWhy } from './yahoo-pages';
import type { ScoreSoFar } from './matchup';
import type { TeamRecord } from './records';
import { readRaw, removeRaw, storageKey, writeRaw } from './storage';
import { PARAMS } from '../generated/parameters';

export type Scoring = 'cats9' | 'cats8' | 'points';
/** Rotisserie ranks season totals against every team; head-to-head plays one opponent a week. */
export type Format = 'roto' | 'h2h';

/** Stats a points league scores, read from the projected per-game line. */
export const POINT_STATS = [
  { key: 'points', label: 'PTS', column: 'proj_points_pg' },
  { key: 'rebounds', label: 'REB', column: 'proj_rebounds_total_pg' },
  { key: 'assists', label: 'AST', column: 'proj_assists_pg' },
  { key: 'steals', label: 'STL', column: 'proj_steals_pg' },
  { key: 'blocks', label: 'BLK', column: 'proj_blocks_pg' },
  { key: 'threes', label: '3PM', column: 'proj_three_pointers_made_pg' },
  { key: 'turnovers', label: 'TO', column: 'proj_turnovers_pg' },
  { key: 'fgm', label: 'FGM', column: 'proj_fgm_pg' },
  { key: 'fga', label: 'FGA', column: 'proj_fga_pg' },
  { key: 'ftm', label: 'FTM', column: 'proj_ftm_pg' },
  { key: 'fta', label: 'FTA', column: 'proj_fta_pg' },
] as const;

type PointKey = (typeof POINT_STATS)[number]['key'];
export type PointWeights = Record<PointKey, number>;

/** The default points scoring of the two big hosts, as the starting point to edit. */
export const POINT_PRESETS: Record<string, { label: string; weights: PointWeights }> = {
  espn: {
    label: 'ESPN points',
    weights: { points: 1, rebounds: 1, assists: 2, steals: 4, blocks: 4, threes: 1, turnovers: -2, fgm: 2, fga: -1, ftm: 1, fta: -1 },
  },
  yahoo: {
    label: 'Yahoo points',
    weights: { points: 1, rebounds: 1.2, assists: 1.5, steals: 3, blocks: 3, threes: 0, turnovers: -1, fgm: 0, fga: 0, ftm: 0, fta: 0 },
  },
};

export interface LeagueSettings {
  teams: number;
  rosterSpots: number;
  scoring: Scoring;
  weights: PointWeights;
  format: Format;
  /** Categories the manager gives up on (a categories league): every page values players without them (#661). */
  punts: string[];
  /** The starting lineup's slots (#735): what the weekly planner fills each day. */
  lineup: Slots;
  /** The playoffs (#821): the teams that make them and the fantasy weeks they take, the schedule's last. */
  playoffs: Playoffs;
  /** Injured-list slots: players there take no roster spot; an IL move needs a free one (#1022). */
  ilSlots: number;
  /** Adds a team may make in a fantasy week; null when the league sets no limit or it is not known (#1022). */
  addsPerWeek: number | null;
  /** Days a dropped player waits on waivers before he can be claimed; null when not known (#1022). */
  waiverDays: number | null;
}

/**
 * A head-to-head league's playoffs: how many teams make them, over how many weeks, and the Monday
 * of their first week (#874). Without a first week they take the schedule's last weeks, though
 * most hosts end before the NBA's last week.
 */
interface Playoffs {
  teams: number;
  weeks: number;
  start: string | null;
}

/** How a league's records count a matchup: each category won or lost, or one result a week. */
export type Tally = 'categories' | 'matchups';

/** The standings entered by hand for a league whose host does not send them (#874): each team's record, by index. */
interface EnteredStandings {
  records: (TeamRecord | null)[];
  tally: Tally;
}

/** The most fantasy weeks a playoff can take here. */
export const MAX_PLAYOFF_WEEKS = 6;

interface Pick {
  team: number;
  player: string;
}

/**
 * Where the league came from (#815): an ESPN public league, which the pages re-import on a visit,
 * or a Yahoo league brought in by the bookmarklet, which only the manager can run again.
 */
export interface LeagueSource {
  host: 'espn' | 'yahoo';
  leagueId: string;
  /** The board's season the league was read for (ESPN), e.g. 2026-27. */
  season?: string;
  /** When it was last imported (ms since the epoch). */
  syncedAt: number;
  /** The rosters as imported: the copy differs from them only where the manager edited it. */
  rosters: string[][];
  /** ESPN's id of each team, in the league's order. */
  teamIds?: (number | null)[];
  /** The roster adds and drops the latest re-import brought in; null after a first import. */
  changes: number | null;
  /** Each team's opponent this week from ESPN's schedule, by index; null on a bye or with no schedule. */
  opponents?: (number | null)[];
  /** Each team's score so far in this week's matchup at `syncedAt`, by index; null without one (#817). */
  scores?: (ScoreSoFar | null)[];
  /** Each team's record and place at `syncedAt`, by index; null where ESPN gave none (#822). */
  records?: (TeamRecord | null)[];
  /** ESPN's playoff matchup periods and their first and last days at `syncedAt` (#821). */
  playoffWeeks?: { periods: [number, number]; from: string; to: string };
  /** The regular season's matchups from this week on, in ESPN's schedule: each week's pairs of team indexes (#821). */
  fixtures?: [number, number][][];
  /** How the host's records count a matchup: each category, or one result a week (#821). */
  tally?: Tally;
  /** Today's games on ESPN's scoreboard when the score so far was read: which it already holds (#875). */
  games?: GamesRead;
  /** The players in ESPN's IR slot at `syncedAt` (#878): they join the injured list, and leave it when ESPN activates them. */
  ir?: string[];
  /** When each import ran (ms since the epoch), oldest first, the newest kept (#1001): saved with the account. */
  imports?: number[];
  /** Each rostered player's slot as the host had it set at `syncedAt` (PG, UTIL, BN, IL...), by player id (#1022): the lineup as set. */
  slots?: Record<string, string>;
  /** The day (YYYY-MM-DD) the host's page showed the lineups of, when it said: the day `slots` is the lineup of. */
  slotsDate?: string;
  /** The manager's roster at the first import of the fantasy week (its Monday), for the adds made since (#1022). */
  week?: { monday: string; roster: string[] };
  /** Yahoo's count of the week's adds used, read from the manager's team page at an import, and the roster it counted (#1028). */
  addsUsed?: { monday: string; used: number; roster: string[]; /** the limit in Yahoo's sentence (#1157) */ limit?: number; /** when the count was read (ms since the epoch) */ at?: number };
  /** The trade deadline, the trade review and the playoff tie-breaker as the host words them (#1025). */
  rules?: { tradeDeadline?: string; tradeReview?: string; tieBreaker?: string };
  /** Every week's matchup totals the Yahoo import holds (#1049), by week: finished weeks kept across imports of the league. */
  weeks?: LeagueWeek[];
  /**
   * The week page the latest import stopped at (#1049): its week and its path in the league; why,
   * when the page answered without the team asked for, and that team's name at the import (#1063).
   */
  weeksStop?: { week: number; page: string; why?: WeeksStopWhy; shown?: number; team?: string };
}

/** The league: its settings, its teams in draft order, their rosters and a draft log. */
export interface LeagueSetup extends LeagueSettings {
  names: string[];
  rosters: string[][];
  /** The manager's own team, by index. */
  mine: number;
  /** Players on an injured-list slot (IL, IL+): owned, but not taking a roster spot. */
  il: string[];
  drafting: boolean;
  picks: Pick[];
  /** The team the manager faces this week in a head-to-head league, by index; null until chosen. */
  opponent: number | null;
  /** Where the league was imported from, when it was (#815). */
  source?: LeagueSource;
  /** The records entered on the League page, for a league whose import brings none (#874). */
  standings: EnteredStandings;
}

/** The league the published values assume (dbt var `fantasy`). */
export const DEFAULT_SETTINGS: Record<League, LeagueSettings> = {
  // Yahoo's standard NBA lineup (PG, SG, G, SF, PF, F, C, C, Util, Util) folded into G, F, C and Util
  nba: {
    teams: 12,
    rosterSpots: 13,
    scoring: 'cats9',
    weights: POINT_PRESETS['espn']!.weights,
    format: 'roto',
    punts: [],
    lineup: { G: 3, F: 3, C: 2, UTIL: 2 },
    playoffs: { teams: PARAMS['playoffs.teams'].nba, weeks: PARAMS['playoffs.weeks'].nba, start: null },
    ilSlots: 2,
    addsPerWeek: null,
    waiverDays: null,
  },
  wnba: {
    teams: 10,
    rosterSpots: 10,
    scoring: 'cats9',
    weights: POINT_PRESETS['espn']!.weights,
    format: 'roto',
    punts: [],
    lineup: { G: 2, F: 2, C: 1, UTIL: 2 },
    playoffs: { teams: PARAMS['playoffs.teams'].wnba, weeks: PARAMS['playoffs.weeks'].wnba, start: null },
    ilSlots: 2,
    addsPerWeek: null,
    waiverDays: null,
  },
};

/**
 * The categories the league's values count: all nine, less turnovers in an 8-category league,
 * less the manager's punts. Empty for a points league.
 */
export function keptCategories(s: { scoring: Scoring; punts: string[] }): string[] {
  if (s.scoring === 'points') return [];
  return CATEGORIES.filter((c) => !s.punts.includes(c) && !(s.scoring === 'cats8' && c === 'z_turnovers'));
}

/** Each kept category's weight in value: 1, a punted one left out. Empty for a points league. */
export function categoryWeights(s: { scoring: Scoring; punts: string[] }): Record<string, number> {
  return Object.fromEntries(keptCategories(s).map((c) => [c, 1]));
}

/** A player's (or a team's) categories summed with the weights; a category without a weight counts 0. */
export function weightedSum(values: Record<string, number> | undefined, weights: Record<string, number>): number {
  if (!values) return 0;
  let s = 0;
  for (const c in weights) s += (weights[c] ?? 0) * (values[c] ?? 0);
  return s;
}

/** Whether the settings are the league's defaults, the ones the published values assume. */
export function isDefaultSettings(s: LeagueSettings, d: LeagueSettings): boolean {
  return (
    s.teams === d.teams &&
    s.rosterSpots === d.rosterSpots &&
    s.scoring === d.scoring &&
    s.format === d.format &&
    s.punts.length === 0 &&
    JSON.stringify(s.weights) === JSON.stringify(d.weights)
  );
}

export const MIN_TEAMS = 4;
export const MAX_TEAMS = 20;

const defaultName = (i: number) => `Team ${i + 1}`;

const isIds = (x: unknown): x is string[] => Array.isArray(x) && x.every((id) => typeof id === 'string');
const isTeamIndex = (x: unknown): x is number | null => x === null || (typeof x === 'number' && Number.isInteger(x) && x >= 0);

const isTotals = (x: unknown): x is Record<string, number> =>
  !!x && typeof x === 'object' && !Array.isArray(x) && Object.values(x).every((v) => typeof v === 'number' && Number.isFinite(v));
const isShots = (x: unknown): x is Record<string, [number, number]> =>
  !!x &&
  typeof x === 'object' &&
  !Array.isArray(x) &&
  Object.values(x).every((v) => Array.isArray(v) && v.length === 2 && v.every((n) => typeof n === 'number' && Number.isFinite(n) && n >= 0));
/** A stored score so far, or null when it is missing or malformed. */
const cleanScore = (raw: unknown): ScoreSoFar | null => {
  const s = raw as Partial<ScoreSoFar> | null;
  return s && isTotals(s.totals) && isShots(s.shots) ? { totals: s.totals, shots: s.shots } : null;
};

const count = (x: unknown) => typeof x === 'number' && Number.isInteger(x) && x >= 0;
/** A stored record, or null when it is missing or malformed. */
const cleanRecord = (raw: unknown): TeamRecord | null => {
  const r = raw as Partial<TeamRecord> | null;
  if (!r || !count(r.wins) || !count(r.losses) || !count(r.ties)) return null;
  return { wins: r.wins!, losses: r.losses!, ties: r.ties!, seed: typeof r.seed === 'number' && count(r.seed) && r.seed > 0 ? r.seed : null };
};

const isDay = (x: unknown): x is string => typeof x === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(x);
const isPeriod = (x: unknown): x is number => typeof x === 'number' && Number.isInteger(x) && x > 0;
/** Stored playoff weeks, or undefined when they are missing or malformed. */
const cleanPlayoffWeeks = (raw: unknown): LeagueSource['playoffWeeks'] => {
  const p = raw as { periods?: unknown[]; from?: unknown; to?: unknown } | null;
  if (!p || !Array.isArray(p.periods) || p.periods.length !== 2 || !p.periods.every(isPeriod) || !isDay(p.from) || !isDay(p.to)) return undefined;
  return { periods: [p.periods[0] as number, p.periods[1] as number], from: p.from, to: p.to };
};
const isPair = (x: unknown): x is [number, number] => Array.isArray(x) && x.length === 2 && x.every((t) => typeof t === 'number' && isTeamIndex(t));
/** Stored fixtures, or undefined when any week is malformed. */
const cleanFixtures = (raw: unknown): [number, number][][] | undefined =>
  Array.isArray(raw) && raw.every((w) => Array.isArray(w) && w.every(isPair)) ? (raw as [number, number][][]) : undefined;

const isShare = (v: unknown) => typeof v === 'number' && v >= 0 && v <= 1;
/** A stored scoreboard read, or undefined when it is missing or malformed. */
const cleanGames = (raw: unknown): GamesRead | undefined => {
  const g = raw as Partial<GamesRead> | null;
  if (!g || !isDay(g.date) || typeof g.scoreAt !== 'number' || !count(g.games) || !count(g.started)) return undefined;
  if (!g.left || typeof g.left !== 'object' || !Object.values(g.left).every(isShare) || !isIds(g.off)) return undefined;
  return { date: g.date, scoreAt: g.scoreAt, left: g.left, off: g.off, games: g.games!, started: g.started! };
};

/** The host's trade and tie rules as stored, each a short text, or undefined when there are none (#1025). */
function cleanRules(raw: unknown): LeagueSource['rules'] | undefined {
  if (!raw || typeof raw !== 'object') return undefined;
  const r = raw as Record<string, unknown>;
  const text = (x: unknown) => (typeof x === 'string' && x.trim() ? x.trim().slice(0, 80) : undefined); // def: a settings line, at most
  const out = { tradeDeadline: text(r['tradeDeadline']), tradeReview: text(r['tradeReview']), tieBreaker: text(r['tieBreaker']) };
  const kept = Object.fromEntries(Object.entries(out).filter(([, v]) => v !== undefined));
  return Object.keys(kept).length ? kept : undefined;
}

/** Stored weeks of matchup totals (#1049): each well-formed week once, in order; a malformed score is null. */
function cleanWeeks(raw: unknown): LeagueWeek[] | undefined {
  if (!Array.isArray(raw)) return undefined;
  const weeks = (raw as Partial<LeagueWeek>[])
    .filter((w, i, all): w is LeagueWeek => !!w && isPeriod(w.week) && typeof w.final === 'boolean' && Array.isArray(w.teams) && all.findIndex((o) => o?.week === w.week) === i)
    .map((w) => {
      const left = Array.isArray(w.left) ? w.left.filter((i): i is number => typeof i === 'number' && Number.isInteger(i) && i >= 0) : [];
      return { week: w.week, teams: w.teams.map(cleanScore), final: w.final, ...(left.length ? { left } : {}) };
    })
    .sort((a, b) => a.week - b.week);
  return weeks.length ? weeks : undefined;
}

/** A stored source as this build reads it, or undefined when it is missing or malformed. */
function cleanSource(raw: unknown): LeagueSource | undefined {
  if (!raw || typeof raw !== 'object') return undefined;
  const s = raw as Partial<LeagueSource>;
  if ((s.host !== 'espn' && s.host !== 'yahoo') || typeof s.leagueId !== 'string' || typeof s.syncedAt !== 'number') return undefined;
  if (!Array.isArray(s.rosters) || !s.rosters.every(isIds)) return undefined;
  const playoffWeeks = cleanPlayoffWeeks(s.playoffWeeks);
  const fixtures = cleanFixtures(s.fixtures);
  const games = cleanGames(s.games);
  const weeks = cleanWeeks(s.weeks);
  const stop = s.weeksStop as { week?: unknown; page?: unknown; why?: unknown; shown?: unknown; team?: unknown } | undefined;
  return {
    host: s.host,
    leagueId: s.leagueId,
    ...(typeof s.season === 'string' ? { season: s.season } : {}),
    syncedAt: s.syncedAt,
    rosters: s.rosters,
    ...(Array.isArray(s.teamIds) ? { teamIds: s.teamIds.map((id) => (typeof id === 'number' ? id : null)) } : {}),
    changes: typeof s.changes === 'number' && s.changes >= 0 ? s.changes : null,
    ...(Array.isArray(s.opponents) ? { opponents: s.opponents.map((o) => (isTeamIndex(o) ? o : null)) } : {}),
    ...(Array.isArray(s.scores) ? { scores: s.scores.map(cleanScore) } : {}),
    ...(Array.isArray(s.records) ? { records: s.records.map(cleanRecord) } : {}),
    ...(playoffWeeks ? { playoffWeeks } : {}),
    ...(fixtures ? { fixtures } : {}),
    ...(s.tally === 'categories' || s.tally === 'matchups' ? { tally: s.tally } : {}),
    ...(games ? { games } : {}),
    ...(isIds(s.ir) ? { ir: s.ir } : {}),
    ...(Array.isArray(s.imports) ? { imports: s.imports.filter((t): t is number => typeof t === 'number' && Number.isFinite(t)) } : {}),
    ...(s.week && typeof s.week === 'object' && isDay((s.week as { monday?: unknown }).monday) && isIds((s.week as { roster?: unknown }).roster)
      ? { week: { monday: (s.week as { monday: string }).monday, roster: (s.week as { roster: string[] }).roster } }
      : {}),
    ...(cleanRules(s.rules) ? { rules: cleanRules(s.rules) } : {}),
    // Yahoo's count of the week's adds at an import (#1028)
    ...(s.addsUsed && typeof s.addsUsed === 'object' && isDay((s.addsUsed as { monday?: unknown }).monday) && Number.isInteger((s.addsUsed as { used?: unknown }).used) && isIds((s.addsUsed as { roster?: unknown }).roster)
      ? { addsUsed: { monday: (s.addsUsed as { monday: string }).monday, used: Math.max(0, (s.addsUsed as { used: number }).used), roster: (s.addsUsed as { roster: string[] }).roster, ...(Number.isInteger((s.addsUsed as { limit?: unknown }).limit) && (s.addsUsed as { limit: number }).limit >= 0 ? { limit: (s.addsUsed as { limit: number }).limit } : {}), ...(Number.isFinite((s.addsUsed as { at?: unknown }).at) ? { at: (s.addsUsed as { at: number }).at } : {}) } }
      : {}),
    // every week's matchup totals and the page an import stopped at (#1049)
    ...(weeks ? { weeks } : {}),
    ...(stop && typeof stop === 'object' && isPeriod(stop.week) && typeof stop.page === 'string' ? { weeksStop: { week: stop.week, page: stop.page.slice(0, 80), ...stopWhy(stop), ...(typeof stop.team === 'string' ? { team: stop.team.slice(0, 60) } : {}) } } : {}), // def: a page's path and a team's name, at most
    // the home page failed or showed no matchups, so no week was read (#1049)
    ...(stop && typeof stop === 'object' && stop.week === 0 && (stop.page === 'home' || stop.page === 'home-no-matchups') ? { weeksStop: { week: 0, page: stop.page } } : {}),
    ...(s.slots && typeof s.slots === 'object' && !Array.isArray(s.slots)
      ? { slots: Object.fromEntries(Object.entries(s.slots).filter((e): e is [string, string] => typeof e[1] === 'string' && e[1].length <= 6)) }
      : {}),
    ...(typeof s.slotsDate === 'string' && /^\d{4}-\d\d-\d\d$/.test(s.slotsDate) ? { slotsDate: s.slotsDate } : {}),
  };
}

const whole = (x: unknown, fallback: number, low: number, high: number) =>
  Math.min(high, Math.max(low, typeof x === 'number' && Number.isFinite(x) ? Math.round(x) : fallback));

/** The Monday of the Monday-to-Sunday week a date falls in. */
export function mondayOf(iso: string): string {
  const d = new Date(`${iso}T12:00:00Z`);
  return new Date(d.getTime() - ((d.getUTCDay() + 6) % 7) * 86_400_000).toISOString().slice(0, 10); // def: days back to Monday (Sunday is 0), a day in ms
}

/** The playoffs, from two teams to the whole league and from one week to the most this page plans; a first week is its Monday. */
function normalizePlayoffs(raw: Partial<Playoffs> | undefined, fallback: Playoffs, teams: number): Playoffs {
  const most = Math.max(2, teams); // def: a playoff needs two teams
  return {
    teams: whole(raw?.teams, Math.min(fallback.teams, most), 2, most), // def: two teams
    weeks: whole(raw?.weeks, fallback.weeks, 1, MAX_PLAYOFF_WEEKS),
    start: isDay(raw?.start) ? mondayOf(raw.start) : null,
  };
}

/** The standings entered by hand, one record (or none) per team; any other tally counts categories. */
function normalizeStandings(raw: Partial<EnteredStandings> | undefined, teams: number): EnteredStandings {
  return {
    records: Array.from({ length: teams }, (_, i) => cleanRecord(raw?.records?.[i] ?? null)),
    tally: raw?.tally === 'matchups' ? 'matchups' : 'categories',
  };
}

/** Sizes the teams, rosters and draft log to the number of teams, keeping what fits. */
export function normalize(raw: Partial<LeagueSetup>, fallback: LeagueSettings): LeagueSetup {
  const teams = Math.min(MAX_TEAMS, Math.max(MIN_TEAMS, Math.round(raw.teams ?? fallback.teams)));
  const names = Array.from({ length: teams }, (_, i) => (raw.names?.[i] ?? '').trim() || defaultName(i));
  const seen = new Set<string>();
  const rosters = Array.from({ length: teams }, (_, i) =>
    (raw.rosters?.[i] ?? []).filter((id) => typeof id === 'string' && !seen.has(id) && !!seen.add(id)),
  );
  const il = (raw.il ?? []).filter((id, i, all) => typeof id === 'string' && seen.has(id) && all.indexOf(id) === i);
  const mine = Math.min(teams - 1, Math.max(0, raw.mine ?? 0));
  const picks = (raw.picks ?? []).filter((p) => p.team < teams && rosters[p.team]?.includes(p.player));
  // The opponent is another team in the league, or not chosen.
  const opponent = typeof raw.opponent === 'number' && Number.isInteger(raw.opponent) && raw.opponent >= 0 && raw.opponent < teams && raw.opponent !== mine ? raw.opponent : null;
  const source = cleanSource(raw.source);
  return {
    teams,
    rosterSpots: Math.min(20, Math.max(6, Math.round(raw.rosterSpots ?? fallback.rosterSpots))),
    scoring: raw.scoring ?? fallback.scoring,
    weights: { ...fallback.weights, ...raw.weights },
    format: raw.format === 'h2h' || raw.format === 'roto' ? raw.format : fallback.format,
    // known categories only, once each, in the board's order
    punts: CATEGORIES.filter((c) => (Array.isArray(raw.punts) ? raw.punts : fallback.punts).includes(c)),
    lineup: normalizeSlots(raw.lineup, fallback.lineup),
    playoffs: normalizePlayoffs(raw.playoffs, fallback.playoffs, teams),
    ilSlots: whole(raw.ilSlots, fallback.ilSlots, 0, MAX_IL_SLOTS),
    addsPerWeek: raw.addsPerWeek === null ? null : typeof raw.addsPerWeek === 'number' ? whole(raw.addsPerWeek, 0, 0, MAX_ADDS) : fallback.addsPerWeek,
    waiverDays: raw.waiverDays === null ? null : typeof raw.waiverDays === 'number' ? whole(raw.waiverDays, 0, 0, MAX_WAIVER_DAYS) : fallback.waiverDays,
    names,
    rosters,
    mine,
    il,
    drafting: raw.drafting ?? false,
    picks,
    opponent,
    ...(source ? { source } : {}),
    standings: normalizeStandings(raw.standings, teams),
  };
}

/**
 * A team's roster as the host counts it (#1022): players on the IL take no roster spot, so a team
 * holds `active` of `rosterSpots` and `il` of `ilSlots`. Over is when either is past its limit.
 */
export function rosterCount(setup: LeagueSetup, team: number): { active: number; il: number; over: boolean } {
  const roster = setup.rosters[team] ?? [];
  const il = roster.filter((id) => setup.il.includes(id)).length;
  const active = roster.length - il;
  return { active, il, over: active > setup.rosterSpots || il > setup.ilSlots };
}

/** "13/13 players · 2/2 IL": what the League page says of a roster (#1022). */
export function rosterCountText(setup: LeagueSetup, team: number): string {
  const { active, il } = rosterCount(setup, team);
  return `${active}/${setup.rosterSpots} players${il || setup.ilSlots ? ` · ${il}/${setup.ilSlots} IL` : ''}`;
}

/** Which team holds each rostered player. */
export function owners(setup: LeagueSetup): Map<string, number> {
  const out = new Map<string, number>();
  setup.rosters.forEach((roster, team) => roster.forEach((id) => out.set(id, team)));
  return out;
}

/** Puts a player on a team (or on no team), taking them off any other. */
export function assign(setup: LeagueSetup, player: string, team: number | null): LeagueSetup {
  const rosters = setup.rosters.map((r, i) => (i === team ? [...r.filter((id) => id !== player), player] : r.filter((id) => id !== player)));
  const il = team === null ? setup.il.filter((id) => id !== player) : setup.il;
  return { ...setup, rosters, il, picks: setup.picks.filter((p) => p.player !== player) };
}

/** Moves a rostered player onto or off the injured list. */
export function toggleIl(setup: LeagueSetup, player: string): LeagueSetup {
  const on = setup.il.includes(player);
  return { ...setup, il: on ? setup.il.filter((id) => id !== player) : [...setup.il, player] };
}

/** The pick a snake draft is on: round and pick within it (from 1), and the team on the clock. */
export function onTheClock(setup: LeagueSetup): { overall: number; round: number; pick: number; team: number } {
  const n = setup.picks.length;
  const round = Math.floor(n / setup.teams);
  const slot = n % setup.teams;
  return { overall: n + 1, round: round + 1, pick: slot + 1, team: round % 2 === 0 ? slot : setup.teams - 1 - slot };
}

export function draftPick(setup: LeagueSetup, player: string): LeagueSetup {
  const { team } = onTheClock(setup);
  const next = assign(setup, player, team);
  return { ...next, picks: [...next.picks, { team, player }] };
}

export function undoPick(setup: LeagueSetup): LeagueSetup {
  const last = setup.picks.at(-1);
  if (!last) return setup;
  const rosters = setup.rosters.map((r, i) => (i === last.team ? r.filter((id) => id !== last.player) : r));
  return { ...setup, rosters, il: setup.il.filter((id) => id !== last.player), picks: setup.picks.slice(0, -1) };
}

/**
 * The version of the stored object. Raise it with every change to what is stored and add the step
 * to `migrate`; an object without a version is the shape the League page first wrote.
 *
 * 1: the first League page (teams, names, rosters, mine, picks); the board's Mine marks lived
 *    under their own key and joined the manager's team on first read.
 * 2: the injured list (`il`) and the point-scoring weights.
 * 3: the league format (`format`: roto or head-to-head) and this week's opponent (`opponent`).
 * 4: the punted categories (`punts`), which until then were a view setting on the board.
 * 5: the focus categories (`focus`).
 * 6: focus categories withdrawn (#706); the field is dropped.
 * 7: where the league was imported from (`source`, #815), which an older copy does not know.
 * 8: the playoffs (`playoffs`: the teams that make them and the weeks they take, #821).
 * 9: the playoffs' first week (`playoffs.start`) and the records entered by hand (`standings`, #874).
 * 10: the injured-list slots, the adds a week and the waiver days (`ilSlots`, `addsPerWeek`, `waiverDays`, #1022).
 */
export const SETUP_VERSION = 10;
/** The most IL slots, adds a week and waiver days a setup holds (#1022). */
const MAX_IL_SLOTS = 6;
const MAX_ADDS = 30;
const MAX_WAIVER_DAYS = 7;

interface StoredSetup extends LeagueSetup {
  version: number;
  /** When this browser last saved it (ms since the epoch); between it and the account's copy, the newer wins (#684). */
  savedAt?: number;
}

/** What an older build left under its own keys, for the migrations that read it. */
export interface LegacyStorage {
  /** `fantasyscout:marks:<league>` from before the League page: the players marked Mine on the board. */
  marks?: string[];
}

/**
 * The stored object of any version, brought to the current shape. Each step takes the object from
 * one version to the next, so a browser that skipped versions walks every step; `normalize`
 * then sizes and cleans it as it always has. An object from a newer build than this one keeps
 * what this build understands.
 */
export function migrate(raw: unknown, fallback: LeagueSettings, legacy: LegacyStorage = {}): LeagueSetup {
  let value: Partial<StoredSetup> = raw && typeof raw === 'object' ? (raw as Partial<StoredSetup>) : {};
  const version = typeof value.version === 'number' && value.version >= 1 ? value.version : 1;
  if (version === 1) {
    // 1 -> 2: the injured list arrives empty; the weights take the league's preset. (The next step,
    // when there is one, follows here and reads the object as version 2.)
    value = { ...value, il: Array.isArray(value.il) ? value.il : [], weights: { ...fallback.weights, ...value.weights } };
  }
  if (version <= 2) {
    // 2 -> 3: every league so far was rotisserie, with no opponent to face.
    value = { ...value, format: fallback.format, opponent: null };
  }
  if (version <= 3) {
    // 3 -> 4: no league had punts; the board's own punts stayed in its URL.
    value = { ...value, punts: [] };
  }
  if (version <= 4) {
    // 4 -> 5: no league had a focus.
    value = { ...value, focus: [] } as typeof value;
  }
  if (version <= 5) {
    // 5 -> 6: focus categories were withdrawn (#706); the field goes.
    const rest: Record<string, unknown> = { ...value };
    delete rest['focus'];
    value = rest as typeof value;
  }
  if (version <= 6) {
    // 6 -> 7: no copy knew where it came from; it is treated as entered by hand.
    const rest: Record<string, unknown> = { ...value };
    delete rest['source'];
    value = rest as typeof value;
  }
  if (version <= 7) {
    // 7 -> 8: no copy had playoffs; they take the league's default (no more teams than it holds).
    value = { ...value, playoffs: fallback.playoffs };
  }
  if (version <= 8) {
    // 8 -> 9: the playoffs keep their teams and weeks and have no first week yet, so they stay the
    // schedule's last until the manager or an import sets one; no records were entered by hand.
    const playoffs = (value.playoffs ?? fallback.playoffs) as Partial<Playoffs>;
    value = { ...value, playoffs: { ...fallback.playoffs, ...playoffs, start: null }, standings: { records: [], tally: 'categories' } };
  }
  if (version <= 9) {
    // 9 -> 10: no copy knew its IL slots, adds or waivers; they take the defaults until an import
    // or the League page sets them (#1022)
    value = { ...value, ilSlots: fallback.ilSlots, addsPerWeek: fallback.addsPerWeek, waiverDays: fallback.waiverDays };
  }
  const setup = normalize(value, fallback);
  if (legacy.marks?.length) {
    // The board's Mine marks join the manager's team, once.
    setup.rosters[setup.mine] = [...new Set([...(setup.rosters[setup.mine] ?? []), ...legacy.marks])];
  }
  return normalize(setup, fallback);
}

const setupKey = (league: League) => storageKey('league', league);
const marksKey = (league: League) => storageKey('marks', league);

function parseJson(text: string | null): unknown {
  if (!text) return undefined;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return undefined;
  }
}

function load(league: League): LeagueSetup {
  const fallback = DEFAULT_SETTINGS[league];
  const stored = parseJson(readRaw(setupKey(league)));
  const marks = parseJson(readRaw(marksKey(league))) as { mine?: unknown } | undefined;
  const legacy: LegacyStorage = {
    marks: Array.isArray(marks?.mine) ? marks.mine.filter((id): id is string => typeof id === 'string') : undefined,
  };
  const setup = migrate(stored, fallback, legacy);
  if (legacy.marks || (stored && (stored as { version?: unknown }).version !== SETUP_VERSION)) {
    // migrated: write the current shape back and retire the old key (a migration is not an edit,
    // so the time it was saved stays)
    save(league, setup, savedAt(league));
    removeRaw(marksKey(league));
  }
  return setup;
}

/** When this browser last saved the league's setup, or 0 when it never has. */
function savedAt(league: League): number {
  const stored = parseJson(readRaw(setupKey(league))) as { savedAt?: unknown } | undefined;
  return typeof stored?.savedAt === 'number' ? stored.savedAt : 0;
}

function save(league: League, setup: LeagueSetup, at = Date.now()): void {
  const stored: StoredSetup = { ...setup, version: SETUP_VERSION, savedAt: at };
  writeRaw(setupKey(league), JSON.stringify(stored));
}

/** What the account is sent: the stored object as this browser holds it, and when it was saved. */
function storedForAccount(league: League): { setup: unknown; savedAt: number } | null {
  const stored = parseJson(readRaw(setupKey(league)));
  return stored && typeof stored === 'object' ? { setup: stored, savedAt: savedAt(league) } : null;
}

const synced = new Map<League, Promise<LeagueSetup | null>>();

/**
 * Brings this browser and the account into line once per page (#684): the account's copy when it
 * is newer, which is then this browser's too; otherwise this browser's copy goes to the account.
 * Resolves to the setup to show when the account's copy won, or null.
 */
function syncWithAccount(league: League): Promise<LeagueSetup | null> {
  let pending = synced.get(league);
  if (!pending) {
    pending = (async () => {
      if (!(await accountStatus()).signedIn) return null;
      const remote = await loadSaved(league);
      const local = savedAt(league);
      if (remote && (remote.savedAt ?? 0) > local) {
        const setup = migrate(remote.setup, DEFAULT_SETTINGS[league]);
        save(league, setup, remote.savedAt ?? Date.now());
        return setup;
      }
      if (local > (remote?.savedAt ?? 0)) saveSoon(league, () => storedForAccount(league), 0);
      return null;
    })();
    synced.set(league, pending);
  }
  return pending;
}

/**
 * The league for this browser, and for the manager's account when signed in (#684). Another tab
 * changing it (the League page during a draft, say) updates this one too.
 */
export function useLeague(league: League): [LeagueSetup, (change: (current: LeagueSetup) => LeagueSetup) => void] {
  const [setup, setSetup] = useState<LeagueSetup>(() => load(league));
  useEffect(() => {
    let live = true;
    setSetup(load(league));
    // signed in to an account: its copy, when newer, replaces this browser's (#684)
    void syncWithAccount(league).then((remote) => {
      if (live && remote) setSetup(remote);
    });
    const onStorage = (e: StorageEvent) => {
      if (e.key === setupKey(league)) setSetup(load(league));
    };
    window.addEventListener('storage', onStorage);
    return () => {
      live = false;
      window.removeEventListener('storage', onStorage);
    };
  }, [league]);
  const update = useCallback(
    (change: (current: LeagueSetup) => LeagueSetup) =>
      setSetup((current) => {
        const next = normalize(change(current), DEFAULT_SETTINGS[league]);
        save(league, next);
        // and to the account, once the edits pause
        saveSoon(league, () => storedForAccount(league));
        return next;
      }),
    [league],
  );
  return [setup, update];
}

/** A name reduced for matching: no accents, punctuation or suffixes, lower case. */
export function nameKey(name: string): string {
  return name
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z\s-]/g, '')
    .replace(/-/g, ' ')
    .split(/\s+/)
    .filter((w) => w && !['jr', 'sr', 'ii', 'iii', 'iv'].includes(w))
    .join(' ');
}

/**
 * Matches pasted lines (one player each, as any fantasy host lists them) to players. A line may
 * carry extra text such as a team or position; the longest player name it contains wins. A long
 * name a host shortens to an initial ("N. Alexander-Walker") matches the one player whose surname
 * fits and whose first name starts with that initial (#519).
 */
export function matchNames(text: string, players: { player_id: string; full_name: string | null }[]): { matched: string[]; unmatched: string[] } {
  const byKey = new Map<string, string>();
  for (const p of players) if (p.full_name) byKey.set(nameKey(p.full_name), p.player_id);
  const keys = [...byKey.keys()].sort((a, b) => b.length - a.length);
  // A long name a host shortens to an initial ("N. Alexander-Walker"): one player per alias, or none when two share it.
  const byAlias = new Map<string, string | null>();
  for (const p of players) {
    const parts = p.full_name ? nameKey(p.full_name).split(' ') : [];
    if (parts.length < 2) continue;
    const alias = `${parts[0]!.charAt(0)} ${parts.slice(1).join(' ')}`;
    byAlias.set(alias, byAlias.has(alias) ? null : p.player_id);
  }
  const aliases = [...byAlias.keys()].sort((a, b) => b.length - a.length);
  const matched: string[] = [];
  const unmatched: string[] = [];
  for (const line of text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean)) {
    const k = nameKey(line);
    const key = byKey.has(k) ? k : keys.find((candidate) => ` ${k} `.includes(` ${candidate} `));
    let id = key ? byKey.get(key) : undefined;
    if (!id) {
      const alias = byAlias.has(k) ? k : aliases.find((candidate) => ` ${k} `.includes(` ${candidate} `));
      if (alias) id = byAlias.get(alias) ?? undefined;
    }
    if (id && !matched.includes(id)) matched.push(id);
    else if (!id) unmatched.push(line);
  }
  return { matched, unmatched };
}
