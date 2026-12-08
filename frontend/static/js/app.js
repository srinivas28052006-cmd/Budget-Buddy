/* BudgetBuddy shared utilities, navigation drawer, status sync, and scroll-reveal */

(function () {
    const sidebar = document.getElementById("appSidebar");
    const overlay = document.getElementById("sidebarOverlay");
    const menuBtn = document.getElementById("mobileMenuBtn");

    function closeSidebar() {
        if (sidebar) sidebar.classList.remove("open");
        if (overlay) overlay.classList.remove("open");
        if (menuBtn) menuBtn.setAttribute("aria-expanded", "false");
    }

    if (menuBtn && sidebar && overlay) {
        menuBtn.addEventListener("click", () => {
            const isOpen = sidebar.classList.toggle("open");
            overlay.classList.toggle("open", isOpen);
            menuBtn.setAttribute("aria-expanded", isOpen ? "true" : "false");
        });
        overlay.addEventListener("click", closeSidebar);
        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape") closeSidebar();
        });
    }

    function initRealistic3DTilt() {
        const prefersReduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        const isTouch = window.matchMedia && window.matchMedia("(pointer: coarse)").matches;
        if (prefersReduced || isTouch) return;

        document.querySelectorAll(".kpi-card, .tilt-3d").forEach((el) => {
            el.addEventListener("mousemove", (e) => {
                const rect = el.getBoundingClientRect();
                const x = (e.clientX - rect.left) / rect.width;
                const y = (e.clientY - rect.top) / rect.height;
                const rotateY = (x - 0.5) * 4.0;
                const rotateX = (0.5 - y) * 3.5;
                el.style.transform = `perspective(900px) rotateX(${rotateX.toFixed(2)}deg) rotateY(${rotateY.toFixed(2)}deg) translateY(-2px)`;
            });

            el.addEventListener("mouseleave", () => {
                el.style.transform = "";
            });
        });
    }

    function initStatementReveal() {
        const lines = document.querySelectorAll(".statement-line");
        if (!lines.length) return;

        if (!("IntersectionObserver" in window)) {
            lines.forEach((line) => line.classList.add("is-visible"));
            return;
        }

        const observer = new IntersectionObserver(
            (entries) => {
                entries.forEach((entry) => {
                    if (entry.isIntersecting) {
                        entry.target.classList.add("is-visible");
                        observer.unobserve(entry.target);
                    }
                });
            },
            { threshold: 0.15 }
        );

        lines.forEach((line, idx) => {
            line.style.transitionDelay = `${idx * 70}ms`;
            observer.observe(line);
        });
    }

    async function refreshGlobalStatus() {
        try {
            const res = await fetch("/api/health");
            if (!res.ok) return;
            const data = await res.json();

            const sidePill = document.getElementById("sidebarIndexStatus");
            if (sidePill) {
                sidePill.textContent = `${data.uploaded_speeches}/5 Speeches • ${data.indexed_paragraphs} Paras`;
            }
            const topBadge = document.getElementById("topbarDbBadge");
            if (topBadge) {
                topBadge.textContent = `${data.indexed_paragraphs} Paras`;
                topBadge.className = "status-text";
            }
            const statusDot = document.getElementById("topbarStatusDot");
            if (statusDot) {
                statusDot.className = data.indexed_paragraphs > 0 ? "status-dot ready" : "status-dot empty";
            }
            const navDocCount = document.getElementById("navDocCount");
            if (navDocCount) {
                navDocCount.textContent = String(data.uploaded_speeches ?? 0);
            }
        } catch (err) {
            // Silent fallback if health endpoint unavailable
        }
    }

    window.BudgetBuddy = {
        escapeHtml(str) {
            if (str === null || str === undefined) return "";
            return String(str)
                .replace(/&/g, "&amp;")
                .replace(/</g, "&lt;")
                .replace(/>/g, "&gt;")
                .replace(/"/g, "&quot;")
                .replace(/'/g, "&#39;");
        },
        formatDate(isoStr) {
            if (!isoStr) return "—";
            const d = new Date(isoStr);
            if (Number.isNaN(d.getTime())) return isoStr;
            return d.toLocaleString(undefined, {
                year: "numeric",
                month: "short",
                day: "numeric",
                hour: "2-digit",
                minute: "2-digit",
            });
        },
        refreshGlobalStatus,
        initRealistic3DTilt,
    };

    document.addEventListener("DOMContentLoaded", () => {
        refreshGlobalStatus();
        initRealistic3DTilt();
        initStatementReveal();
    });
})();
