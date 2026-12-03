import { loadContent, loadManifest } from "./content.mjs";
import { profileIssues } from "./engine.mjs";
import { getCustomContent } from "./extras.mjs";

const chaosModes = ["classic", "random", "joker", "undercover", "alliance"];
const modes = [...chaosModes, "question", "chaos"];
const retiredRandomModes = ["none", "reverse", "all"];
const extraRoles = ["spy", "accomplice", "double_agent"];
const levels = ["familiar", "intermediate", "expert"];
const hintOptions = ["easy", "normal", "hard", "none"];
const extraModes = ["classic", "random", "alliance"];
const categoryGroups = {
    entertainment: ["games", "minecraft", "fortnite", "clash-royale", "film-tv", "music"],
    everyday: ["everyday", "home-school-clothes", "food", "occupations"],
    technology: ["technology", "el", "vehicles"],
    outdoors: ["nature", "animals", "sports", "travel"],
};
const categoryIcons = {
    minecraft: "⬢", fortnite: "☂", "clash-royale": "♜", games: "✦", everyday: "▦", technology: "⌘", el: "⚡",
    food: "◒", animals: "❉", nature: "✿", sports: "◉", vehicles: "➤", "film-tv": "▣",
    music: "♫", travel: "✧", occupations: "⚒", "home-school-clothes": "⌂",
};

export const DEFAULT_SETTINGS = Object.freeze({
    freePlay: true,
    mode: "classic",
    joker: false,
    extraRole: null,
    randomMin: null,
    randomMax: null,
    language: "sv",
    hint: "normal",
    subcategories: Object.freeze([]),
    levels: Object.freeze(["familiar"]),
    chaos: Object.freeze([]),
    disabledChaosModes: Object.freeze([]),
});

function activeChaosProfiles(settings) {
    return settings.chaos.filter((profile) => !settings.disabledChaosModes.includes(profile.mode));
}

function profileUsesHints({ mode, extraRole, randomMax }) {
    if (["undercover", "none", "question"].includes(mode)) return false;
    if (mode === "random") return randomMax !== 0 && (extraRole !== "spy" || randomMax !== 1);
    return mode !== "classic" || extraRole !== "spy";
}

function usesHints(settings) {
    return settings.mode === "chaos" ? activeChaosProfiles(settings).some(profileUsesHints) : profileUsesHints(settings);
}

export function getRoundSettings(settings) {
    const round = settings.mode === "chaos" ? { ...settings, chaos: activeChaosProfiles(settings) } : settings;
    return usesHints(settings) ? round : { ...round, hint: "none" };
}

const profileDefaults = { joker: false, extraRole: null, randomMin: null, randomMax: null };

function newProfile(mode) {
    return { mode, ...profileDefaults, weight: 1 };
}

function choose(value, allowed, fallback) {
    return allowed.includes(value) ? value : fallback;
}

function chosenIds(value, fallback) {
    return Array.isArray(value) ? [...new Set(value.filter((id) => typeof id === "string"))] : fallback;
}

function resolveRandomPreset(settings, count) {
    if (!settings.randomPreset) return settings;
    const offset = settings.randomPreset === "reverse" ? 1 : 0;
    const fixed = settings.randomPreset === "none" ? 0 : Math.max(0, count - offset);
    return { ...settings, randomMin: fixed, randomMax: fixed };
}

function readMode(mode) {
    return retiredRandomModes.includes(mode) ? "random" : mode;
}

function readModifiers(settings, count, fallback = profileDefaults) {
    const { joker = fallback.joker, extraRole = fallback.extraRole, randomMin = fallback.randomMin, randomMax = fallback.randomMax } = settings;
    if (retiredRandomModes.includes(settings.mode)) {
        return resolveRandomPreset({ ...profileDefaults, randomPreset: settings.mode }, count);
    }
    const modifiers = { joker, extraRole: choose(extraRole, extraRoles, null), randomMin, randomMax };
    if (settings.mode === "random" && retiredRandomModes.includes(settings.randomPreset)) {
        return resolveRandomPreset({ ...modifiers, randomPreset: settings.randomPreset }, count);
    }
    return modifiers;
}

