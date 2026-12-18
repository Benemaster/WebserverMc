async function updateMetrics() {
  try {
    const response = await fetch("/api/stats", { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error(`Metrics request failed (${response.status})`);
    const metrics = await response.json();

    for (const key of ["cpu_usage", "ram_usage", "disk_usage"]) {
      const element = document.querySelector(`[data-metric="${key}"]`);
      if (element) element.textContent = `${Math.round(metrics[key])}%`;
    }

    const uptime = document.querySelector("[data-uptime]");
    if (uptime) uptime.textContent = `${metrics.host_uptime} seconds`;
  } catch (error) {
    console.error("Could not refresh host metrics:", error);
  }
}

if (document.querySelector("[data-metric]")) {
  window.setInterval(updateMetrics, 15000);
}
