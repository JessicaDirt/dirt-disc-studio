/* SPDX-FileCopyrightText: 2026 Dirt Disc Studio contributors
   SPDX-License-Identifier: GPL-3.0-or-later */
"use strict";

const el = id => document.getElementById(id);
const audio = el("audio");
const selected = new Map();
let visible = [];
let entries = [];
let projectId = "";
let activeGroup = null;
let groupTotal = 0;
let offset = 0;
let queue = [];
let playing = -1;
let dragged = -1;
let dirty = false;
let searchVersion = 0;
let jobsVersion = 0;
let jobsOffset = 0;
const jobsPageSize = 25;
let scanWasRunning = false;
let noticeTimer;

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function button(label, action, disabled = false) {
  const control = node("button", label);
  control.disabled = disabled;
  control.addEventListener("click", () => Promise.resolve().then(action).catch(report));
  return control;
}

function notice(text) {
  clearTimeout(noticeTimer);
  el("notice").textContent = text;
  el("notice").hidden = false;
  noticeTimer = setTimeout(() => { el("notice").hidden = true; }, 9000);
}

function report(error) { notice(error.message || String(error)); }

async function api(path, method = "GET", body) {
  const response = await fetch("/api/" + path, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body)
  });
  if (response.status === 204) return null;
  const result = await response.json();
  if (!response.ok) {
    const detail = result.detail;
    throw new Error(Array.isArray(detail) ? detail.map(item => item.msg).join(". ") : detail || response.statusText);
  }
  return result;
}

function listen(id, action, event = "click") {
  el(id).addEventListener(event, e => {
    try { Promise.resolve(action(e)).catch(report); } catch (error) { report(error); }
  });
}

function countLabel(count, noun) { return `${count} ${noun}${count === 1 ? "" : "s"}`; }

function duration(seconds) {
  seconds = Math.floor(seconds || 0);
  return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
}

function titleArtist(track) { return [track.title, track.artist].filter(Boolean).join(" — "); }

function art(track) {
  const image = node("img");
  image.alt = "";
  image.loading = "lazy";
  image.src = "/api/tracks/" + track.id + "/art";
  image.addEventListener("error", () => image.remove(), { once: true });
  return image;
}

function selectionCount() { el("add-selected").disabled = !selected.size; }

async function loadLibrary() {
  const version = ++searchVersion;
  const group = el("browse").value;
  const showingGroups = group && activeGroup === null;
  const parameters = new URLSearchParams({ q: showingGroups || !group ? el("search").value : "", offset });
  if (group) parameters.set("group", group);
  if (activeGroup !== null) parameters.set("value", activeGroup);
  const data = await api((showingGroups ? "groups?" : "tracks?") + parameters);
  if (version !== searchVersion) return;
  el("library").replaceChildren();
  el("back").hidden = activeGroup === null;
  el("add-all").hidden = activeGroup === null;
  el("group-name").textContent = activeGroup === null ? "" : activeGroup || "Unknown";
  el("prev-page").disabled = offset === 0;
  el("next-page").disabled = showingGroups ? !data.more : offset + data.items.length >= data.total;
  el("page").textContent = data.items.length ? `${offset + 1}–${offset + data.items.length}` +
    (showingGroups ? "" : ` of ${data.total}`) : "No matches";
  visible = showingGroups ? [] : data.items;
  groupTotal = activeGroup === null ? 0 : data.total;
  el("add-all").disabled = groupTotal > trackLimit() - entries.length;
  for (const item of data.items) {
    const row = node("li", undefined, "row");
    if (showingGroups) {
      row.append(button(`${item.name || "Unknown"} (${item.count})`, () => {
        activeGroup = item.name;
        offset = 0;
        return loadLibrary();
      }));
    } else {
      const check = node("input");
      check.type = "checkbox";
      check.checked = selected.has(item.id);
      check.setAttribute("aria-label", "Select " + item.title);
      check.addEventListener("change", () => {
        if (check.checked) selected.set(item.id, item);
        else selected.delete(item.id);
        selectionCount();
      });
      const name = node("div", undefined, "name");
      name.append(node("strong", item.title), node("span",
        [item.artist, item.album, duration(item.duration), item.format].filter(Boolean).join(" · "), "details"));
      row.append(check);
      if (item.artwork) row.append(art(item));
      row.append(name, button("Play", () => startPlayback(visible, visible.indexOf(item))),
        button("Add", () => add([item])));
    }
    el("library").append(row);
  }
  selectionCount();
}

