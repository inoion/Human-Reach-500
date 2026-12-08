# HumanReach 500

**How easy is it to reach a real human on the support website of a big US brand?**

HumanReach 500 visited the public support pages of 500 large US consumer brands and recorded what any visitor can see without signing in:

- 📞 **Phone numbers** for customer support
- 💬 **Live chat** widgets and what they show when opened
- 🙋 **A way to reach a human**, such as "talk to an agent"
- 🤖 **AI assistants**, and whether they say they are automated

Each brand gets a **HumanReach score** from 0 to 100.

> Data collected 7–8 December 2026. Websites change, so results describe what was visible then.
> This is independent research. The companies named did not take part in it or endorse it.

---

## The results

The full dataset is one CSV file with one row per brand:

**➡ [`docs/public/humanreach500_public.csv`](docs/public/humanreach500_public.csv)**

| Status | Brands | What it means |
|---|---:|---|
| Completed | 213 | Everything was checked. |
| Partial | 156 | Most things were checked; something (often the chat widget) could not be. |
| Blocked | 113 | A CAPTCHA, robots.txt rule or login page stopped the check. |
| Failed | 14 | The website could not be loaded. |
| Skipped | 4 | The website was unreachable before the study began. |

**Blocked or failed does not mean a brand has no human support.** It only means we could not check.

---

## How the score works

| Part | Points | What earns points |
|---|---:|---|
| Phone | 30 | A customer-support phone number that is easy to find |
| Human option | 35 | A clear way to reach a person, ideally inside the chat |
| Chat | 20 | A chat widget that opens without signing in |
| Transparency | 15 | An easy-to-find contact page, more than one way to get in touch, and AI that says it is AI |

**Missing information is never counted as zero.** If something could not be checked, it is left out, and the score shows how many points could be checked. For example, "45 of 65" means 45 points out of the 65 that could be checked. These scores are marked **provisional**.

The score is a research measure. It is not a ranking, a rating of service quality, or a legal judgement.

### What the study did not do
- It did not sign in, fill in forms, send chat messages or make calls.
- It never bypassed CAPTCHAs, robots.txt rules or logins.
- It checked at most 10 pages per brand and only the first screen of each chat widget, so some options may have been missed.

---

## CSV columns

| Column | Meaning |
|---|---|
| `brand`, `industry_group`, `website` | The brand |
| `research_status` | completed, partial, blocked, failed or skipped |
| `score_v2` | The HumanReach score |
| `assessable_points` | How many of the 100 points could be checked |
| `provisional` | `Yes` if some parts could not be checked |
| `score_phone_of_30`, `score_human_of_35`, `score_chat_of_20`, `score_disclosure_of_15` | Points for each part (blank = not checked) |
| `phone_number`, `phone_classification` | The main support number and what kind of line it is |
| `chat_detected`, `chat_provider`, `chat_status` | Chat widget findings |
| `ai_assistant`, `human_option_status` | AI and human-agent findings |
| `access_limitations`, `missing_evidence` | What stopped or limited the check |
| `phone_source_url`, `evidence_source_urls` | The pages the findings came from |
| `study_phase` | 1 = first 10 brands, 2 = the expansion to 500 |

Empty cells mean "unknown", not zero. E-mail addresses are hidden.

---

## Run it yourself

The project has two parts:
- a **Python backend** that crawls websites and serves an API;
- a **Next.js dashboard** for browsing the results.

**You need:** Docker, Python 3.12 and Node.js 20 or newer.

> A fresh copy starts with an **empty database**. To collect new results you need a [ScrapeOps](https://scrapeops.io) API key, and crawling **costs credits**. To just look at the results, open the CSV above.

### 1. Settings
```bash
cp .env.example .env
```
Open `.env` and set:
- `POSTGRES_PASSWORD`: **required**; any long random text. You can create one with
  `python -c "import secrets; print(secrets.token_urlsafe(32))"`
- `SCRAPEOPS_API_KEY`: only if you want to crawl.

Never commit your `.env` file.

### 2. Database
```bash
docker compose up -d
```

### 3. Backend
```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium
python -m scripts.init_db
uvicorn app.main:app --port 8000
```

### 4. Dashboard
In a second terminal:
```bash
cd frontend
cp .env.example .env.local
npm install
npm run build
npm run start
```
Open http://localhost:3000.

### 5. Crawl (optional, costs credits)
```bash
cd backend
python -m scripts.run_crawl --brands "Target"      # one brand
python -m scripts.run_research_batch --next         # next batch from the 500-brand list
```
Credit limits are set in `.env` (`MAX_CREDITS_PER_BRAND`, `MAX_CREDITS_PER_BATCH`).

### Tests
```bash
cd backend && python -m pytest       # needs the database; spends no credits
cd frontend && npm run lint && npm run build
```
Some tests check the finished 500-brand data, so they only pass against the original research database.

---

## Hosting it publicly (optional)

To host the dashboard publicly, use the **read-only public mode**. It allows only viewing: nothing can be changed and nothing can be crawled.

| Where | Setting |
|---|---|
| Backend | `PUBLIC_READ_ONLY=true` |
| Backend | `PUBLIC_FRONTEND_ORIGIN=https://your-dashboard-address` |
| Backend | Do **not** set `SCRAPEOPS_API_KEY` |
| Dashboard | `NEXT_PUBLIC_PUBLIC_MODE=true` |
| Dashboard | `NEXT_PUBLIC_API_URL=https://your-api-address` |

Use HTTPS and keep the database on a private network.

---

## Project structure

```
backend/          Python API and crawler (FastAPI, PostgreSQL)
  app/            application code (scoring is in app/analysis/)
  scripts/        command-line tools (crawl, export, setup)
  tests/          automated tests
frontend/         Dashboard (Next.js)
docs/public/      The public dataset (CSV)
```

---

## License

- **Code:** MIT. See [`LICENSE`](LICENSE).
- **Dataset:** CC BY 4.0. See [`LICENSE-DATA`](LICENSE-DATA). You may reuse it freely if you credit
  *"HumanReach 500 (snapshot 8 December 2026)"*.

Brand names and trademarks belong to their owners.
