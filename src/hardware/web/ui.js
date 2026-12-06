// Front end of index.html: live dual-array localization sphere, calibration and pipeline controls.
const get = id => document.getElementById(id);
function setLabel(id, text) {
    const element = get(id);
    if (element.textContent !== text) element.textContent = text;
}

const sphere = new DirectionSphere(get("sphere"));
let mode, running = false, demoElevation = 36, frame;
const pendingSettings = new Set();
const staticAzimuth = 72;
const directionColors = ["direction-one", "direction-two", "direction-three", "direction-four"];
const roundSeconds = .34;
const markerHoldMs = 1600;
const sameDirection = Math.cos(30 * Math.PI / 180);
let clapCursor, clapRound, renderedRound, markers = [];
const previewUrls = {};
let previewLoading = false;

get("reset").onclick = () => sphere.reset();

function formatAzimuth(azimuth) {
    return azimuth === null ? "—" : Math.round(azimuth) % 360 + "°";
}

function formatElevation(elevation) {
    const roundedElevation = Math.round(elevation);
    return elevation === null ? "—" :
        (roundedElevation > 0 ? "+" : roundedElevation < 0 ? "−" : "") + Math.abs(roundedElevation) + "°";
}

function render(azimuth, elevation) {
    get("azimuth").textContent = formatAzimuth(azimuth);
    get("elevation").textContent = formatElevation(elevation);
    sphere.setDirection({ azimuth, elevation }, markers);
}

function addClapEvent(event, now) {
    if (!clapRound || now >= clapRound.until || event.at < clapRound.at ||
        event.at - clapRound.at > roundSeconds) {
        clapRound = { at: event.at, until: now + markerHoldMs, directions: [] };
    }
    const directions = clapRound.directions;
    for (const { azimuth, elevation } of event.groups) {
        if (directions.length === directionColors.length) break;
        const vector = sphere.vector(azimuth ?? 0, elevation ?? 0);
        if (directions.some(item => item.vector.reduce((dot, v, i) => dot + v * vector[i], 0) >= sameDirection)) {
            continue;
        }
        directions.push({ azimuth, elevation, vector });
    }
    clapRound.until = now + markerHoldMs;
}

async function refreshClaps() {
    try {
        const query = clapCursor === undefined ? "" : "?after=" + clapCursor;
        const response = await fetch("/api/claps" + query);
        if (!response.ok) throw new Error("clap feed unavailable");
        const feed = await response.json();
        const now = performance.now();
        if (!feed.ready || (clapCursor !== undefined && feed.cursor < clapCursor) ||
            (clapRound && now >= clapRound.until)) clapRound = null;
        clapCursor = feed.cursor;
        if (feed.ready) for (const event of feed.events) addClapEvent(event, now);
    } catch {
        clapCursor = undefined;
        clapRound = null;
    }
    showClapDirections();
}

function showClapDirections(speechDirection, speechCount) {
    const directions = speechDirection ? [speechDirection] : clapRound?.directions ?? [];
    const source = speechDirection ? speechCount : clapRound;
    if (renderedRound === source && markers.length === directions.length) return;
    renderedRound = source;
    const readout = get("clap-directions");
    readout.replaceChildren();
    get("clap-readout").hidden = !directions.length;
    get("continuous-readout").hidden = Boolean(directions.length);
    markers = directions.map(({ azimuth, elevation }, i) => {
        const row = readout.insertRow();
        const number = document.createElement("span");
        number.className = "direction-number " + directionColors[i];
        number.textContent = i + 1;
        row.insertCell().append(number);
        row.insertCell().textContent = formatAzimuth(azimuth);
        row.insertCell().textContent = formatElevation(elevation);
        return { azimuth, elevation, number: i + 1, color: getComputedStyle(number).backgroundColor };
    });
}

function demoButtons() {
    for (const button of document.querySelectorAll("[data-el]")) {
        button.setAttribute("aria-pressed", String(!running && Number(button.dataset.el) === demoElevation));
    }
    setLabel("sweep", running ? "Pause orbit demo" : "Play orbit demo");
    get("sweep").setAttribute("aria-pressed", String(running));
}

for (const button of document.querySelectorAll("[data-el]")) {
    button.onclick = () => {
        running = false;
        cancelAnimationFrame(frame);
        demoElevation = Number(button.dataset.el);
        render(staticAzimuth, demoElevation);
        demoButtons();
    };
}
get("sweep").onclick = () => {
    running = !running;
    demoButtons();
    if (!running) {
        cancelAnimationFrame(frame);
        return;
    }
    const started = performance.now();
    function animate(now) {
        const time = (now - started) / 1000;
        render((staticAzimuth + time * 37) % 360, 54 * Math.cos(time * .82));
        frame = requestAnimationFrame(animate);
    }
    frame = requestAnimationFrame(animate);
};

get("calibrate").onclick = async () => {
    get("calibrate").disabled = true;
    try {
        const response = await fetch("/api/calibrate", { method: "POST", headers: { "X-Array-UI": "local" } });
        if (!response.ok) setLabel("calibration-note", "Calibration could not start. Check that both boards are online and their microphones align vertically.");
    } catch {
        setLabel("calibration-note", "Local service disconnected.");
    }
};

