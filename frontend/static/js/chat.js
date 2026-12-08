/* BudgetBuddy AI Chat Assistant client logic */

(function () {
    const messagesEl = document.getElementById("chatMessages");
    const formEl = document.getElementById("chatForm");
    const inputEl = document.getElementById("chatInput");
    const yearSelectEl = document.getElementById("chatYearSelect");
    const sendBtn = document.getElementById("chatSendBtn");

    if (!messagesEl || !formEl || !inputEl) return;

    const { escapeHtml } = window.BudgetBuddy;

    function scrollToBottom() {
        messagesEl.scrollTop = messagesEl.scrollHeight;
    }

    function appendUserMessage(text, yearLabel) {
        const wrapper = document.createElement("div");
        wrapper.className = "chat-msg user";
        wrapper.innerHTML = `
            <div class="text-muted" style="font-size:0.75rem;">You • Scope: ${escapeHtml(yearLabel)}</div>
            <div class="msg-bubble">${escapeHtml(text)}</div>
        `;
        messagesEl.appendChild(wrapper);
        scrollToBottom();
    }

    function renderCitationCards(sources) {
        if (!sources || sources.length === 0) return "";
        const cards = sources
            .map((src) => {
                const figs = (src.exact_figures || [])
                    .map((f) => `<span class="badge badge-sky">${escapeHtml(f)}</span>`)
                    .join("");
                const pdfUrl = `/api/speeches/${encodeURIComponent(src.speech_id)}/pdf#page=${encodeURIComponent(src.page_number)}`;
                return `
                    <div class="citation-card">
                        <div class="citation-meta">
                            <div class="citation-tags">
                                <span class="badge badge-navy">Budget ${escapeHtml(src.budget_year)}</span>
                                <span class="badge badge-muted">Paragraph ${escapeHtml(src.paragraph_number)}</span>
                                <span class="badge badge-muted">Page ${escapeHtml(src.page_number)}</span>
                                <span class="badge badge-muted">${escapeHtml(src.topic)}</span>
                                ${figs}
                            </div>
                            <a class="btn btn-outline btn-sm" href="${pdfUrl}" target="_blank" rel="noopener">
                                Open PDF p.${escapeHtml(src.page_number)}
                            </a>
                        </div>
                        <blockquote class="citation-quote">"${escapeHtml(src.quoted_text)}"</blockquote>
                    </div>
                `;
            })
            .join("");

        return `
            <div class="citations-stack">
                <div style="font-size:0.78rem; font-weight:700; color:var(--navy-900); text-transform:uppercase; letter-spacing:0.04em;">
                    Supporting Official Speech Quotations (${sources.length})
                </div>
                ${cards}
            </div>
        `;
    }

    function statusBadge(status) {
        const map = {
            verified: '<span class="badge badge-success">Verified Speech Evidence</span>',
            ambiguous: '<span class="badge badge-warning">Multiple / Ambiguous Mentions</span>',
            not_found: '<span class="badge badge-muted">No Supporting Speech Text</span>',
            year_conflict: '<span class="badge badge-danger">Budget Year Conflict</span>',
            calculation_disallowed: '<span class="badge badge-warning">Strict Evidence Rule</span>',
        };
        return map[status] || '<span class="badge badge-muted">Processed</span>';
    }

    function appendAssistantResponse(data) {
        const wrapper = document.createElement("div");
        wrapper.className = "chat-msg assistant";
        wrapper.innerHTML = `
            <div class="flex-row" style="font-size:0.75rem; color:var(--text-muted);">
                <strong>BudgetBuddy</strong>
                ${statusBadge(data.status)}
                <span>Scope: ${escapeHtml(data.budget_year || "All Years")}</span>
            </div>
            <div class="msg-bubble">${escapeHtml(data.answer)}</div>
            ${renderCitationCards(data.sources)}
        `;
        messagesEl.appendChild(wrapper);
        scrollToBottom();
    }

    function appendLoading() {
        const el = document.createElement("div");
        el.id = "chatLoadingMsg";
        el.className = "chat-msg assistant";
        el.innerHTML = `
            <div class="msg-bubble text-muted">Searching official budget speeches and verifying evidence...</div>
        `;
        messagesEl.appendChild(el);
        scrollToBottom();
        return el;
    }

    async function askQuestion(questionText) {
        const trimmed = questionText.trim();
        if (!trimmed) return;

        const selectedYear = yearSelectEl ? yearSelectEl.value : "All Years";
        appendUserMessage(trimmed, selectedYear);
        inputEl.value = "";
        sendBtn.disabled = true;

        const loadingEl = appendLoading();
        try {
            const res = await fetch("/api/chat", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    question: trimmed,
                    budget_year: selectedYear,
                }),
            });
            const data = await res.json();
            loadingEl.remove();

            if (!res.ok) {
                appendAssistantResponse({
                    answer: data.error || "Unable to process question.",
                    status: "not_found",
                    budget_year: selectedYear,
                    sources: [],
                });
            } else {
                appendAssistantResponse(data);
                window.BudgetBuddy.refreshGlobalStatus();
            }
        } catch (err) {
            loadingEl.remove();
            appendAssistantResponse({
                answer: "Network error while contacting BudgetBuddy backend.",
                status: "not_found",
                budget_year: selectedYear,
                sources: [],
            });
        } finally {
            sendBtn.disabled = false;
            inputEl.focus();
        }
    }

    formEl.addEventListener("submit", (e) => {
        e.preventDefault();
        askQuestion(inputEl.value);
    });

    document.querySelectorAll(".sample-question-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
            const q = btn.getAttribute("data-question") || btn.textContent;
            const yr = btn.getAttribute("data-year");
            if (yr && yearSelectEl) {
                yearSelectEl.value = yr;
            }
            askQuestion(q);
        });
    });

    // Support ?q=... prefill from History or Landing page
    const params = new URLSearchParams(window.location.search);
    const prefillQ = params.get("q");
    const prefillYear = params.get("year");
    if (prefillYear && yearSelectEl) {
        for (const opt of yearSelectEl.options) {
            if (opt.value === prefillYear) {
                yearSelectEl.value = prefillYear;
                break;
            }
        }
    }
    if (prefillQ) {
        askQuestion(prefillQ);
    }
})();
