# BudgetBuddy – Budget Speech Assistant

BudgetBuddy is a responsive, evidence-grounded financial research web application that answers questions about India's Union Budget speeches (**2022–23 to 2026–27**) exclusively using official uploaded Budget Speech PDFs.

## Key Capabilities

- **PDF Document Processing (PyMuPDF)**: Extracts text page-by-page, preserves original paragraph numbering (and handles unnumbered PDFs gracefully), detects duplicate uploads via SHA-256 hash/year/filename, and stores structured artifacts.
- **SQLite Persistence**: Stores uploaded speeches, indexed paragraphs, query history, and exact source quotations across four normalized tables (`budget_speeches`, `budget_paragraphs`, `query_history`, `answer_sources`).
- **Semantic + Hybrid Search (Sentence Transformers + FAISS)**: Indexes all speech paragraphs using `all-MiniLM-L6-v2` and FAISS `IndexFlatIP`, combined with keyword and exact financial-figure matching.
- **Strict Evidence Verification**:
  - Never invents financial figures or calculates totals/growth rates independently.
  - Never mixes figures from different financial years.
  - Returns `"Not mentioned in the budget speeches."` when supporting evidence is absent.
  - Flags conflicting/multiple mentions and year-filter mismatches transparently.
- **7 Complete Web Pages**: Overview (`/`), Research Dashboard (`/dashboard`), AI Chat Assistant (`/chat`), Budget Explorer (`/explorer`), Document Management (`/documents`), Chat History (`/history`), and About Project (`/about`).

## Project Structure

```text
BudgetBuddy/
├── app.py
├── config.py
├── requirements.txt
├── README.md
├── .env.example
├── dataset/
│   ├── raw_pdfs/
│   ├── processed/
│   └── embeddings/
├── backend/
│   ├── __init__.py
│   ├── answer_generator.py
│   ├── database.py
│   ├── paragraph_extractor.py
│   ├── pdf_processor.py
│   ├── search_engine.py
│   └── verification.py
├── frontend/
│   ├── templates/
│   │   ├── about.html
│   │   ├── base.html
│   │   ├── chat.html
│   │   ├── dashboard.html
│   │   ├── documents.html
│   │   ├── explorer.html
│   │   ├── history.html
│   │   └── index.html
│   └── static/
│       ├── css/style.css
│       ├── js/
│       │   ├── app.js
│       │   ├── chat.js
│       │   └── dashboard.js
│       └── images/
├── instance/
│   └── budgetbuddy.db
└── tests/
    └── test_budgetbuddy.py
```

## Local Installation & Execution

1. **Navigate to the project directory**:
   ```bash
   cd BudgetBuddy
   ```

2. **Install Python dependencies** (Python 3.10+ recommended):
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure environment variables (optional)**:
   ```bash
   copy .env.example .env
   ```
   By default (`LLM_PROVIDER=none`), BudgetBuddy runs 100% locally with deterministic evidence-grounded formatting and requires no external API keys.

4. **Run the application**:
   ```bash
   python app.py
   ```
   Open `http://127.0.0.1:5000` in your browser.

5. **Upload Official Union Budget PDFs**:
   Go to **Document Management** (`/documents`) and upload the official Union Budget Speech PDFs for `2022-23` through `2026-27` (downloaded from `https://www.indiabudget.gov.in`).

## Sample Questions for Testing

- *How much was allocated for railways in 2025-26?*
- *What was the fiscal deficit target in 2024-25?*
- *What did the government mention about education in 2023-24?*
- *What were the major announcements regarding agriculture?*
- *In which paragraph was a particular financial figure mentioned?*

## Running Automated Tests

```bash
pytest -v
```
