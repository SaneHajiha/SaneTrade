// Keep existing panel bookmarks and installed windows working after the public home changes.
const panelPages = new Set([
  "accounts", "capture", "data", "help", "notification", "price-chart", "project",
  "research", "security", "sms", "workspace",
])
const page = location.hash.slice(1).split("/")[0]
if (panelPages.has(page) || matchMedia("(display-mode: standalone)").matches || navigator.standalone === true) {
  location.replace("/login" + (panelPages.has(page) ? location.hash : ""))
}
