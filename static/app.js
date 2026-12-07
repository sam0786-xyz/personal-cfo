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
    const feedFilters = document.getElementById("feedFilters");
    let feedFilter = "all";
    let feedPage = 0; // 0 is the newest page
    const DAYS_PER_PAGE = 7; // days that have entries, so a quiet week does not leave an empty page
    const feedPager = document.getElementById("feedPager");
    const feedPageLabel = document.getElementById("feedPageLabel");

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
    const timeOnly = (isoString) => {
        const date = new Date(isoString);
        return Number.isNaN(date.getTime()) ? "" : date.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" });
    };
    // "Today", "Yesterday", or "Thu, 3 Dec": the heading for a day's entries in the feed.
    const dayLabel = (date) => {
        const days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(date).setHours(0, 0, 0, 0)) / 86400000);
        if (days === 0) return "Today";
        if (days === 1) return "Yesterday";
        return date.toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" });
    };
    const shortDay = (date) => date.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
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

    // Money that left the account in this entry, for the day totals and the daily chart.
    const moneyOut = (tx) => (describe(tx).tone === "out" ? Number(tx.approved_amount || 0) : 0);
    const moneyIn = (tx) => (describe(tx).tone === "in" ? Number(tx.funds_added || 0) : 0);

    const FILTERS = {
        all: () => true,
        out: (tx) => describe(tx).tone === "out",
        in: (tx) => describe(tx).tone === "in",
        review: (tx) => Boolean(tx.needs_review),
    };
    const EMPTY = {
        all: "No transactions yet. Bank alerts appear here as they arrive.",
        out: "No money out yet.",
        in: "No money in yet.",
        review: "Nothing to review.",
    };

    // The feed, grouped by day (newest first), each day headed by its money out and in.
    const renderLogs = () => {
        const shown = transactions.filter(FILTERS[feedFilter]);
        if (shown.length === 0) {
            logsFeed.innerHTML = `<p class="empty-copy">${EMPTY[feedFilter]}</p>`;
            feedPager.hidden = true;
            return;
        }
        const days = [];
        shown.forEach((tx) => {
            const date = new Date(tx.timestamp);
            const key = Number.isNaN(date.getTime()) ? "unknown" : date.toDateString();
            if (!days.length || days[days.length - 1].key !== key) days.push({ key, date, entries: [] });
            days[days.length - 1].entries.push(tx);
        });
        const pages = Math.ceil(days.length / DAYS_PER_PAGE);
        feedPage = Math.min(feedPage, pages - 1);
        const page = days.slice(feedPage * DAYS_PER_PAGE, (feedPage + 1) * DAYS_PER_PAGE);
        const named = (day) => (day.key === "unknown" ? "Unknown day" : shortDay(day.date));
        feedPager.hidden = pages < 2;
        feedPager.querySelector('[data-page="newer"]').disabled = feedPage === 0;
        feedPager.querySelector('[data-page="older"]').disabled = feedPage === pages - 1;
        feedPageLabel.textContent = `${named(page[page.length - 1])} – ${named(page[0])}\nPage ${feedPage + 1} of ${pages}`;
        logsFeed.innerHTML = page.map((day) => {
            const out = day.entries.reduce((sum, tx) => sum + moneyOut(tx), 0);
            const inn = day.entries.reduce((sum, tx) => sum + moneyIn(tx), 0);
            const totals = [out ? `<span class="out">−₹${formatCurrency(out)}</span>` : "", inn ? `<span class="in">+₹${formatCurrency(inn)}</span>` : ""].join("");
            const rows = day.entries.map((tx) => {
                const row = describe(tx);
                const bank = tx.source === "GMAIL_SYNC";
                const ref = tx.txn_ref ? `ref …${String(tx.txn_ref).slice(-4)}` : "";
                const meta = [timeOnly(tx.timestamp), bank && tx.category && tx.category !== "Unknown" ? tx.category : "", bank ? tx.channel : "", ref]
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
            const label = day.key === "unknown" ? "Unknown day" : dayLabel(day.date);
            return `<div class="day"><div class="day-head"><span>${escapeHtml(label)}</span><span class="day-totals">${totals}</span></div>${rows}</div>`;
        }).join("");
    };

    feedFilters.addEventListener("click", (event) => {
        const button = event.target.closest("[data-filter]");
        if (!button) return;
        feedFilter = button.dataset.filter;
        feedPage = 0;
        feedFilters.querySelectorAll("[data-filter]").forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
        renderLogs();
    });

    feedPager.addEventListener("click", (event) => {
        const button = event.target.closest("[data-page]");
        if (!button || button.disabled) return;
        feedPage = Math.max(0, feedPage + (button.dataset.page === "older" ? 1 : -1));
        renderLogs();
        document.querySelector(".area-ledger").scrollIntoView({ block: "start", behavior: "smooth" });
    });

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
        const usual = likelyCategories();
        reviewListEl.innerHTML = reviewTx.length
            ? reviewTx.map((tx) => renderReviewCard(tx, usual)).join("")
            : '<p class="empty-copy">Nothing to sort. New payments the CFO is unsure about appear here.</p>';
    };

    // The four categories you sort payments into most, for one-tap sorting; common ones until there is history.
    const QUICK = 4;
    const NOT_QUICK = new Set(["Unknown", "Income", "Refund", "Transfer"]);
    const likelyCategories = () => {
        const counts = {};
        transactions.forEach((tx) => {
            if (tx.action_taken !== "BANK_DEBIT" || tx.needs_review || !tx.category || NOT_QUICK.has(tx.category)) return;
            counts[tx.category] = (counts[tx.category] || 0) + 1;
        });
        const ranked = Object.entries(counts).sort((a, b) => b[1] - a[1]).map(([category]) => category);
        return [...new Set([...ranked, "Food", "Transport", "Shopping", "Household"])].slice(0, QUICK);
    };

    const renderReviewCard = (tx, usual) => {
        const selected = tx.category || "Unknown";
        const guess = selected !== "Unknown" && CATEGORIES.includes(selected) ? [selected] : [];
        const quick = [...new Set([...guess, ...usual])].slice(0, QUICK);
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
                <div class="quick-picks" role="group" aria-label="Sort ${escapeHtml(payeeName(tx))} as">
                    ${quick.map((category) => `<button class="filter quick" type="button" data-category="${escapeHtml(category)}">${escapeHtml(category)}</button>`).join("")}
                </div>
                <select aria-label="Other category for ${escapeHtml(payeeName(tx))}">${options}</select>
                <button class="btn btn-primary review-save" type="button">Save</button>
            </div>
        `;
    };

    // A quick pick saves its own category; Save saves the select's.
    reviewListEl.addEventListener("click", async (event) => {
        const button = event.target.closest(".review-save, .quick");
        if (!button) return;
        const card = button.closest(".review-card");
        const transactionId = card.dataset.transactionId;
        const category = button.dataset.category || card.querySelector("select").value;
        const label = button.textContent;
        card.querySelectorAll("button").forEach((b) => (b.disabled = true));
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
            card.querySelectorAll("button").forEach((b) => (b.disabled = false));
            button.textContent = label;
        }
    });

    const drawCharts = () => {
        const daysLeft = daysLeftFromServer ?? getDaysRemaining();
        window.CfoCharts.burndown({
            svg: runwayChartEl,
            readout: document.getElementById("runwayReadout"),
            table: document.getElementById("runwayTable"),
            transactions,
            currentBalance,
            daysLeft,
        });
        window.CfoCharts.dailySpend({
            svg: document.getElementById("dailyChart"),
            readout: document.getElementById("dailyReadout"),
            table: document.getElementById("dailyTable"),
            legend: document.getElementById("dailyBudgetKey"),
            transactions,
            out: moneyOut,
            budget: Math.max(Math.round(currentBalance / daysLeft), 0),
        });
    };

    let resizeTimer = null;
    window.addEventListener("resize", () => {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(() => {
            if (!privateApp.hidden) drawCharts();
        }, 150);
    });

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
            drawCharts();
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
