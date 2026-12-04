const heartbeatMs = 20_000;
const closeRetryMs = 24 * 60 * 60 * 1_000;
const closeKeyPrefix = "imposter:liveGameClose:";
const tokenPattern = /^[0-9a-f]{64}$/u;

export function createLiveGameReporter() {
    let active;
    const pending = new Map();
    const closing = new Set();
    try {
        for (const key of Object.keys(localStorage)) {
            if (!key.startsWith(closeKeyPrefix)) continue;
            const token = key.slice(closeKeyPrefix.length);
            if (tokenPattern.test(token)) pending.set(token, Number(localStorage.getItem(key)));
        }
    } catch {
        // A pending closure can still be retried while the page is open.
    }

    function forgetClosure(token) {
        pending.delete(token);
        try {
            localStorage.removeItem(closeKeyPrefix + token);
        } catch {
            // Browser storage may be unavailable.
        }
    }

    function retryClosures() {
        const now = Date.now();
        for (const [token, expires] of pending) {
            if (!(expires > now)) {
                forgetClosure(token);
                continue;
            }
            if (closing.has(token)) continue;
            closing.add(token);
            void fetch("/api/live-games", {
                method: "DELETE",
                mode: "same-origin",
                credentials: "omit",
                redirect: "error",
                headers: { Authorization: `Bearer ${token}` },
                keepalive: true,
            }).then((response) => {
                if (response.status === 204) forgetClosure(token);
            }).catch(() => {}).finally(() => closing.delete(token));
        }
    }

    function refresh() {
        retryClosures();
        if (!active) return;
        const { token, status, controller } = active;
        void fetch("/api/live-games", {
            method: "PUT",
            mode: "same-origin",
            credentials: "omit",
            redirect: "error",
            headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
            body: JSON.stringify(status),
            signal: controller.signal,
        }).catch(() => {});
    }

    function finish() {
        if (!active) return;
        const { token, controller } = active;
        active = undefined;
        controller.abort();
        const expires = Date.now() + closeRetryMs;
        pending.set(token, expires);
        try {
            localStorage.setItem(closeKeyPrefix + token, String(expires));
        } catch {
            // The token stays in memory for retries on this page.
        }
        retryClosures();
    }

    const heartbeat = setInterval(refresh, heartbeatMs);
    retryClosures();

    return {
        get token() {
            return active?.token;
        },
        start(status, savedToken) {
            if (!status) return;
            active?.controller.abort();
            let token = savedToken;
            if (typeof token !== "string" || !tokenPattern.test(token)) {
                const bytes = crypto.getRandomValues(new Uint8Array(32));
                token = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
            }
            active = { token, status: { ...status }, controller: new AbortController() };
            refresh();
        },
        updatePhase(phase) {
            if (!active || active.status.phase === phase) return;
            active.status.phase = phase;
            refresh();
        },
        updateStatus(status) {
            if (!active || !status) return;
            active.status = status;
            refresh();
        },
        refresh,
        finish,
        detach() {
            clearInterval(heartbeat);
            active?.controller.abort();
            active = undefined;
        },
    };
}
