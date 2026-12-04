import { loadContent, loadManifest } from "./content.mjs";
import { createRound, normalizeUnboundedAnswer, restoreTableRound } from "./engine.mjs";
import { getCustomContent } from "./extras.mjs";
import { createLiveGameReporter } from "./live-games.mjs";
import { DEFAULT_SETTINGS, getRoundSettings, mountSettings } from "./settings.mjs";

const usedWords = [];
const maxPlayers = 20;
const maxNameLength = 32;
const activeRoundKey = "imposter:activeRound";
const activeRoundVersion = 1;
const lastRoundRolesKey = "imposter:lastRoundRoles";

function isRecord(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
}

function clearSavedRound() {
    try {
        sessionStorage.removeItem(activeRoundKey);
    } catch {
        // The game can still run when session storage is unavailable.
    }
}

function loadLastRoundRoles() {
    try {
        return JSON.parse(sessionStorage.getItem(lastRoundRolesKey));
    } catch {
        return null;
    }
}

function playerId() {
    const parts = crypto.getRandomValues(new Uint32Array(4));
    return Array.from(parts, (part) => part.toString(16).padStart(8, "0")).join("");
}

function rememberWords(result) {
    for (const id of [result.wordId, result.pairedWordId]) {
        if (!id) continue;
        const previous = usedWords.indexOf(id);
        if (previous >= 0) usedWords.splice(previous, 1);
        usedWords.push(id);
    }
}