function readSettings(settings, count) {
    const modifiers = readModifiers(settings, count);
    const mode = choose(readMode(settings.mode), modes, DEFAULT_SETTINGS.mode);
    const profiles = Array.isArray(settings.chaos)
        ? settings.chaos.filter((profile) => profile && typeof profile === "object")
        : [];
    const disabledChaosModes = chosenIds(settings.disabledChaosModes, []);
    const activeProfiles = profiles.filter((profile) => !disabledChaosModes.includes(readMode(profile.mode)));
    // Replace a Blind-only pool without reactivating any previously disabled Classic profiles.
    const migrateBlindPool = mode === "chaos" && activeProfiles.length > 0 && activeProfiles.every(({ mode }) => mode === "blind");
    const chaos = profiles.filter((profile) => profile.mode !== (migrateBlindPool ? "classic" : "blind"));
    const value = {
        freePlay: true,
        mode,
        ...modifiers,
        language: DEFAULT_SETTINGS.language,
        hint: settings.mode === "blind" || migrateBlindPool ? "none" : choose(settings.hint, hintOptions, DEFAULT_SETTINGS.hint),
        subcategories: chosenIds(settings.subcategories, []),
        levels: chosenIds(settings.levels, DEFAULT_SETTINGS.levels).filter((level) => levels.includes(level)),
        chaos: chaos.map((profile) => ({
            mode: profile.mode === "blind" ? "classic" : readMode(profile.mode),
            ...readModifiers(profile, count, mode === "chaos" ? modifiers : profileDefaults),
            weight: profile.weight,
        })),
        disabledChaosModes: disabledChaosModes.filter((id) => chaosModes.includes(id) && !(migrateBlindPool && id === "classic")),
    };
    if (Array.isArray(settings.categories)) {
        value.categories = chosenIds(settings.categories);
    }
    return cleanMode(value);
}

function cleanMode(value) {
    const result = { ...value };
    if (!extraModes.includes(value.mode)) result.joker = false;
    if (!extraModes.includes(value.mode) || (value.extraRole === "spy" && !["classic", "random"].includes(value.mode))) {
        result.extraRole = null;
    }
    if (value.mode !== "random") {
        Object.assign(result, { randomMin: null, randomMax: null });
        delete result.randomPreset;
    }
    return result;
}

function editSettings(settings, patch) {
    const next = { ...settings, ...patch };
    if ("randomMin" in patch || "randomMax" in patch) delete next.randomPreset;
    if ("mode" in patch && patch.mode !== "random" && next.randomPreset) {
        delete next.randomPreset;
        Object.assign(next, { randomMin: null, randomMax: null });
    }
    return next;
}

