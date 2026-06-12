let fileId = null;
let choicesInstances = {};

const $ = (sel) => document.querySelector(sel);
const show = (el) => el.classList.remove("d-none");
const hide = (el) => el.classList.add("d-none");

function showLoading(msg = "Processing...") {
    $("#loadingText").textContent = msg;
    show($("#loadingOverlay"));
}
function hideLoading() {
    hide($("#loadingOverlay"));
}

// --- Drag and Drop ---
const dropZone = $("#dropZone");

dropZone.addEventListener("click", () => $("#csvInput").click());

dropZone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropZone.classList.add("drag-over");
});
dropZone.addEventListener("dragleave", () => {
    dropZone.classList.remove("drag-over");
});
dropZone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropZone.classList.remove("drag-over");
    const file = e.dataTransfer.files[0];
    if (file && file.name.toLowerCase().endsWith(".csv")) {
        uploadFile(file);
    }
});

$("#csvInput").addEventListener("change", (e) => {
    if (e.target.files[0]) uploadFile(e.target.files[0]);
});

// --- Logo Upload ---
$("#logoInput").addEventListener("change", (e) => {
    if (e.target.files[0]) uploadLogo(e.target.files[0]);
});

async function uploadLogo(file) {
    const fd = new FormData();
    fd.append("logo", file);

    try {
        const res = await fetch("/upload-logo", { method: "POST", body: fd });
        const data = await res.json();
        if (data.error) {
            $("#logoStatus").textContent = data.error;
            return;
        }
        const preview = $("#logoPreview");
        preview.innerHTML = `<img src="/static/logos/${data.logo_filename}" alt="Logo">`;
        $("#logoStatus").textContent = "Logo uploaded";
    } catch {
        $("#logoStatus").textContent = "Upload failed";
    }
}

// --- CSV Upload ---
async function uploadFile(file) {
    showLoading("Uploading and parsing CSV...");
    const fd = new FormData();
    fd.append("file", file);

    try {
        const res = await fetch("/upload", { method: "POST", body: fd });
        const data = await res.json();
        hideLoading();

        if (data.error) {
            alert(data.error);
            return;
        }

        fileId = data.file_id;
        $("#fileName").textContent = data.filename;
        $("#rowCount").textContent = `${data.total_rows.toLocaleString()} tickets`;
        show($("#fileInfo"));
        $("#statusText").textContent = `Loaded: ${data.filename}`;

        populateFilters(data.options);
        updateStats(data.stats);
        renderPreview(data.preview, data.total_rows);

        show($("#filtersSection"));
        $("#generateBtn").disabled = false;
    } catch (err) {
        hideLoading();
        alert("Upload failed: " + err.message);
    }
}

// --- Filters ---
function populateFilters(options) {
    Object.values(choicesInstances).forEach((c) => c.destroy());
    choicesInstances = {};

    const configs = [
        { id: "filterTags", items: options.tags, placeholder: "Select tags..." },
        { id: "filterTypes", items: options.types, placeholder: "Select types..." },
        { id: "filterGroups", items: options.groups, placeholder: "Select groups..." },
        { id: "filterEmailDomains", items: options.email_domains, placeholder: "e.g. @mukuru.com ..." },
    ];

    configs.forEach(({ id, items, placeholder }) => {
        const el = $(`#${id}`);
        el.innerHTML = "";

        const choices = new Choices(el, {
            removeItemButton: true,
            searchEnabled: true,
            placeholderValue: placeholder,
            shouldSort: false,
            position: "bottom",
            choices: items.map((v) => ({
                value: v,
                label: v || "(blank)",
                selected: false,
            })),
        });

        const container = choices.containerOuter.element;
        container.addEventListener("mousedown", () => {
            container._savedScrollY = window.scrollY;
        }, true);
        container.addEventListener("click", () => {
            if (container._savedScrollY !== undefined) {
                requestAnimationFrame(() => window.scrollTo(0, container._savedScrollY));
            }
        }, true);

        choicesInstances[id] = choices;
    });
}

// --- Subject Contains Keywords ---
let subjectKeywords = [];

document.addEventListener("DOMContentLoaded", () => {
    const input = $("#subjectInput");
    if (input) {
        input.addEventListener("keydown", (e) => {
            if (e.key === "Enter") {
                e.preventDefault();
                const val = input.value.trim();
                if (val && !subjectKeywords.includes(val)) {
                    subjectKeywords.push(val);
                    renderSubjectKeywords();
                }
                input.value = "";
            }
        });
    }
});

