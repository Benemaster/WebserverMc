const minecraftLog = document.querySelector("[data-minecraft-log]");
const minecraftLogStatus = document.querySelector("[data-minecraft-log-status]");

if (minecraftLog && minecraftLogStatus) {
  let refreshing = false;

  async function refreshMinecraftLog() {
    if (refreshing || document.hidden) return;
    refreshing = true;

    try {
      const response = await fetch("/api/admin/minecraft/logs", {
        cache: "no-store",
        headers: { Accept: "application/json" },
      });
      const result = await response.json();
      if (!response.ok) {
        throw new Error(result.error || `Log request failed (${response.status})`);
      }

      if (!result.available) {
        minecraftLog.textContent = "Noch keine Serverausgabe vorhanden.";
        minecraftLogStatus.textContent = "Warte auf Serverlog";
        return;
      }

      const wasAtBottom =
        minecraftLog.scrollHeight - minecraftLog.scrollTop - minecraftLog.clientHeight < 24;
      minecraftLog.textContent = result.lines.join("\n") || "(Noch keine Logzeilen.)";
      if (wasAtBottom) minecraftLog.scrollTop = minecraftLog.scrollHeight;
      minecraftLogStatus.textContent = `Live · ${new Date().toLocaleTimeString("de-DE")}`;
    } catch (error) {
      minecraftLogStatus.textContent = "Log nicht erreichbar";
      minecraftLog.textContent = error.message;
      console.error("Could not refresh Minecraft log:", error);
    } finally {
      refreshing = false;
    }
  }

  refreshMinecraftLog();
  window.setInterval(refreshMinecraftLog, 2000);
}