export function mountSettings(ctx, {
    root = ctx.root, settings = DEFAULT_SETTINGS, playerCount = 0, onChange = () => {}, onSelection = () => {},
} = {}) {
    const { el, button, t, modeName, roleName } = ctx;
    const controller = new AbortController();
    const fetchContent = (input, init) => fetch(input, { ...init, signal: controller.signal });
    const scope = new Intl.NumberFormat(ctx.lang);
    const editor = el("div", { class: "settings-editor stack" });
    const catalog = el("section", { class: "settings-catalog stack", "aria-label": t("settings.categories") });
    const choices = el("div", { class: "category-groups stack" });
    const counts = el("p", { class: "settings-counts muted", role: "status" });
    const questionStatus = el("p", { class: "muted", role: "status", hidden: true });
    const issuesList = el("ul", { class: "settings-issues error", "aria-live": "polite" });
    const modeDescription = el("p", { class: "settings-mode__description muted" });
    const modeRange = el("div", { class: "stack" });
    const modeAdvanced = el("div", { class: "settings-mode-advanced stack" });
    const advanced = el("details", { class: "settings-advanced" },
        el("summary", {}, t("settings.advanced")), modeAdvanced);
    const pool = el("section", { class: "chaos-pool stack", "aria-label": t("settings.chaos_pool") });
    const chaosChoices = el("div", { class: "settings-grid chaos-modes" });
    const chaosIssues = el("ul", { class: "settings-issues error", "aria-live": "polite" });
    const profileForms = el("div", { class: "stack" });
    const addProfile = button(t("settings.add_profile"), addChaosProfile, { variant: "secondary", "data-action": "add-profile" });
    const chaosDetails = el("details", { class: "settings-advanced", onToggle: renderChaosIssues },
        el("summary", {}, t("settings.chaos_profiles")),
        el("div", { class: "stack" }, el("p", { class: "muted" }, t("settings.chaos_help")), profileForms, addProfile));
    const buttonAttrs = { variant: "ghost" };
    let value = readSettings(settings === DEFAULT_SETTINGS ? {} : settings, playerCount);
    let chaosInitialized = value.mode === "chaos" || value.chaos.length > 0 || value.disabledChaosModes.length > 0;
    let selection = { words: [], pairs: [], categories: [], issues: [], loading: true, error: null };
    let revision = 0;
    let manifest;
    let rules;
    let manifestTask;
    let rulesTask;
    let categories = [];
    const categoryDetails = new Map();
    const profileErrorLists = new Map();
    const selectedCustom = getCustomContent();

    function label(text, input) {
        return el("label", { class: "field" }, el("span", {}, text), input);
    }

    function select(key, selected, options, change) {
        const input = el("select", { name: key }, ...options.map(([id, title]) => el("option", { value: id }, title)));
        input.value = selected === null ? "" : String(selected);
        input.addEventListener("change", () => change(input.value));
        return label(t(`settings.${key}`), input);
    }

    function checkbox(text, checked, change, className = "settings-check") {
        const input = el("input", { type: "checkbox" });
        input.checked = checked;
        input.addEventListener("change", () => change(input.checked));
        return el("label", { class: className }, input, text);
    }

    function modeOptions(allowed = modes) {
        return allowed.map((id) => {
            const min = rules?.modes[id]?.min ?? (["joker", "alliance"].includes(id) ? 5 : 3);
            const name = min <= 3 || playerCount >= min ? modeName(id) : t("settings.mode_min", { mode: modeName(id), min });
            return [id, name];
        });
    }

    function updateModeOptions() {
        const names = new Map(modeOptions());
        for (const option of editor.querySelectorAll('select[name="mode"] option, select[name="profile_mode"] option')) {
            option.textContent = names.get(option.value);
        }
        for (const input of chaosChoices.querySelectorAll('input[name="chaos_mode"]')) {
            input.nextSibling.textContent = names.get(input.value);
        }
    }

    function getSettings() {
        return structuredClone(value);
    }

    function handleChange(next, { filtering = false, modeChanged = false, poolChanged = false } = {}) {
        value = next;
        if (modeChanged) renderMode();
        else if (poolChanged) renderPool();
        hintInput.hidden = !usesHints(value);
        updateRandomRanges();
        onChange(getSettings());
        if (filtering) void refreshSelection();
        else validateSelection();
    }

    function changeField(key, next, options) {
        handleChange(editSettings(value, { [key]: next }), options);
    }

    function selectMode(mode) {
        const filtering = mode === "question" || value.mode === "question";
        const next = cleanMode({ ...value, mode });
        if (mode === "chaos" && !chaosInitialized) {
            chaosInitialized = true;
            next.chaos = [newProfile("classic"), newProfile("random")];
        }
        handleChange(next, { modeChanged: true, filtering });
    }

    function numberField(key, number, update, { min = 1, max, step = 1 } = {}) {
        const attributes = { name: key, type: "number", min, step };
        if (max !== undefined) attributes.max = max;
        const input = el("input", attributes);
        if (Number.isFinite(number)) input.value = String(number);
        input.addEventListener("input", () => update(Number.isNaN(input.valueAsNumber) ? null : input.valueAsNumber));
        return label(t(`settings.${key}`), input);
    }

    function updateRandomRange(group, settings) {
        const automaticUsesFullRange = !settings.joker && !settings.extraRole;
        for (const field of group.querySelectorAll("input")) {
            field.max = String(playerCount);
            const count = field.name === "randomMin" ? 0 : playerCount;
            field.placeholder = automaticUsesFullRange ? t("settings.auto_count", { count }) : t("settings.auto");
            if (settings.randomPreset) field.value = String(settings[field.name]);
        }
        group.querySelector("[data-range-help]").textContent = t("settings.random_help", { max: playerCount });
        const specials = group.querySelector("[data-range-specials]");
        specials.hidden = playerCount < (rules?.modes.random?.min ?? 3);
        specials.textContent = t("settings.random_specials", {
            max: playerCount, reverse: playerCount - 1,
            noneMode: modeName("none"), reverseMode: modeName("reverse"), allMode: modeName("all"),
        });
        const preset = group.querySelector("[data-range-preset]");
        preset.hidden = !settings.randomPreset;
        preset.textContent = settings.randomPreset ? t("settings.random_saved_preset", { mode: modeName(settings.randomPreset) }) : "";
    }

    function randomRange(settings, change, owner) {
        const bounds = ["randomMin", "randomMax"].map((key) => numberField(key, settings[key], (number) => change(key, number),
            { min: 0, max: playerCount }));
        const group = el("div", { class: "stack", "data-random-range": owner },
            el("div", { class: "settings-grid" }, ...bounds),
            el("p", { class: "muted", "data-range-help": "" }),
            el("p", { class: "muted", "data-range-specials": "" }),
            el("p", { class: "notice", "data-range-preset": "" }));
        updateRandomRange(group, settings);
        return group;
    }

    function updateRandomRanges() {
        for (const group of editor.querySelectorAll("[data-random-range]")) {
            const owner = group.dataset.randomRange;
            updateRandomRange(group, owner === "main" ? value : value.chaos[Number(owner)]);
        }
    }

    function modifiers(modifier, mode, change) {
        const controls = el("div", { class: "stack" });
        const supportsJoker = extraModes.includes(mode);
        const availableExtraRoles = extraRoles.filter((role) => rules
            ? rules.extras[role]?.modes.includes(mode)
            : extraModes.includes(mode) && (role !== "spy" || ["classic", "random"].includes(mode)));
        if (!supportsJoker && !modifier.joker && availableExtraRoles.length === 0 && !modifier.extraRole) return null;
        if (supportsJoker || (modifier.joker && mode !== "joker")) {
            controls.append(checkbox(t("settings.joker"), Boolean(modifier.joker), (checked) => change("joker", checked)));
        }
        if (supportsJoker) {
            controls.append(el("p", { class: "muted" }, t("settings.joker_help")));
        } else if (mode === "joker") {
            controls.append(el("p", { class: "muted" }, t("settings.joker_included")));
        } else {
            controls.append(el("p", { class: "muted" }, t("settings.joker_disabled")));
        }
        if (availableExtraRoles.length || modifier.extraRole) {
            const listed = new Set(availableExtraRoles);
            if (modifier.extraRole) listed.add(modifier.extraRole);
            const options = [["", t("settings.no_extra")], ...Array.from(listed, (id) => [id, roleName(id)])];
            controls.append(select("extraRole", modifier.extraRole, options, (id) => change("extraRole", id || null)));
        }
        if (availableExtraRoles.length) {
            controls.append(el("p", { class: "muted" }, t("settings.extra_help")));
            if (!availableExtraRoles.includes("spy")) controls.append(el("p", { class: "muted" }, t("settings.spy_modes")));
        } else {
            controls.append(el("p", { class: "muted" }, t("settings.extra_disabled")));
        }
        return controls;
    }

    function patchProfile(index, patch, rerender = false) {
        const chaos = value.chaos.map((profile, i) => i === index ? editSettings(profile, patch) : profile);
        const disabledChaosModes = value.disabledChaosModes.filter((id) => id !== patch.mode);
        handleChange({ ...value, chaos, disabledChaosModes }, { poolChanged: rerender });
        if (rerender) profileForms.querySelector(`[data-profile-index="${index}"] select`)?.focus();
    }

    function changeChaosMode(mode, checked) {
        const chaos = checked && !value.chaos.some((profile) => profile.mode === mode)
            ? [...value.chaos, newProfile(mode)] : value.chaos;
        const disabledChaosModes = checked
            ? value.disabledChaosModes.filter((id) => id !== mode) : [...value.disabledChaosModes, mode];
        handleChange({ ...value, chaos, disabledChaosModes }, { poolChanged: true });
    }

    function addChaosProfile() {
        const activeProfiles = activeChaosProfiles(value);
        const mode = chaosModes.find((id) => !value.chaos.some((profile) => profile.mode === id))
            ?? chaosModes.find((id) => activeProfiles.some((profile) => profile.mode === id))
            ?? "classic";
        const disabledChaosModes = value.disabledChaosModes.filter((id) => id !== mode);
        handleChange({ ...value, chaos: [...value.chaos, newProfile(mode)], disabledChaosModes }, { poolChanged: true });
        profileForms.querySelector('fieldset:last-of-type select')?.focus();
    }

    function renderPool() {
        profileForms.replaceChildren();
        profileErrorLists.clear();
        pool.hidden = value.mode !== "chaos";
        if (pool.hidden) return;
        const included = new Set(activeChaosProfiles(value).map((profile) => profile.mode));
        for (const input of chaosChoices.querySelectorAll('input[name="chaos_mode"]')) {
            input.checked = included.has(input.value);
        }
        value.chaos.forEach((profile, index) => {
            if (!included.has(profile.mode)) return;
            const position = profileErrorLists.size;
            const identity = t("settings.profile", { count: position + 1 });
            const labelText = `${identity} · ${modeName(profile.mode)}`;
            const remove = button(t("settings.remove_profile"), () => {
                const chaos = value.chaos.filter((_, i) => i !== index);
                const disabledChaosModes = !chaos.some(({ mode }) => mode === profile.mode) && chaosModes.includes(profile.mode)
                    ? [...value.disabledChaosModes, profile.mode] : value.disabledChaosModes;
                handleChange({ ...value, chaos, disabledChaosModes }, { poolChanged: true });
                const inputs = profileForms.querySelectorAll('select[name="profile_mode"]');
                (inputs[Math.min(position, inputs.length - 1)] ?? addProfile).focus();
            }, { ...buttonAttrs, "aria-label": t("settings.remove_named_profile", { name: labelText }) });
            const heading = el("legend", {}, identity);
            const form = el("fieldset", { class: "chaos-profile panel panel--subtle stack", "data-profile-index": index }, heading,
                el("div", { class: "settings-grid" },
                    select("profile_mode", profile.mode, modeOptions(chaosModes), (mode) => patchProfile(index, { mode }, true)),
                    numberField("weight", profile.weight, (weight) => patchProfile(index, { weight }), { min: 0, step: "any" })),
                el("p", { class: "muted" }, t(`settings.mode_description.${profile.mode}`)),
            );
            if (profile.mode === "random") {
                form.append(randomRange(profile, (key, number) => patchProfile(index, { [key]: number }), index));
            }
            if (chaosModes.includes(profile.mode)) {
                const controls = modifiers(profile, profile.mode, (key, item) => patchProfile(index, { [key]: item }));
                if (controls) {
                    form.append(el("details", { class: "settings-advanced" }, el("summary", {}, t("settings.profile_options")), controls));
                }
            }
            const profileIssuesList = el("ul", { class: "settings-issues error", "aria-live": "polite" });
            profileErrorLists.set(index, profileIssuesList);
            form.append(profileIssuesList, remove);
            profileForms.append(form);
        });
    }

    function renderMode() {
        modeDescription.textContent = t(`settings.mode_description.${value.mode}`);
        catalog.hidden = value.mode === "question";
        const range = value.mode === "random" ? randomRange(value, changeField, "main") : null;
        modeRange.replaceChildren(...(range ? [range] : []));
        modeRange.hidden = !range;
        const controls = modifiers(value, value.mode, (key, item) => changeField(key, item));
        modeAdvanced.replaceChildren(...(controls ? [controls] : []));
        advanced.hidden = !controls;
        renderPool();
    }

    function updateCategory(category, checked) {
        const active = value.categories ?? categories.map(({ id }) => id);
        const selected = new Set(active);
        if (checked) selected.add(category.id);
        else selected.delete(category.id);
        const subcategoryIds = new Set(category.subcategories.map(({ id }) => id));
        const subcategories = checked ? value.subcategories : value.subcategories.filter((id) => !subcategoryIds.has(id));
        handleChange({ ...value, categories: [...selected], subcategories }, { filtering: true });
        const details = categoryDetails.get(category.id);
        if (details) {
            details.hidden = !checked;
            if (!checked) for (const input of details.querySelectorAll('input[type="checkbox"]')) input.checked = false;
        }
    }

    function toggleMembership(key, id, checked) {
        const ids = new Set(value[key]);
        if (checked) ids.add(id);
        else ids.delete(id);
        changeField(key, [...ids], { filtering: true });
    }

    function renderCategoryCard(category, isActive) {
        const name = category.names[ctx.lang] ?? category.names.sv ?? category.id;
        const icon = categoryIcons[category.id] ?? "◇";
        const choice = checkbox(el("span", { class: "category-card__label" },
            el("span", { class: "category-card__icon", "aria-hidden": "true" }, icon),
            el("span", {}, name)),
            isActive, (checked) => updateCategory(category, checked), "category-card__select");
        const card = el("div", { class: "category-card", "data-category": category.id }, choice);
        if (category.subcategories.length) {
            const details = el("details", { class: "category-card__details" },
                el("summary", {}, t("settings.subcategories")),
                el("div", { class: "stack" }, ...category.subcategories.map((item) => checkbox(
                    item.names[ctx.lang] ?? item.names.sv ?? item.id, value.subcategories.includes(item.id),
                    (checked) => toggleMembership("subcategories", item.id, checked),
                ))));
            details.hidden = !isActive;
            categoryDetails.set(category.id, details);
            card.append(details);
        }
        return card;
    }

    function renderCategories() {
        categoryDetails.clear();
        const categorySelection = new Set(value.categories ?? categories.map(({ id }) => id));
        const ungrouped = new Map(categories.map((category) => [category.id, category]));
        const groups = Object.entries(categoryGroups).map(([group, ids]) => {
            const members = ids.map((id) => ungrouped.get(id)).filter(Boolean);
            for (const { id } of members) ungrouped.delete(id);
            return [group, members];
        });
        groups.push(["other", [...ungrouped.values()]]);

        choices.replaceChildren(...groups.filter(([, members]) => members.length).map(([group, members]) => {
            const headingId = `settings-category-group-${group}`;
            const cards = members.map((category) => renderCategoryCard(category, categorySelection.has(category.id)));
            return el("section", { class: "category-group stack", "aria-labelledby": headingId },
                el("h3", { id: headingId }, t(`settings.category_group.${group}`)),
                el("div", { class: "category-grid" }, ...cards));
        }));
    }

    function setCategories(all) {
        const next = { ...value, subcategories: [] };
        if (all) delete next.categories;
        else next.categories = [];
        handleChange(next, { filtering: true });
        renderCategories();
    }

    function formatIssue(issue, showMode = false) {
        const mode = issue.mode;
        const min = Math.max(3, rules?.modes[mode]?.min ?? 0);
        const max = rules?.playerMax ?? 20;
        const key = `settings.issue.${issue.code}`;
        const translated = t(key, { min, max });
        const message = translated === key ? t("settings.issue.invalid_settings") : translated;
        return showMode && isProfileIssue(issue) ? `${modeName(mode)} · ${message}` : message;
    }

    function renderIssues(list, issues, showMode = false) {
        list.replaceChildren(...issues.map((issue) => el("li", {}, formatIssue(issue, showMode))));
        list.hidden = issues.length === 0;
    }

    function isProfileIssue({ mode }) {
        return mode !== "chaos" && mode !== null;
    }

    function renderChaosIssues() {
        const issues = chaosDetails.open ? selection.issues.filter((issue) => !isProfileIssue(issue)) : selection.issues;
        renderIssues(chaosIssues, value.mode === "chaos" ? issues : [], true);
    }

    function renderStatus() {
        counts.replaceChildren();
        questionStatus.replaceChildren();
        const questionMode = value.mode === "question";
        const status = questionMode ? questionStatus : counts;
        questionStatus.hidden = !questionMode || (!selection.loading && !selection.error);
        if (selection.loading) status.append(t("settings.loading"));
        else if (selection.error) status.append(selection.error, button(t("settings.retry"), () => void refreshSelection(), buttonAttrs));
        else if (!questionMode) counts.append(t("settings.counts", { words: scope.format(selection.words.length), pairs: scope.format(selection.pairs.length) }));
        renderIssues(issuesList, value.mode === "chaos" ? [] : selection.issues);
        renderChaosIssues();
        for (const [index, list] of profileErrorLists.entries()) {
            const issues = selection.loading || selection.error || !rules ? [] : profileIssues(
                { ...value, chaos: [value.chaos[index]] }, playerCount, selection.words, selection.pairs, rules,
            ).filter(isProfileIssue);
            renderIssues(list, issues);
        }
    }

    function publish(next) {
        selection = next;
        renderStatus();
        onSelection(selection);
    }

    function validateSelection() {
        if (!selection.loading && !selection.error && rules) {
            publish({ ...selection, issues: profileIssues(getRoundSettings(value), playerCount, selection.words, selection.pairs, rules) });
        }
    }

    async function getManifest() {
        if (manifest) return manifest;
        manifestTask ??= loadManifest({ fetch: fetchContent }).then((loaded) => {
            manifest = loaded;
            return manifest;
        }).finally(() => { manifestTask = undefined; });
        return manifestTask;
    }

    async function getRules() {
        if (rules) return rules;
        rulesTask ??= Promise.resolve().then(() => ctx.rules()).then((loaded) => {
            rules = loaded;
            updateModeOptions();
            return rules;
        }).finally(() => { rulesTask = undefined; });
        return rulesTask;
    }

    async function refreshSelection() {
        if (controller.signal.aborted) return;
        const request = ++revision;
        const snapshot = getSettings();
        const isCurrent = () => request === revision && !controller.signal.aborted;
        publish({ words: [], pairs: [], categories, issues: [], loading: true, error: null });
        if (snapshot.mode === "question") {
            try {
                const ruleData = await getRules();
                if (!isCurrent()) return;
                const issues = profileIssues(getRoundSettings(value), playerCount, [], [], ruleData);
                publish({ words: [], pairs: [], categories: [], issues, loading: false, error: null });
            } catch {
                if (!isCurrent()) return;
                publish({ words: [], pairs: [], categories: [], issues: [], loading: false, error: t("settings.rules_error") });
            }
            return;
        }
        try {
            const currentManifest = await getManifest();
            if (!isCurrent()) return;
            if (!categories.length) {
                categories = [...currentManifest.categories, ...(selectedCustom?.categories ?? [])];
                renderCategories();
            }
            const [content, ruleData] = await Promise.all([
                loadContent(snapshot, { manifest: currentManifest, custom: selectedCustom, fetch: fetchContent }),
                getRules(),
            ]);
            if (!isCurrent()) return;
            const validation = profileIssues(getRoundSettings(value), playerCount, content.words, content.pairs, ruleData);
            publish({ ...content, categories, loading: false, error: null, issues: validation });
        } catch {
            if (!isCurrent()) return;
            publish({ words: [], pairs: [], categories, issues: [], loading: false, error: t(manifest ? "settings.content_error" : "settings.catalog_error") });
        }
    }

    const modeInput = select("mode", value.mode, modeOptions(), selectMode);
    const hintInput = select("hint", value.hint, hintOptions.map((id) => [id, t(`settings.hint.${id}`)]),
        (id) => changeField("hint", id));
    hintInput.hidden = !usesHints(value);
    const basic = el("div", { class: "settings-grid settings-modes" },
        el("div", { class: "settings-mode stack" }, modeInput, modeDescription), hintInput);
    for (const [mode, name] of modeOptions(chaosModes)) {
        const choice = checkbox(name, false, (checked) => changeChaosMode(mode, checked));
        const input = choice.querySelector("input");
        input.name = "chaos_mode";
        input.value = mode;
        chaosChoices.append(choice);
    }
    pool.append(el("fieldset", { class: "stack" }, el("legend", {}, t("settings.chaos_pool")), chaosChoices, chaosIssues), chaosDetails);
    catalog.append(el("header", { class: "split settings-catalog__header" }, el("h2", {}, t("settings.categories")),
        el("div", { class: "cluster settings-catalog__tools" }, button(t("settings.all_categories"), () => setCategories(true), buttonAttrs),
            button(t("settings.clear_categories"), () => setCategories(false), buttonAttrs))),
        choices, el("p", { class: "muted" }, t("settings.subcategories_help")),
        el("fieldset", { class: "stack" }, el("legend", {}, t("settings.levels")),
            el("div", { class: "cluster" }, ...levels.map((level) => checkbox(t(`settings.level.${level}`), value.levels.includes(level),
                (checked) => toggleMembership("levels", level, checked))))), counts);
    editor.append(el("section", { class: "panel stack settings-round", "aria-labelledby": "settings-round-title" },
        el("h2", { id: "settings-round-title" }, t("settings.round")), basic, modeRange, advanced, pool, questionStatus), catalog, issuesList);
    root.replaceChildren(editor);
    renderMode();
    ctx.signal?.addEventListener("abort", destroy, { once: true, signal: controller.signal });
    queueMicrotask(() => void refreshSelection());

    function destroy() {
        controller.abort();
        editor.remove();
    }

    return {
        getSettings,
        getSelection: () => selection,
        formatIssue,
        setPlayerCount(count) {
            if (playerCount === count) return;
            playerCount = count;
            if (value.randomPreset || value.chaos.some((profile) => profile.randomPreset)) {
                value = {
                    ...resolveRandomPreset(value, count),
                    chaos: value.chaos.map((profile) => resolveRandomPreset(profile, count)),
                };
                onChange(getSettings());
            }
            updateModeOptions();
            updateRandomRanges();
            hintInput.hidden = !usesHints(value);
            validateSelection();
        },
        destroy,
    };
}
