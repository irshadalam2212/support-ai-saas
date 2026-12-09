# Deploying SupportAI: Netlify + AWS EC2 (t3.micro)

```
Browser ─► Netlify (React)
   │
   └─HTTPS─► api.<your-domain> ─► EC2 t3.micro (Ubuntu 24.04, Elastic IP)
                                   └─ Docker Compose
                                      ├─ caddy   reverse proxy, automatic HTTPS (ports 80, 443)
                                      ├─ api     FastAPI (private network only)
                                      ├─ worker  Celery, processes uploaded documents
                                      └─ redis   job queue (private network only)
Supabase (Postgres, Auth, Storage) stays managed and is reached over the internet.
```

Everything in the repo that makes this work:

| File | What it does |
|---|---|
| `server/Dockerfile` | One image for the API and the worker. |
| `deploy/docker-compose.prod.yml` | The four services, with memory limits sized for 1 GB. |
| `deploy/Caddyfile` | HTTPS and the reverse proxy. |
| `deploy/bootstrap.sh` | One-time server setup: Docker, swap, firewall, SSH hardening, updates. |
| `deploy/deploy.sh` | Pull, migrate, restart, health check, roll back on failure. |
| `deploy/env.production.example` | The server's `.env`, with no real values. |
| `.github/workflows/ci.yml` | Tests on every push and pull request. |
| `.github/workflows/deploy.yml` | On `main`: test, build the image, deploy. |

**Secrets rule:** real values live only in `/opt/supportai/.env` on the server and in GitHub's
secrets page. Never paste them into chat, commits, or issues.

---

## Part 0. Before you start

- [ ] An AWS account. Set a **budget alert** first: Billing and Cost Management > Budgets > create a
      monthly cost budget of $5 with an email alert. Check Billing > Free Tier to see which free plan you have.
- [ ] A **production Supabase project** (do not reuse the one you develop against). Apply the migrations and
      create the restricted login, as in `server/README.md` (Database migrations, Restricted database role).