function isMp3Disc() { return el("disc-format").value === "mp3"; }
function isCassette() { return el("disc-format").value === "cassette"; }
function trackLimit() { return isMp3Disc() || isCassette() ? 999 : 99; }

function cassettePlan() {
  const capacity = Number(el("cassette-minutes").value) * 30;
  const gap = el("cassette-gap").checked ? 3 : 0;
  const fillA = el("cassette-layout").value === "fill_a";
  const lengths = entries.map(track => track.duration || 0);
  const total = lengths.reduce((sum, length) => sum + length, 0);
  let prefix = 0;
  let best = null;
  const lastCut = fillA || lengths.length === 1 ? lengths.length : lengths.length - 1;
  for (let cut = 1; cut <= lastCut; cut++) {
    prefix += lengths[cut - 1];
    const left = prefix + (cut - 1) * gap;
    const right = total - prefix + Math.max(0, lengths.length - cut - 1) * gap;
    if (Math.max(left, right) > capacity) continue;
    if (fillA || !best || Math.abs(left - right) < Math.abs(best.left - best.right)) best = {cut, left, right};
  }
  return {capacity, best};
}
function mebibytes(bytes) { return (bytes / 1048576).toFixed(1) + " MiB"; }

function add(tracks) {
  if (!tracks.length) return;
  if (entries.length + tracks.length > trackLimit()) {
    throw new Error(`This disc type allows at most ${trackLimit()} tracks.`);
  }
  for (const track of tracks) {
    entries.push({
      id: track.id, title: track.title.slice(0, 250), artist: track.artist.slice(0, 250),
      songwriter: (track.songwriter || "").slice(0, 250), composer: (track.composer || "").slice(0, 250),
      isrc: /^[A-Z]{2}[A-Z0-9]{3}\d{7}$/.test(track.isrc) ? track.isrc : "",
      fingerprint: track.fingerprint, duration: track.duration, artwork: track.artwork, format: track.format
    });
  }
  dirty = true;
  renderDisc();
}

function gapSectors() {
  return Math.round(Math.max(0, Math.min(10, Number(el("gap").value))) * 75);
}

