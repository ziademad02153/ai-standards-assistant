<p align="center">
  <img src="docs/screens/landing.png" alt="RAGURA: answers on engineering standards, traced to the clause" width="100%">
</p>

# RAGURA

**A standards verification assistant by PhotonX.** Ask a question about an engineering standard in Arabic or English and get the answer in plain language, with the exact clauses it comes from and the original page one click away.

RAGURA is a retrieval-augmented generation (RAG) platform for test and compliance engineers. It turns the PDFs of the standards a company works to (IEC, EN and their national adoptions) into a library of numbered clauses, finds the clauses that answer a question, lets a language model write the answer from those clauses only, and checks the result before showing it. The models run on your own [Ollama](https://ollama.com) server. No cloud service is involved.

[What it does](#what-it-does) · [How it works](#how-it-works) · [Getting started](#getting-started) · [Settings](#settings) · [Project structure](#project-structure) · [API](#api) · [Good to know](#good-to-know)

<p align="center">
  <img src="docs/screens/answer.png" alt="An answer with the clause it was taken from" width="100%">
  <br><sub>An answer with the clause it was taken from (example document).</sub>
</p>

## What it does

- **Every answer is traced to its clauses.** The clause numbers stand in the text and under the answer. One click opens the page of the original PDF.
- **Every answer is checked.** Its values and clause numbers are compared with the clauses it was written from. What does not match goes back for correction before the answer is shown. If the standards say nothing about a question, the answer says so.
- **Only the right standards are searched.** Country, category, product and test type decide which standards answer. The general part of a standard and the particular part for the product (for example 60335-1 and 60335-2-24) are read together.
- **Scanned standards work too.** Pages without text are read by an OCR model and compared with a second reader. Tables are checked against the printed page, and pages that could not be read are listed.
- **Figures and tables come with the answer.** They are cut out of the page of the standard itself, not drawn by a model, and are shown under the answers that use them.
- **Answers leave as reports.** A chat becomes a PDF report or an Excel sheet with the questions, the answers and their clauses.
- **Nothing is lost.** Answers are prepared in the background, so the page can be closed. If the Ollama server is away, the question waits and goes on by itself when the server is back.

<p align="center">
  <img src="docs/screens/dashboard.png" alt="The dashboard: choose country, category, product and test type, then start a chat" width="100%">
  <br><sub>The dashboard: choose the scope, then start a chat.</sub>
</p>

## How it works

![Overall flow, from the first account to a verified answer](docs/flow/1-overall-flow.png)

The details are drawn on four more sheets. Click a title to open one.

<details>
<summary><b>Sheet 2: Access and setup</b> (sign-in, accounts, lists and commands)</summary>
<br>

![Access and setup](docs/flow/2-access-and-setup.png)

</details>

<details>
<summary><b>Sheet 3: Standard onboarding</b> (from a PDF file to numbered clauses)</summary>
<br>

![Standard onboarding](docs/flow/3-standard-onboarding.png)

</details>

<details>
<summary><b>Sheet 4: Question to verified answer</b> (ask, answer, verify)</summary>
<br>

![Question to verified answer](docs/flow/4-question-to-answer.png)

</details>

<details>
<summary><b>Sheet 5: After the answer</b> (history, reports and feedback)</summary>
<br>

![After the answer](docs/flow/5-after-the-answer.png)

</details>

### Architecture

The browser talks to the server over HTTP. The server keeps its data in two local databases and asks the Ollama server for everything a model has to do.

| Part | Built with | What it does |
| :--- | :--- | :--- |
| Interface | React, Vite | All pages, and the PDF report through the print function of the browser |
| Server | Python, FastAPI | Accounts, files, chats, and the answers prepared in the background |
| PDF reading | PyMuPDF, `deepseek-ocr`, the reader built into Windows | Text, tables, formulas and figures of digital and scanned pages |
| Clause index | ChromaDB with `bge-m3`, BM25 | Search by meaning and by words |
| Answers | `qwen3.5:35b-a3b` | Written from the clauses that were found, then checked |
| Database | SQLite | Accounts, files, chats and feedback |

**From a PDF to clauses**

1. If the file is bilingual, only its English part is read.
2. Pages with text are read directly (`pymupdf4llm`, with `PyMuPDF` as fallback). Scanned pages go to the OCR model (`deepseek-ocr`), one page at a time. On Windows they are also read by the reader built into the system, which finds the lines the model left out. Every page is read once and kept.
3. The text is split at the clause numbers of the standard, and references from one clause to another are recorded.
4. Every clause is embedded with `bge-m3` and stored in ChromaDB. The new version of a file replaces the old one only when it is complete.
5. Figures and tables are cut out of the pages in the background.

**From a question to an answer**

1. The question is rewritten into search queries, using the earlier questions of the chat.
2. Two searches run side by side: by meaning (embeddings, which also match an Arabic question with an English clause) and by words (BM25). Their results are combined.
3. Clauses that the best hits refer to are added. The most relevant clauses (about 16) go to the chat model, within 65 % of its context window.
4. The model writes the answer from these clauses only, in the language of the question.
5. The values and clause numbers of the answer are compared with the clauses. An answer that falls below 95 of 100 points is corrected and checked again.

## Getting started

### 1. What you need

| Software | Requirement |
| :--- | :--- |
| Python | 3.10 or newer (developed with 3.13) |
| Node.js | 22.12 or newer, to build the interface |
| Ollama | A server the machine can reach, with the three models below |
| C++ runtime | The newest [Visual C++ Redistributable](https://aka.ms/vc14/vc_redist.x64.exe) of Microsoft (x64). RAGURA says so at the start when it is missing or older than 14.40 |
| Windows | Developed and used on Windows. `run.bat` and the second page reader are for Windows only |

On the Ollama server:

```bash
ollama pull qwen3.5:35b-a3b    # writes the answers
ollama pull bge-m3             # finds clauses by meaning
ollama pull deepseek-ocr       # reads scanned pages
```

### 2. Install

```powershell
git clone https://github.com/ziademad02153/ai-standards-assistant.git
cd ai-standards-assistant
python -m pip install -r requirements.txt
npm install
```

### 3. Set the address of the Ollama server

Skip this step if Ollama runs on the same machine. Otherwise copy the list of settings:

```powershell
Copy-Item .env.example .env
```

Then open `.env`, remove the `#` in front of this line and enter the address:

```ini
PHOTONX_OLLAMA_HOST=http://localhost:11434
```

### 4. Start

```powershell
.\run.bat
```

Open `http://localhost:8900`. The first start builds the interface, which takes a moment. To do the same by hand, run `npm run build` once and then `python -m uvicorn backend.main:app --host 0.0.0.0 --port 8900`.

### 5. Sign in and load the first standard

1. The first start creates one super admin, `admin`, with a random password. It is kept in `data/first-admin-password.txt`. Sign in with it and change it on the **Users** page; the file is then deleted.
2. On the **Users** page, create an account for an admin and one for a user.
3. As the admin, fill the lists on the **Settings** page (country, category, sub category, test type). Then open **Standards Library**, choose the scope, upload the PDF and press **Index documents**.
4. As the user, choose the same scope on the **Dashboard**, press **Start Chat** and ask.

| Role | Pages |
| :--- | :--- |
| Super admin | Users: accounts, passwords, roles and rights |
| Admin | Standards Library, Settings, Commands (ready questions), Feedback |
| User | Dashboard, chats, History, Feedback |

### Development

```powershell
npm run dev
```

This starts the server and the interface together, and changes show at once at `http://localhost:5173`. After a change to the interface, run `npm run build` before using `run.bat` again.

### On a server

`run.bat` is for starting by hand: the site runs as long as its window is open. On a server, let the Task Scheduler start `run-server.bat` with Windows instead. It needs no window, starts the site again if it ends by itself or no longer answers, and writes what the site says to `data/logs/ragura-<year>-<month>.log`, every line with date and time.

`stop-server.bat` ends it, for example before an update or a backup. Keep `data/`, `uploads/` and `.env` when you replace the program files: they hold the accounts, chats, standards and settings.

### Troubleshooting

| What you see | What to do |
| :--- | :--- |
| "Waiting for the AI server" in a chat | The Ollama server does not answer, or a model is missing: the text below the title names it. Check the address in `.env`, start `run.bat` again after a change, and check with `ollama list` on the server that the three models are there. The question is sent again every 15 seconds for up to one hour |
| "Not on the AI server" at the bottom left | A model of the settings is not installed. Run `ollama pull <name>` on the Ollama server |
| "RAGURA is already running on this computer" | The index can be open in one program only. Use the window that is already open, or close it first |
| Port 8900 is taken by another program | Start with a different port, for example `.\run.bat 9000` |
| The first answer after a break takes longer | The Ollama server loads its models again when they have not been used for a few minutes |
| A standard is not offered on the Dashboard | It appears after it has been indexed, under the country, category, sub category and test type it was uploaded with |

## Settings

All settings are optional. Set them in the file `.env` or as environment variables; the environment comes first.

| Name | Default | Meaning |
| :--- | :--- | :--- |
| `PHOTONX_OLLAMA_HOST` | `http://localhost:11434` | Address of the Ollama server |
| `PHOTONX_CHAT_MODEL` | `qwen3.5:35b-a3b` | Model that writes the answers |
| `PHOTONX_EMBED_MODEL` | `bge-m3:latest` | Model for the search by meaning. After a change, index all files again |
| `PHOTONX_OCR_MODEL` | `deepseek-ocr:latest` | Model that reads scanned pages |
| `PHOTONX_NUM_CTX` | `32768` | Context window of the chat model, in tokens |
| `PHOTONX_MAX_CONTEXT_CLAUSES` | `16` | Clauses given to the model for one answer; those that belong together may add a few |
| `PHOTONX_HTTP_TIMEOUT` | `300` | Longest wait for one reply of the Ollama server, in seconds |
| `PHOTONX_QA_ENABLED` | `1` | Check of every answer (`1` on, `0` off) |
| `PHOTONX_QA_REVISE` | `1` | Correction of what the check found wrong (`1` on, `0` off) |
| `PHOTONX_ADMIN_PASSWORD` | random | Password of the first super admin, read on the first start only |
| `PHOTONX_TOKEN_TTL_HOURS` | `72` | How long a sign-in lasts, in hours |
| `PHOTONX_MAX_UPLOAD_MB` | `200` | Largest PDF that can be uploaded, in MB |
| `PHOTONX_API_DOCS` | `0` | Interactive API documentation at `/docs` (`1` on, `0` off) |

## Project structure

```text
ai-standards-assistant/
├── backend/                 # Python server (FastAPI)
│   ├── main.py              # Routes: sign-in, accounts, files, chats, feedback
│   ├── config.py            # Settings, model names and search parameters
│   ├── rag.py               # Splitting into clauses, search, prompts
│   ├── qa.py                # Check and correction of the answers
│   ├── jobs.py              # Answers prepared in the background, step by step
│   ├── pdf_extract.py       # PDF pages as text, by direct reading or OCR
│   ├── table_grid.py        # Tables of scanned pages, with merged or empty cells
│   ├── table_text.py        # Tables of PDFs with real text
│   ├── formula_text.py      # Fractions and root signs of PDFs with real text
│   ├── plain_math.py        # Formulas as readable text for the Excel export
│   ├── lost_lines.py        # Lines the first OCR reader left out
│   ├── winocr.ps1           # Second page reader, built into Windows
│   ├── figures.py           # Figures and tables cut out of the pages
│   ├── validate.py          # Compares the index of a file with its PDF
│   ├── memory.py            # Correction rules given to the model with a question
│   ├── vector_store.py      # ChromaDB: vectors and keyword search
│   ├── ollama_client.py     # Connection to the Ollama server
│   ├── database.py          # SQLite: accounts, files, chats
│   ├── auth.py              # Passwords and sign-in tokens
│   └── server.py            # Keeps the site running on a server and writes its log
├── frontend/                # React interface (Vite)
│   ├── src/pages/           # One file per page
│   ├── src/components/      # Shared parts: icons, dialogs, clause sources, figures
│   ├── src/lib/             # API calls, text and formula display, PDF and Excel export
│   └── src/style.css        # Design of the whole interface
├── docs/                    # Flow drawings and screenshots
├── eval/                    # Fixed questions and the script that measures the answers
├── .env.example             # All settings, ready to copy to .env
├── requirements.txt         # Python packages
├── package.json             # Interface packages and the commands dev and build
├── run.bat                  # Start by hand, in a window
├── run-server.bat           # Start on a server, for the Task Scheduler
└── stop-server.bat          # End what run-server.bat started
```

The folders `data/` (database, index, pages read, figures, logs) and `uploads/` (the PDFs) are created on the first start.

## API

The interface uses a JSON API that other programs can use as well. Sign in first and send the token as `Authorization: Bearer <token>`. The full list is at `/docs` when `PHOTONX_API_DOCS=1` is set.

| Method | Address | What it does |
| :--- | :--- | :--- |
| `POST` | `/api/auth/login` | Sign in and receive the token |
| `POST` | `/api/files/upload` | Upload PDFs with their scope (admin with the right to add) |
| `POST` | `/api/files/{id}/ingest` | Read and index an uploaded PDF (admin with the right to add) |
| `GET` | `/api/files` | List the files of the library |
| `GET` | `/api/scopes/available` | The choices that lead to an indexed standard |
| `POST` | `/api/chats` | Start a chat for a scope |
| `POST` | `/api/chats/{id}/ask` | Ask a question; the answer is prepared as a job |
| `GET` | `/api/jobs/{id}` | Follow the job and its steps |
| `GET` | `/api/chats/{id}` | Questions, answers and their clauses |
| `GET` | `/api/chats/{id}/export.xlsx` | The chat as an Excel sheet |
| `GET` | `/api/documents/{doc}/page/{page}` | A page of the original PDF as a picture |
| `GET` | `/api/documents/{doc}/figures/{name}` | A figure or table as a picture |

## Measuring the quality

`eval/` holds 30 fixed questions on IEC 60335-1, in Arabic and English, with the clauses and values a right answer must contain. With that standard indexed and the site stopped (the index can be open in one program only):

```powershell
python eval/run_eval.py --retrieval-only
```

This measures the search alone. Without the option, the answers are written and checked too.

## Good to know

- **The standards are not part of this repository.** They are protected by copyright. Load your own licensed copies.
- **Everything stays on your machine.** `data/`, `uploads/` and `.env` are never uploaded with the code. Copy the first two to keep a backup.
- **An answer is a help, not a certificate.** Verify each requirement against the cited clause before use.
