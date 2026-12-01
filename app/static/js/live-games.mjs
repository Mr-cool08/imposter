const heartbeatMs = 20_000;

export function createLiveGameReporter() {
    let active;
    let heartbeat;

    function refresh() {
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

    function stop() {
        if (!active) return;
        const { token, controller } = active;
        active = undefined;
        clearInterval(heartbeat);
        controller.abort();
        void fetch("/api/live-games", {
            method: "DELETE",
            mode: "same-origin",
            credentials: "omit",
            redirect: "error",
            headers: { Authorization: `Bearer ${token}` },
            keepalive: true,
        }).catch(() => {});
    }

    return {
        start(status) {
            stop();
            if (!status) return;
            const bytes = crypto.getRandomValues(new Uint8Array(32));
            const token = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
            active = { token, status: { ...status }, controller: new AbortController() };
            refresh();
            heartbeat = setInterval(refresh, heartbeatMs);
        },
        updatePhase(phase) {
            if (!active || active.status.phase === phase) return;
            active.status.phase = phase;
            refresh();
        },
        refresh,
        stop,
    };
}