function renderCapacity() {
  const mp3 = isMp3Disc();
  const tape = isCassette();
  el("audio-capacity").hidden = mp3 || tape;
  el("data-capacity").hidden = !mp3;
  el("gap-setting").hidden = mp3 || tape;
  el("tape-setting").hidden = !tape;
  el("tape-layout-setting").hidden = !tape;
  el("cassette-gap-setting").hidden = !tape;
  el("normalize-label").textContent = tape ? "Normalize track loudness" : "Normalize volume";
  el("normalize-setting").hidden = mp3;
  el("add-all").disabled = groupTotal > trackLimit() - entries.length;
  el("preview-disc").disabled = !entries.length;
  if (tape) {
    const {capacity, best} = cassettePlan();
    el("meter").max = capacity;
    el("meter").low = capacity * .9;
    el("meter").high = capacity * .98;
    el("meter").value = best ? Math.max(best.left, best.right) : entries.length ? capacity : 0;
    el("capacity-text").textContent = best
      ? `Side A ${duration(best.left)} · Side B ${duration(best.right)} / ${duration(capacity)} per side`
      : entries.length ? "Tracks may exceed the tape capacity in this order" : duration(capacity) + " per side";
    el("compilation").querySelectorAll(".row").forEach((row, index) => {
      row.dataset.side = best && index === 0 ? "Side A" : best && index === best.cut ? "Side B" : "";
    });
    el("build").textContent = "Build cassette";
    el("build").disabled = !entries.length;
    return;
  }
  const estimate = mp3
    ? entries.reduce((sum, track) => sum + (track.format === "MP3"
      ? track.fingerprint[0] : (track.duration || 0) * 40000), entries.length ? 2 * 1048576 : 0)
    : entries.reduce((sum, track) => sum + Math.max(300, Math.ceil((track.duration || 0) * 75)), 0)
      + Math.max(entries.length - 1, 0) * gapSectors();
  const capacity = mp3 ? Number(el("capacity-mib").value) * 1048576 : Number(el("capacity").value) * 60 * 75;
  el("meter").max = capacity;
  el("meter").low = capacity * .9;
  el("meter").high = capacity * .98;
  el("meter").value = Math.min(estimate, capacity);
  const extra = estimate > capacity ? " · Over capacity" : estimate >= capacity * .9 ? " · Near capacity" : "";
  const size = mp3 ? mebibytes(estimate) + " / " + mebibytes(capacity)
    : duration(estimate / 75) + " / " + duration(capacity / 75);
  const count = entries.length > trackLimit() ? ` · ${trackLimit()}-track limit` : "";
  el("capacity-text").textContent = size + extra + count;
  el("build").textContent = mp3 ? "Build MP3 ISO" : "Build CD";
  el("build").disabled = !entries.length || estimate > capacity || entries.length > trackLimit();
}

function move(from, to) {
  if (from === to || from < 0 || to < 0 || to >= entries.length) return;
  entries.splice(to, 0, entries.splice(from, 1)[0]);
  dirty = true;
  renderDisc();
}

function renderDisc() {
  el("compilation").replaceChildren();
  entries.forEach((track, index) => {
    const row = node("li", undefined, "row");
    row.dataset.index = index;
    const handle = node("span", "⠿", "handle");
    handle.draggable = true;
    handle.title = "Drag to reorder";
    handle.addEventListener("dragstart", event => {
      dragged = index;
      event.dataTransfer.setData("text/plain", String(index));
      event.dataTransfer.effectAllowed = "move";
    });
    handle.addEventListener("dragend", () => {
      dragged = -1;
      el("compilation").querySelectorAll(".drag-target").forEach(item => item.classList.remove("drag-target"));
    });
    let touch = null;
    handle.addEventListener("pointerdown", event => {
      if (event.pointerType === "touch") {
        touch = event.pointerId;
        handle.setPointerCapture(touch);
      }
    });
    handle.addEventListener("pointerup", event => {
      if (event.pointerId !== touch) return;
      touch = null;
      const target = document.elementFromPoint(event.clientX, event.clientY)?.closest("#compilation li");
      if (target) move(index, Number(target.dataset.index));
    });
    row.addEventListener("dragover", event => {
      if (dragged < 0) return;
      event.preventDefault();
      row.classList.add("drag-target");
    });
    row.addEventListener("dragleave", () => row.classList.remove("drag-target"));
    row.addEventListener("drop", event => {
      event.preventDefault();
      row.classList.remove("drag-target");
      move(dragged, index);
      dragged = -1;
    });
    const name = node("span", `${index + 1}. ${titleArtist(track)} · ${duration(track.duration)}`, "name");
    const details = node("details");
    details.hidden = isCassette();
    details.append(node("summary", isMp3Disc() ? "Edit MP3 filenames" : "Edit CD-TEXT"));
    const fields = node("div", undefined, "fields");
    const labels = {title: "Track title", artist: "Track artist"};
    if (!isMp3Disc()) Object.assign(labels, {songwriter: "Songwriter", composer: "Composer", isrc: "ISRC"});
    for (const [field, label] of Object.entries(labels)) {
      const wrapper = node("label", label);
      const input = node("input");
      input.value = track[field];
      input.maxLength = field === "isrc" ? 12 : 250;
      input.addEventListener("input", () => {
        track[field] = field === "isrc" ? input.value.toUpperCase() : input.value;
        name.textContent = `${index + 1}. ${titleArtist(track)} · ${duration(track.duration)}`;
        dirty = true;
      });
      wrapper.append(input);
      fields.append(wrapper);
    }
    details.append(fields);
    row.append(handle, name, button("↑", () => move(index, index - 1), index === 0),
      button("↓", () => move(index, index + 1), index === entries.length - 1),
      button("Duplicate", () => {
        entries.splice(index + 1, 0, { ...track });
        dirty = true;
        renderDisc();
      }, entries.length >= trackLimit()),
      button("Remove", () => {
        entries.splice(index, 1);
        dirty = true;
        renderDisc();
      }), details);
    el("compilation").append(row);
  });
  renderCapacity();
}