const previewPlayer = get("preview-player");
for (const version of ["raw", "cleaned"]) {
    get("preview-" + version).onclick = async () => {
        previewPlayer.src = previewUrls[version];
        get("preview-raw").setAttribute("aria-pressed", String(version === "raw"));
        get("preview-cleaned").setAttribute("aria-pressed", String(version === "cleaned"));
        try {
            await previewPlayer.play();
        } catch (error) {
            if (error.name !== "AbortError") setLabel("preview-status", "Click Play on the audio player to start playback.");
        }
    };
}

get("capture-preview").onclick = async () => {
    previewLoading = true;
    get("capture-preview").disabled = true;
    setLabel("preview-status", "Preparing audio…");
    try {
        const response = await fetch("/api/audio-preview", { method: "POST", headers: { "X-Array-UI": "local" } });
        if (!response.ok) throw new Error("no preview");
        const clip = await response.json();
        previewPlayer.pause();
        previewPlayer.removeAttribute("src");
        previewPlayer.load();
        for (const version of ["raw", "cleaned"]) {
            if (previewUrls[version]) URL.revokeObjectURL(previewUrls[version]);
            const bytes = Uint8Array.from(atob(clip[version]), char => char.charCodeAt(0));
            previewUrls[version] = URL.createObjectURL(new Blob([bytes], { type: "audio/wav" }));
            get("preview-" + version).setAttribute("aria-pressed", "false");
        }
        get("preview-controls").hidden = false;
        get("preview-cleaned").disabled = !clip.noise_ready;
        const seconds = clip.duration.toFixed(1);
        const gap = clip.missing_ms ? ` (${clip.missing_ms} ms of missing audio filled with silence)` : "";
        setLabel("preview-status", `Captured ${seconds} seconds${gap}. Both clips use the same playback gain.`);
    } catch {
        setLabel("preview-status", "Audio capture failed. Check that both boards are receiving audio.");
    } finally {
        previewLoading = false;
    }
};

const audioFields = ["sensitivity", "software_gain_db", "trigger_input", "denoise", "transport_format"];
for (const field of audioFields) {
    get(field).onchange = async event => {
        const selection = event.target.value;
        const value = field === "denoise" ? event.target.checked :
            field === "software_gain_db" ? Number(selection) : selection;
        pendingSettings.add(field);
        event.target.disabled = true;
        try {
            const response = await fetch("/api/audio-settings", {
                method: "POST",
                headers: { "X-Array-UI": "local", "Content-Type": "application/json" },
                body: JSON.stringify({ field, value }),
            });
            if (!response.ok) throw new Error("setting rejected");
            setLabel("audio-settings-note", "Sensitivity adjusts the detection threshold. Gain adjusts the displayed level.");
        } catch {
            setLabel("audio-settings-note", "Could not apply settings. Try again.");
        } finally {
            event.target.disabled = false;
            pendingSettings.delete(field);
        }
    };
}

let lastWifiSample, gapPercent;
function renderTransport(state) {
    const selector = get("transport_format");
    selector.disabled = pendingSettings.has("transport_format") || !state.format_available;
    if (!state.boards.some(Boolean)) {
        setLabel("transport-note", "Waiting for audio");
    } else if (!state.format_available) {
        setLabel("transport-note", "Original stream · format switching unavailable");
    } else if (state.transport_format !== state.format_active) {
        setLabel("transport-note", "Waiting for the requested format…");
    } else {
        setLabel("transport-note", "Selected format is streaming");
    }
    const {format_active: format, wifi_records: received, wifi_missing: missing} = state;
    const now = performance.now();
    if (!lastWifiSample || format !== lastWifiSample.format || received < lastWifiSample.received ||
        missing < lastWifiSample.missing || !state.boards.every(Boolean)) {
        lastWifiSample = {format, received, missing, now};
        gapPercent = null;
    } else if (now - lastWifiSample.now >= 5000) {
        const lost = missing - lastWifiSample.missing;
        const total = received - lastWifiSample.received + lost;
        gapPercent = total > 0 ? (100 * lost / total).toFixed(2) : null;
        lastWifiSample = {format, received, missing, now};
    }
    const rate = state.wifi_mbps?.toFixed(2);
    const enGaps = gapPercent == null ? "" : ` · ${gapPercent}% sequence gaps (5 s)`;
    setLabel("transport-rate", rate ? `Received ${rate} Mbps (IPv4/UDP)${enGaps}` : "");
}

