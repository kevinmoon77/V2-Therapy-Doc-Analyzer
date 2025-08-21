# V2-Therapy-Doc-Analyzer

V2 Therapy Doc Analyzer combines a FastAPI backend for encrypted clinical text analysis with a PyQt6 desktop UI for uploading PDFs, chatting with an AI service, and viewing results.

## Setup

1. Create and activate a virtual environment
   - Python 3.10+ recommended
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

## Backend (FastAPI)

Environment variables (optional):
- `PASSWORD_FILE` (default: `password.txt`)
- `AES_KEY_FILE` (default: `aes_key.bin`)
- `THRESHOLD` (default: `0.5`)
- `APOLLO_URL` (default: `http://localhost:8001/api/chat`)
- `HOST` (default: `0.0.0.0`), `PORT` (default: `8000`), `RELOAD` (set `1` for dev reload)

Run the server:
```bash
python /workspace/main.py
# or with uvicorn explicitly
uvicorn main:app --host 0.0.0.0 --port 8000
```

Default credentials:
- username: `admin`
- password: stored in `password.txt` (created with default `a` on first run)

Health endpoint returns the AES key needed by the GUI at `/health`.

## GUI (PyQt6)

Environment variables (optional):
- `API_BASE_URL` (default: `http://localhost:8000`)
- `HTTP_TIMEOUT` (seconds, default: `60`)

Run the desktop app:
```bash
python /workspace/app.py
```

Features:
- Drag-and-drop or select PDFs to analyze
- OCR fallback using Tesseract for image-only PDFs
- Background extraction and analysis with progress and cancel support
- AI chat via backend `/chat` proxy
- Save analysis transcript to a text file

Notes:
- If Tesseract is not installed, OCR is skipped with a warning; native text is still extracted.
- For best OCR results, install Tesseract on your system (`apt-get install tesseract-ocr`).
