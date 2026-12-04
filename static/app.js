document.addEventListener("DOMContentLoaded", () => {
    const publicShell = document.getElementById("publicShell");
    const privateApp = document.getElementById("privateApp");
    const unlockForm = document.getElementById("unlockForm");
    const unlockToken = document.getElementById("unlockToken");
    const unlockError = document.getElementById("unlockError");

    const balanceAmountEl = document.getElementById("balanceAmount");
    const daysLeftTextEl = document.getElementById("daysLeftText");
    const dailyBudgetEl = document.getElementById("dailyBudget");
    const totalBurnsCountEl = document.getElementById("totalBurnsCount");
    const totalOwedAmountEl = document.getElementById("totalOwedAmount");
    const owedBreakdownEl = document.getElementById("owedBreakdown");
    const runwayChartEl = document.getElementById("runwayChart");
    const deadCapitalWidget = document.getElementById("deadCapitalWidget");
    const deadCapitalVal = document.getElementById("deadCapitalVal");
    const deadCapitalBleed = document.getElementById("deadCapitalBleed");
    const apiBurnWidget = document.getElementById("apiBurnWidget");
    const apiRunwayDays = document.getElementById("apiRunwayDays");
    const apiBurnRate = document.getElementById("apiBurnRate");
    const resetBtn = document.getElementById("resetBtn");
    const logsFeed = document.getElementById("logsFeed");
    const bankSyncPill = document.getElementById("bankSyncPill");
    const categorySpendEl = document.getElementById("categorySpend");
    const learnedRulesEl = document.getElementById("learnedRules");
    const reviewListEl = document.getElementById("reviewList");
    const reviewCountEl = document.getElementById("reviewCount");

    const DEFAULT_BALANCE = 5000;
    const TARGET_DATE = new Date("2026-06-22T00:00:00");
    const TOKEN_KEY = "agent_cfo_access_token";
    const CATEGORIES = [
        "Food",
        "Transport",
        "Shopping",
        "Household",
        "Donation",
        "Credit Card Bill",
        "Subscriptions",
        "Business/Tools",
        "Travel",
        "Healthcare",
        "Income",
        "Transfer",
        "Refund",
        "Fees/Charges",
        "Unknown",
    ];

    let currentBalance = DEFAULT_BALANCE;
    let daysLeftFromServer = null;
    let transactions = [];
    let owedByState = {};
    let merchantRules = [];
    let refreshTimer = null;
    let syncTimer = null;

    const formatCurrency = (amount) => Number(amount || 0).toLocaleString("en-IN");
    const escapeHtml = (text) => {
        if (text == null) return "";
        const map = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;" };
        return String(text).replace(/[&<>"']/g, (m) => map[m]);
    };
    const formatTime = (isoString) => {
        const date = new Date(isoString);
        if (Number.isNaN(date.getTime())) return "Unknown time";
        return date.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" }) + " · " + date.toLocaleDateString("en-IN", { month: "short", day: "numeric" });
    };
    const getDaysRemaining = () => Math.max(Math.ceil((TARGET_DATE - new Date()) / (1000 * 60 * 60 * 24)), 1);
    const accessToken = () => sessionStorage.getItem(TOKEN_KEY) || "";

    const apiFetch = (url, options = {}) => {
        const headers = new Headers(options.headers || {});
        const token = accessToken();
        if (token) headers.set("X-CFO-Token", token);
        return fetch(url, { ...options, headers, credentials: "same-origin" });
    };

    const showPublic = async () => {
        privateApp.hidden = true;
        publicShell.hidden = false;
        try {
            const res = await fetch("/public-profile");
            if (!res.ok) return;
            const profile = await res.json();
            document.getElementById("publicTitle").textContent = profile.title || "AgentCFO";
            document.getElementById("publicTagline").textContent = profile.tagline || "";
            document.getElementById("publicPrivacy").textContent = profile.privacy_note || "";
            document.getElementById("publicActivity").innerHTML = (profile.public_activity || []).map((item) => `
                <div class="public-item">
                    <strong>${escapeHtml(item.label)}</strong>
                    <span>${escapeHtml(item.detail)}</span>
                </div>
            `).join("");
        } catch (err) {
            console.error("Public profile load failed:", err);
        }
    };

    const showPrivate = () => {
        publicShell.hidden = true;
        privateApp.hidden = false;
        if (!refreshTimer) refreshTimer = setInterval(() => fetchState(true), 30000);
        if (!syncTimer) syncTimer = setInterval(fetchBankSyncStatus, 60000);
    };

    const authenticate = async (token) => {
        const cleanToken = String(token || "").trim();
        if (!cleanToken) throw new Error("Enter the private access token.");
        const res = await fetch("/auth/session", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            credentials: "same-origin",
            body: JSON.stringify({ token: cleanToken }),
        });
        if (!res.ok) throw new Error("Private access token was rejected.");
        sessionStorage.setItem(TOKEN_KEY, cleanToken);
    };

    const extractPerson = (tx) => {
        if (!tx.owed_by_snapshot) return "";
        const names = Object.keys(tx.owed_by_snapshot);
        return names.length > 0 ? names[0] : "";
    };

    // "UPI/P2M/123456789012/Example Cafe" -> "Example Cafe": the payee, without the bank's prefix.
    const payeeName = (tx) => {
        const raw = tx.payee_raw || tx.merchant || tx.upi_vpa || "Unknown payee";
        const match = raw.match(/^UPI\/P2[AM]\/\d+\/(.+)$/i);
        return (match ? match[1] : raw).trim();
    };

    // What a ledger row shows: a name, a signed amount (or a short label) and whether money came in.
    const describe = (tx) => {
        const person = extractPerson(tx);
        const spoken = `"${tx.expense_text || ""}"`;
        const out = (amount) => `−₹${formatCurrency(amount)}`;
        const inn = (amount) => `+₹${formatCurrency(amount)}`;
        switch (tx.action_taken) {
            case "BANK_DEBIT": return { name: payeeName(tx), amount: out(tx.approved_amount), tone: "out" };
            case "BANK_CREDIT": return { name: payeeName(tx), amount: inn(tx.funds_added), tone: "in" };
            case "ADD_FUNDS": return { name: "Money added", amount: inn(tx.funds_added || 0), tone: "in" };
            case "DEBT_COLLECTED": return { name: person ? `Collected from ${person}` : "Debt collected", amount: inn(tx.funds_added || 0), tone: "in" };
            case "SET_EXACT_BALANCE": return { name: "Balance set", amount: `₹${formatCurrency(tx.remaining_balance)}`, tone: "" };
            case "LEND_MONEY": return { name: person ? `Lent to ${person}` : "Lent", amount: out(tx.approved_amount), tone: "out" };
            case "RETROACTIVE_DEDUCTION": return { name: spoken, amount: out(tx.approved_amount), tone: "out" };
            case "APPROVE_INTENT": return { name: spoken, amount: out(tx.approved_amount), tone: "out" };
            case "REJECT_INTENT": return { name: spoken, amount: "Talked out of", tone: "" };
            case "QUERY_STATUS": return { name: spoken, amount: "Question", tone: "" };
            case "SIMULATE_CONTRACT": return { name: spoken, amount: "Simulation", tone: "" };
            case "UPDATE_SYNTHETIC": return { name: spoken, amount: "Asset update", tone: "" };
            case "REROUTE_TO_SYNTHETIC": return { name: spoken, amount: "Redirected", tone: "" };
            default: return { name: tx.expense_text || "Entry", amount: "", tone: "" };
        }
    };

    const renderStats = () => {
        const daysLeft = daysLeftFromServer ?? getDaysRemaining();
        daysLeftTextEl.textContent = `${daysLeft} ${daysLeft === 1 ? "day" : "days"} left`;
        dailyBudgetEl.textContent = `₹${formatCurrency(Math.max(Math.round(currentBalance / daysLeft), 0))}`;
        totalBurnsCountEl.textContent = transactions.filter((t) => t.action_taken === "REJECT_INTENT").length;
        const totalOwed = Object.values(owedByState).reduce((acc, val) => acc + Number(val || 0), 0);
        totalOwedAmountEl.textContent = `₹${formatCurrency(totalOwed)}`;
        const entries = Object.entries(owedByState).filter(([, v]) => v > 0);
        owedBreakdownEl.innerHTML = entries
            .map(([name, amt]) => `<span>${escapeHtml(name)} ₹${formatCurrency(amt)}</span>`)
            .join("");
    };

    const renderLogs = () => {
        if (transactions.length === 0) {
            logsFeed.innerHTML = '<p class="empty-copy">No transactions yet. Bank alerts appear here as they arrive.</p>';
            return;
        }
        logsFeed.innerHTML = transactions.map((tx) => {
            const row = describe(tx);
            const bank = tx.source === "GMAIL_SYNC";
            const ref = tx.txn_ref ? `ref …${String(tx.txn_ref).slice(-4)}` : "";
            const meta = [formatTime(tx.timestamp), bank && tx.category && tx.category !== "Unknown" ? tx.category : "", bank ? tx.channel : "", ref]
                .filter(Boolean)
                .join(" · ");
            const note = bank ? "" : tx.message;
            return `
                <div class="txn${tx.needs_review ? " review" : ""}">
                    <span class="txn-name">${escapeHtml(row.name)}</span>
                    <span class="txn-amount ${row.tone}">${escapeHtml(row.amount)}</span>
                    <span class="txn-meta">${escapeHtml(meta)}</span>
                    <span class="txn-after">₹${formatCurrency(tx.remaining_balance)}</span>
                    ${note ? `<span class="txn-note">${escapeHtml(note)}</span>` : ""}
                </div>`;
        }).join("");
    };

    const renderClassification = () => {
        const categoryTotals = {};
        transactions.forEach((tx) => {
            if (tx.action_taken !== "BANK_DEBIT") return;
            const category = tx.category || "Unknown";
            categoryTotals[category] = (categoryTotals[category] || 0) + Number(tx.approved_amount || 0);
        });
        const totals = Object.entries(categoryTotals).sort((a, b) => b[1] - a[1]);
        const largest = totals.length ? totals[0][1] : 0;
        categorySpendEl.innerHTML = totals.length
            ? totals.map(([category, amount]) => `
                <div class="category-row">
                    <span>${escapeHtml(category)}</span>
                    <span>₹${formatCurrency(amount)}</span>
                    <span class="category-bar"><span style="width: ${largest ? Math.max((amount / largest) * 100, 2) : 0}%"></span></span>
                </div>`).join("")
            : '<p class="empty-copy">No bank payments sorted yet.</p>';

        const learned = merchantRules.filter((rule) => ["learned", "manual"].includes(rule.source));
        learnedRulesEl.innerHTML = learned.length
            ? learned.slice(0, 8).map((rule) => `
                <div class="rule-row">
                    <span>${escapeHtml(rule.pattern)}</span>
                    <span class="rule-meta">${escapeHtml(rule.category)} · ${Number(rule.usage_count || 0)} uses</span>
                </div>
            `).join("")
            : '<p class="empty-copy">None yet. Sorting a payment in Needs review teaches its payee.</p>';

        const reviewTx = transactions.filter((tx) => tx.needs_review && tx.action_taken === "BANK_DEBIT");
        reviewCountEl.textContent = `${reviewTx.length} open`;
        reviewCountEl.toggleAttribute("data-zero", reviewTx.length === 0);
        reviewListEl.innerHTML = reviewTx.length
            ? reviewTx.map(renderReviewCard).join("")
            : '<p class="empty-copy">Nothing to sort. New payments the CFO is unsure about appear here.</p>';
    };

    const renderReviewCard = (tx) => {
        const selected = tx.category || "Unknown";
        const options = CATEGORIES.map((category) => `<option value="${category}" ${category === selected ? "selected" : ""}>${category}</option>`).join("");
        const meta = [formatTime(tx.timestamp), tx.upi_vpa || tx.upi_handle || tx.channel || "UPI", tx.txn_ref ? `ref …${String(tx.txn_ref).slice(-4)}` : ""]
            .filter(Boolean)
            .join(" · ");
        return `
            <div class="review-card" data-transaction-id="${escapeHtml(tx.id)}">
                <div class="review-head">
                    <span class="review-merchant">${escapeHtml(payeeName(tx))}</span>
                    <span class="review-amount">₹${formatCurrency(tx.approved_amount)}</span>
                </div>
                <span class="review-meta">${escapeHtml(meta)}</span>
                <select aria-label="Category for ${escapeHtml(payeeName(tx))}">${options}</select>
                <button class="btn btn-primary review-save" type="button">Save</button>
            </div>
        `;
    };

    reviewListEl.addEventListener("click", async (event) => {
        const button = event.target.closest(".review-save");
        if (!button) return;
        const card = button.closest(".review-card");
        const transactionId = card.dataset.transactionId;
        const category = card.querySelector("select").value;
        button.disabled = true;
        button.textContent = "Saving";
        try {
            const res = await apiFetch(`/transactions/${encodeURIComponent(transactionId)}/classify`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ category, subcategory: "", always_apply: true }),
            });
            if (!res.ok) throw new Error("Classification update failed");
            await fetchState(false);
        } catch (err) {
            alert(err.message);
            button.disabled = false;
            button.textContent = "Save";
        }
    });

    const drawRunwayChart = () => {
        const svgWidth = 600, svgHeight = 80;
        const pointsBase = [DEFAULT_BALANCE, ...[...transactions].reverse().map((tx) => tx.remaining_balance)];
        if (pointsBase[pointsBase.length - 1] !== currentBalance) pointsBase.push(currentBalance);
        const maxBalance = Math.max(DEFAULT_BALANCE, ...pointsBase);
        const stepX = svgWidth / (Math.max(pointsBase.length, 3) - 1);
        const points = pointsBase.map((val, idx) => ({
            x: idx * stepX,
            y: 6 + (1 - Math.max(val / maxBalance, 0)) * 68,
        }));
        const dLine = points.map((p, idx) => `${idx === 0 ? "M" : "L"} ${p.x} ${p.y}`).join(" ");
        const dArea = `M ${points[0].x} ${svgHeight} L ${points.map((p) => `${p.x} ${p.y}`).join(" L ")} L ${points[points.length - 1].x} ${svgHeight} Z`;
        runwayChartEl.innerHTML = `
            <defs><linearGradient id="runwayFill" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0" stop-color="currentColor" stop-opacity="0.28"></stop>
                <stop offset="1" stop-color="currentColor" stop-opacity="0"></stop>
            </linearGradient></defs>
            <path class="chart-area" d="${dArea}"></path><path class="chart-line" d="${dLine}"></path>`;
    };

    const fetchState = async () => {
        try {
            const res = await apiFetch("/cfo-state");
            if (res.status === 401 || res.status === 503) {
                await showPublic();
                return false;
            }
            if (!res.ok) throw new Error("Failed to sync agent state");
            const state = await res.json();
            currentBalance = state.current_balance;
            daysLeftFromServer = Number.isFinite(state.days_left) ? state.days_left : null;
            transactions = state.transactions || [];
            owedByState = state.owed_by || {};
            merchantRules = state.merchant_rules || [];

            if (state.dead_capital_opportunity_cost && currentBalance > 2000) {
                deadCapitalWidget.style.display = "block";
                deadCapitalVal.textContent = `₹${formatCurrency(currentBalance)}`;
                deadCapitalBleed.textContent = `₹${state.dead_capital_opportunity_cost}/day`;
            } else {
                deadCapitalWidget.style.display = "none";
            }
            if (state.gcp_billing) {
                const daysLeft = state.gcp_billing.vertex_runway_days;
                if (daysLeft >= 0 && daysLeft < 30) {
                    apiBurnWidget.style.display = "block";
                    apiRunwayDays.textContent = `${daysLeft} days`;
                    apiBurnRate.textContent = `$${state.gcp_billing.vertex_daily_burn_usd}/day`;
                } else {
                    apiBurnWidget.style.display = "none";
                }
            }

            showPrivate();
            renderStats();
            renderLogs();
            renderClassification();
            drawRunwayChart();
            balanceAmountEl.textContent = formatCurrency(currentBalance);
            return true;
        } catch (err) {
            console.error("Agent Sync Error:", err);
            await showPublic();
            return false;
        }
    };

    const fetchBankSyncStatus = async () => {
        try {
            const res = await apiFetch("/gmail-status");
            if (!res.ok) return;
            const status = await res.json();
            if (status.watch_active && status.last_sync_at) {
                const ago = Math.round((Date.now() - new Date(status.last_sync_at).getTime()) / 60000);
                const agoText = ago < 1 ? "Just now" : ago < 60 ? `${ago}m ago` : `${Math.round(ago / 60)}h ago`;
                bankSyncPill.textContent = `Synced ${agoText.toLowerCase()}`;
                bankSyncPill.title = `${status.total_synced} bank alerts synced`;
                bankSyncPill.classList.add("active");
            } else {
                bankSyncPill.textContent = "Bank sync off";
                bankSyncPill.title = "Bank sync is not set up";
                bankSyncPill.classList.remove("active");
            }
        } catch (e) {
            bankSyncPill.textContent = "Bank sync unavailable";
        }
    };

    resetBtn.addEventListener("click", async () => {
        if (!confirm("Erase every transaction and set the balance to ₹5,000?")) return;
        try {
            const res = await apiFetch("/cfo-reset", { method: "POST" });
            if (!res.ok) throw new Error("Failed to reset ledger");
            await fetchState(true);
        } catch (err) {
            alert(`Reset Error: ${err.message}`);
        }
    });

    unlockForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        unlockError.hidden = true;
        try {
            await authenticate(unlockToken.value);
            unlockToken.value = "";
            await fetchState(false);
            await fetchBankSyncStatus();
        } catch (err) {
            unlockError.textContent = err.message;
            unlockError.hidden = false;
        }
    });

    const boot = async () => {
        const url = new URL(window.location.href);
        const tokenFromUrl = url.searchParams.get("token");
        if (tokenFromUrl) {
            try {
                await authenticate(tokenFromUrl);
            } catch (err) {
                console.warn(err);
            }
            url.searchParams.delete("token");
            window.history.replaceState({}, "", url.toString());
        }
        const ok = await fetchState(false);
        if (ok) await fetchBankSyncStatus();
        else await showPublic();
    };

    boot();
});