function renderSound(state) {
    renderTransport(state);
    const input = state.level_dbfs;
    const level = Number.isFinite(input) ? Math.max(-100, Math.min(0, input + state.software_gain_db)) : null;
    get("level-meter").value = level === null ? 0 : level + 100;
    get("level-text").textContent = level === null ? "—" : level.toFixed(1) + " dBFS";
    const rise = Number.isFinite(state.noise_floor_dbfs) && level !== null
        ? Math.round(input - state.noise_floor_dbfs) : null;
    const relative = rise >= 0 ? "+" + rise : String(rise);
    setLabel("level-reference",
        rise === null ? "" : `Raw ${input.toFixed(1)} dBFS · ${relative} dB relative to background`);
    const speech = state.trigger_input === "speech";
    const live = speech ? state.speech_active : state.clap_active;
    const clap = {
        transient: ["Transient detected"],
        possible: ["Possible clap"],
        confirmed: ["Clap detected"]
    }[state.clap_kind];
    let triggerLabel;
    if (speech) {
        triggerLabel = live ? ["Snake recognized"] : state.speech_missed
            ? ["Speech heard, no keyword match"] : ["Listening for Snake"];
    } else {
        triggerLabel = !state.clap_available ? ["Clap detection unavailable"]
            : live && clap ? clap : ["Listening for a clap"];
    }
    const unstable = live && (speech ? !state.speech_direction : state.clap_available && !state.clap_direction_valid);
    setLabel("clap-status", triggerLabel[0] + (unstable ? " · direction uncertain" : ""));
    get("clap-status").classList.toggle("detected", Boolean(live));
    get("clap-count").textContent = (speech ? state.speech_count : state.clap_count) ?? 0;
    get("speech-attempts").hidden = !speech;
    get("speech-attempts").textContent = ` / ${state.speech_attempts ?? 0}`;
    get("capture-preview").disabled = previewLoading || !state.preview_ready;
    get("transient-count").textContent = state.transient_count ?? 0;
    get("voice-option").disabled = !state.speech_available;
    setLabel("voice-option", state.keyword_model ? "Keyword model · Snake" : "Voice · Snake");
    for (const field of audioFields) {
        if (pendingSettings.has(field) || state[field] === undefined) continue;
        if (field === "denoise") get(field).checked = state[field];
        else get(field).value = field === "transport_format" && !state.format_available ? "original" : state[field];
    }
}


async function refresh() {
    try {
        const response = await fetch("/api/state");
        const state = await response.json();
        get("multiplayer-link").hidden = state.multiplayer_url !== "/multiplayer";
        setLabel("mode", state.mode === "demo" ? "Demo mode" : "Live capture");
        if (!mode) {
            mode = state.mode;
            get("live-panel").hidden = mode !== "live";
            get("demo-panel").hidden = mode !== "demo";
            const gap = state.gap_cm.toFixed(1) + " cm";
            setLabel("geometry", "Board spacing " + gap);
            if (mode === "demo") {
                demoButtons();
                render(staticAzimuth, demoElevation);
                return;
            }
        }
        for (const key of ["windows", "skips", "gaps"]) get(key).textContent = state[key];
        setLabel("status", state.status);
        for (const [i, id] of ["board-a", "board-b"].entries()) {
            setLabel(id, state.boards[i] ? "Online" : "Offline");
        }
        renderSound(state);
        get("calibrate").disabled = !state.boards.every(Boolean) || state.source === "learning" || state.calibration === "sampling";
        const hasSavedOffset = state.offset_samples != null;
        setLabel("calibrate", state.calibration === "calibrated" || (state.calibration === "retry" && hasSavedOffset)
            ? "Recalibrate zero elevation" : "Calibrate zero elevation");
        const tracking = {
            learning: ["Measuring background noise. Keep quiet for one second."],
            quiet: ["Listening for sound"],
            uncertain: ["Checking direction. Stay in place and keep making sound."],
            tracking: ["Tracking sound source"]
        }[state.source];
        setLabel("tracking-note", ...(tracking ?? ["", ""]));
        const calibration = {
            ready: ["Place the sound source halfway between the boards. Click Calibrate and make a steady sound for about 5 seconds."],
            sampling: ["Calibrating. Keep the source at the same height and continue making sound."],
            calibrated: state.calibration_saved && hasSavedOffset
                ? [`Using last saved calibration (${state.offset_samples} samples). Click Recalibrate anytime if elevation looks off.`]
                : ["Calibrated. Make a sound above and below the array to check the elevation sign."],
            retry: hasSavedOffset
                ? [`Recalibration did not lock — kept previous calibration (${state.offset_samples} samples). Try again if needed.`]
                : ["Calibration needs a steadier sound. Speak continuously halfway between the boards and try again."]
        }[state.calibration];
        setLabel("calibration-note", ...(calibration ?? ["", ""]));
        if (state.trigger_input === "speech") {
            clapCursor = undefined;
            clapRound = null;
            showClapDirections(state.speech_direction, state.speech_count);
        } else {
            await refreshClaps();
        }
        render(state.azimuth, state.elevation);
    } catch {
        get("multiplayer-link").hidden = true;
        setLabel("mode", "Local service disconnected");
        get("transport_format").disabled = true;
        setLabel("transport-note", "Waiting for audio");
        setLabel("transport-rate", "", "");
        get("capture-preview").disabled = true;
        clapCursor = undefined;
        clapRound = null;
        showClapDirections();
        render(null, null);
    }
    setTimeout(refresh, 160);
}
refresh();
