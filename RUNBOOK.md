# Deployment & GitHub Workflow Runbook

This runbook documents the repeatable workflow used for **Workshop Hardware Drawers** (`bfish2/hardware-drawers`) on `192.168.86.124` with **Arcane** and **Docker Compose**. Use it as a template when migrating other projects to GitHub-backed deployments.

## 1. Current Setup Summary

| Item | Value |
| --- | --- |
| **GitHub Repo** | https://github.com/bfish2/hardware-drawers (public, branch `main`) |
| **Local PC Path** | `C:\Users\betro\OneDrive\Documents\Technical\Antigravity_Projects\Hardware_Drawers_Contents` |
| **Docker Host** | `root@192.168.86.124` |
| **Arcane Stack Folder** | `/opt/docker/Hardware-Drawers` |
| **Host Port** | `8085` → container `8080` (`8080` is used by `searxng`) |
| **Database Volume** | `hardware-drawers_hardware_drawers_data` (mounted at `/data`) |

## 2. Routine Updates (After Pushing Changes to GitHub)

Run this single command from PowerShell:

```powershell
ssh root@192.168.86.124 "cd /opt/docker/Hardware-Drawers && git pull && docker compose up -d --build"
```

Then hard-refresh your browser (`Ctrl + F5` on desktop).

### Important Arcane Gotcha
- **Do not rely on Arcane's *Redeploy* button alone** for locally built (`build: .`) stacks.
- Arcane's **Redeploy** dialog (*"Pull latest images for this redeploy"*) only pulls prebuilt images from a registry (Docker Hub / GHCR) and does **not** run `git pull` or pass `--build`.
- Running `git pull && docker compose up -d --build` over SSH both fetches the latest code and rebuilds the container image.

## 3. One-Time Setup on the Docker Host (For New / Existing Arcane Projects)

Because Arcane runs inside a container that mounts `/opt/docker` (and **not** `/opt/stacks`), always keep the Git repo directly inside `/opt/docker/<StackFolder>`.

1. Create the GitHub repository (if public, no deploy key is needed; if private, create a read-only SSH deploy key in GitHub under **Settings → Deploy keys**).
2. Make sure the project includes a `.gitignore` excluding local databases (`*.db`, `data/`), `.venv/`, `__pycache__/`, and `.env`.
3. Push the project from your local PC to GitHub (`main` branch).
4. Initialize Git inside the Arcane stack folder on the Docker host (leaves Arcane's `compose.yaml` untouched):
   ```powershell
   ssh root@192.168.86.124 "cd /opt/docker/Hardware-Drawers && git init -b main && git remote add origin https://github.com/bfish2/hardware-drawers.git && git fetch origin && git checkout -B main origin/main"
   ```
5. Ensure Arcane's `compose.yaml` uses:
   - `build: .` (never an external path like `/opt/stacks/...` that Arcane can't see)
   - An explicit non-conflicting host port (check existing ports first)
   - Named/external volumes marked `external: true` with the exact existing volume name so Arcane never creates a blank second database volume:
     ```yaml
     volumes:
       hardware_drawers_data:
         external: true
         name: hardware-drawers_hardware_drawers_data
     ```
6. Build and start the stack:
   ```powershell
   ssh root@192.168.86.124 "cd /opt/docker/Hardware-Drawers && docker compose up -d --build"
   ```

When adapting steps 4–6 to another project, replace the folder name (`/opt/docker/Hardware-Drawers`), repository URL, port, and volume name with that project's values.

## 4. Quick Troubleshooting

| Symptom | Likely Cause | Check / Fix |
| --- | --- | --- |
| **502 Bad Gateway** | Container stopped or port collision | `ssh root@192.168.86.124 "docker ps -a --filter name=hardware-drawers && docker logs --tail 40 hardware-drawers"` |
| **Port already allocated** | Another container owns the host port (e.g., `searxng` on `8080`) | `ssh root@192.168.86.124 "docker ps --format '{{.Names}}\t{{.Ports}}'"` and change host port in `compose.yaml` |
| **UI changes didn't show up** | Reused old image or browser cache | Run `git pull && docker compose up -d --build`, then hard-refresh (`Ctrl + F5`) |
| **Build context not found in Arcane** | `build:` points outside `/opt/docker` | Move/clone the repo into `/opt/docker/<StackFolder>` and set `build: .` |
| **App looks empty / reset** | Wrong Docker volume attached | `ssh root@192.168.86.124 "docker volume ls"` and verify `external: true` points to the original volume |

## 5. Useful Checks

Verify code inside the running container:

```powershell
ssh root@192.168.86.124 "cd /opt/docker/Hardware-Drawers && git log -n 3 --oneline && docker compose ps"
```

Verify available ports on the Docker host before setting up a new project:

```powershell
ssh root@192.168.86.124 "docker ps --format '{{.Names}}\t{{.Ports}}'"
```
