// Two small SVG charts for the CFO: the runway burn-down and daily money out.
// Drawn at the container's real width (no stretched text), redrawn on resize.
// Each chart has a readout line that follows the pointer or arrow keys, and a
// "Show numbers" table, so no value is reachable only by hovering.
(() => {
    const SVG = "http://www.w3.org/2000/svg";
    const DAY = 86400000;

    const rupees = (n) => `₹${Math.round(n).toLocaleString("en-IN")}`;
    const shortDate = (d) => d.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
    const longDate = (d) => d.toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" });
    const startOfDay = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
    const dayKey = (d) => `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`;

    // A clean tick step for a range (1, 2 or 5 times a power of ten).
    const niceStep = (max, count) => {
        const raw = Math.max(max, 1) / count;
        const power = 10 ** Math.floor(Math.log10(raw));
        return [1, 2, 5, 10].map((m) => m * power).find((s) => s >= raw);
    };
    // One style per axis: compact (5K) when the axis reaches 10,000, in full below that.
    const tick = (n, top) => (top >= 10000 ? (n ? `${Math.round(n / 1000)}K` : "0") : Math.round(n).toLocaleString("en-IN"));

    const el = (name, attrs = {}, parent) => {
        const node = document.createElementNS(SVG, name);
        Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, v));
        if (parent) parent.appendChild(node);
        return node;
    };
    const text = (parent, x, y, value, cls, anchor = "start") => {
        const node = el("text", { x, y, class: cls, "text-anchor": anchor }, parent);
        node.textContent = value;
        return node;
    };

    // Rows of plain text cells, built with textContent (payee-free, but never innerHTML).
    const fillTable = (table, head, rows) => {
        table.replaceChildren();
        const thead = table.createTHead().insertRow();
        head.forEach((h) => {
            const th = document.createElement("th");
            th.textContent = h;
            thead.appendChild(th);
        });
        const body = table.createTBody();
        rows.forEach((cells) => {
            const row = body.insertRow();
            cells.forEach((c) => (row.insertCell().textContent = c));
        });
    };

    // Pointer and arrow keys pick the nearest index; leaving restores the summary.
    const track = (svg, count, xOf, select) => {
        let index = null;
        const pick = (i) => {
            index = Math.max(0, Math.min(count - 1, i));
            select(index);
        };
        svg.onpointermove = (event) => {
            const box = svg.getBoundingClientRect();
            const x = event.clientX - box.left;
            let best = 0;
            for (let i = 1; i < count; i++) if (Math.abs(xOf(i) - x) < Math.abs(xOf(best) - x)) best = i;
            pick(best);
        };
        svg.onpointerleave = () => {
            index = null;
            select(null);
        };
        svg.onkeydown = (event) => {
            if (event.key === "ArrowLeft") pick((index ?? count) - 1);
            else if (event.key === "ArrowRight") pick((index ?? -1) + 1);
            else if (event.key === "Escape") svg.onpointerleave();
            else return;
            event.preventDefault();
        };
        svg.onblur = () => svg.onpointerleave();
    };

    // End-of-day balances for the window, oldest first, from transactions (newest first).
    const dailyBalances = (transactions, currentBalance, today, windowDays) => {
        const closing = new Map();
        let oldest = null;
        transactions.forEach((tx) => {
            if (tx.remaining_balance == null || !tx.timestamp) return;
            const day = startOfDay(new Date(tx.timestamp));
            if (!closing.has(dayKey(day))) closing.set(dayKey(day), tx.remaining_balance);
            oldest = day;
        });
        const first = new Date(Math.max(today - (windowDays - 1) * DAY, oldest ? oldest.getTime() : today.getTime()));
        const points = [];
        let balance = null;
        for (let d = startOfDay(first); d <= today; d = new Date(d.getTime() + DAY)) {
            if (closing.has(dayKey(d))) balance = closing.get(dayKey(d));
            if (d.getTime() === today.getTime()) balance = currentBalance;
            if (balance != null) points.push({ date: d, balance });
        }
        return points.length ? points : [{ date: today, balance: currentBalance }];
    };

    // Balance so far against an even pace: the window's first balance spent evenly to zero on salary day.
    const burndown = ({ svg, readout, table, transactions, currentBalance, daysLeft }) => {
        const today = startOfDay(new Date());
        const salary = new Date(today.getTime() + daysLeft * DAY);
        const points = dailyBalances(transactions, currentBalance, today, 30);
        const start = points[0];
        const span = Math.max((salary - start.date) / DAY, 1);
        const paceOn = (d) => Math.max(start.balance * (1 - (d - start.date) / DAY / span), 0);

        const width = svg.clientWidth || 340;
        const height = 168;
        const pad = { left: 40, right: 12, top: 10, bottom: 24 };
        const plotW = width - pad.left - pad.right;
        const plotH = height - pad.top - pad.bottom;
        const max = Math.max(start.balance, ...points.map((p) => p.balance), 1);
        const step = niceStep(max, 3);
        const top = Math.ceil(max / step) * step;
        const x = (d) => pad.left + ((d - start.date) / DAY / span) * plotW;
        const y = (v) => pad.top + (1 - Math.max(v, 0) / top) * plotH;

        svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
        svg.replaceChildren();
        for (let v = 0; v <= top; v += step) {
            el("line", { x1: pad.left, x2: width - pad.right, y1: y(v), y2: y(v), class: "grid" }, svg);
            text(svg, pad.left - 8, y(v) + 4, tick(v, top), "tick", "end");
        }
        text(svg, pad.left, height - 6, shortDate(start.date), "tick");
        text(svg, width - pad.right, height - 6, `Salary ${shortDate(salary)}`, "tick", "end");

        el("line", { x1: x(start.date), y1: y(start.balance), x2: x(salary), y2: y(0), class: "pace" }, svg);
        const line = points.map((p, i) => `${i ? "L" : "M"}${x(p.date).toFixed(1)},${y(p.balance).toFixed(1)}`).join("");
        const last = points[points.length - 1];
        el("path", { d: `${line}L${x(last.date)},${y(0)}L${x(start.date)},${y(0)}Z`, class: "wash" }, svg);
        el("path", { d: line, class: "series" }, svg);
        el("circle", { cx: x(last.date), cy: y(last.balance), r: 4, class: "dot" }, svg);
        const cross = el("line", { y1: pad.top, y2: pad.top + plotH, class: "cross", visibility: "hidden" }, svg);
        const focus = el("circle", { r: 4, class: "dot", visibility: "hidden" }, svg);

        const gap = Math.round(last.balance - paceOn(last.date));
        const summary =
            Math.abs(gap) < Math.max(50, start.balance * 0.02)
                ? "On an even pace to salary day"
                : gap > 0
                  ? `${rupees(gap)} ahead of an even pace`
                  : `${rupees(-gap)} behind an even pace`;
        readout.textContent = summary;
        svg.setAttribute("aria-label", `Balance since ${shortDate(start.date)}: ${summary}. Use the arrow keys to read each day.`);

        track(svg, points.length, (i) => x(points[i].date), (i) => {
            const shown = i != null;
            cross.setAttribute("visibility", shown ? "visible" : "hidden");
            focus.setAttribute("visibility", shown ? "visible" : "hidden");
            if (!shown) return (readout.textContent = summary);
            const p = points[i];
            cross.setAttribute("x1", x(p.date));
            cross.setAttribute("x2", x(p.date));
            focus.setAttribute("cx", x(p.date));
            focus.setAttribute("cy", y(p.balance));
            readout.textContent = `${longDate(p.date)} · ${rupees(p.balance)} · even pace ${rupees(paceOn(p.date))}`;
        });
        fillTable(table, ["Day", "Balance", "Even pace"], points.map((p) => [longDate(p.date), rupees(p.balance), rupees(paceOn(p.date))]));
    };

    // Money out per day for the last 14 days, against today's daily budget.
    const dailySpend = ({ svg, readout, table, legend, transactions, out, budget }) => {
        const today = startOfDay(new Date());
        const days = Array.from({ length: 14 }, (_, i) => ({ date: new Date(today.getTime() - (13 - i) * DAY), total: 0, count: 0 }));
        const byKey = new Map(days.map((d) => [dayKey(d.date), d]));
        transactions.forEach((tx) => {
            const amount = out(tx);
            if (!amount || !tx.timestamp) return;
            const day = byKey.get(dayKey(startOfDay(new Date(tx.timestamp))));
            if (!day) return;
            day.total += amount;
            day.count += 1;
        });

        const width = svg.clientWidth || 340;
        const height = 150;
        const pad = { left: 40, right: 12, top: 10, bottom: 24 };
        const plotW = width - pad.left - pad.right;
        const plotH = height - pad.top - pad.bottom;
        const max = Math.max(budget, ...days.map((d) => d.total), 1);
        const step = niceStep(max, 3);
        const top = Math.ceil(max / step) * step;
        const slot = plotW / days.length;
        const barW = Math.min(24, slot - 4);
        const cx = (i) => pad.left + slot * i + slot / 2;
        const y = (v) => pad.top + (1 - v / top) * plotH;

        svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
        svg.replaceChildren();
        for (let v = 0; v <= top; v += step) {
            el("line", { x1: pad.left, x2: width - pad.right, y1: y(v), y2: y(v), class: "grid" }, svg);
            text(svg, pad.left - 8, y(v) + 4, tick(v, top), "tick", "end");
        }
        text(svg, cx(0), height - 6, shortDate(days[0].date), "tick", "middle");
        text(svg, cx(days.length - 1), height - 6, "Today", "tick", "middle");

        const bars = days.map((d, i) => {
            if (d.total <= 0) return null; // a day with nothing out draws nothing
            const h = Math.max(y(0) - y(d.total), 2);
            const r = Math.min(4, h, barW / 2);
            const left = cx(i) - barW / 2;
            const topY = y(0) - h;
            // Rounded at the data end, square at the baseline.
            const d_ = `M${left},${y(0)}V${topY + r}Q${left},${topY} ${left + r},${topY}H${left + barW - r}Q${left + barW},${topY} ${left + barW},${topY + r}V${y(0)}Z`;
            return el("path", { d: d_, class: "bar" }, svg);
        });
        if (budget > 0) el("line", { x1: pad.left, x2: width - pad.right, y1: y(budget), y2: y(budget), class: "budget" }, svg);
        legend.textContent = `Daily budget ${rupees(budget)}`;

        const over = days.filter((d) => budget > 0 && d.total > budget).length;
        const summary = budget > 0 ? `${over} of 14 days over today's daily budget` : "Money out per day";
        readout.textContent = summary;
        svg.setAttribute("aria-label", `Money out per day for 14 days: ${summary}. Use the arrow keys to read each day.`);

        track(svg, days.length, cx, (i) => {
            bars.forEach((bar, j) => bar && bar.classList.toggle("on", j === i));
            if (i == null) return (readout.textContent = summary);
            const d = days[i];
            readout.textContent = d.total
                ? `${longDate(d.date)} · ${rupees(d.total)} out · ${d.count} ${d.count === 1 ? "payment" : "payments"}`
                : `${longDate(d.date)} · nothing out`;
        });
        fillTable(table, ["Day", "Money out", "Payments"], days.map((d) => [longDate(d.date), rupees(d.total), String(d.count)]));
    };

    window.CfoCharts = { burndown, dailySpend };
})();