export function mountLocal(ctx) {
    const { root, el, t, button, signal, storage } = ctx;
    const liveGames = document.body.hasAttribute("data-live-games") ? createLiveGameReporter() : null;

    let players = ctx.preferences().rememberNames ? storage.get("localPlayers", []) : [];
    if (!Array.isArray(players)) players = [];
    players = players.filter((player) => typeof player?.id === "string" && typeof player?.name === "string").slice(0, maxPlayers);
    let settings = { ...DEFAULT_SETTINGS, ...storage.get("localSettings", {}), language: ctx.lang, freePlay: true };
    let previousRoles = loadLastRoundRoles();
    let editor;
    let round;
    let roundSelection;
    let categoryNames;
    let starting = false;
    let privateOpen = false;

    const test = (name) => ({ "data-testid": `local-${name}` });
    const paragraph = (text, style = "muted") => el("p", { class: style }, text);
    function heading(title, description) {
        return el("header", { class: "page-header" }, el("h1", { tabindex: "-1" }, title),
            description ? paragraph(description) : "");
    }

    function savePlayers() {
        if (ctx.preferences().rememberNames) storage.set("localPlayers", players);
        else storage.remove("localPlayers");
    }

    function saveSettings() {
        storage.set("localSettings", settings);
    }

    function saveActiveRound() {
        try {
            sessionStorage.setItem(activeRoundKey, JSON.stringify({
                version: activeRoundVersion, round: round.snapshotTableRound(), settings, categoryNames,
                liveGameToken: liveGames?.token,
            }));
        } catch {
            clearSavedRound();
        }
    }

    function restoreActiveRound() {
        try {
            const value = sessionStorage.getItem(activeRoundKey);
            if (value === null) return false;
            const saved = JSON.parse(value);
            if (saved?.version !== activeRoundVersion || !isRecord(saved.settings)
                || !Array.isArray(saved.settings.chaos) || !saved.settings.chaos.every(isRecord)
                || !Array.isArray(saved.settings.disabledChaosModes)
                || !isRecord(saved.categoryNames) || !Object.values(saved.categoryNames).every(name => typeof name === "string")) {
                throw new Error("Invalid saved round");
            }
            const restored = restoreTableRound(saved.round);
            players = restored.publicState().players;
            settings = { ...DEFAULT_SETTINGS, ...saved.settings, language: ctx.lang, freePlay: true };
            categoryNames = saved.categoryNames;
            round = restored;
            if (liveGames) {
                liveGames.start(round.liveStatus(), saved.liveGameToken);
                if (liveGames.token !== saved.liveGameToken) saveActiveRound();
            }
            return true;
        } catch {
            clearSavedRound();
            return false;
        }
    }

    function renderSetup() {
        const nameDraft = root.querySelector("#local-name")?.value ?? "";
        editor?.destroy();
        editor = null;
        round = null;
        roundSelection = null;
        categoryNames = null;
        privateOpen = false;
        ctx.setRoundActive(false);
        root.dataset.localPhase = "setup";
        root.dataset.testid = "local-setup";

        const playersList = el("ol", { class: "local-player-list stack", role: "list" });
        const count = el("p", { class: "local-player-count", "aria-live": "polite" });
        const orderStatus = el("p", { class: "sr-only", role: "status" });
        let editingId = null;
        let pendingUndo = null;
        const nameAttributes = {
            type: "text",
            maxlength: maxNameLength,
            autocomplete: "off",
            required: true,
        };
        const nameInput = el("input", {
            ...nameAttributes,
            id: "local-name",
            value: nameDraft,
            placeholder: t("local.players.placeholder"),
            "aria-describedby": "local-roster-error",
            ...test("player-name"),
        });
        const add = button(t("local.players.add"), null, { class: "local-player-add", variant: "secondary", type: "submit", ...test("add-player") });
        const clear = button(t("local.players.clear"), () => {
            removePlayers([], players[0].id);
        }, { variant: "ghost", class: "local-player-clear" });
        const undoButton = button(t("local.players.undo"), () => {
            const { roster: previousPlayers, focusId } = pendingUndo;
            changePlayers(previousPlayers, { focusId });
        }, { variant: "secondary", hidden: true });
        const rosterActions = el("div", { class: "cluster local-roster-actions" }, clear, undoButton);
        const rosterError = el("p", { id: "local-roster-error", class: "error", "aria-live": "polite" });
        const roster = el("form", { class: "stack local-roster-form", onSubmit: (event) => {
            event.preventDefault();
            if (players.length >= maxPlayers) return;
            const name = validateName(nameInput, rosterError);
            if (!name) return;
            nameInput.value = "";
            changePlayers([...players, { id: playerId(), name }]);
            nameInput.focus();
        } }, el("label", { for: "local-name" }, t("local.players.name")),
        el("div", { class: "cluster local-name-entry" }, nameInput, add), rosterError);

        function validateName(input, error, editing = null) {
            const name = input.value.trim().replace(/\s+/gu, " ");
            let message = "";
            if (!name) message = t("local.players.required");
            else if (players.some((player) => player.id !== editing && player.name.localeCompare(name, ctx.lang, { sensitivity: "accent" }) === 0)) {
                message = t("local.players.duplicate");
            }
            error.textContent = message;
            if (message) {
                input.setAttribute("aria-invalid", "true");
                input.focus();
                return null;
            }
            input.removeAttribute("aria-invalid");
            return name;
        }

        function changePlayers(next, { undo = null, focusId = null } = {}) {
            players = next;
            editingId = null;
            pendingUndo = undo;
            savePlayers();
            updatePlayers(focusId);
        }

        function removePlayers(next, focusId) {
            changePlayers(next, { undo: { roster: players, focusId } });
            undoButton.focus();
        }

        function movePlayer(index, direction) {
            const position = index + direction;
            if (starting || position < 0 || position >= players.length) return;
            const reordered = [...players];
            const [player] = reordered.splice(index, 1);
            reordered.splice(position, 0, player);
            players = reordered;
            pendingUndo = null;
            undoButton.hidden = true;
            savePlayers();
            renderPlayerList(player.id, direction);
            orderStatus.textContent = t("local.players.moved", { name: player.name, position: position + 1, count: players.length });
        }

        function renderPlayerList(focusId = null, moveDirection = 0) {
            const editingRow = moveDirection && playersList.querySelector(".local-player-edit")?.parentElement;
            let focusControl;
            playersList.replaceChildren(...players.map((player, index) => {
                const { id, name } = player;
                if (id === editingId && editingRow) return editingRow;
                const avatar = el("span", { class: "local-player-avatar", "aria-hidden": "true" }, Array.from(name)[0]?.toLocaleUpperCase(ctx.lang));
                const row = el("li", { class: "local-player-row" }, avatar);
                if (id === editingId) {
                    const input = el("input", {
                        ...nameAttributes,
                        value: name,
                        "aria-label": t("local.players.name"),
                        "aria-describedby": "local-player-edit-error",
                    });
                    const error = el("p", { id: "local-player-edit-error", class: "error", "aria-live": "polite" });
                    const save = button(t("local.players.saveEdit"), null, { variant: "secondary", type: "submit" });
                    const cancel = button(t("local.players.cancelEdit"), () => {
                        editingId = null;
                        renderPlayerList(id);
                    }, { variant: "ghost" });
                    row.append(el("form", { class: "stack local-player-edit", onSubmit: (event) => {
                        event.preventDefault();
                        const editedName = validateName(input, error, id);
                        if (!editedName) return;
                        if (editedName === name) {
                            editingId = null;
                            renderPlayerList(id);
                            return;
                        }
                        changePlayers(players.map((entry) => entry.id === id ? { ...entry, name: editedName } : entry), { focusId: id });
                    } }, input, error, el("div", { class: "cluster local-player-actions" }, save, cancel)));
                    if (id === focusId) focusControl = input;
                } else {
                    const edit = button(t("local.players.edit"), () => {
                        editingId = id;
                        renderPlayerList(id);
                    }, { variant: "ghost", "aria-label": t("local.players.editNamed", { name }) });
                    const remove = button(t("local.players.remove"), () => {
                        removePlayers(players.filter((entry) => entry.id !== id), id);
                    }, { variant: "ghost", "aria-label": t("local.players.removeNamed", { name }) });
                    const moveUp = button("↑", () => movePlayer(index, -1), {
                        variant: "secondary", class: "local-player-move", disabled: index === 0,
                        "aria-label": t("local.players.moveUp", { name }),
                    });
                    const moveDown = button("↓", () => movePlayer(index, 1), {
                        variant: "secondary", class: "local-player-move", disabled: index === players.length - 1,
                        "aria-label": t("local.players.moveDown", { name }),
                    });
                    row.append(el("span", { class: "local-player-name" }, name),
                        el("div", { class: "local-player-tools" },
                            el("div", { class: "local-player-order" }, moveUp, moveDown),
                            el("div", { class: "cluster local-player-actions" }, edit, remove)));
                    if (id === focusId) {
                        focusControl = edit;
                        if (moveDirection < 0) focusControl = moveUp.disabled ? moveDown : moveUp;
                        if (moveDirection > 0) focusControl = moveDown.disabled ? moveUp : moveDown;
                    }
                }
                return row;
            }));
            focusControl?.focus();
        }

        function updatePlayers(focusId) {
            renderPlayerList(focusId);
            count.textContent = t("local.players.count", { count: players.length });
            orderStatus.textContent = "";
            clear.hidden = players.length === 0;
            undoButton.hidden = pendingUndo === null;
            rosterActions.hidden = clear.hidden && undoButton.hidden;
            add.disabled = players.length >= maxPlayers;
            nameInput.disabled = add.disabled;
            rosterError.textContent = "";
            nameInput.removeAttribute("aria-invalid");
            editor?.setPlayerCount(players.length);
            adjustStart();
        }

        const configRoot = el("div", { class: "stack setup-config" });
        const start = button(t("local.setup.start"), () => {
            const selection = editor.getSelection();
            if (startBlocker(selection)) return;
            settings = { ...editor.getSettings(), freePlay: true };
            void beginRound(selection, setupError, adjustStart);
        }, {
            ...test("start"), class: "local-start-button",
            "aria-describedby": liveGames ? "local-start-help local-live-games-notice" : "local-start-help",
        });
        const setupError = el("p", { class: "error", "aria-live": "polite" });
        const startHelp = el("p", {
            id: "local-start-help", class: "muted", role: "status", "aria-live": "polite", "aria-atomic": "true",
        });
        const liveGamesNotice = liveGames && el("p", {
            id: "local-live-games-notice", class: "muted", ...test("live-games-notice"),
        });

        function startBlocker(selection) {
            if (players.length < 3) return t("local.players.minimum");
            if (starting) return t("local.setup.loading");
            if (!selection || selection.loading) return t("settings.loading");
            if (selection.error) return selection.error;
            if (selection.issues.length) return editor.formatIssue(selection.issues[0], settings.mode === "chaos");
            if (settings.mode !== "question" && !selection.words.length) return t("settings.issue.no_words");
            return "";
        }

        function adjustStart(selection = editor?.getSelection()) {
            if (liveGamesNotice) {
                const noticeKey = settings.mode === "question" ? "local.setup.liveQuestions" : "local.setup.liveGames";
                const notice = t(noticeKey);
                if (liveGamesNotice.textContent !== notice) liveGamesNotice.textContent = notice;
            }
            const message = startBlocker(selection);
            start.disabled = Boolean(message);
            if (startHelp.textContent !== message) startHelp.textContent = message;
        }

        const hero = el("header", { class: "setup-hero" },
            el("div", { class: "setup-hero__copy" },
                el("h1", { tabindex: "-1" }, t("local.setup.title")), paragraph(t("local.setup.intro"))),
            el("div", { class: "setup-hero__art", "aria-hidden": "true" },
                el("span", { class: "setup-hero__orbit" }),
                el("span", { class: "setup-hero__spark setup-hero__spark--near" }, "✦"),
                el("span", { class: "setup-hero__spark setup-hero__spark--far" }, "✧"),
                el("span", { class: "setup-hero__card setup-hero__card--back" }),
                el("span", { class: "setup-hero__card setup-hero__card--front" }, "?")));
        root.replaceChildren(hero,
            el("section", { class: "panel stack setup-roster", "aria-labelledby": "local-players-title" },
                el("div", { class: "split" },
                    el("h2", { id: "local-players-title" }, t("local.players.title")), count),
                roster, playersList, orderStatus, rosterActions), configRoot,
            el("div", { class: "panel stack local-start-actions" }, setupError, startHelp, liveGamesNotice, start));

        updatePlayers();
        editor = mountSettings(ctx, {
            root: configRoot,
            settings,
            playerCount: players.length,
            onChange: (value) => {
                settings = { ...value, freePlay: true };
                saveSettings();
                setupError.textContent = "";
            },
            onSelection: adjustStart,
        });
        adjustStart();
    }

    async function loadRoundSelection(selected) {
        if (selected.mode === "question") return { words: [], pairs: [], categories: [] };
        const fetchContent = (input, init) => fetch(input, { ...init, signal });
        const custom = getCustomContent();
        const manifest = await loadManifest({ fetch: fetchContent });
        const content = await loadContent(selected, { manifest, custom, fetch: fetchContent });
        return { ...content, categories: [...manifest.categories, ...custom.categories] };
    }

    async function beginRound(selection, sourceError, updatePending) {
        if (starting) return;
        const selected = { ...settings, freePlay: true };
        const roster = players;
        starting = true;
        sourceError.textContent = "";
        updatePending();
        try {
            const [rules, content] = await Promise.all([ctx.rules(), selection ?? loadRoundSelection(selected)]);
            if (signal.aborted) return;
            const nextRound = createRound(roster, getRoundSettings(selected), content.words, content.pairs, rules, {
                used: usedWords, flow: "table", previousRoles,
            });
            categoryNames = Object.fromEntries(content.categories.map(({ id, names }) => [id, names?.[ctx.lang] ?? id]));
            roundSelection = content;
            round = nextRound;
        } catch {
            if (!signal.aborted) {
                sourceError.textContent = t(selected.mode === "question" ? "local.error.startQuestion" : "local.error.start");
            }
            return;
        } finally {
            starting = false;
            updatePending();
        }

        players = roster;
        settings = selected;
        saveSettings();
        savePlayers();
        liveGames?.start(round.liveStatus());
        saveActiveRound();
        editor?.destroy();
        editor = null;
        privateOpen = false;
        ctx.setRoundActive(true);
        renderRound();
    }

    const cancelRound = button(t("local.cancel.action"), () => {
        concealPrivate();
        cancelRound.focus();
        cancelConfirmation.showModal();
    }, { variant: "ghost", class: "local-cancel-round", "aria-haspopup": "dialog", ...test("cancel-round") });
    const cancelConfirmation = el("dialog", {
        class: "panel local-round-dialog",
        "aria-labelledby": "local-cancel-question",
        ...test("cancel-confirmation"),
    }, el("div", { class: "stack" },
        el("h2", { id: "local-cancel-question" }, t("local.cancel.question")),
        el("div", { class: "cluster local-dialog-actions" },
            button(t("local.cancel.continue"), () => cancelConfirmation.close(), {
                variant: "secondary", autofocus: true, ...test("continue-round"),
            }),
            button(t("local.cancel.action"), () => {
                if (!cancelConfirmation.open) return;
                cancelConfirmation.close();
                advance(players[0].id, "abort");
            }, { variant: "danger", ...test("confirm-cancel") }))));

    function renderRound({ focus = true, error = "" } = {}) {
        const state = round.publicState();
        const stage = el("section", { class: "stack local-stage" });
        root.dataset.localPhase = state.phase;
        delete root.dataset.testid;

        let focusControl;
        const handoff = state.phase === "roles" || state.phase === "voting";
        if (handoff) focusControl = renderPrivate(stage, state);
        else if (state.phase === "playing") renderPlaying(stage, state);
        else renderResult(stage, state);

        if (handoff || state.phase === "playing") stage.append(cancelRound, cancelConfirmation);
        if (error) stage.append(paragraph(error, "error"));
        root.replaceChildren(stage);
        if (focus && !document.hidden && document.hasFocus()) {
            window.scrollTo(0, 0);
            (focusControl ?? stage.querySelector("h1"))?.focus({ preventScroll: true });
        }
    }

    function renderPrivate(stage, state) {
        const voting = state.phase === "voting";
        const answering = state.mode === "question" && !voting;
        const { id, name } = state.players[state.completed];
        const position = { step: state.completed + 1, count: state.players.length };
        const progress = el("div", { class: "local-handoff-progress" },
            paragraph(t(voting ? "local.vote.step" : "local.private.step", position), "local-phase-label"),
            el("div", { class: "local-handoff-track", "aria-hidden": "true" }, state.players.map((_, index) =>
                el("span", { "data-step": index < state.completed ? "done" : index === state.completed ? "current" : "upcoming" }))));
        const content = el("div", { class: "hand-off panel stack", ...test(voting ? "vote-handoff" : "handoff") }, progress);
        const title = el("h1", { tabindex: "-1" }, t("local.private.pass", { name }));
        stage.append(content);

        if (!privateOpen) {
            const description = el("span", { id: "local-handoff-description", hidden: true },
                t(voting ? "local.vote.description" : "local.private.description", { name, ...position }));
            const openLabel = voting ? "local.vote.show" : answering ? "local.question.show" : "local.private.show";
            const openTest = voting ? "show-vote" : answering ? "show-question" : "show-private";
            const open = button(t(openLabel), () => {
                if (document.hidden || !document.hasFocus()) return;
                privateOpen = true;
                renderRound();
                ctx.feedback("reveal");
            }, { "aria-describedby": description.id, ...test(openTest) });
            content.append(el("div", { class: "local-handoff-body" },
                el("div", { class: "local-handoff-art", "aria-hidden": "true" }, el("span", {}, voting ? "✓" : "?")),
                el("div", { class: "stack local-handoff-copy" }, title, paragraph(t("local.private.ready")), open, description)));
            return open;
        }

        const opened = el("div", { class: "local-handoff-open stack" }, title);
        content.append(opened);
        if (voting) return renderBallot(opened, state, id);
        if (answering) return renderQuestion(opened, id);
        return renderCard(opened, state, id);
    }

    function renderCard(content, state, id) {
        const card = round.privateState(id).card;
        const role = el("h2", { tabindex: "-1" }, card.role ? ctx.roleName(card.role) : t("local.card.word"));
        const field = card.word ? "word" : card.hint ? "hint" : "note";
        const value = card.word ?? card.hint ?? t("local.card.empty");
        const fields = el("dl", { class: "local-card-data" },
            el("dt", { class: card.role ? null : "sr-only" }, t("local.card." + field)),
            el("dd", { class: "local-card-value", lang: ctx.lang }, value));

        if (card.partners.length) {
            const partners = state.players.filter((player) => card.partners.includes(player.id));
            fields.append(el("dt", {}, t("local.card.partners")), el("dd", {}, partners.map((player) => player.name).join(", ")));
        }
        content.append(el("div", {
            class: "local-private-content stack", "data-role": card.role, ...test("private-content"),
        }, role, fields,
            button(t("local.card.hide"), () => advance(id, "ack_role"), test("hide-card"))));
        return role;
    }

    function renderQuestion(content, id) {
        const { text, answerType, options, min, max } = round.privateState(id).question;
        const question = el("h2", { id: "local-question-text", tabindex: "-1", ...test("question-text") }, text);
        const form = el("form", {
            class: "local-private-content stack", autocomplete: "off", novalidate: true,
            "aria-labelledby": question.id, ...test("private-question"),
        }, question);
        if (answerType === "player") renderPlayerAnswer(form, id, options);
        else renderNumberAnswer(form, id, { answerType, min, max });
        content.append(form);
        return question;
    }

    function renderPlayerAnswer(form, id, options) {
        const choices = renderChoices(options, "value", t("local.question.choosePlayer"));
        const lock = button(t("local.question.lock"), null, { type: "submit", disabled: true, ...test("lock-answer") });
        form.addEventListener("change", () => { lock.disabled = !choices.querySelector(":checked"); });
        form.addEventListener("submit", (event) => {
            event.preventDefault();
            const selected = choices.querySelector(":checked");
            if (selected) advance(id, "answer", { value: selected.value });
        });
        form.append(choices, lock);
    }

    function renderNumberAnswer(form, id, { answerType, min, max }) {
        const unbounded = answerType === "unbounded";
        const help = unbounded
            ? el("p", { id: "local-question-unbounded", class: "muted", ...test("question-unbounded") },
                t("local.question.unbounded"))
            : el("p", { id: "local-question-range", class: "muted", ...test("question-range") },
                t("local.question.range", { min, max }));
        const error = el("p", { id: "local-answer-error", class: "error", "aria-live": "polite" });
        const input = el("input", {
            name: "value", required: true,
            ...(unbounded
                ? { type: "text", autocapitalize: "off", spellcheck: "false" }
                : { type: "number", inputmode: "numeric", min, max, step: 1 }),
            "aria-describedby": `${help.id} ${error.id}`, ...test("answer"),
            onInput: () => {
                input.removeAttribute("aria-invalid");
                error.textContent = "";
            },
        });
        form.addEventListener("submit", (event) => {
            event.preventDefault();
            const value = unbounded ? normalizeUnboundedAnswer(input.value) : input.valueAsNumber;
            if (!input.validity.valid || (unbounded ? value === null : !Number.isSafeInteger(value))) {
                input.setAttribute("aria-invalid", "true");
                error.textContent = t(unbounded ? "local.question.invalidUnboundedAnswer" : "local.question.invalidAnswer");
                input.focus();
                return;
            }
            advance(id, "answer", { value });
        });
        const fieldClass = unbounded ? "field local-answer-field local-answer-field--unbounded" : "field local-answer-field";
        form.append(help, el("label", { class: fieldClass }, t("local.question.answer"), input),
            error, button(t("local.question.lock"), null, { type: "submit", ...test("lock-answer") }));
    }

    function renderChoices(options, fieldName, caption) {
        return el("fieldset", { class: "local-vote-choices" }, el("legend", {}, caption),
            el("div", { class: "local-vote-options" }, options.map(({ id, name }) =>
                el("label", { class: "local-vote-option" },
                    el("input", { type: "radio", name: fieldName, value: id, required: true }),
                    el("span", {}, name)))));
    }

    function voteOptionName(state, targetId) {
        const player = state.players.find(({ id }) => id === targetId);
        if (player) return player.name;
        const name = ctx.modeName(targetId.slice(1));
        return state.players.some((entry) => entry.name === name) ? t("local.vote.groupOption", { name }) : name;
    }

    function renderBallot(content, state, voterId) {
        const title = el("h2", { tabindex: "-1" }, t("local.vote.title"));
        const options = state.options.filter((id) => id !== voterId).map((id) => ({ id, name: voteOptionName(state, id) }));
        const choices = renderChoices(options, "target", t("local.vote.choose"));
        const confirm = button(t("local.vote.confirm"), null, {
            type: "submit", disabled: true, ...test("confirm-vote"),
        });
        content.append(el("form", {
            class: "local-private-content stack",
            autocomplete: "off",
            ...test("private-vote"),
            onChange: () => { confirm.disabled = !choices.querySelector(":checked"); },
            onSubmit: (event) => {
                event.preventDefault();
                const target = choices.querySelector(":checked");
                if (target) advance(voterId, "vote", { targetId: target.value });
            },
        }, title, choices, confirm));
        return title;
    }

    function renderPlaying(stage, state) {
        const startVoting = button(t("local.playing.vote"), () => {
            advance(state.players[0].id, "start_voting");
        }, test("start-voting"));
        const showRoles = button(t("local.playing.show"), () => {
            showRoles.focus();
            confirmation.showModal();
        }, { variant: "secondary", "aria-haspopup": "dialog", ...test("show-roles") });
        const confirmation = el("dialog", {
            class: "panel local-round-dialog",
            "aria-labelledby": "local-reveal-question",
            ...test("reveal-confirmation"),
        }, el("div", { class: "stack" },
            el("h2", { id: "local-reveal-question" },
                t(state.question ? "local.question.reveal" : "local.playing.revealQuestion")),
            el("div", { class: "cluster local-dialog-actions" },
                button(t("local.playing.continue"), () => confirmation.close(), {
                    variant: "secondary", autofocus: true, ...test("continue-playing"),
                }),
                button(t("local.playing.confirmReveal"), () => {
                    if (!confirmation.open) return;
                    confirmation.close();
                    advance(state.players[0].id, "reveal_roles");
                }, test("confirm-reveal")))));
        const actions = el("div", { class: "cluster local-playing-actions" }, startVoting, showRoles);
        if (state.question) {
            stage.append(renderQuestionSummary(state, actions), confirmation);
            return;
        }
        const starter = state.players.find(({ id }) => id === state.firstClueGiverId);
        stage.append(el("section", { class: "panel local-playing-card" },
            el("div", { class: "local-playing-art", "aria-hidden": "true" }, el("span", {})),
            el("div", { class: "stack local-playing-copy" },
                el("header", { class: "page-header" },
                    el("h1", { tabindex: "-1", ...test("first-clue-giver") }, t("local.playing.starter", { name: starter.name })),
                    paragraph(t("local.playing.prompt"))),
                actions), confirmation));
    }

    function renderQuestionSummary({ question, result, players: roster }, actions = null) {
        const questionHeading = el(result ? "h2" : "h1", { id: "local-main-question", tabindex: "-1" }, question.text);
        const tableClass = {
            player: "local-answer-table",
            unbounded: "local-answer-table local-answer-table--unbounded",
        }[question.answerType] ?? "local-answer-table local-answer-table--number";
        const answers = el("table", { class: tableClass, "aria-labelledby": questionHeading.id },
            el("thead", {}, el("tr", {},
                el("th", { scope: "col" }, t("local.result.column.participant")),
                result ? el("th", { scope: "col" }, t("local.result.column.role")) : null,
                el("th", { scope: "col" }, t("local.question.answerColumn")))),
            el("tbody", {}, question.answers.map(({ playerId, name, value }) =>
                el("tr", {}, el("th", { scope: "row" }, name),
                    result ? el("td", {}, resultRole(result.roles[playerId])) : null,
                    el("td", {}, value)))));
        const section = el("section", {
            class: "panel stack local-question-summary", ...test("question-summary"),
        }, questionHeading);
        if (result) {
            const imposter = roster.find(({ id }) => id === result.imposterId);
            section.append(el("div", { class: "stack local-alternative-question" },
                el("h3", { ...test("question-imposter") }, t("local.question.imposter", { name: imposter.name })),
                el("p", { ...test("alternative-question") }, result.alternativeQuestion)));
        }
        section.append(answers);
        if (actions) section.append(paragraph(t("local.question.discuss")), actions);
        return section;
    }

    function renderVoteResult(state) {
        const { voteTotals, voteWinner, winnerTeam } = state.result;
        const outcome = voteWinner === null
            ? t("local.vote.tie")
            : t("local.vote.most", { name: voteOptionName(state, voteWinner) });
        const rows = Object.entries(voteTotals).sort(([, a], [, b]) => b - a).map(([id, count]) =>
            el("tr", {}, el("th", { scope: "row" }, voteOptionName(state, id)), el("td", {}, count)));
        return el("section", { class: "panel stack local-vote-result", ...test("vote-result") },
            el("h2", {}, t("local.vote.result")),
            el("p", { class: "local-vote-winner" }, t("local.vote.winner." + winnerTeam)),
            paragraph(outcome),
            el("table", { "aria-label": t("local.vote.result") },
                el("thead", {}, el("tr", {},
                    el("th", { scope: "col" }, t("local.vote.option")),
                    el("th", { scope: "col" }, t("local.vote.count")))),
                el("tbody", {}, rows)));
    }

    function resultRole(role) {
        return el("span", { class: "local-result-role", "data-role": role }, ctx.roleName(role));
    }

    function renderWordResult(stage, state, actions) {
        const { result } = state;
        const categoryText = Object.hasOwn(categoryNames, result.category) ? categoryNames[result.category] : result.category;
        const wordGroup = el("div", { class: "local-result-words" },
            el("dt", {}, t(result.pairedWord ? "local.result.words" : "local.card.word")),
            el("dd", { class: "local-card-value", lang: settings.language }, result.word));
        if (result.pairedWord) {
            wordGroup.append(el("dd", { class: "local-card-value", lang: settings.language }, result.pairedWord));
        }
        const words = el("dl", { class: "local-result-data" }, wordGroup,
            categoryText ? el("div", { class: "local-result-detail" },
                el("dt", {}, t("local.result.category")), el("dd", {}, categoryText)) : null,
            el("div", { class: "local-result-detail" },
                el("dt", {}, t("local.result.mode")), el("dd", {}, ctx.modeName(result.mode))));

        const rows = state.players.map(({ id, name }) => {
            const { word, hint } = result.cardContents[id];
            const value = word ?? (hint ? t("local.result.hint", { hint }) : t("local.result.empty"));
            return el("tr", {}, el("th", { scope: "row" }, name),
                el("td", {}, resultRole(result.roles[id])),
                el("td", { lang: settings.language }, value));
        });
        const roles = el("table", { class: "local-result-table" },
            el("thead", {}, el("tr", {},
                el("th", { scope: "col" }, t("local.result.column.participant")),
                el("th", { scope: "col" }, t("local.result.column.role")),
                el("th", { scope: "col" }, t("local.result.column.card")))),
            el("tbody", {}, rows));

        stage.append(
            el("section", { class: "panel stack local-result-reveal" }, words,
                result.reused ? paragraph(t("local.result.reused")) : ""),
            actions,
            el("section", { class: "panel stack local-result-roles" }, el("h2", {}, t("local.result.roles")), roles));
    }

    function renderResult(stage, state) {
        const replayError = el("p", { class: "error", "aria-live": "polite" });
        const setup = button(t("local.result.settings"), returnToSetup, { variant: "secondary" });
        const next = button(t("local.result.next"), () => void beginRound(roundSelection, replayError, () => {
            next.disabled = starting;
            setup.disabled = starting;
            if (starting) replayError.textContent = t("local.setup.loading");
        }), test("next-round"));
        stage.setAttribute("data-testid", "local-result");
        stage.append(heading(t("local.result.title")));
        if (state.result.voteTotals) stage.append(renderVoteResult(state));
        const actions = el("div", { class: "stack local-result-actions" },
            el("div", { class: "cluster" }, next, setup), replayError);
        if (state.question) stage.append(renderQuestionSummary(state), actions);
        else renderWordResult(stage, state, actions);
    }

    function concealPrivate() {
        if (!privateOpen || !round) return;
        privateOpen = false;
        renderRound({ focus: false });
    }

    function advance(id, action, data) {
        if (signal.aborted || (["ack_role", "answer", "vote"].includes(action) && !privateOpen)) return;
        if (privateOpen) {
            privateOpen = false;
            root.querySelector(".local-private-content")?.remove();
        }

        try {
            round.act(id, action, data);
        } catch {
            renderRound({ error: t("local.error.action") });
            return;
        }
        if (round.phase === "aborted" || round.phase === "reveal") {
            previousRoles = round.roleAssignments();
            try {
                sessionStorage.setItem(lastRoundRolesKey, JSON.stringify(previousRoles));
            } catch {
                // Keep the previous roles in memory if session storage is unavailable.
            }
            liveGames?.finish();
            clearSavedRound();
        } else {
            saveActiveRound();
        }
        if (round.phase === "aborted") {
            returnToSetup();
            return;
        }
        if (round.phase === "reveal") {
            rememberWords(round.publicState().result);
            ctx.setRoundActive(false);
            ctx.feedback("finish");
        } else {
            if (action === "answer") liveGames?.updateStatus(round.liveStatus());
            else liveGames?.updatePhase(round.phase === "voting" ? "playing" : round.phase);
            ctx.feedback("advance");
        }
        renderRound();
    }

    function returnToSetup() {
        renderSetup();
        window.scrollTo(0, 0);
        root.querySelector("h1")?.focus({ preventScroll: true });
    }

    const concealOnHidden = () => {
        if (document.hidden) concealPrivate();
        else liveGames?.refresh();
    };
    const concealOnRestore = (event) => {
        if (!event.persisted) return;
        concealPrivate();
        liveGames?.refresh();
    };
    function refreshSetup() {
        if (root.dataset.localPhase === "setup" && !starting) renderSetup();
    }

    window.addEventListener("blur", concealPrivate, { signal });
    window.addEventListener("pagehide", concealPrivate, { signal });
    window.addEventListener("pageshow", concealOnRestore, { signal });
    if (liveGames) window.addEventListener("online", liveGames.refresh, { signal });
    window.addEventListener("popstate", concealPrivate, { signal, capture: true });
    window.addEventListener("imposter:custom-content", refreshSetup, { signal });
    document.addEventListener("visibilitychange", concealOnHidden, { signal });
    document.addEventListener("freeze", concealPrivate, { signal });
    ctx.setNavigationGuard(() => {
        concealPrivate();
        root.querySelector(".local-round-dialog[open]")?.close();
    });

    if (restoreActiveRound()) {
        ctx.setRoundActive(true);
        renderRound();
    } else {
        renderSetup();
    }
    return () => {
        editor?.destroy();
        liveGames?.detach();
        if (round && round.phase !== "reveal") ctx.setRoundActive(false);
        round = null;
    };
}