function projectData() {
  return {
    title: el("title").value, artist: el("artist").value, capacity_minutes: Number(el("capacity").value),
    disc_format: el("disc-format").value, capacity_mib: Number(el("capacity-mib").value),
    cassette_minutes: Number(el("cassette-minutes").value), cassette_gap: el("cassette-gap").checked,
    cassette_layout: el("cassette-layout").value,
    gap_sectors: gapSectors(), normalize: el("normalize").checked,
    tracks: entries.map(({duration, artwork, format, ...track}) => track)
  };
}

async function refreshProjects() {
  const projects = await api("projects");
  el("projects").replaceChildren(new Option("Saved projects", ""));
  for (const project of projects) el("projects").add(new Option(project.title || "Untitled disc", project.id));
  el("projects").value = projects.some(project => project.id === projectId) ? projectId : "";
  el("delete").disabled = !el("projects").value;
}

async function save(duplicate = false) {
  const update = projectId && !duplicate;
  const result = await api(update ? "projects/" + projectId : "projects",
    update ? "PUT" : "POST", projectData());
  projectId = result.id;
  dirty = false;
  await refreshProjects();
  return projectId;
}

async function chooseProject(id) {
  if (!id || (dirty && !confirm("Discard unsaved changes?"))) return;
  const project = await api("projects/" + id);
  const sources = await api("references", "POST", [...new Set(project.tracks.map(track => track.id))]);
  entries = project.tracks.map(track => ({
    ...track, duration: sources[track.id]?.duration || 0, artwork: sources[track.id]?.artwork || 0,
    format: sources[track.id]?.format
  }));
  projectId = id;
  el("title").value = project.title;
  el("artist").value = project.artist;
  el("disc-format").value = project.disc_format || "cdda";
  el("capacity-mib").value = project.capacity_mib || 700;
  el("cassette-minutes").value = project.cassette_minutes || 90;
  el("cassette-gap").checked = project.cassette_gap ?? true;
  el("cassette-layout").value = project.cassette_layout || "balance";
  el("capacity").value = project.capacity_minutes;
  el("gap").value = Math.round(project.gap_sectors / 75 * 1000) / 1000;
  el("normalize").checked = project.normalize;
  dirty = false;
  renderDisc();
}

function reset() {
  if (dirty && !confirm("Discard unsaved changes?")) return;
  dirty = false;
  projectId = "";
  entries = [];
  el("projects").value = "";
  el("delete").disabled = true;
  el("title").value = "";
  el("artist").value = "";
  el("disc-format").value = "cdda";
  el("capacity-mib").value = 700;
  el("cassette-minutes").value = 90;
  el("cassette-gap").checked = true;
  el("cassette-layout").value = "balance";
  el("capacity").value = 80;
  el("gap").value = 2;
  el("normalize").checked = false;
  renderDisc();
}