- [ ] A **domain** for the API. Free option: [duckdns.org](https://www.duckdns.org), for example
      `supportai-api.duckdns.org`. HTTPS needs a real name, because a page on Netlify cannot call a plain-HTTP API.
- [ ] A **paid Gemini key** if real customer data will go through it. The free tier may use submitted data
      to improve Google's products.
- [ ] The code is on GitHub and `main` is pushed.

## Part 1. Create the server (AWS console)

1. **Region:** pick one close to your Supabase project (top right of the console).
2. **EC2 > Launch instance**
   - Name: `supportai-api`
   - Image: **Ubuntu Server 24.04 LTS**, 64-bit (x86)
   - Type: **t3.micro** (marked free-tier eligible)
   - Key pair: create `supportai-admin` (ed25519), download the `.pem`, keep it safe. This is *your* key for
     logging in by hand.
   - Network: create a **security group** `supportai-api` with these inbound rules only:

     | Port | Source | Why |
     |---|---|---|
     | 22 (SSH) | **My IP** | Your admin access. Not "anywhere". |
     | 80 (HTTP) | Anywhere | Certificate issuing and redirect to HTTPS. |
     | 443 (HTTPS) | Anywhere | The API. |

   - Storage: **20 GB gp3** (the free allowance is 30 GB).
3. **Elastic IP:** EC2 > Elastic IPs > Allocate > Associate with the instance. Without it the address
   changes whenever the instance stops. Note the address.
4. **DNS:** point your domain's A record (DuckDNS: the "current ip" box) at the Elastic IP.
   Check with `nslookup api.example.com`.

## Part 2. Prepare the server

1. Make a **deploy key** on your own computer. It is a different key from the one above, used only by GitHub:

   ```bash
   ssh-keygen -t ed25519 -f supportai-deploy -C "github-actions-deploy" -N ""
   ```

   `supportai-deploy.pub` is public. `supportai-deploy` (no extension) is private and goes only into GitHub.
2. Log in as the default user and run the setup script:

   ```bash
   ssh -i supportai-admin.pem ubuntu@<elastic-ip>
   ```

   Then on the server, with the repository's `deploy/bootstrap.sh` copied over
   (`scp -i supportai-admin.pem deploy/bootstrap.sh ubuntu@<elastic-ip>:`):

   ```bash
   sudo bash bootstrap.sh "$(cat supportai-deploy.pub)"   # paste the public key's text
   ```

   It installs Docker, creates a 2 GB swap file (a 1 GB machine needs it), sets log rotation, creates the
   `deploy` user, disables SSH passwords and root login, turns on the firewall, fail2ban and automatic
   security updates.
3. Create the server's `.env`, still logged in as `ubuntu`:

   ```bash
   sudo -u deploy install -m 600 /dev/null /opt/supportai/.env
   sudo -u deploy nano /opt/supportai/.env      # paste deploy/env.production.example, fill in the values
   ```

   Keep the single quotes. `CORS_ORIGINS` must be a JSON list. Use your Netlify address (you can come back
   and change it after Part 4).

## Part 3. GitHub: secrets and the first deploy

In the repo: **Settings > Environments > New environment** `production` (optionally add yourself as a
required reviewer so each deploy needs a click). Then **Settings > Secrets and variables > Actions** and add
these as **secrets**:

| Name | Value |
|---|---|
| `EC2_HOST` | The Elastic IP. |
| `EC2_USER` | `deploy` |
| `EC2_SSH_KEY` | The whole text of the private file `supportai-deploy`. |
| `EC2_HOST_KEY` | The server's host key. Get it with `ssh-keyscan -t ed25519 <elastic-ip>` and paste only the part after the IP (starts with `ssh-ed25519`). Compare it with the fingerprint on the server (`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`) once. |

Then merge to `main` and push, or run the workflow by hand (Actions > Deploy API > Run workflow). It will:

1. run the tests (the same as CI);
2. build the image and push it to GitHub Container Registry as `ghcr.io/<owner>/<repo>-api`;
3. copy the files in `deploy/` to the server;
4. run `deploy.sh`: pull, migrate, start, check `https://<domain>/api/v1/health`, roll back if it fails.

First time only: Caddy needs a minute to get the certificate. If the health check times out, look at
`docker compose logs caddy` on the server (see Part 6) and confirm DNS and ports 80 and 443.

## Part 4. Connect the frontend

1. Netlify: import the repo, base directory `client` (the `netlify.toml` there does the rest). Set
   `VITE_FASTAPI_BASE_URL=https://<api-domain>`, `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY`
   to the **production** values. Deploy.
2. Put the Netlify address into the server's `.env` (`CORS_ORIGINS`, `FRONTEND_BASE_URL`) and restart:
   `cd /opt/supportai && docker compose --env-file .env --env-file release.env -f docker-compose.prod.yml up -d`.
3. Supabase > Authentication > URL configuration: set the Site URL to the Netlify address and add it to the
   redirect URLs.

## Part 5. Smoke test

- `curl https://<api-domain>/api/v1/health` returns `{"status":"ok",...}`.
- `https://<api-domain>/docs` returns 404 (the interactive docs are off in production).
- Sign up on the Netlify site, create a workspace, upload a small PDF: its status should go from
  PROCESSING to READY (that proves the worker and Redis work), then ask the assistant a question about it.
- From the outside, ports other than 22, 80 and 443 are closed: `nmap -Pn <elastic-ip>` (Redis 6379 and the
  API 8000 must not appear).

## Part 6. Running it

On the server, as `deploy`:

```bash
cd /opt/supportai
alias dc='docker compose --env-file .env --env-file release.env -f docker-compose.prod.yml'
dc ps                      # what is running and healthy
dc logs -f --tail=100 api  # follow the API; use worker, caddy or redis for the others
docker stats --no-stream   # memory use; the whole stack should stay under about 750 MB
free -h                    # if swap use keeps growing, the box is too small
```

| Situation | What to do |
|---|---|
| Deploy failed | `deploy.sh` already rolled back to the previous image. Read its output in the Actions log. Migrations are **not** undone, so write each migration to work with the old code too (add a column first, remove the old one in a later release). |
| Roll back by hand | `./deploy.sh ghcr.io/<owner>/<repo>-api <older-tag>`. Tags are the first 12 characters of the commit. |
| Change a secret | Edit `/opt/supportai/.env`, then `dc up -d` (containers restart with the new values). |
| Out of memory | Check `docker stats`. Find the hungry container, and if it is the worker, process fewer or smaller documents at once or move to a t3.small. |
| Certificate problem | `dc logs caddy`. Usually DNS does not point at the Elastic IP yet, or port 80 is closed in the security group. |
| Supabase paused | Free Supabase projects pause after about 7 days without activity. Restore it in the dashboard. Regular use prevents it. |

## Part 7. Costs and cleanup

- On the 12-month free tier (older accounts) the instance, IPv4 address and 30 GB disk cost about nothing for a
  year; newer accounts draw on credits instead. Afterwards a t3.micro costs about $13 to $15 a month in total
  (instance about $8, IPv4 address $3.65, disk about $2). Check the Billing > Free Tier page now and then.
- To stop paying: terminate the instance, **release the Elastic IP**, and delete leftover volumes and snapshots.
  A stopped instance still pays for its disk and, if attached, the IP.

## Learning next

Things worth doing once it runs, in rough order:

1. Replace SSH deploys with **AWS Systems Manager (SSM)** and an IAM role, then close port 22 entirely.
2. Send container logs to **CloudWatch** and add an alarm on memory and on the health URL.
3. Describe the instance, security group, Elastic IP and IAM role in **Terraform**, then destroy and recreate
   the server from code.
4. Add a nightly **EBS snapshot** (Data Lifecycle Manager).

## Notes on what was and was not tested

The configuration check, YAML files and shell scripts were checked for syntax, and the server's test suite passes.
The Docker image, the Compose stack, the workflows and the scripts could not be run on the development machine
(no Docker, no AWS account), so the first deployment is also their first real run. Expect to fix small things
then, and send me the failing log.
