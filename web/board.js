"use strict";
const byId = id => document.getElementById(id);
const make = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
};
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  use.setAttribute("href", "#" + name);
  svg.setAttribute("aria-hidden", "true");
  svg.append(use);
  return svg;
}
const labels = {
  healthy: "Online", reachable: "Reachable", unknown: "Unknown", inactive: "Inactive",
  active: "Active", failed: "Failed", unreachable: "Unreachable", unconfigured: "Not set",
  recent: "Recent", stale: "Stale", online: "Online", offline: "Offline", starting: "Starting",
  stopping: "Stopping", up: "Interface up", down: "Interface down", disabled: "Off"
};
function badge(key, label, tone) {
  const colour = ["healthy","reachable","active","online"].includes(key) ? "good" :
    ["unreachable","down","offline","failed"].includes(key) ? "bad" :
    ["stale","starting","stopping","inactive"].includes(key) ? "warn" : "";
  return make("span", "status " + (tone ?? colour), label || labels[key]);
}
const gib = n => (n / (1024 ** 3)).toFixed(1);
const duration = s => s >= 86400 ? Math.floor(s/86400)+"d "+Math.floor(s/3600)%24+"h" :
  s >= 3600 ? Math.floor(s/3600)+"h "+Math.floor(s/60)%60+"m" :
  s >= 60 ? Math.floor(s/60)+"m" : "<1m";

function metrics(m = {}) {
  byId("uptime").textContent = m.uptime == null ? "Uptime unknown" : "Up for " + duration(m.uptime);
  function stat(label, value, unit, detail, percent) {
    const node = make("div", "stat", label);
    const big = make("div", "value", value ?? "—");
    if (value != null && unit) big.append(make("small", "", unit));
    node.append(big, make("div","secondary", detail || "Unavailable"));
    if (percent != null) {
      const bar = make("progress");
      bar.max = 100;
      bar.value = percent;
      bar.setAttribute("aria-label", label);
      node.append(bar);
    }
    return node;
  }
  function capacity(label, pair) {
    if (!pair) return stat(label);
    const [amount, total] = pair;
    const percent = 100 * amount / total;
    return stat(label, percent.toFixed(1), "%", gib(amount)+" of "+gib(total)+" GiB", percent);
  }
  byId("stats").replaceChildren(
    capacity("Storage free", m.disk), capacity("RAM used", m.ram),
    stat("CPU temperature", m.temperature?.toFixed(1), " °C", m.temperature != null && "Thermal zone 0"),
    stat("System load", m.load?.toFixed(2), "", m.load != null && "1 minute average")
  );
}

function applications(apps, available) {
  const reachable = apps.filter(a => a.probe === "reachable").length;
  const checked = apps.filter(a => ["reachable","unreachable"].includes(a.probe)).length;
  byId("count").textContent = available && checked ? reachable+" of "+checked+" reachable" : "";
  const focused = [...byId("apps").children].indexOf(document.activeElement);
  byId("apps").replaceChildren(...apps.map(app => {
    const tile = make("a", "tile");
    const link = new URL(location.origin);
    link.port = app.port;
    link.pathname = app.path;
    tile.href = link.href;
    const top = make("div","tile-top");
    const box = make("span","icon "+app.icon);
    box.append(icon(app.icon));
    top.append(box, icon("arrow"));
    const state = available ? app.status : "unknown";
    if (available) tile.title = "Local TCP · "+labels[app.probe]+" / Service · "+labels[app.service];
    tile.append(top, make("span","app-title",app.name), badge(state));
    return tile;
  }));
  if (focused >= 0) byId("apps").children[focused]?.focus({preventScroll:true});
}

function row(label, detail, status) {
  const node = make("div","row");
  const body = make("div","",label);
  if (detail) body.append(make("div","secondary",detail));
  node.append(body,status);
  return node;
}
function localDate(ts, seconds = false) {
  return new Date(ts*1000).toLocaleString(undefined,
    {dateStyle:"medium",timeStyle:seconds ? "medium" : "short"});
}