function startPlayback(tracks, index) {
  queue = [...tracks];
  play(index);
}

function play(index) {
  if (index < 0 || index >= queue.length) return;
  playing = index;
  const track = queue[index];
  el("playing").replaceChildren();
  if (track.artwork) el("playing").append(art(track));
  el("playing").append(titleArtist(track));
  audio.src = "/api/tracks/" + track.id + "/audio";
  audio.play().catch(() => {});
  updateTransport();
}

function updateTransport() {
  el("previous").disabled = playing <= 0;
  el("next").disabled = playing < 0 || playing + 1 >= queue.length;
  el("add-playing").disabled = playing < 0;
}

async function refreshScan() {
  const status = await api("scan");
  el("scan").disabled = status.running;
  el("stats").textContent = status.running ? `Scanning · ${status.processed} checked · ${status.changed} indexed` :
    [countLabel(status.tracks, "track"), countLabel(status.artists, "artist"),
      countLabel(status.albums, "album")].join(" · ") +
    (status.error_count ? ` · ${status.error_count} scan errors` : "");
  if (scanWasRunning && !status.running) {
    await loadLibrary();
    if (status.errors.length) notice(status.errors.join("\n"));
  }
  scanWasRunning = status.running;
}

async function refreshJobs() {
  const version = ++jobsVersion;
  const results = await api(`jobs?offset=${jobsOffset}&limit=${jobsPageSize + 1}`);
  if (version !== jobsVersion) return;
  const jobs = results.slice(0, jobsPageSize);
  const more = results.length > jobsPageSize;
  el("job-pages").hidden = !jobsOffset && !more;
  el("newer-jobs").disabled = jobsOffset === 0;
  el("older-jobs").disabled = !more;
  el("job-page").textContent = `Page ${jobsOffset / jobsPageSize + 1}`;
  const signature = JSON.stringify(jobs);
  if (el("jobs").dataset.signature === signature) return;
  el("jobs").dataset.signature = signature;
  el("jobs").replaceChildren();
  if (!jobs.length) el("jobs").append(node("li", "No builds yet", "details"));
  for (const job of jobs) {
    const row = node("li", undefined, "row");
    row.append(node("span", `${job.filename} · ${job.stage} · ${job.completed}/${job.total} · ${job.progress}%`, "name"));
    if (job.error) row.append(node("span", job.error, "details"));
    if (job.download) {
      const iso = job.filename.endsWith(".iso");
      const size = iso ? mebibytes(job.size_bytes || 0) : job.side_seconds
        ? `Side A ${duration(job.side_seconds[0])} · Side B ${duration(job.side_seconds[1])}`
        : duration(job.duration_seconds);
      row.append(node("span", size, "details"));
      const link = node("a", iso ? "Download ISO" : job.side_seconds ? "Download side WAVs" : "Download ZIP");
      link.href = job.download;
      row.append(link, button("Delete export", async () => {
        if (!confirm(`Permanently delete ${job.filename} (${mebibytes(job.size_bytes)})? The project and build history will stay.`)) return;
        await api("jobs/" + job.id + "/download", "DELETE");
        await refreshJobs();
        notice("Export deleted.");
      }));
    }
    if (job.warnings?.length) row.append(button("CD-TEXT warnings", () => notice(job.warnings.join("\n"))));
    if (["queued", "running"].includes(job.status)) row.append(button("Cancel", async () => {
      await api("jobs/" + job.id + "/cancel", "POST");
    }));
    if (["failed", "cancelled"].includes(job.status)) row.append(button("Retry", async () => {
      await api("jobs/" + job.id + "/retry", "POST");
      await refreshJobs();
    }));
    el("jobs").append(row);
  }
}

listen("older-jobs", () => { jobsOffset += jobsPageSize; return refreshJobs(); });
listen("newer-jobs", () => { jobsOffset = Math.max(0, jobsOffset - jobsPageSize); return refreshJobs(); });

