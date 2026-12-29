// Keep existing panel bookmarks and installed windows working after the public home changes.
const panelPages = new Set([
  "accounts", "capture", "data", "help", "notification", "price-chart", "project",
  "research", "security", "sms", "workspace",
])
function openExistingPanel() {
  const page = location.hash.slice(1).split("/")[0]
  const isPanelPage = panelPages.has(page)
  if (isPanelPage || matchMedia("(display-mode: standalone)").matches || navigator.standalone === true) {
    location.replace("/login" + (isPanelPage ? location.hash : ""))
  }
}
addEventListener("hashchange", openExistingPanel)
openExistingPanel()
