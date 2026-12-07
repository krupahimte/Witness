// Copy buttons for recipe commands, opening a run's row when its mark is
// followed, and live updates while reruns are in progress.
document.addEventListener("click", async (event) => {
  const button = event.target.closest("button.copy");
  if (!button) return;
  const pre = document.getElementById(button.dataset.copy);
  const label = button.querySelector("span");
  try {
    await navigator.clipboard.writeText(pre.textContent);
    label.textContent = "Copied";
  } catch {
    const range = document.createRange();
    range.selectNodeContents(pre);
    const selection = getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    label.textContent = "Selected: press Ctrl+C";
  }
  setTimeout(() => { label.textContent = "Copy"; }, 2200);
});

function openTarget() {
  const id = decodeURIComponent(location.hash.slice(1));
  if (!id.startsWith("run-")) return;
  const row = document.getElementById(id);
  if (!row) return;
  const details = row.querySelector("details");
  if (details) details.open = true;
  row.classList.remove("flash");
  void row.offsetWidth;
  row.classList.add("flash");
}
addEventListener("hashchange", openTarget);
addEventListener("DOMContentLoaded", openTarget);

// While running: swap only the evidence board, the verdict, the status line
// and the audit log, so open disclosures, focus and scroll stay where they are.
// When the investigation finishes, load the final page once.
const LIVE = ["live-meta", "live-board", "live-verdict", "live-decision", "live-audit"];
addEventListener("DOMContentLoaded", () => {
  const every = Number(document.body.dataset.live);
  if (!every) return;
  const tick = async () => {
    try {
      const response = await fetch(location.pathname, { cache: "no-store" });
      if (!response.ok) throw new Error(response.status);
      const next = new DOMParser().parseFromString(await response.text(), "text/html");
      if (!next.body.dataset.live) { location.reload(); return; }
      for (const id of LIVE) {
        const now = document.getElementById(id);
        const fresh = next.getElementById(id);
        if (!now || !fresh || now.innerHTML === fresh.innerHTML) continue;
        if (now.contains(document.activeElement)) continue; // never pull focus away
        now.replaceWith(fresh);
        fresh.classList.add("live-swap");
      }
    } catch {
      // the server may be restarting; try again on the next tick
    }
    setTimeout(tick, every);
  };
  setTimeout(tick, every);
});