function network(n = {}) {
  const wire = labels[n.wireguard || "unknown"].toLowerCase();
  const kill = labels[n.kill || "unknown"].toLowerCase();
  const recent = n.handshakeState === "recent";
  const handshake = n.handshake ? localDate(n.handshake,true) :
    n.handshakeState === "never" ? "No handshake since startup" : "No current reading";
  const ruleState = n.rules === "matched" ? badge("", "Rules match", "good") :
    n.rules === "mismatch" ? badge("", "Check rules", "bad") : badge("unknown","Unverified");
  const ruleText = n.rules === "matched" ? "Forwarding and DNS rules match" :
    n.rules === "mismatch" ? "Expected rules missing or different" : "No verified rule match";
  byId("network").replaceChildren(
    row("Tailscale", "Local node status", badge(n.mesh || "unknown")),
    row("Mullvad", "WireGuard unit "+wire+" · Exit unverified", badge(n.interface || "unknown")),
    row("Last handshake", handshake, recent ? badge("", "Under 5 min", "good") :
      n.handshakeState === "stale" ? badge("", "5 min or more", "warn") :
      n.handshakeState === "never" ? badge("", "None", "warn") : badge("unknown")),
    row("Kill switch", "Unit "+kill+" · "+ruleText, ruleState)
  );
}
function storage(schedule = {}) {
  const {backup = {}, check = {}, mounted, hours} = schedule;
  const section = byId("storage");
  const rows = byId("storage-rows");
  section.hidden = !schedule.backup && !schedule.check;
  rows.replaceChildren();
  if (section.hidden) return;
  const issues = {
    drive:"Check USB drive", readonly:"Read-only drive", repository:"Check repository",
    partial:"Incomplete", backup:"Backup failed", verification:"Unverified",
    retention:"Cleanup failed", integrity:"Check failed", configuration:"Check settings",
    failed:"Failed", interrupted:"Interrupted", sources:"Check sources"
  };
  function outcome(item) {
    if (issues[item.result]) return badge("", issues[item.result], "bad");
    if (item.result === "running") return badge("", "Running", "warn");
    if (item.result === "ok") return badge("", "Passed", "good");
    return badge("unknown", item.attempt ? "Unknown" : "No result yet");
  }
  function scheduleRow(title,item) {
    return row(title, item.next ? "Next · "+localDate(item.next) : "No next run reported",
      badge(item.timer || "unknown",item.timer === "active" ? "Enabled" : null));
  }
  const checked = check.success ? "Last pass · "+localDate(check.success) : "No confirmed pass";
  rows.append(
    row("Backup drive","Warning after "+hours+" hours",mounted === true ? badge("", "Mounted", "good") :
        mounted === false ? badge("", "Not mounted", "bad") : badge("unknown")),
    scheduleRow("Daily backup",backup),
    row("Last backup attempt",backup.attempt ? localDate(backup.attempt) : "Awaiting first run",outcome(backup)),
    row("Last successful backup",backup.success ? localDate(backup.success) : "No confirmed backup yet",
        backup.success ? (backup.overdue ? badge("", "Overdue", "bad") : badge("", "Recent", "good")) :
        badge("unknown")),
    scheduleRow("Monthly full check",check),
    row("Repository integrity",checked,check.overdue && !issues[check.result] && check.result !== "running" ?
      badge("", "Overdue", "warn") : outcome(check))
  );
}