function renderSubjectKeywords() {
    const container = $("#subjectKeywords");
    if (!container) return;
    container.innerHTML = subjectKeywords.map((kw, i) =>
        `<span class="badge bg-primary d-inline-flex align-items-center gap-1 px-2 py-1">
            ${kw}
            <button type="button" class="btn-close btn-close-white" style="font-size:0.55rem" onclick="removeSubjectKeyword(${i})"></button>
        </span>`
    ).join("");
}

function removeSubjectKeyword(idx) {
    const scrollY = window.scrollY;
    subjectKeywords.splice(idx, 1);
    renderSubjectKeywords();
    requestAnimationFrame(() => window.scrollTo(0, scrollY));
}

function toggleFilterMode(btn) {
    const scrollY = window.scrollY;
    const current = btn.dataset.mode;
    if (current === "exclude") {
        btn.dataset.mode = "include";
        btn.className = "btn btn-outline-success btn-xs filter-mode-btn";
        btn.innerHTML = '<i class="bi bi-plus-circle me-1"></i>Include';
    } else {
        btn.dataset.mode = "exclude";
        btn.className = "btn btn-outline-danger btn-xs filter-mode-btn";
        btn.innerHTML = '<i class="bi bi-dash-circle me-1"></i>Exclude';
    }
    requestAnimationFrame(() => window.scrollTo(0, scrollY));
}

function getFilterValues() {
    const vals = {};
    const keys = { filterTags: "tags", filterTypes: "types", filterGroups: "groups", filterEmailDomains: "email_domains" };
    for (const [elId, key] of Object.entries(keys)) {
        if (choicesInstances[elId]) {
            const selected = choicesInstances[elId].getValue(true);
            if (selected && selected.length > 0) {
                vals[key] = selected;
            }
        }
    }

    if (subjectKeywords.length > 0) {
        vals.subject_contains = subjectKeywords;
    }

    document.querySelectorAll(".filter-mode-btn").forEach((btn) => {
        vals[btn.dataset.filter + "_mode"] = btn.dataset.mode;
    });

    return vals;
}

function clearFilters() {
    Object.values(choicesInstances).forEach((c) => c.removeActiveItems());
    subjectKeywords = [];
    renderSubjectKeywords();
    applyFilters();
}

async function applyFilters() {
    if (!fileId) return;

    showLoading("Applying filters...");
    const filters = getFilterValues();
    filters.file_id = fileId;

    try {
        const res = await fetch("/filter", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(filters),
        });
        const data = await res.json();
        hideLoading();

        if (data.error) {
            alert(data.error);
            return;
        }

        updateStats(data.stats);
        renderPreview(data.preview, data.total_rows);
    } catch (err) {
        hideLoading();
        alert("Filter failed: " + err.message);
    }
}

// --- Stats & Charts ---
const CHART_COLORS = [
    "#0077BB", "#EE7733", "#009988", "#CC3311", "#33BBEE",
    "#EE3377", "#BBBBBB", "#AA3377", "#DDCC77", "#332288",
    "#44AA99", "#882255", "#661100", "#999933", "#117733",
];

let chartInstances = {};

function updateStats(stats) {
    $("#statTotal").textContent = stats.total_tickets.toLocaleString();
    $("#statResponse").textContent = stats.avg_response_time;
    $("#statResolution").textContent = stats.avg_resolution_time;
    renderAvgByType(stats.avg_resolution_by_type);
    renderIncidentTagCounts(stats.incident_tag_counts);
    renderCharts(stats);
}

function renderAvgByType(data) {
    const card = $("#avgByTypeCard");
    const body = $("#avgByTypeBody");
    if (!data || Object.keys(data).length === 0) {
        card.style.display = "none";
        return;
    }
    card.style.display = "";

    const sorted = Object.entries(data).sort((a, b) => a[0].localeCompare(b[0]));
    body.innerHTML = sorted.map(([type, info]) =>
        `<tr><td>${type}</td><td class="text-center">${info.count.toLocaleString()}</td><td class="text-center fw-semibold">${info.avg}</td></tr>`
    ).join("");
}

function renderIncidentTagCounts(data) {
    const card = $("#incidentTagCard");
    const body = $("#incidentTagBody");
    if (!data || Object.keys(data).length === 0) {
        card.style.display = "none";
        return;
    }
    const hasAny = Object.values(data).some((v) => v.count > 0);
    if (!hasAny) {
        card.style.display = "none";
        return;
    }
    card.style.display = "";

    body.innerHTML = Object.entries(data).map(([tag, info]) =>
        `<tr><td>${tag}</td><td class="text-center">${info.count.toLocaleString()}</td><td class="text-center fw-semibold">${info.avg_resolution}</td></tr>`
    ).join("");
}

