// Drawer plumbing for the sessions and memory panels.
//
// Both used to be permanent columns, which cost 500px of a 1000px window before
// a single word of the conversation was drawn. They overlay now, and only one
// is open at a time: on a window this size two open drawers would leave the
// reading column narrower than the panels flanking it.
//
// `hidden` is the single source of truth for open/closed. Anything that wants
// to know should ask isDrawerOpen() rather than reading a class, and anything
// that needs to react to opening should listen for the "drawer:open" event.

const scrimEl = document.getElementById("scrim");

function isDrawerOpen(id) {
  return !document.getElementById(id).hidden;
}

function closeDrawers() {
  for (const drawer of document.querySelectorAll(".drawer")) drawer.hidden = true;
  scrimEl.hidden = true;
}

function openDrawer(id) {
  const wasOpen = isDrawerOpen(id);
  closeDrawers();
  if (wasOpen) return; // clicking the same trigger twice closes it
  document.getElementById(id).hidden = false;
  scrimEl.hidden = false;
  document.dispatchEvent(new CustomEvent("drawer:open", { detail: id }));
}

scrimEl.addEventListener("click", closeDrawers);

for (const btn of document.querySelectorAll("[data-close-drawer]")) {
  btn.addEventListener("click", closeDrawers);
}

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closeDrawers();
});

document.getElementById("sessions-btn").addEventListener("click", () => {
  openDrawer("sessions-drawer");
});
document.getElementById("memory-btn").addEventListener("click", () => {
  openDrawer("memory-drawer");
});