function tasks(job = {}, backup = {}, usb = {}, schedule = {}) {
  storage(schedule);
  const automated = schedule.backup || schedule.check;
  const running = job.unit === "starting" || job.unit === "active";
  const rows = [
    row(job.name || "Monitor", job.unit === "failed" ? "Most recent run failed" :
      running ? "Run in progress" : job.unit === "inactive" ? "Idle between runs" : "Run state unknown",
      job.unit === "failed" ? badge("failed","Run failed") :
        badge(job.timer || "unknown", job.timer === "active" ? "Scheduled" : null)),
    row("Last successful run", job.last ? localDate(job.last) : "No confirmed completion",
      job.last ? badge("", "Exited OK", "good") : badge("unknown")),
    row("Next run", job.next ? localDate(job.next) : "No upcoming time reported",
      job.next ? badge("", "Upcoming", "good") : badge("unknown"))
  ];
  if (usb.checked && !automated) {
    rows.push(row("USB backup drive", "Checked "+localDate(usb.checked)+" · Warning after "+usb.hours+"h",
      usb.mounted === true ? badge("", "Mounted", "good") : usb.mounted === false ?
      badge("", "Not mounted", "bad") : badge("unknown")));
    rows.push(row("Last imported snapshot", usb.snapshot ? localDate(usb.snapshot)+" · Completeness unverified" :
      "No snapshot date", usb.snapshotStale ? badge("", "Overdue", "warn") :
      usb.snapshot ? badge("", "Imported") : badge("unknown")));
    rows.push(row("Last successful backup", usb.success ? localDate(usb.success)+" · Reported by backup hook" :
      "No successful exit recorded", usb.successStale ? badge("", "Overdue", "bad") :
      usb.success ? badge("", "Reported", "good") : badge("unknown")));
  }
  if (backup.timer && (backup.timer !== "unknown" || backup.state !== "unconfigured")) {
    rows.push(row("LedgerHome timer", "Separate backup schedule", badge(backup.timer)));
  }
  if (backup.state !== "unconfigured" || (!usb.checked && !automated)) {
    const text = backup.timestamp ? localDate(backup.timestamp)+" · Marker only" :
      backup.state === "unconfigured" ? "USB metadata or success marker required" : "No reliable timestamp";
    rows.push(row(usb.checked || automated ? "LedgerHome backup" : "Last backup", text,
      badge(backup.state || "unknown",backup.state === "stale" ? "Overdue" : null)));
  }
  byId("tasks").replaceChildren(...rows);
}

let timer, expiry, previous, deadline = 0;
function unavailable(message) {
  byId("error").hidden = false;
  byId("error").textContent = message;
  byId("update").textContent = "No current data";
  byId("interval").textContent = "";
  metrics();
  applications(previous?.apps || [], false);
  network();
  tasks({name:previous?.job.name});
  deadline = 0;
}
async function refresh() {
  const button = byId("refresh");
  if (button.disabled) return;
  clearTimeout(timer);
  button.disabled = true;
  let delay = 10;
  const controller = new AbortController();
  const cancel = setTimeout(() => controller.abort(), 4500);
  const start = Date.now();
  try {
    const response = await fetch("/api/status", {headers:{"X-Board":"1"}, signal:controller.signal});
    if (!response.ok) throw Error();
    const data = await response.json();
    if (data.state === "starting") {
      delay = 2;
      unavailable("Waiting for the first system check…");
    } else {
      if (data.state !== "ready" || start + data.ttl*1000 <= Date.now()) throw Error();
      previous = data;
      byId("error").hidden = true;
      byId("update").textContent = "Checked "+new Date(data.time*1000).toLocaleTimeString(
        undefined,{hour:"2-digit", minute:"2-digit", second:"2-digit"});
      byId("interval").textContent = "Checks every "+data.interval+"s";
      metrics(data.metrics);
      applications(data.apps, true);
      network(data.network);
      tasks(data.job,data.backup,data.usb,data.schedule);
      deadline = start + data.ttl*1000;
      clearTimeout(expiry);
      expiry = setTimeout(() => unavailable("Readings expired. Waiting for new checks…"), deadline-Date.now());
      delay = Math.min(data.interval, Math.max(2, data.ttl-8));
    }
  } catch {
    unavailable("Can’t get current readings. Retrying automatically…");
  } finally {
    clearTimeout(cancel);
    timer = setTimeout(refresh, delay*1000);
    setTimeout(() => { button.disabled = false; }, 450);
  }
}
byId("refresh").addEventListener("click",refresh);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) {
    if (deadline && deadline <= Date.now()) unavailable("Updating readings…");
    refresh();
  }
});
refresh();
