const games = document.querySelector("#admin-games");
const updateError = document.querySelector("#admin-update-error");
const dateTime = new Intl.DateTimeFormat("sv-SE", { dateStyle: "short", timeStyle: "medium" });
let refreshing = false;
let lastHtml = games.innerHTML;

function showLocalTimes() {
  for (const time of games.querySelectorAll("time")) {
    time.textContent = dateTime.format(new Date(time.dateTime));
  }
}

async function refreshGames() {
  if (refreshing) return;
  refreshing = true;
  try {
    const response = await fetch(games.dataset.gamesUrl, {
      headers: { Accept: "text/html" },
      signal: AbortSignal.timeout(5000),
    });
    if (response.status === 401) {
      games.replaceChildren();
      window.location.replace(games.dataset.loginUrl);
      return;
    }
    if (!response.ok) throw new Error("Kunde inte hämta omgångar");

    const html = await response.text();
    if (html !== lastHtml) {
      games.innerHTML = html;
      lastHtml = html;
      showLocalTimes();
    }
    updateError.hidden = true;
  } catch {
    updateError.textContent = "Kunde inte uppdatera. Visar de senast hämtade uppgifterna.";
    updateError.hidden = false;
  } finally {
    refreshing = false;
  }
}

showLocalTimes();
window.setInterval(() => {
  if (!document.hidden) refreshGames();
}, 5000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refreshGames();
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) refreshGames();
});
