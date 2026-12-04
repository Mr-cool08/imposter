const PROFILE_SETTINGS = ["joker", "extraRole", "randomMin", "randomMax", "lastGuess"];
const COMMON_SETTINGS = [
  "clueRounds", "discussionSeconds", "clueStyle", "language", "hint",
  "categories", "subcategories", "levels", "freePlay",
];
const PHASE_ACTIONS = new Map([
  ["ack_role", "roles"], ["answer", "roles"], ["clue", "clues"], ["ability", "abilities"],
  ["end_discussion", "discussion"], ["vote", "voting"], ["guess", "last_guess"],
  ["start_voting", "playing"], ["reveal_roles", "playing"],
]);
const FINISHED_PHASES = new Set(["reveal", "aborted"]);
const TABLE_PHASES = new Set(["roles", "playing", "voting"]);
const TABLE_SNAPSHOT_VERSION = 1;

export class EngineError extends Error {
  constructor(code, issues = []) {
    super(code);
    this.name = "EngineError";
    this.code = code;
    this.issues = issues;
  }
}

function isRecord(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function trim(text) {
  return text.replace(/^\p{White_Space}+|\p{White_Space}+$/gu, "");
}

function nonempty(value) {
  return typeof value === "string" && trim(value).length > 0;
}

function normalizeGuess(text) {
  return trim(text).normalize("NFC").toLowerCase().replace(/\p{White_Space}+/gu, " ");
}

function sameSetting(first, second) {
  if (Array.isArray(first) && Array.isArray(second)) {
    return first.length === second.length && first.every((value, index) => value === second[index]);
  }
  return first === second;
}

function stringList(value) {
  return Array.isArray(value) && value.every(nonempty);
}

function validQuestionPair(pair) {
  if (!isRecord(pair) || !nonempty(pair.mainQuestion) || !nonempty(pair.alternativeQuestion)
      || trim(pair.mainQuestion) === trim(pair.alternativeQuestion)) return false;
  if (pair.answerType === "player" || pair.answerType === "unbounded") {
    return !Object.hasOwn(pair, "min") && !Object.hasOwn(pair, "max");
  }
  return pair.answerType === undefined
    && Number.isSafeInteger(pair.min) && Number.isSafeInteger(pair.max) && pair.min <= pair.max;
}

function copyQuestionPair({ mainQuestion, alternativeQuestion, answerType, min, max }) {
  return answerType === undefined ? { mainQuestion, alternativeQuestion, min, max }
    : { mainQuestion, alternativeQuestion, answerType };
}

export function normalizeUnboundedAnswer(value) {
  if (typeof value !== "string") return null;
  const text = trim(value);
  if (!/^[+-]?(?:[0-9]+|[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+)$/u.test(text)) return null;

  const answer = text.replace(/[+ \u00a0\u202f]/gu, "").replace(/^(-?)0+(?=[0-9])/u, "$1");
  return answer === "-0" ? "0" : answer;
}

function normalizeAnswer(value, { answerType, min, max }, ids) {
  if (answerType === "player") return ids.includes(value) ? value : null;
  if (answerType === "unbounded") return normalizeUnboundedAnswer(value);
  return Number.isSafeInteger(value) && value >= min && value <= max ? value : null;
}

function commonSettingsValid(settings, rules) {
  return typeof settings.freePlay === "boolean"
    && rules.clueRounds.includes(settings.clueRounds)
    && rules.discussionSeconds.includes(settings.discussionSeconds)
    && rules.clueStyles.includes(settings.clueStyle)
    && rules.languages.includes(settings.language)
    && rules.hints.includes(settings.hint)
    && stringList(settings.categories)
    && stringList(settings.subcategories)
    && stringList(settings.levels)
    && settings.levels.length > 0
    && settings.levels.every(level => rules.levels.includes(level));
}

function profileSettingsValid(settings, rules) {
  return typeof settings.joker === "boolean"
    && typeof settings.lastGuess === "boolean"
    && (settings.extraRole === null || (
      typeof settings.extraRole === "string" && Object.hasOwn(rules.extras, settings.extraRole)
    ))
    && (settings.randomMin === null || Number.isInteger(settings.randomMin))
    && (settings.randomMax === null || Number.isInteger(settings.randomMax));
}

function selectContent(words, pairs, settings) {
  const categories = new Set(settings.categories);
  const subcategories = new Set(settings.subcategories);
  const levels = new Set(settings.levels);
  const needsHint = settings.hint !== "none";
  const byId = new Map();
  for (const entry of Array.isArray(words) ? words : []) {
    if (!isRecord(entry) || !nonempty(entry.id) || !nonempty(entry.category) || byId.has(entry.id)) continue;
    if (categories.size && !categories.has(entry.category)) continue;
    if (subcategories.size && !subcategories.has(entry.subcategory)) continue;
    if (!levels.has(entry.level)) continue;
    const language = isRecord(entry.languages) ? entry.languages[settings.language] : null;
    if (!isRecord(language) || !nonempty(language.word)) continue;
    const hint = needsHint && isRecord(language.hints) ? language.hints[settings.hint] : null;
    if (needsHint && !nonempty(hint)) continue;
    byId.set(entry.id, {
      id: entry.id, category: entry.category, word: language.word, hint,
      aliases: Array.isArray(language.aliases)
        ? language.aliases.filter(alias => typeof alias === "string") : [],
    });
  }

  const uniquePairs = [];
  const pairKeys = new Set();
  for (const pair of Array.isArray(pairs) ? pairs : []) {
    if (!stringList(pair) || pair.length !== 2) continue;
    const [first, second] = pair;
    if (first === second || !byId.has(first) || !byId.has(second)) continue;
    const key = JSON.stringify(first < second ? [first, second] : [second, first]);
    if (pairKeys.has(key)) continue;
    pairKeys.add(key);
    uniquePairs.push([byId.get(first), byId.get(second)]);
  }
  return { words: [...byId.values()], pairs: uniquePairs };
}

function validateProfile(settings, playerCount, content, rules, addIssue) {
  const { mode, extraRole, randomMin, randomMax, lastGuess } = settings;
  const rule = rules.modes[mode];
  const joker = Boolean(rule.forcedJoker || settings.joker);
  const extra = extraRole === null ? null : rules.extras[extraRole];
  const freePlayRandom = rule.imposters === "random" && settings.freePlay && !joker && !extra
    ? rules.freePlayRandom : null;
  const wholeCount = Number.isInteger(playerCount);
  const countOk = wholeCount && playerCount >= rule.min && playerCount <= rules.playerMax;
  if (!countOk) addIssue("player_count", mode);
  if (joker && !rule.joker) addIssue("joker_incompatible", mode);
  if (joker && wholeCount && playerCount < rules.jokerMin) addIssue("joker_players", mode);
  if (extra && !extra.modes.includes(mode)) addIssue("extra_incompatible", mode);
  if (extra && wholeCount && playerCount < extra.min) addIssue("extra_players", mode);

  let counts = [];
  if (countOk && rule.imposters === "all") {
    counts = [playerCount];
  } else if (countOk && rule.imposters === "reverse") {
    counts = [playerCount - 1];
  } else if (countOk && rule.imposters === 0) {
    counts = [0];
  } else if (countOk) {
    const numberOfAllies = extra?.team === "impostors" && !extra.replacesImposter ? 1 : 0;
    const validDistribution = count => {
      const impostorTeam = count + numberOfAllies;
      const civils = playerCount - impostorTeam - Number(joker);
      return count >= 1 && civils > impostorTeam && (!joker || civils >= rules.jokerCivilMin);
    };
    if (rule.imposters === "random") {
      const lower = freePlayRandom?.min ?? 1;
      const upper = freePlayRandom?.max === "players" ? playerCount : Math.floor((playerCount - 1) / 2);
      for (let count = lower; count <= upper; count += 1) {
        if (freePlayRandom || validDistribution(count)) counts.push(count);
      }
      if (counts.length === 0) {
        addIssue("invalid_distribution", mode);
      } else {
        const min = randomMin ?? counts[0];
        const max = randomMax ?? counts.at(-1);
        if (!counts.includes(min) || !counts.includes(max) || min > max) {
          addIssue("invalid_random_range", mode);
        }
        counts = counts.filter(count => count >= min && count <= max);
      }
    } else {
      counts = [rule.imposters];
      if (!validDistribution(rule.imposters)) addIssue("invalid_distribution", mode);
    }
  }

  if (lastGuess && !rule.lastGuess) addIssue("last_guess_incompatible", mode);
  const requiresPair = Boolean(rule.requiresPair || extra?.requiresPair);
  if (mode === "question") {
    if (!content.questionPairs.length) addIssue("no_questions", mode);
  } else {
    if (!content.words.length) addIssue("no_words", mode);
    if (requiresPair && !content.pairs.length) addIssue("no_pairs", mode);
  }
  return { settings: { ...settings, joker }, rule, extra, requiresPair, counts };
}

function prepare(settings, playerCount, words, pairs, rules) {
  const issues = [];
  const addIssue = (code, mode) => issues.push({ code, mode });
  if (!isRecord(settings)) {
    addIssue("invalid_settings", null);
    return { issues };
  }
  const selected = { ...rules.defaults, ...settings };
  const { mode } = selected;
  const modeId = typeof mode === "string" ? mode : null;
  if (modeId === null || !Object.hasOwn(rules.modes, modeId)) {
    addIssue("invalid_mode", modeId);
    return { issues };
  }
  if (!commonSettingsValid(selected, rules) || !profileSettingsValid(selected, rules)) {
    addIssue("invalid_settings", mode);
    return { issues };
  }
  const content = mode === "question" ? {
    questionPairs: Array.isArray(rules.questionPairs) ? rules.questionPairs.filter(validQuestionPair) : [],
  } : selectContent(words, pairs, selected);
  if (mode !== "chaos") {
    const profiles = [validateProfile(selected, playerCount, content, rules, addIssue)];
    return { selected, profiles, content, issues };
  }

  if (!Number.isInteger(playerCount) || playerCount < rules.modes.chaos.min || playerCount > rules.playerMax) {
    addIssue("player_count", mode);
  }
  const profiles = [];
  if (!Array.isArray(selected.chaos) || selected.chaos.length === 0) {
    addIssue("chaos_empty", mode);
  } else {
    for (const profile of selected.chaos) {
      if (!isRecord(profile)) {
        addIssue("invalid_settings", null);
        continue;
      }
      const profileMode = typeof profile.mode === "string" ? profile.mode : null;
      if (!Number.isFinite(profile.weight) || profile.weight <= 0) {
        addIssue("chaos_weight", profileMode);
      }
      if (profileMode === null || profileMode === "chaos" || profileMode === "question"
          || !Object.hasOwn(rules.modes, profileMode)) {
        addIssue("invalid_mode", profileMode);
        continue;
      }
      if (COMMON_SETTINGS.some(key => (
        Object.hasOwn(profile, key) && !sameSetting(profile[key], selected[key])
      ))) {
        addIssue("invalid_settings", profileMode);
        continue;
      }
      const effective = { ...selected, mode: profileMode, weight: profile.weight };
      for (const key of PROFILE_SETTINGS) {
        if (Object.hasOwn(profile, key)) effective[key] = profile[key];
      }
      if (!Object.hasOwn(profile, "lastGuess") && !rules.modes[profileMode].lastGuess) {
        effective.lastGuess = false;
      }
      if (!profileSettingsValid(effective, rules)) {
        addIssue("invalid_settings", profileMode);
        continue;
      }
      profiles.push(validateProfile(effective, playerCount, content, rules, addIssue));
    }
  }
  return { selected, profiles, content, issues };
}

export function profileIssues(settings, playerCount, words, pairs, rules) {
  return prepare(settings, playerCount, words, pairs, rules).issues;
}

function randomValue() {
  return globalThis.crypto.getRandomValues(new Uint32Array(1))[0] / 0x100000000;
}

function choose(values, rng) {
  return values[Math.floor(rng() * values.length)];
}

function selectQuestionPair(questionPairs, freeChoice, rng) {
  const pair = copyQuestionPair(choose(questionPairs, rng));
  const chance = freeChoice?.chance;
  const isFreeChoice = Number.isFinite(chance) && chance > 0 && chance <= 1 && rng() >= 1 - chance;
  if (!isFreeChoice) return pair;

  const { answerType, min, max } = pair;
  const prompt = answerType === "player" ? freeChoice.playerPrompt
    : answerType === "unbounded" ? freeChoice.unboundedPrompt : freeChoice.numberPrompt;
  if (!nonempty(prompt)) return pair;
  const alternativeQuestion = answerType === undefined
    ? prompt.replaceAll("{min}", String(min)).replaceAll("{max}", String(max)) : prompt;
  if (trim(alternativeQuestion) !== trim(pair.mainQuestion)) pair.alternativeQuestion = alternativeQuestion;
  return pair;
}

function shuffled(values, rng) {
  const result = [...values];
  for (let last = result.length - 1; last > 0; last -= 1) {
    const index = Math.floor(rng() * (last + 1));
    [result[index], result[last]] = [result[last], result[index]];
  }
  return result;
}

function chooseWeighted(values, weights, rng) {
  const draw = rng() * weights.reduce((sum, weight) => sum + weight, 0);
  let cumulative = 0;
  for (let index = 0; index < values.length; index += 1) {
    cumulative += weights[index];
    if (draw < cumulative) return values[index];
  }
  return values.at(-1);
}

function chooseProfile(profiles, rng) {
  let maxWeight = 0;
  for (const { settings } of profiles) maxWeight = Math.max(maxWeight, settings.weight);
  const weights = profiles.map(({ settings, countFraction = 1 }) => settings.weight / maxWeight * countFraction);
  return chooseWeighted(profiles, weights, rng);
}

function effectiveMode(mode, count, playerCount, rules) {
  if (mode !== "random") return mode;
  const specials = rules.freePlayRandom.specialCounts;
  if (count === 0) return specials.zero;
  if (count === playerCount - 1) return specials.allButOne;
  if (count === playerCount) return specials.all;
  return mode;
}

function selectWords(content, requiresPair, used, rng) {
  const recent = new Map(used.map((id, index) => [id, index]));
  const candidates = requiresPair ? content.pairs : content.words.map(word => [word]);
  let bestRank = [Infinity, Infinity, Infinity];
  let best = [];
  for (const candidate of candidates) {
    const first = recent.get(candidate[0].id) ?? -1;
    const second = requiresPair ? recent.get(candidate[1].id) ?? -1 : -1;
    const rank = [Number(first >= 0) + Number(second >= 0), Math.max(first, second), Math.min(first, second)];
    const difference = rank[0] - bestRank[0] || rank[1] - bestRank[1] || rank[2] - bestRank[2];
    if (difference < 0) {
      bestRank = rank;
      best = [candidate];
    } else if (difference === 0) {
      best.push(candidate);
    }
  }
  const chosen = choose(best, rng);
  const [word, pairedWord = null] = requiresPair && rng() >= 0.5 ? [...chosen].reverse() : chosen;
  return { word, pairedWord, reused: bestRank[0] > 0 };
}

function assignRoles(ids, profile, count, rng, previousRoles) {
  const { mode, joker, extraRole } = profile.settings;
  const assignments = new Map(ids.map(id => [id, "civil"]));
  const dealt = shuffled(ids, rng);
  if (mode === "undercover") {
    assignments.set(dealt[0], "undercover");
  } else {
    const imposters = mode === "reverse" ? dealt.slice(1) : dealt.slice(0, count);
    for (const id of imposters) assignments.set(id, "imposter");
    if (profile.extra?.replacesImposter) assignments.set(imposters[0], extraRole);
    if (joker) assignments.set(dealt[count], "joker");
    if (profile.extra && !profile.extra.replacesImposter) {
      assignments.set(dealt[count + Number(joker)], extraRole);
    }
  }
  if (previousRoles && ids.every(id => assignments.get(id) === previousRoles[id])) {
    const first = dealt[0];
    const firstRole = assignments.get(first);
    const alternatives = dealt.filter(id => assignments.get(id) !== firstRole);
    if (alternatives.length) {
      const other = choose(alternatives, rng);
      assignments.set(first, assignments.get(other));
      assignments.set(other, firstRole);
    }
  }
  const actual = dealt.filter(id => {
    const role = assignments.get(id);
    return role === "imposter" || (profile.extra?.replacesImposter && role === extraRole);
  });
  const accomplicePartner = extraRole === "accomplice" ? choose(actual, rng) : null;
  return { assignments, actual: new Set(actual), accomplicePartner };
}

function newId(rng) {
  const parts = Array.from({ length: 4 }, () => Math.floor(rng() * 0x100000000).toString(16).padStart(8, "0"));
  return `round-${parts.join("")}`;
}

function checkedPlayers(players, rules) {
  if (!Array.isArray(players)) throw new EngineError("invalid_players");
  const ids = new Set();
  return players.map(player => {
    if (!isRecord(player) || !nonempty(player.id) || ids.has(player.id)
        || rules.groupOptions.includes(player.id) || !nonempty(player.name)) {
      throw new EngineError("invalid_players");
    }
    ids.add(player.id);
    return { id: player.id, name: player.name };
  });
}

export function createRound(players, settings, words, pairs, rules, { rng, used, now, flow, previousRoles } = {}) {
  const roster = checkedPlayers(players, rules);
  const { selected, profiles, content, issues } = prepare(settings, roster.length, words, pairs, rules);
  if (issues.length) throw new EngineError(issues[0].code, issues);
  instant(now);
  if (flow !== undefined && flow !== "table") throw new EngineError("invalid_data");
  if (selected.mode === "question" && flow !== "table") throw new EngineError("invalid_mode");
  const random = rng ?? randomValue;
  const chaos = selected.mode === "chaos";
  const ids = roster.map(({ id }) => id);
  const priorAssignments = isRecord(previousRoles) && Object.keys(previousRoles).length === ids.length
    && ids.every(id => Object.hasOwn(previousRoles, id)) ? previousRoles : null;
  let drawn = chaos ? chooseProfile(profiles, random) : profiles[0];
  let count = drawn.rule.imposters === "random" ? choose(drawn.counts, random) : drawn.counts[0];
  let mode = effectiveMode(drawn.settings.mode, count, roster.length, rules);
  if (priorAssignments && (mode === "all" || mode === "none")) {
    const repeatedRole = mode === "all" ? "imposter" : "civil";
    if (ids.every(id => priorAssignments[id] === repeatedRole)) {
      const alternatives = profiles.flatMap(profile => {
        const counts = profile.counts.filter(count => effectiveMode(profile.settings.mode, count, ids.length, rules) !== mode);
        return counts.length ? [{ ...profile, counts, countFraction: counts.length / profile.counts.length }] : [];
      });
      if (alternatives.length) {
        drawn = chaos ? chooseProfile(alternatives, random) : alternatives[0];
        count = drawn.rule.imposters === "random" ? choose(drawn.counts, random) : drawn.counts[0];
        mode = effectiveMode(drawn.settings.mode, count, ids.length, rules);
      }
    }
  }
  const effectiveRule = rules.modes[mode];
  const profile = {
    ...drawn, rule: effectiveRule,
    settings: { ...drawn.settings, mode, lastGuess: drawn.settings.lastGuess && Boolean(effectiveRule.lastGuess) },
  };
  const chosen = mode === "question"
    ? { questionPair: selectQuestionPair(content.questionPairs, rules.questionFreeChoice, random) }
    : selectWords(content, profile.requiresPair, used ?? [], random);
  const roles = assignRoles(ids, profile, count, random, priorAssignments);
  const order = shuffled(ids, random);
  const id = newId(random);
  let groupOptions = effectiveRule.groupOption ? [effectiveRule.groupOption] : [];
  let neutralGuess = false;
  if (chaos || (selected.mode === "random" && selected.freePlay)) {
    const possible = profiles.flatMap(({ settings, counts }) => counts.map(count => ({
      rule: rules.modes[effectiveMode(settings.mode, count, roster.length, rules)],
      lastGuess: settings.lastGuess,
    })));
    groupOptions = possible.some(({ rule }) => rule.groupOption) ? rules.groupOptions : [];
    neutralGuess = possible.some(({ rule, lastGuess }) => lastGuess && rule.lastGuess);
  }
  return new Round({
    id, roster, ids, selected, profile, chosen, roles, order, rules, groupOptions, neutralGuess,
    table: flow === "table", random,
  });
}

function uniqueMembers(values, allowed) {
  return Array.isArray(values) && new Set(values).size === values.length
    && values.every(value => allowed.includes(value));
}

function validStoredWord(word) {
  return isRecord(word) && [word.id, word.category, word.word].every(nonempty)
    && (word.hint === null || nonempty(word.hint));
}

function validStoredAnswers(answers, ids, phase, pair) {
  if (!Array.isArray(answers) || (phase === "roles" ? answers.length >= ids.length : answers.length !== ids.length)) {
    return false;
  }
  for (const [index, entry] of answers.entries()) {
    if (!Array.isArray(entry) || entry.length !== 2 || entry[0] !== ids[index]) return false;
    const stored = entry[1];
    if (stored === null || normalizeAnswer(stored, pair, ids) !== stored) return false;
  }
  return true;
}

export function restoreTableRound(snapshot) {
  if (!isRecord(snapshot) || snapshot.version !== TABLE_SNAPSHOT_VERSION) {
    throw new EngineError("invalid_data");
  }
  const { id, players, selected, mode, chosen, roles, order, rules, groupOptions, progress } = snapshot;
  const questionRound = mode === "question";
  if (!nonempty(id) || !isRecord(selected) || !isRecord(rules) || !isRecord(rules.modes)
      || !isRecord(rules.extras) || !stringList(rules.groupOptions) || !Number.isInteger(rules.playerMax)
      || !Number.isInteger(rules.teamPoints) || !Number.isInteger(rules.jokerPoints)
      || !nonempty(selected.mode) || !Object.hasOwn(rules.modes, selected.mode) || !isRecord(rules.modes[selected.mode])
      || !nonempty(mode) || !Object.hasOwn(rules.modes, mode) || !isRecord(rules.modes[mode])
      || !nonempty(selected.clueStyle) || !Number.isInteger(selected.clueRounds)
      || !Number.isInteger(selected.discussionSeconds)
      || questionRound !== (selected.mode === "question")
      || !uniqueMembers(groupOptions, rules.groupOptions)
      || (rules.modes[mode].groupOption && !groupOptions.includes(rules.modes[mode].groupOption))) {
    throw new EngineError("invalid_data");
  }

  const roster = checkedPlayers(players, rules);
  const ids = roster.map(({ id }) => id);
  if (!Number.isInteger(rules.modes[mode].min) || ids.length === 0
      || ids.length < rules.modes[mode].min || ids.length > rules.playerMax
      || !uniqueMembers(order, ids) || order.length !== ids.length
      || !isRecord(roles) || !isRecord(roles.assignments) || Object.keys(roles.assignments).length !== ids.length) {
    throw new EngineError("invalid_data");
  }
  const allowedRoles = ["civil", "imposter", "undercover", "joker", ...Object.keys(rules.extras)];
  if (!ids.every(id => Object.hasOwn(roles.assignments, id) && allowedRoles.includes(roles.assignments[id]))) {
    throw new EngineError("invalid_data");
  }
  const assignments = new Map(ids.map(id => [id, roles.assignments[id]]));
  const imposters = ids.filter(id => {
    const role = assignments.get(id);
    return role === "imposter" || rules.extras[role]?.replacesImposter;
  });
  const dealtRoles = [...assignments.values()];
  const needsPair = mode === "undercover" || dealtRoles.includes("undercover") || dealtRoles.includes("spy");
  const hasAccomplice = dealtRoles.includes("accomplice");
  if (!uniqueMembers(roles.actual, imposters) || roles.actual.length !== imposters.length
      || (hasAccomplice ? !imposters.includes(roles.accomplicePartner) : roles.accomplicePartner !== null)
      || !isRecord(chosen)) {
    throw new EngineError("invalid_data");
  }
  if (questionRound) {
    if (!validQuestionPair(chosen.questionPair) || imposters.length !== 1 || groupOptions.length
        || dealtRoles.some(role => role !== "civil" && role !== "imposter")) {
      throw new EngineError("invalid_data");
    }
  } else if (!validStoredWord(chosen.word) || typeof chosen.reused !== "boolean"
      || (chosen.pairedWord === null ? needsPair : !validStoredWord(chosen.pairedWord) || chosen.pairedWord.id === chosen.word.id)) {
    throw new EngineError("invalid_data");
  }

  if (!isRecord(progress) || !TABLE_PHASES.has(progress.phase) || typeof progress.paused !== "boolean"
      || !uniqueMembers(progress.roleReady, ids) || !uniqueMembers(progress.voted, ids)) {
    throw new EngineError("invalid_data");
  }
  const { phase, roleReady, firstClueGiverId, voted, voteTotals, answers } = progress;
  let ready;
  if (questionRound) {
    ready = firstClueGiverId === null && roleReady.length === 0 && validStoredAnswers(answers, ids, phase, chosen.questionPair);
  } else {
    ready = phase === "roles" ? firstClueGiverId === null && roleReady.length < ids.length
      : ids.includes(firstClueGiverId) && roleReady.length === ids.length;
  }
  const targets = phase === "voting" ? [...ids, ...groupOptions] : [];
  if (!ready || voted.length >= ids.length || (phase !== "voting" && voted.length > 0)
      || !Array.isArray(voteTotals) || voteTotals.length !== targets.length
      || !voteTotals.every(total => Number.isInteger(total) && total >= 0)
      || voteTotals.reduce((sum, total) => sum + total, 0) !== voted.length) {
    throw new EngineError("invalid_data");
  }

  return new Round({
    id, roster, ids, selected, profile: { settings: { mode } }, order, rules, groupOptions,
    chosen: questionRound ? { questionPair: copyQuestionPair(chosen.questionPair) } : chosen,
    roles: { assignments, actual: new Set(roles.actual), accomplicePartner: roles.accomplicePartner },
    table: true, random: randomValue,
  }, {
    ...progress,
    answers: questionRound ? answers : [],
    voteTotals: targets.map((target, index) => [target, voteTotals[index]]),
  });
}

function instant(now) {
  if (now == null) return Date.now();
  if (!Number.isInteger(now)) throw new EngineError("invalid_data");
  return now;
}

function actionText(value, limit) {
  if (typeof value !== "string") throw new EngineError("invalid_text");
  const text = trim(value);
  if (!text || [...text].length > limit) throw new EngineError("invalid_text");
  return text;
}

class Round {
  #round;
  #phase = "roles";
  #roleReady = new Set();
  #answers = new Map();
  #firstClueGiverId = null;
  #abilityReady = new Set();
  #votes = new Map();
  #voteTotals = new Map();
  #investigations = new Map();
  #protection = null;
  #clueIndex = 0;
  #clues = [];
  #paused = false;
  #deadline = null;
  #remainingMs = null;
  #verdict = null;
  #guessPlayer = null;
  #guess = null;
  #result = null;

  constructor(round, progress) {
    this.#round = round;
    if (progress) {
      this.#phase = progress.phase;
      this.#paused = progress.paused;
      this.#roleReady = new Set(progress.roleReady);
      this.#answers = new Map(progress.answers);
      this.#firstClueGiverId = progress.firstClueGiverId;
      this.#votes = new Map(progress.voted.map(id => [id, null]));
      this.#voteTotals = new Map(progress.voteTotals);
    }
  }

  get phase() {
    return this.#phase;
  }

  roleAssignments() {
    return Object.fromEntries(this.#round.roles.assignments);
  }

  snapshotTableRound() {
    const { id, roster, selected, profile, chosen, roles, order, rules, groupOptions, table } = this.#round;
    if (!table || !TABLE_PHASES.has(this.#phase)) throw new EngineError("invalid_data");
    // The table flow skips timed phases and role abilities.
    return structuredClone({
      version: TABLE_SNAPSHOT_VERSION, id, players: roster, mode: profile.settings.mode,
      selected: {
        mode: selected.mode, clueStyle: selected.clueStyle,
        clueRounds: selected.clueRounds, discussionSeconds: selected.discussionSeconds,
      },
      chosen, order, groupOptions,
      rules: {
        playerMax: rules.playerMax, modes: rules.modes, extras: rules.extras,
        groupOptions: rules.groupOptions, teamPoints: rules.teamPoints, jokerPoints: rules.jokerPoints,
      },
      roles: {
        assignments: this.roleAssignments(), actual: [...roles.actual],
        accomplicePartner: roles.accomplicePartner,
      },
      progress: {
        phase: this.#phase, paused: this.#paused, roleReady: [...this.#roleReady],
        firstClueGiverId: this.#firstClueGiverId, voted: [...this.#votes.keys()], voteTotals: [...this.#voteTotals.values()],
        ...(profile.settings.mode === "question" ? { answers: [...this.#answers] } : {}),
      },
    });
  }

  liveStatus() {
    const { roster, profile, selected, chosen, table } = this.#round;
    if (!table || !TABLE_PHASES.has(this.#phase)) return null;
    const mode = profile.settings.mode;
    const questionPair = mode === "question" ? chosen.questionPair : null;
    return {
      phase: this.#phase === "voting" ? "playing" : this.#phase,
      mode,
      selectedMode: selected.mode,
      word: chosen.word?.word ?? null,
      pairedWord: chosen.pairedWord?.word ?? null,
      ...(questionPair ? { question: questionPair.mainQuestion, alternativeQuestion: questionPair.alternativeQuestion } : {}),
      ...(questionPair?.answerType === "unbounded" ? { answerType: questionPair.answerType } : {}),
      players: roster.map(({ id, name }) => {
        const role = this.#role(id);
        if (questionPair) {
          const answer = this.#questionAnswer(id);
          return answer === undefined ? { name, role } : { name, role, answer };
        }
        const { role: cardRole, word, hint, partners } = this.#card(id, role);
        const partnerNames = roster.filter((player) => partners.includes(player.id)).map((player) => player.name);
        return { name, role, card: { role: cardRole, word, hint, partners: partnerNames } };
      }),
    };
  }

  localGuessNominee() {
    if (this.#phase !== "last_guess") return null;
    const { voteWinner } = this.#verdict;
    const { roles, order } = this.#round;
    return roles.assignments.has(voteWinner) ? voteWinner : order[0];
  }

  publicState() {
    const { id, selected, roster, order, table, chosen } = this.#round;
    const { mode, clueStyle, clueRounds, discussionSeconds } = selected;
    const phase = this.#phase;
    const questionRound = mode === "question";
    const collecting = questionRound && phase === "roles";
    let question = null;
    if (questionRound && this.#answers.size === roster.length) {
      const { mainQuestion, answerType } = chosen.questionPair;
      question = {
        text: mainQuestion,
        ...(answerType === undefined ? {} : { answerType }),
        answers: roster.map(({ id: playerId, name }) => ({ playerId, name, value: this.#questionAnswer(playerId) })),
      };
    }
    const completed = {
      roles: questionRound ? this.#answers.size : this.#roleReady.size,
      abilities: this.#abilityReady.size,
      voting: this.#votes.size,
    };
    return {
      id, mode, phase, players: roster.map(player => ({ ...player })), order: [...order],
      clueStyle, clueRounds, discussionSeconds,
      clueRound: phase === "clues" ? Math.floor(this.#clueIndex / order.length) + 1 : null,
      currentPlayerId: collecting ? roster[this.#answers.size].id
        : phase === "clues" ? order[this.#clueIndex % order.length] : null,
      ...(questionRound ? { question } : {}),
      ...(table ? { firstClueGiverId: this.#firstClueGiverId } : {}),
      clues: this.#clues.map(clue => ({ ...clue })), completed: completed[phase] ?? 0,
      options: phase === "voting" ? [...this.#voteTotals.keys()] : [],
      paused: this.#paused, deadline: this.#deadline, remainingMs: this.#remainingMs,
      result: this.#result === null ? null : structuredClone(this.#result),
    };
  }

  privateState(playerId) {
    const role = this.#role(playerId);
    const { chosen, ids, profile, roster, table } = this.#round;
    const questionRound = profile.settings.mode === "question";
    const active = !FINISHED_PHASES.has(this.#phase);
    const cardAvailable = !questionRound && (table ? this.#phase === "roles" : active);
    let question = null;
    if (questionRound && this.#phase === "roles" && ids[this.#answers.size] === playerId) {
      const { mainQuestion, alternativeQuestion, answerType, min, max } = chosen.questionPair;
      const text = role === "imposter" ? alternativeQuestion : mainQuestion;
      question = answerType === "player"
        ? { text, answerType, options: roster.map(player => ({ ...player })) }
        : answerType === "unbounded" ? { text, answerType } : { text, min, max };
    }
    const result = active ? this.#investigations.get(playerId) : null;
    return {
      playerId, card: cardAvailable ? this.#card(playerId, role) : null,
      ...(questionRound ? { question } : {}),
      roleReady: this.#roleReady.has(playerId), abilityReady: this.#abilityReady.has(playerId),
      voted: this.#votes.has(playerId),
      ability: this.#phase === "abilities" && (role === "guardian" || role === "detective") ? role : null,
      investigation: result ? { ...result } : null,
      canGuess: this.#phase === "last_guess" && this.#guessPlayer === playerId && this.#guess === null,
    };
  }

  #questionAnswer(playerId) {
    const answer = this.#answers.get(playerId);
    if (answer === undefined || this.#round.chosen.questionPair.answerType !== "player") return answer;
    return this.#round.roster.find(({ id }) => id === answer).name;
  }

  #role(playerId) {
    const role = this.#round.roles.assignments.get(playerId);
    if (role === undefined) throw new EngineError("unknown_player");
    return role;
  }

  #card(playerId, role) {
    const { selected, profile, chosen, roles } = this.#round;
    const mode = profile.settings.mode;
    const card = { role, word: null, hint: null, partners: [] };
    if (mode === "undercover" || (selected.mode === "chaos" && role === "civil")) card.role = null;
    if (role === "imposter" || role === "accomplice") {
      card.hint = chosen.word.hint;
      if (role === "imposter" && mode === "alliance") {
        card.partners = [...roles.actual].filter(id => id !== playerId);
      } else if (role === "accomplice") {
        card.partners = [roles.accomplicePartner];
      }
    } else {
      card.word = (role === "undercover" || role === "spy" ? chosen.pairedWord : chosen.word).word;
    }
    return card;
  }

  act(playerId, action, data, now) {
    const role = this.#role(playerId);
    if (action !== "abort" && !PHASE_ACTIONS.has(action)) throw new EngineError("unknown_action");
    if (data != null && !isRecord(data)) throw new EngineError("invalid_data");
    data ??= {};
    now = instant(now);
    this.tick(now);
    if (FINISHED_PHASES.has(this.#phase)) throw new EngineError("wrong_phase");
    if (action === "abort") {
      this.#finish("aborted");
      return true;
    }
    if (this.#paused) throw new EngineError("paused");
    if (PHASE_ACTIONS.get(action) !== this.#phase) throw new EngineError("wrong_phase");

    switch (action) {
      case "ack_role":
        if (this.#round.profile.settings.mode === "question") throw new EngineError("wrong_phase");
        if (this.#roleReady.has(playerId)) throw new EngineError("already_done");
        if (this.#roleReady.size === this.#round.ids.length - 1) {
          const { ids, roles, random, table } = this.#round;
          if (table) {
            const weights = ids.map(id => {
              if (roles.actual.has(id)) return 0.5;
              return roles.assignments.get(id) === "civil" ? 1 : 0.9;
            });
            this.#firstClueGiverId = chooseWeighted(ids, weights, random);
          }
          this.#phase = table ? "playing" : "clues";
        }
        this.#roleReady.add(playerId);
        break;
      case "answer":
        if (this.#round.profile.settings.mode !== "question") throw new EngineError("wrong_phase");
        this.#answer(playerId, data.value);
        break;
      case "clue":
        this.#clue(playerId, data.text, now);
        break;
      case "ability":
        this.#ability(playerId, role, data.targetId ?? null, now);
        break;
      case "end_discussion":
      case "start_voting":
        this.#startVoting();
        break;
      case "vote":
        this.#vote(playerId, data.targetId, now);
        break;
      case "guess":
        this.#submitGuess(playerId, data.text ?? null);
        break;
      case "reveal_roles":
        this.#revealTable();
        break;
    }
    return true;
  }

  tick(now) {
    now = instant(now);
    if (this.#paused || this.#deadline === null || now < this.#deadline) return false;
    if (this.#phase === "discussion") {
      this.#startVoting();
    } else if (this.#phase === "last_guess") {
      if (this.#guessPlayer !== null && this.#guess === null) {
        this.#guess = { playerId: this.#guessPlayer, text: null, correct: false };
      }
      this.#reveal();
    }
    return true;
  }

  pause(now) {
    now = instant(now);
    if (this.#paused || FINISHED_PHASES.has(this.#phase)) return false;
    const changed = this.tick(now);
    if (FINISHED_PHASES.has(this.#phase)) return changed;
    this.#paused = true;
    this.#remainingMs = this.#deadline === null ? null : this.#deadline - now;
    this.#deadline = null;
    return true;
  }

  resume(now) {
    now = instant(now);
    if (!this.#paused) return false;
    this.#paused = false;
    this.#deadline = this.#remainingMs === null ? null : now + this.#remainingMs;
    this.#remainingMs = null;
    return true;
  }

  #clue(playerId, text, now) {
    const { order, selected, profile, rules } = this.#round;
    if (order[this.#clueIndex % order.length] !== playerId) throw new EngineError("not_your_turn");
    if (selected.clueStyle === "text") {
      this.#clues.push({
        playerId, round: Math.floor(this.#clueIndex / order.length) + 1,
        text: actionText(text, rules.clueMaxLength),
      });
    }
    this.#clueIndex += 1;
    if (this.#clueIndex === order.length * selected.clueRounds) {
      if (selected.mode === "chaos" || profile.extra?.ability) this.#phase = "abilities";
      else this.#startDiscussion(now);
    }
  }

  #ability(playerId, role, target, now) {
    if (this.#abilityReady.has(playerId)) throw new EngineError("already_done");
    if (target !== null) {
      const targetRole = this.#round.roles.assignments.get(target);
      if (target === playerId || !targetRole || (role !== "detective" && role !== "guardian")) {
        throw new EngineError("invalid_target");
      }
      if (role === "guardian") this.#protection = target;
      else this.#investigations.set(playerId, { playerId: target, impostorTeam: this.#isImpostor(targetRole) });
    }
    this.#abilityReady.add(playerId);
    if (this.#abilityReady.size === this.#round.ids.length) this.#startDiscussion(now);
  }

  #isImpostor(role) {
    return role === "imposter" || this.#round.rules.extras[role]?.team === "impostors";
  }

  #answer(playerId, value) {
    const { ids, chosen } = this.#round;
    if (this.#answers.has(playerId)) throw new EngineError("already_done");
    if (ids[this.#answers.size] !== playerId) throw new EngineError("not_your_turn");
    const answer = normalizeAnswer(value, chosen.questionPair, ids);
    if (answer === null) throw new EngineError("invalid_answer");
    this.#answers.set(playerId, answer);
    if (this.#answers.size === ids.length) this.#phase = "playing";
  }

  #startDiscussion(now) {
    this.#phase = "discussion";
    const seconds = this.#round.selected.discussionSeconds;
    this.#deadline = seconds === 0 ? null : now + seconds * 1000;
  }

  #startVoting() {
    const { ids, groupOptions } = this.#round;
    // Keep the tally in ballot option order before any votes are cast.
    for (const target of [...ids, ...groupOptions]) this.#voteTotals.set(target, 0);
    this.#phase = "voting";
    this.#deadline = null;
  }

  #vote(playerId, target, now) {
    const { ids, table } = this.#round;
    if (this.#votes.has(playerId)) throw new EngineError("already_done");
    if (target === playerId || !this.#voteTotals.has(target)) {
      throw new EngineError("invalid_target");
    }
    // Table rounds retain only confirmation status for individual players.
    this.#votes.set(playerId, table ? null : target);
    this.#voteTotals.set(target, this.#voteTotals.get(target) + 1);
    if (this.#votes.size === ids.length) this.#closeVoting(now);
  }

  #closeVoting(now) {
    const maxVotes = Math.max(...this.#voteTotals.values());
    const leaders = [...this.#voteTotals].filter(([, total]) => total === maxVotes);
    const voteWinner = leaders.length === 1 ? leaders[0][0] : null;
    const { profile, roles, rules, neutralGuess, table } = this.#round;
    const protectedPlayer = voteWinner === this.#protection ? this.#protection : null;
    const eliminated = roles.assignments.has(voteWinner) && protectedPlayer === null ? voteWinner : null;
    const [winnerTeam, reason] = this.#voteOutcome(voteWinner, eliminated, profile.settings.mode);
    this.#verdict = { voteWinner, eliminated, protected: protectedPlayer, winnerTeam, reason };
    if (table) {
      this.#reveal();
      return;
    }
    if (profile.settings.lastGuess && roles.actual.has(eliminated)) this.#guessPlayer = eliminated;
    if (this.#guessPlayer !== null || neutralGuess) {
      this.#phase = "last_guess";
      this.#deadline = now + rules.guessSeconds * 1000;
    } else {
      this.#reveal();
    }
  }

  #voteOutcome(voteWinner, eliminated, mode) {
    const { roles } = this.#round;
    const role = roles.assignments.get(eliminated);
    if (role === "joker") return ["joker", "joker_eliminated"];
    switch (mode) {
      case "all":
      case "none":
        return voteWinner === this.#round.rules.modes[mode].groupOption
          ? ["all", `${mode}_correct`]
          : ["none", `${mode}_missed`];
      case "reverse":
        return role === "civil" ? ["impostors", "reverse_civil_eliminated"] : ["civils", "reverse_civil_survived"];
      case "undercover":
        return role === "undercover" ? ["civils", "undercover_eliminated"] : ["impostors", "undercover_survived"];
      default:
        return roles.actual.has(eliminated) ? ["civils", "imposter_eliminated"] : ["impostors", "imposter_survived"];
    }
  }

  #submitGuess(playerId, input) {
    if (playerId !== this.#guessPlayer) throw new EngineError("not_your_turn");
    if (this.#guess !== null) throw new EngineError("already_done");
    const { chosen, rules, neutralGuess } = this.#round;
    const text = input === null ? null : actionText(input, rules.guessMaxLength);
    const possible = [chosen.word.word, ...chosen.word.aliases];
    const key = text === null ? null : normalizeGuess(text);
    const correct = key !== null && possible.some(alias => normalizeGuess(alias) === key);
    this.#guess = { playerId, text, correct };
    if (!neutralGuess) this.#reveal();
  }

  #finish(phase) {
    this.#phase = phase;
    this.#paused = false;
    this.#deadline = null;
    this.#remainingMs = null;
  }

  #revealDetails() {
    const { id, selected, profile, chosen, roles, table } = this.#round;
    const mode = profile.settings.mode;
    const assignments = this.roleAssignments();
    if (mode === "question") {
      return {
        id, mode, selectedMode: selected.mode, roles: assignments,
        alternativeQuestion: chosen.questionPair.alternativeQuestion,
        imposterId: roles.actual.values().next().value,
      };
    }
    const details = {
      id, mode, selectedMode: selected.mode, wordId: chosen.word.id,
      word: chosen.word.word, pairedWordId: chosen.pairedWord?.id ?? null,
      pairedWord: chosen.pairedWord?.word ?? null, category: chosen.word.category,
      reused: chosen.reused, roles: assignments,
    };
    if (table) {
      details.cardContents = Object.fromEntries(Array.from(roles.assignments, ([playerId, role]) => {
        const { word, hint } = this.#card(playerId, role);
        return [playerId, { word, hint }];
      }));
    }
    return details;
  }

  #revealTable() {
    this.#result = {
      ...this.#revealDetails(), votes: {}, voteWinner: null, eliminated: null, protected: null,
      winners: [], winnerTeam: null, reason: "roles_revealed", guess: null, points: {},
    };
    this.#finish("reveal");
  }

  #reveal() {
    const { ids, roles, rules, table } = this.#round;
    const { voteWinner, eliminated, protected: protectedPlayer } = this.#verdict;
    let { winnerTeam, reason } = this.#verdict;
    if (this.#guess !== null) {
      if (this.#guess.correct) {
        winnerTeam = "impostors";
        reason = "guess_correct";
      } else {
        reason = this.#guess.text === null ? "guess_timeout" : "guess_wrong";
      }
    }

    const winners = ids.filter(playerId => {
      const role = roles.assignments.get(playerId);
      const isImpostor = this.#isImpostor(role) || role === "undercover";
      switch (winnerTeam) {
        case "all": return true;
        case "joker": return role === "joker";
        case "impostors": return isImpostor;
        case "civils": return !isImpostor && role !== "joker";
        default: return false;
      }
    });
    const winnersSet = new Set(winners);
    const winnerPoints = winnerTeam === "joker" ? rules.jokerPoints : rules.teamPoints;
    this.#result = {
      ...this.#revealDetails(),
      votes: table ? {} : Object.fromEntries(ids.map(playerId => [playerId, this.#votes.get(playerId)])),
      voteWinner, eliminated, protected: protectedPlayer, winners, winnerTeam, reason, guess: this.#guess,
      points: Object.fromEntries(ids.map(playerId => [playerId, winnersSet.has(playerId) ? winnerPoints : 0])),
    };
    if (table) {
      this.#result.voteTotals = Object.fromEntries([...this.#voteTotals].filter(([, total]) => total > 0));
    }
    this.#finish("reveal");
  }
}
