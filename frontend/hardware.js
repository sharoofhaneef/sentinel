let lastMemoriesSaved = null;

function setBar(barId, valueId, percent, label) {
  document.getElementById(barId).style.width = `${Math.min(percent, 100)}%`;
  document.getElementById(valueId).textContent = label;
}

function connectHardwareSocket() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws/stats`);

  ws.onmessage = (event) => {
    const s = JSON.parse(event.data);
    setBar("cpu-bar", "cpu-val", s.cpu_percent, `CPU ${s.cpu_percent.toFixed(0)}%`);
    const ramPercent = (s.ram_used_gb / s.ram_total_gb) * 100;
    setBar("ram-bar", "ram-val", ramPercent, `RAM ${s.ram_used_gb.toFixed(1)}/${s.ram_total_gb.toFixed(1)}GB`);
    // vram_* are null on machines with no NVIDIA GPU - show the bar empty
    // rather than crashing the whole stats socket on a missing reading.
    if (s.vram_total_gb) {
      const vramPercent = (s.vram_used_gb / s.vram_total_gb) * 100;
      setBar("vram-bar", "vram-val", vramPercent, `VRAM ${s.vram_used_gb.toFixed(1)}/${s.vram_total_gb.toFixed(1)}GB`);
    } else {
      setBar("vram-bar", "vram-val", 0, "VRAM n/a");
    }
    document.getElementById("toks-val").textContent = s.busy
      ? `${s.tokens_per_sec.toFixed(1)} tok/s`
      : s.tokens_per_sec
        ? `${s.tokens_per_sec.toFixed(1)} tok/s (last)`
        : "idle";
    if (typeof s.memories_saved === "number") {
      if (lastMemoriesSaved !== null && s.memories_saved > lastMemoriesSaved) {
        window.notifyMemorySaved?.();
      }
      lastMemoriesSaved = s.memories_saved;
    }
  };

  ws.onclose = () => {
    setTimeout(connectHardwareSocket, 2000);
  };
}

connectHardwareSocket();
