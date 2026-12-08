/* BudgetBuddy Dashboard Charts & Live Database Metrics */

(function () {
    let yearChartInstance = null;
    let topicChartInstance = null;

    async function loadDashboard() {
        const { escapeHtml, formatDate } = window.BudgetBuddy;
        try {
            const res = await fetch("/api/dashboard");
            if (!res.ok) return;
            const data = await res.json();

            document.getElementById("kpiSpeeches").textContent = `${data.uploaded_speeches} / ${data.supported_years_total}`;
            document.getElementById("kpiParagraphs").textContent = data.indexed_paragraphs;
            document.getElementById("kpiTopics").textContent = data.supported_topics;
            document.getElementById("kpiQuestions").textContent = data.questions_asked;

            // Populate coverage table
            const tbody = document.getElementById("coverageTableBody");
            if (tbody) {
                tbody.innerHTML = data.year_coverage
                    .map((row) => {
                        const statusBadge =
                            row.processing_status === "Processed"
                                ? '<span class="badge badge-success">Processed</span>'
                                : row.processing_status === "Failed"
                                ? '<span class="badge badge-danger">Failed</span>'
                                : '<span class="badge badge-muted">Not Uploaded</span>';
                        return `
                            <tr>
                                <td><strong>${escapeHtml(row.budget_year)}</strong></td>
                                <td>${escapeHtml(row.speech_title)}</td>
                                <td>${row.source_pdf ? `<code>${escapeHtml(row.source_pdf)}</code>` : '<span class="text-muted">—</span>'}</td>
                                <td>${row.total_pages || 0}</td>
                                <td><strong>${row.paragraph_count}</strong></td>
                                <td>${statusBadge}</td>
                                <td class="text-muted text-sm">${row.upload_date ? escapeHtml(formatDate(row.upload_date)) : "—"}</td>
                            </tr>
                        `;
                    })
                    .join("");
            }

            // Render Year Coverage Chart
            const yearCanvas = document.getElementById("yearCoverageChart");
            if (yearCanvas && typeof Chart !== "undefined") {
                const labels = data.year_coverage.map((y) => y.budget_year);
                const counts = data.year_coverage.map((y) => y.paragraph_count);

                if (yearChartInstance) yearChartInstance.destroy();
                yearChartInstance = new Chart(yearCanvas.getContext("2d"), {
                    type: "bar",
                    data: {
                        labels,
                        datasets: [
                            {
                                label: "Indexed Paragraphs",
                                data: counts,
                                backgroundColor: "rgba(255, 77, 0, 0.85)",
                                borderColor: "#FF4D00",
                                borderWidth: 1,
                                borderRadius: 4,
                            },
                        ],
                    },
                    options: {
                        responsive: true,
                        maintainAspectRatio: false,
                        plugins: {
                            legend: { display: false },
                        },
                        scales: {
                            y: {
                                beginAtZero: true,
                                ticks: { precision: 0, color: "#757575", font: { family: "Geist Mono", size: 11 } },
                                grid: { color: "rgba(255, 255, 255, 0.08)" },
                            },
                            x: {
                                ticks: { color: "#E6E6E6", font: { family: "Geist Mono", size: 11 } },
                                grid: { display: false },
                            },
                        },
                    },
                });
            }

            // Render Topic Distribution Chart
            const topicCanvas = document.getElementById("topicDistributionChart");
            const topicEmpty = document.getElementById("topicChartEmpty");
            if (topicCanvas && typeof Chart !== "undefined") {
                if (!data.topic_distribution || data.topic_distribution.length === 0) {
                    topicCanvas.style.display = "none";
                    if (topicEmpty) topicEmpty.style.display = "block";
                } else {
                    topicCanvas.style.display = "block";
                    if (topicEmpty) topicEmpty.style.display = "none";
                    const topTopics = data.topic_distribution.slice(0, 8);

                    if (topicChartInstance) topicChartInstance.destroy();
                    topicChartInstance = new Chart(topicCanvas.getContext("2d"), {
                        type: "bar",
                        data: {
                            labels: topTopics.map((t) => t.topic),
                            datasets: [
                                {
                                    label: "Paragraphs",
                                    data: topTopics.map((t) => t.count),
                                    backgroundColor: "#E6E6E6",
                                    borderRadius: 4,
                                },
                            ],
                        },
                        options: {
                            indexAxis: "y",
                            responsive: true,
                            maintainAspectRatio: false,
                            plugins: {
                                legend: { display: false },
                            },
                            scales: {
                                x: {
                                    beginAtZero: true,
                                    ticks: { precision: 0, color: "#757575", font: { family: "Geist Mono", size: 11 } },
                                    grid: { color: "rgba(255, 255, 255, 0.08)" },
                                },
                                y: {
                                    ticks: { color: "#E6E6E6", font: { family: "Geist", size: 12 } },
                                    grid: { display: false },
                                },
                            },
                        },
                    });
                }
            }
        } catch (err) {
            // Keep UI clean on error
        }
    }

    document.addEventListener("DOMContentLoaded", loadDashboard);
})();