function renderCharts(stats) {
    const charts = [
        { id: "chartStatus", data: stats.status_counts, title: "Status Distribution" },
        { id: "chartPriority", data: stats.priority_counts, title: "Priority Distribution" },
        { id: "chartGroup", data: stats.group_counts, title: "Group Distribution" },
        { id: "chartType", data: stats.type_counts, title: "Type Distribution" },
        { id: "chartTags", data: stats.top_tags, title: "Top 10 Tags" },
        { id: "chartAgent", data: stats.agent_counts, title: "Top Agents" },
    ];

    charts.forEach(({ id, data, title }) => {
        if (chartInstances[id]) {
            chartInstances[id].destroy();
            delete chartInstances[id];
        }

        const canvas = $(`#${id}`);
        if (!canvas || !data || Object.keys(data).length === 0) return;

        let labels = Object.keys(data);
        let values = Object.values(data);

        if (labels.length > 10) {
            const other = values.slice(10).reduce((a, b) => a + b, 0);
            labels = labels.slice(0, 10).concat(["Other"]);
            values = values.slice(0, 10).concat([other]);
        }

        chartInstances[id] = new Chart(canvas, {
            type: "pie",
            data: {
                labels,
                datasets: [{
                    data: values,
                    backgroundColor: CHART_COLORS.slice(0, labels.length),
                    borderColor: "#1e1e2e",
                    borderWidth: 1.5,
                }],
            },
            options: {
                responsive: true,
                plugins: {
                    title: { display: true, text: title, color: "#cdd6f4", font: { size: 13, weight: "bold" } },
                    legend: { position: "bottom", labels: { color: "#bac2de", font: { size: 10 }, boxWidth: 12, padding: 8 } },
                },
            },
        });
    });
}

// --- Preview Table ---
function renderPreview(rows, totalRows) {
    if (!rows || rows.length === 0) {
        $("#previewHead").innerHTML = "";
        $("#previewBody").innerHTML = '<tr><td class="text-center text-body-secondary py-4">No data to display</td></tr>';
        $("#previewCount").textContent = "0 tickets";
        return;
    }

    const displayCols = [
        "Ticket ID", "Subject", "Status", "Priority", "Type",
        "Agent", "Group", "Created time",
        "First response time (in hrs)", "Resolution time (in hrs)",
        "Tags", "Email",
    ];
    const shortLabels = [
        "ID", "Subject", "Status", "Priority", "Type",
        "Agent", "Group", "Created",
        "Response", "Resolution",
        "Tags", "Email",
    ];
    const available = displayCols.filter((c) => c in rows[0]);
    const labels = available.map((c) => shortLabels[displayCols.indexOf(c)]);

    let headHtml = "<tr>";
    labels.forEach((l) => (headHtml += `<th>${l}</th>`));
    headHtml += "</tr>";
    $("#previewHead").innerHTML = headHtml;

    let bodyHtml = "";
    rows.forEach((row) => {
        bodyHtml += "<tr>";
        available.forEach((col) => {
            let val = row[col] ?? "";
            if (col === "Subject" && val.length > 60) val = val.substring(0, 60) + "...";
            if (col === "Tags" && val.length > 40) val = val.substring(0, 40) + "...";
            bodyHtml += `<td title="${String(val).replace(/"/g, "&quot;")}">${val}</td>`;
        });
        bodyHtml += "</tr>";
    });
    $("#previewBody").innerHTML = bodyHtml;

    const showing = rows.length;
    const suffix = totalRows > showing ? ` (showing ${showing} of ${totalRows.toLocaleString()})` : "";
    $("#previewCount").textContent = `${totalRows.toLocaleString()} tickets${suffix}`;
}

// --- Generate PDF ---
async function generatePdf() {
    if (!fileId) return;

    showLoading("Generating PDF report...");
    const filters = getFilterValues();
    filters.file_id = fileId;

    try {
        const res = await fetch("/generate-pdf", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(filters),
        });

        if (!res.ok) {
            const err = await res.json();
            hideLoading();
            alert(err.error || "PDF generation failed");
            return;
        }

        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;

        const disposition = res.headers.get("Content-Disposition");
        let filename = "report.pdf";
        if (disposition) {
            const match = disposition.match(/filename=(.+)/);
            if (match) filename = match[1].replace(/['"]/g, "");
        }
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);

        hideLoading();
    } catch (err) {
        hideLoading();
        alert("PDF generation failed: " + err.message);
    }
}

// --- Reset ---
function resetData() {
    fileId = null;
    hide($("#fileInfo"));
    hide($("#filtersSection"));
    $("#statusText").textContent = "No data loaded";
    $("#csvInput").value = "";
    $("#generateBtn").disabled = true;
    Object.values(choicesInstances).forEach((c) => c.destroy());
    choicesInstances = {};
    subjectKeywords = [];
    renderSubjectKeywords();
}