listen("search-form", event => {
  event.preventDefault();
  activeGroup = null;
  offset = 0;
  return loadLibrary();
}, "submit");
let searchTimer;
listen("search", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    activeGroup = null;
    offset = 0;
    loadLibrary().catch(report);
  }, 180);
}, "input");
listen("browse", () => { activeGroup = null; offset = 0; return loadLibrary(); }, "change");
listen("back", () => { activeGroup = null; offset = 0; return loadLibrary(); });
function pageBy(direction) {
  offset += direction * (el("browse").value && activeGroup === null ? 100 : 50);
  return loadLibrary();
}
listen("prev-page", () => pageBy(-1));
listen("next-page", () => pageBy(1));
listen("scan", async () => { await api("scan", "POST"); scanWasRunning = true; await refreshScan(); });
listen("add-selected", async () => { add([...selected.values()]); selected.clear(); await loadLibrary(); });
listen("add-all", async () => {
  const group = el("browse").value;
  const value = activeGroup;
  const tracks = [];
  let total;
  do {
    const data = await api("tracks?" + new URLSearchParams({group, value, offset: tracks.length, limit: 99}));
    total = data.total;
    if (entries.length + total > trackLimit()) throw new Error("This group will exceed the disc track limit.");
    if (!data.items.length) break;
    tracks.push(...data.items);
  } while (tracks.length < total);
  add(tracks);
});
listen("cache", async () => { await api("cache", "DELETE"); notice("Preview cache cleared."); });
listen("new-disc", reset);
listen("save", async () => { await save(); notice("Project saved."); });
listen("load", () => chooseProject(el("projects").value));
listen("duplicate", async () => {
  if (el("projects").value !== projectId && el("projects").value) {
    await chooseProject(el("projects").value);
    if (el("projects").value !== projectId) return;
  }
  el("title").value = (el("title").value || "Untitled disc").slice(0, 243) + " (copy)";
  await save(true);
  notice("Project duplicated.");
});
listen("projects", () => { el("delete").disabled = !el("projects").value; }, "change");
listen("delete", async () => {
  const picker = el("projects");
  const id = picker.value;
  if (!id || !confirm(`Delete the saved project “${picker.selectedOptions[0].textContent}”? Its exports will remain available.`)) return;
  await api("projects/" + id, "DELETE");
  if (projectId === id) {
    projectId = "";
    dirty = true;
  }
  await refreshProjects();
  notice("Saved project deleted.");
});
listen("build", async () => {
  await api("projects/" + await save() + "/build", "POST");
  jobsOffset = 0;
  await refreshJobs();
});
listen("preview-disc", () => startPlayback(entries, 0));
listen("previous", () => play(playing - 1));
listen("next", () => play(playing + 1));
listen("add-playing", () => { if (playing >= 0) add([queue[playing]]); });
audio.addEventListener("ended", () => play(playing + 1));
audio.addEventListener("error", () => {
  if (!audio.src.includes("?transcode=") && playing >= 0) {
    audio.src = "/api/tracks/" + queue[playing].id + "/audio?transcode=true";
    audio.play().catch(() => {});
  } else if (playing >= 0) notice("This track could not be previewed.");
});
listen("disc-format", () => { dirty = true; renderDisc(); }, "change");
for (const id of ["title", "artist", "capacity", "capacity-mib", "cassette-minutes", "cassette-gap", "cassette-layout", "gap", "normalize"]) {
  listen(id, () => { dirty = true; renderCapacity(); }, "input");
}
window.addEventListener("beforeunload", event => {
  if (dirty) event.preventDefault();
});
renderDisc();
updateTransport();
Promise.all([loadLibrary(), refreshProjects(), refreshJobs(), refreshScan()]).catch(report);
setInterval(() => Promise.all([refreshScan(), refreshJobs()]).catch(console.error), 1500);
