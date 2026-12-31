# Workshop Hardware Drawers

A lightweight, phone-friendly web app for tracking small hardware drawers across your workshop cabinets on your home network.

- **Stack:** Python (Flask + SQLite + Gunicorn) — no external database or build step required
- **Access:** Simple LAN URL (e.g. `http://your-server-ip:8080`), no login required
- **Mobile-first:** Automatically defaults to a thumb-friendly **List** view grouped by row on small phone screens (`<= 600px`), with a one-tap toggle to the visual **Grid** view

## Features

- **Cabinet & Drawer Numbering:** Each cabinet uses a letter (`A`, `B`, `C`, …) plus rows (top → bottom) and columns (left → right), producing clean drawer codes like `A-1-1`, `A-4-2`, `A-5-1`.
- **Mixed Drawer Sizes:** Built-in starter presets (including *"Small top rows + 3 medium + 1 large bottom"*). Use **Edit Layout** to visually merge drawers right/down, split them back to `1×1`, add/remove rows, or set custom labels.
- **Multiple Items per Drawer:** Track compartments like `Full`, `Front`, `Back`, `Left`, `Right`, `Front-Left`, etc., plus optional searchable tags (e.g. `M3, stainless, drywall`).
- **Fuzzy Search:** Matches typos, partial words, transposed letters, tags, and drawer codes (e.g. `m3 scrw`, `drywl anch`, `wago`, `a11`). Tap any result to jump straight to that drawer.
- **Backups:** Export full JSON backups, export flat CSV spreadsheets, or restore a JSON backup from the **Backup ▾** menu.

## Deploying with Arcane (Docker Compose)

1. Copy this folder to your Docker host (e.g., `/opt/stacks/hardware-drawers`).
2. Open **Arcane** → **Compose / Stacks** and point it to `docker-compose.yml` (or paste its contents alongside the repo directory).
3. Change the host port in `docker-compose.yml` if `8080` is already in use:
   ```yaml
   ports:
     - "8085:8080"
   ```
4. Deploy the stack. Your SQLite database is persisted in the named Docker volume `hardware_drawers_data` at `/data/hardware.db`.
5. Open `http://<server-ip>:8080` from any phone, tablet, or PC on your home network.

> **Tip:** On first launch with an empty database, the app seeds one example Cabinet **A** so you can see the mixed drawer layout and fuzzy search immediately. You can delete it anytime via **Settings → Delete Cabinet**, or set `SKIP_SEED=true` in `docker-compose.yml` before first launch.

## Running Locally (Windows / macOS / Linux)

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Then open `http://localhost:8080` (or `http://<your-pc-ip>:8080` from your phone on the same Wi-Fi).

## Project Structure

- `app.py` — Flask API, SQLite schema, drawer numbering, fuzzy search, JSON/CSV export & restore
- `templates/index.html` — Web UI shell
- `static/style.css` — Responsive dark/light theme styles (desktop grid + phone list/sheet layout)
- `static/app.js` — Interactive grid/list views, layout editor, fuzzy search, item CRUD
- `Dockerfile` & `docker-compose.yml` — Ready for Arcane deployment
- `.gitignore` & `.dockerignore` — Exclude local databases (`*.db`, `data/`), `.venv/`, `__pycache__/`, and `.env`
- `RUNBOOK.md` — Repeatable GitHub + Arcane deployment, update, and troubleshooting runbook

## Source Control & Backups (Git / GitHub)

This project is linked to the public GitHub repository:

- **Repository:** https://github.com/bfish2/hardware-drawers
- **Branch:** `main` (tracking `origin/main`)
- **Arcane Stack Folder:** `/opt/docker/Hardware-Drawers` on `192.168.86.124`
- **Host Port:** `8085` (`8085:8080` in `docker-compose.yml`, since `8080` is used by `searxng`)

### Local PC → GitHub

```powershell
git add .
git commit -m "Describe your change"
git push
```

### Pull & Rebuild on Docker Host

```powershell
ssh root@192.168.86.124 "cd /opt/docker/Hardware-Drawers && git pull && docker compose up -d --build"
```

Then hard-refresh your browser (`Ctrl + F5`).

> **Note:** Arcane's **Redeploy** button does **not** run `git pull` or pass `--build` for locally built (`build: .`) stacks, so use the SSH command above to update. See [RUNBOOK.md](RUNBOOK.md) for the full reusable setup and troubleshooting guide.
>
> Local databases (`*.db`, `data/`) and `.env` files are excluded by `.gitignore`. Use the in-app **Backup ▾** menu to export JSON/CSV backups of your drawer contents.
