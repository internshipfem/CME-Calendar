(function () {
    "use strict";

    const root = document.getElementById("cme-chatbot-root");
    if (!root) return;

    const launcherBtn = document.getElementById("cme-cb-launcher");
    const panelEl = document.getElementById("cme-cb-panel");
    const messagesEl = document.getElementById("cme-cb-messages");
    const inputEl = document.getElementById("cme-cb-input");
    const sendBtn = document.getElementById("cme-cb-send");
    const clearBtn = document.getElementById("cme-cb-clear");
    const minBtn = document.getElementById("cme-cb-minimize");
    const closeBtn = document.getElementById("cme-cb-close");
    const statusDot = document.getElementById("cme-cb-status-dot");
    const statusText = document.getElementById("cme-cb-status-text");

    const API_MSG = root.dataset.urlMessage;
    const API_CONFIRM = root.dataset.urlConfirm;
    const API_HEALTH = root.dataset.urlHealth;
    const API_RESET = root.dataset.urlReset;

    let conversationId = null;
    let inFlight = false;
    let healthCheckedOnce = false;
    let activeConfirmControls = [];

    const EXAMPLE_COMMANDS = [
        { label: "Schedule a meeting", text: "Schedule a meeting.", autoSend: true },
        { label: "Show today's events", text: "Show my events for today.", autoSend: true },
        { label: "Create a recurring training session", text: "Create a weekly training session every Monday at 9 AM for 1 hour", autoSend: false },
        { label: "Find available time slots", text: "Find a free 30-minute slot tomorrow afternoon without booking anything.", autoSend: true },
        { label: "Reschedule a meeting", text: "Move tomorrow's meeting to ", autoSend: false },
        { label: "Create a task", text: "Create a task to submit report tomorrow at 5 PM", autoSend: false }
    ];

    function escapeHtml(text) {
        if (text === null || text === undefined) return "";
        const div = document.createElement("div");
        div.textContent = String(text);
        return div.innerHTML;
    }

    function generateRequestId() {
        if (window.crypto && typeof window.crypto.randomUUID === "function") {
            return window.crypto.randomUUID();
        }
        return "req-" + Date.now() + "-" + Math.random().toString(36).slice(2, 10);
    }

    function getCsrfToken() {
        const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        if (match) return decodeURIComponent(match[1]);
        const domTok = document.querySelector("input[name='csrfmiddlewaretoken']");
        return domTok ? domTok.value : "";
    }

    function getClientTimezone() {
        try {
            return Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Kolkata";
        } catch (e) {
            return "Asia/Kolkata";
        }
    }

    function scrollToBottom() {
        messagesEl.scrollTop = messagesEl.scrollHeight;
    }

    function formatLocalRange(evt) {
        if (!evt || !evt.start) return "";
        if (evt.allDay) {
            return evt.start.slice(0, 10) + " (All day)";
        }
        const s = new Date(evt.start);
        const e = evt.end ? new Date(evt.end) : s;
        if (isNaN(s.getTime())) return evt.start;
        const dStr = s.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
        const sTime = s.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
        const eTime = e.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
        const mins = Math.round((e - s) / 60000);
        return `${dStr}, ${sTime} - ${eTime}` + (mins > 0 ? ` (${mins} min)` : "");
    }

    function disableStaleConfirmations() {
        activeConfirmControls.forEach(group => {
            if (!group.resolved) {
                group.resolved = true;
                group.buttons.forEach(btn => { btn.disabled = true; });
                if (group.statusBadge) {
                    group.statusBadge.textContent = "Stale";
                    group.statusBadge.className = "cme-cb-badge warn";
                }
            }
        });
        activeConfirmControls = [];
    }

    function renderWelcome() {
        messagesEl.innerHTML = "";
        const wrap = document.createElement("div");
        wrap.className = "cme-cb-welcome";
        wrap.innerHTML = `
            <p class="cme-cb-welcome-title">CME Calendar AI Assistant</p>
            <div>Ask me in plain English to schedule meetings, create calendar-backed tasks, set recurring sessions, reschedule or delete events (with confirmation), check availability, or find conflicts.</div>
            <div class="cme-cb-chips" id="cme-cb-chips"></div>
        `;
        const chipsWrap = wrap.querySelector("#cme-cb-chips");
        EXAMPLE_COMMANDS.forEach(cmd => {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "cme-cb-chip";
            btn.textContent = cmd.label;
            btn.addEventListener("click", () => {
                if (cmd.autoSend) {
                    sendMessage(cmd.text);
                } else {
                    inputEl.value = cmd.text;
                    autoResizeInput();
                    inputEl.focus();
                }
            });
            chipsWrap.appendChild(btn);
        });
        messagesEl.appendChild(wrap);
    }

    function appendUserBubble(text) {
        const msg = document.createElement("div");
        msg.className = "cme-cb-msg user";
        const bubble = document.createElement("div");
        bubble.className = "cme-cb-bubble";
        bubble.textContent = text;
        msg.appendChild(bubble);
        messagesEl.appendChild(msg);
        scrollToBottom();
    }

    function appendTypingIndicator() {
        const el = document.createElement("div");
        el.className = "cme-cb-typing";
        el.id = "cme-cb-typing";
        el.setAttribute("aria-label", "Assistant is thinking");
        el.innerHTML = "<span></span><span></span><span></span>";
        messagesEl.appendChild(el);
        scrollToBottom();
        return el;
    }

    function removeTypingIndicator() {
        const el = document.getElementById("cme-cb-typing");
        if (el) el.remove();
    }

    function appendAssistantResponse(data, retryCtx) {
        const msg = document.createElement("div");
        const isErr = ["error", "rejected", "permission_denied", "service_unavailable"].includes(data.status);
        msg.className = "cme-cb-msg assistant" + (isErr ? " error" : "");

        const bubble = document.createElement("div");
        bubble.className = "cme-cb-bubble";
        bubble.textContent = data.message || data.clarification || "Response received.";
        msg.appendChild(bubble);

        if (data.clarification && data.clarification !== data.message) {
            const clarNote = document.createElement("div");
            clarNote.className = "cme-cb-card";
            clarNote.innerHTML = `<strong>Clarification needed:</strong> ${escapeHtml(data.clarification)}`;
            msg.appendChild(clarNote);
        }

        // Single completed event card
        if (data.status === "completed" && data.event && data.action !== "delete_event") {
            const ev = data.event;
            const isTask = (data.metadata && data.metadata.is_task) || (ev.description && ev.description.indexOf("[Task]") !== -1);
            const card = document.createElement("div");
            card.className = "cme-cb-card";
            const calName = (data.metadata && data.metadata.calendar_name) || window.CME_CURRENT_CALENDAR_NAME || "Calendar";
            card.innerHTML = `
                <div class="cme-cb-card-header">
                    <span class="cme-cb-card-title">${escapeHtml(ev.title)}</span>
                    <span class="cme-cb-badge success">${isTask ? "Calendar Task" : escapeHtml(data.action === "update_event" ? "Updated" : "Saved")}</span>
                </div>
                <div class="cme-cb-meta-grid">
                    <span class="cme-cb-meta-label">When</span><span>${escapeHtml(formatLocalRange(ev))}</span>
                    <span class="cme-cb-meta-label">Calendar</span><span>${escapeHtml(calName)}</span>
                    ${ev.rrule ? `<span class="cme-cb-meta-label">Repeat</span><span>${escapeHtml(ev.rrule)}${ev.recurrenceUntil ? " (until " + escapeHtml(ev.recurrenceUntil.slice(0, 10)) + ")" : ""}</span>` : ""}
                    ${ev.location ? `<span class="cme-cb-meta-label">Location</span><span>${escapeHtml(ev.location)}</span>` : ""}
                </div>
            `;
            msg.appendChild(card);
        }

        // Deletion / Conflict override confirmation card
        if (data.status === "confirmation_required" && data.confirmation_token) {
            const card = document.createElement("div");
            card.className = "cme-cb-card";
            const isDel = data.action === "delete_event";
            const ev = data.event || {};
            const meta = data.metadata || {};
            const scopeLabel = meta.delete_mode || "entire_series";
            const occLabel = meta.occurrence_date ? meta.occurrence_date.slice(0, 10) : "";

            card.innerHTML = `
                <div class="cme-cb-card-header">
                    <span class="cme-cb-card-title">${isDel ? "Confirm Deletion" : "Conflict Detected"}</span>
                    <span class="cme-cb-badge warn" data-conf-badge="1">Awaiting Confirmation</span>
                </div>
                ${isDel ? `
                <div class="cme-cb-meta-grid">
                    <span class="cme-cb-meta-label">Event</span><span>${escapeHtml(ev.title || "Selected event")}</span>
                    ${meta.calendar_name ? `<span class="cme-cb-meta-label">Calendar</span><span>${escapeHtml(meta.calendar_name)}</span>` : ""}
                    ${occLabel ? `<span class="cme-cb-meta-label">Occurrence</span><span>${escapeHtml(occLabel)}</span>` : ""}
                    <span class="cme-cb-meta-label">Scope</span><span>${escapeHtml(scopeLabel)}</span>
                </div>` : ""}
            `;

            const actionsRow = document.createElement("div");
            actionsRow.className = "cme-cb-actions";

            const confirmBtn = document.createElement("button");
            confirmBtn.type = "button";
            confirmBtn.className = isDel ? "cme-cb-action-btn danger" : "cme-cb-action-btn primary";
            confirmBtn.textContent = isDel ? "Confirm Delete" : "Schedule Anyway";

            const cancelBtn = document.createElement("button");
            cancelBtn.type = "button";
            cancelBtn.className = "cme-cb-action-btn";
            cancelBtn.textContent = "Cancel";

            const badgeEl = card.querySelector("[data-conf-badge]");
            const controlGroup = { resolved: false, buttons: [confirmBtn, cancelBtn], statusBadge: badgeEl };
            activeConfirmControls.push(controlGroup);

            async function submitDecision(decision) {
                if (controlGroup.resolved || inFlight) return;
                controlGroup.resolved = true;
                confirmBtn.disabled = true;
                cancelBtn.disabled = true;
                await sendConfirmation(data.confirmation_token, decision, badgeEl);
            }

            confirmBtn.addEventListener("click", () => submitDecision("confirm"));
            cancelBtn.addEventListener("click", () => submitDecision("cancel"));

            actionsRow.appendChild(confirmBtn);
            actionsRow.appendChild(cancelBtn);
            card.appendChild(actionsRow);
            msg.appendChild(card);
        }

        // Event query results / conflicts list
        if (Array.isArray(data.events) && data.events.length > 0 && data.action !== "create_event") {
            const card = document.createElement("div");
            card.className = "cme-cb-card";
            card.innerHTML = `<div class="cme-cb-card-header"><span class="cme-cb-card-title">${data.action === "detect_conflicts" ? "Overlapping Events" : "Matching Events"} (${data.events.length})</span></div>`;
            const ul = document.createElement("ul");
            ul.className = "cme-cb-list";
            data.events.slice(0, 10).forEach(item => {
                const li = document.createElement("li");
                li.className = "cme-cb-list-item";
                if (item.event_a && item.event_b) {
                    li.innerHTML = `<strong>${escapeHtml(item.event_a.title)}</strong> overlaps <strong>${escapeHtml(item.event_b.title)}</strong><br><span style="color:#5f6368;">${escapeHtml(item.overlap_start)} - ${escapeHtml(item.overlap_end)}</span>`;
                } else {
                    const isTask = item.description && item.description.indexOf("[Task]") !== -1;
                    li.innerHTML = `${isTask ? `<span class="cme-cb-badge">Task</span> ` : ""}<strong>${escapeHtml(item.title)}</strong><br><span style="color:#5f6368;">${escapeHtml(formatLocalRange(item))}${item.rrule ? " • " + escapeHtml(item.rrule) : ""}</span>`;
                }
                ul.appendChild(li);
            });
            card.appendChild(ul);
            msg.appendChild(card);
        } else if (data.action === "create_event" && Array.isArray(data.events) && data.events.length > 0 && data.status === "confirmation_required") {
            const confCard = document.createElement("div");
            confCard.className = "cme-cb-card";
            confCard.innerHTML = `<div class="cme-cb-card-header"><span class="cme-cb-card-title">Conflicting Events</span></div>`;
            const ul = document.createElement("ul");
            ul.className = "cme-cb-list";
            data.events.forEach(ev => {
                const li = document.createElement("li");
                li.className = "cme-cb-list-item";
                li.innerHTML = `<strong>${escapeHtml(ev.title)}</strong><br><span style="color:#5f6368;">${escapeHtml(formatLocalRange(ev))}</span>`;
                ul.appendChild(li);
            });
            confCard.appendChild(ul);
            msg.appendChild(confCard);
        }

        // Alternative free time slots
        if (Array.isArray(data.alternatives) && data.alternatives.length > 0) {
            const slotCard = document.createElement("div");
            slotCard.className = "cme-cb-card";
            slotCard.innerHTML = `<div class="cme-cb-card-header"><span class="cme-cb-card-title">${data.action === "check_availability" ? "Available Slots" : "Suggested Alternative Slots"}</span></div>`;
            const slotActions = document.createElement("div");
            slotActions.className = "cme-cb-actions";

            const pendingEvt = (data.metadata && data.metadata.pending_event) || null;
            const slotButtons = [];

            data.alternatives.forEach(slot => {
                const btn = document.createElement("button");
                btn.type = "button";
                btn.className = "cme-cb-action-btn";
                btn.textContent = slot.label || (slot.start_local + " - " + slot.end_local);
                slotButtons.push(btn);

                btn.addEventListener("click", () => {
                    slotButtons.forEach(b => { b.disabled = true; });
                    const sTime = (slot.start_local || "").split(" ").slice(1).join(" ") || slot.label.split("-")[0].trim();
                    const eTime = (slot.end_local || "").split(" ").slice(1).join(" ") || slot.label.split("-")[1].trim();
                    const dPart = (slot.start_local || "").split(" ")[0];
                    if (pendingEvt && pendingEvt.title) {
                        // Preserve original event details (title, date, duration, location, calendar)
                        let cmd = `Schedule ${pendingEvt.title} on ${pendingEvt.date_local || dPart} from ${sTime} to ${eTime}`;
                        if (pendingEvt.location) cmd += ` at ${pendingEvt.location}`;
                        sendMessage(cmd, { calendarUuidOverride: pendingEvt.calendar_uuid });
                    } else {
                        inputEl.value = `Schedule a meeting on ${dPart} from ${sTime} to ${eTime}`;
                        autoResizeInput();
                        inputEl.focus();
                    }
                });
                slotActions.appendChild(btn);
            });

            slotCard.appendChild(slotActions);
            msg.appendChild(slotCard);
        }

        // Retry button for transient errors / Ollama unavailable
        if (retryCtx && (data.status === "service_unavailable" || data.status === "error")) {
            const retryWrap = document.createElement("div");
            retryWrap.className = "cme-cb-actions";
            const retryBtn = document.createElement("button");
            retryBtn.type = "button";
            retryBtn.className = "cme-cb-action-btn";
            retryBtn.textContent = "Retry";
            retryBtn.addEventListener("click", () => {
                retryBtn.disabled = true;
                checkHealth();
                sendMessage(retryCtx.text, { reuseRequestId: retryCtx.requestId, skipUserBubble: true });
            });
            retryWrap.appendChild(retryBtn);
            msg.appendChild(retryWrap);
        }

        messagesEl.appendChild(msg);
        scrollToBottom();
    }

    async function checkHealth() {
        try {
            const resp = await fetch(API_HEALTH, {
                method: "GET",
                credentials: "same-origin",
                headers: { "Accept": "application/json" }
            });
            if (!resp.ok) throw new Error("HTTP " + resp.status);
            const data = await resp.json();
            const ollama = data.ollama || {};
            if (ollama.available && ollama.model_installed) {
                statusDot.className = "cme-cb-status-dot online";
                statusText.textContent = "Local Gemma 2 2B Ready";
            } else {
                statusDot.className = "cme-cb-status-dot offline";
                statusText.textContent = "Deterministic Mode (AI Offline)";
            }
        } catch (err) {
            statusDot.className = "cme-cb-status-dot offline";
            statusText.textContent = "Deterministic Mode (AI Offline)";
        }
        healthCheckedOnce = true;
    }

    async function sendMessage(rawText, opts) {
        opts = opts || {};
        const text = (rawText || "").trim();
        if (!text || inFlight) return;

        disableStaleConfirmations();
        if (!opts.skipUserBubble) {
            appendUserBubble(text);
        }

        const requestId = opts.reuseRequestId || generateRequestId();
        inFlight = true;
        sendBtn.disabled = true;
        inputEl.value = "";
        autoResizeInput();
        appendTypingIndicator();

        try {
            const resp = await fetch(API_MSG, {
                method: "POST",
                credentials: "same-origin",
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": getCsrfToken()
                },
                body: JSON.stringify({
                    message: text,
                    conversation_id: conversationId,
                    calendar_uuid: opts.calendarUuidOverride || window.CME_CURRENT_CALENDAR_UUID || null,
                    request_id: requestId,
                    timezone: getClientTimezone()
                })
            });
            const data = await resp.json();
            if (data.conversation_id) {
                conversationId = data.conversation_id;
            }
            removeTypingIndicator();
            appendAssistantResponse(data, { text: text, requestId: requestId });
        } catch (err) {
            removeTypingIndicator();
            appendAssistantResponse(
                {
                    status: "error",
                    message: "Network error communicating with the calendar server. Please try again."
                },
                { text: text, requestId: requestId }
            );
        } finally {
            inFlight = false;
            sendBtn.disabled = false;
            inputEl.focus();
        }
    }

    async function sendConfirmation(token, decision, badgeEl) {
        inFlight = true;
        sendBtn.disabled = true;
        appendTypingIndicator();
        try {
            const resp = await fetch(API_CONFIRM, {
                method: "POST",
                credentials: "same-origin",
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": getCsrfToken()
                },
                body: JSON.stringify({
                    confirmation_token: token,
                    decision: decision,
                    timezone: getClientTimezone()
                })
            });
            const data = await resp.json();
            removeTypingIndicator();
            if (badgeEl) {
                if (data.status === "completed") {
                    badgeEl.textContent = "Confirmed";
                    badgeEl.className = "cme-cb-badge success";
                } else if (data.status === "cancelled") {
                    badgeEl.textContent = "Cancelled";
                    badgeEl.className = "cme-cb-badge";
                } else {
                    badgeEl.textContent = "Failed";
                    badgeEl.className = "cme-cb-badge danger";
                }
            }
            appendAssistantResponse(data);
        } catch (err) {
            removeTypingIndicator();
            if (badgeEl) {
                badgeEl.textContent = "Error";
                badgeEl.className = "cme-cb-badge danger";
            }
            appendAssistantResponse({
                status: "error",
                message: "Could not complete confirmation due to a network error."
            });
        } finally {
            inFlight = false;
            sendBtn.disabled = false;
        }
    }

    async function resetConversation() {
        if (inFlight) return;
        disableStaleConfirmations();
        try {
            await fetch(API_RESET, {
                method: "POST",
                credentials: "same-origin",
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": getCsrfToken()
                },
                body: JSON.stringify({ conversation_id: conversationId })
            });
        } catch (err) {
            // Reset UI cleanly even if reset endpoint fails
        }
        conversationId = null;
        renderWelcome();
    }

    function autoResizeInput() {
        inputEl.style.height = "auto";
        inputEl.style.height = Math.min(inputEl.scrollHeight, 96) + "px";
    }

    function syncCalendarLayout() {
        const isExpanded = !panelEl.classList.contains("cme-cb-hidden") && !panelEl.classList.contains("cme-cb-minimized");
        document.body.classList.toggle("cme-chatbot-open", isExpanded);
        window.dispatchEvent(new CustomEvent("cme-chatbot-layout", { detail: { expanded: isExpanded } }));
    }

    function openPanel() {
        panelEl.classList.remove("cme-cb-hidden", "cme-cb-minimized");
        launcherBtn.style.display = "none";
        launcherBtn.setAttribute("aria-expanded", "true");
        syncCalendarLayout();
        if (!healthCheckedOnce) {
            checkHealth();
        }
        inputEl.focus();
        scrollToBottom();
    }

    function minimizePanel() {
        const isMin = panelEl.classList.toggle("cme-cb-minimized");
        minBtn.setAttribute("aria-label", isMin ? "Expand assistant" : "Minimize assistant");
        minBtn.textContent = isMin ? "+" : "—";
        syncCalendarLayout();
    }

    function closePanel() {
        panelEl.classList.add("cme-cb-hidden");
        panelEl.classList.remove("cme-cb-minimized");
        minBtn.textContent = "—";
        launcherBtn.style.display = "inline-flex";
        launcherBtn.setAttribute("aria-expanded", "false");
        syncCalendarLayout();
        launcherBtn.focus();
    }

    launcherBtn.addEventListener("click", openPanel);
    minBtn.addEventListener("click", minimizePanel);
    closeBtn.addEventListener("click", closePanel);
    clearBtn.addEventListener("click", resetConversation);
    sendBtn.addEventListener("click", () => sendMessage(inputEl.value));

    inputEl.addEventListener("input", autoResizeInput);
    inputEl.addEventListener("keydown", function (e) {
        if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            sendMessage(inputEl.value);
        }
    });

    window.addEventListener("resize", function () {
        if (!panelEl.classList.contains("cme-cb-hidden")) {
            syncCalendarLayout();
        }
    });

    renderWelcome();
})();
