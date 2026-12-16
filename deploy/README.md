# Putting RADA online ([radawear.com](https://radawear.com/))

Everything runs with Docker on one Linux server. Caddy in front gets free HTTPS certificates automatically.

| Address | What it serves |
|---|---|
| `https://radawear.com` | The shop (Next.js) |
| `https://api.radawear.com` | The API, and the admin panel at `/admin/` |
| `https://www.radawear.com` | Redirects to the shop |

Steps 1–5 are done once. After that, publishing changes is step 6.

---

## 1. DNS (at your domain registrar)

Create three **A records** pointing to your server's public IP:

| Name | Type | Value |
|---|---|---|
| `@` (radawear.com) | A | your server IP |
| `www` | A | your server IP |
| `api` | A | your server IP |

If you use Cloudflare or ArvanCloud in front, set these records to **DNS only** (grey cloud) at first, so Caddy can get the certificates.

Check from your PC: `nslookup www.radawear.com` should show your server IP.

## 2. Prepare the server (Ubuntu/Debian, once)

```bash
ssh root@YOUR_SERVER_IP

# Docker + Git
curl -fsSL https://get.docker.com | sh
apt-get install -y git

# Firewall: only SSH, HTTP, HTTPS
ufw allow OpenSSH && ufw allow 80 && ufw allow 443 && ufw --force enable
```

**If the server is in Iran:** Docker Hub, npm and PyPI may be blocked or slow. Configure a Docker mirror, for example ArvanCloud's (`https://docker.arvancloud.ir`), in `/etc/docker/daemon.json`:

```json
{ "registry-mirrors": ["https://docker.arvancloud.ir"] }
```

Then run `systemctl restart docker`.

## 3. Send the code to the server

**On your PC**, put the project in a **private** Git repository (GitHub, GitLab…) once, from `D:\NewStore`:

```powershell
cd D:\NewStore
git init
git add .
git commit -m "RADA store"
git branch -M main
git remote add origin https://github.com/YOUR_USER/radawear.git   # create the empty private repo first
git push -u origin main
```

Secrets are not uploaded: `.env` files, uploaded images (`media/`) and `node_modules` are excluded.

**On the server:**

```bash
git clone https://github.com/YOUR_USER/radawear.git /srv/radawear
```

For a private repo, Git asks for a username and a token. On GitHub, create one under Settings → Developer settings → Personal access tokens.

## 4. Settings and first start

```bash
cd /srv/radawear/deploy
cp .env.example .env
python3 -c "import secrets; print(secrets.token_urlsafe(50))"   # copy this into SECRET_KEY
nano .env      # set SECRET_KEY, POSTGRES_PASSWORD (letters and digits only), ACME_EMAIL, ZARINPAL_MERCHANT_ID
docker compose up -d --build
```

The first build takes 5–10 minutes. Check that everything is running:

```bash
docker compose ps                 # all "Up"
docker compose logs caddy --tail 20   # look for "certificate obtained successfully"
```

Open https://radawear.com. At this point the database is empty. Step 5 brings your current content over; if you'd rather start fresh, create an admin user instead:

```bash
docker compose exec web python manage.py createsuperuser
```

### Server already runs nginx (other websites on ports 80/443)

If `docker compose up` fails with `failed to bind host port 0.0.0.0:80/tcp: address already in use`, nginx owns the ports. Keep it, and let it forward the RADA domains to Caddy on a local port:

```bash
cd /srv/radawear/deploy
# 1. Turn on the behind-nginx mode (uncomment these two lines in .env):
#      COMPOSE_FILE=docker-compose.yml:docker-compose.behind-nginx.yml
#      CADDY_HTTP_PORT=8080          # any free local port
nano .env
docker compose up -d                  # Caddy now listens on 127.0.0.1:8080 only

# 2. nginx site for radawear.com, www and api
sudo cp nginx/radawear.conf /etc/nginx/sites-available/radawear.conf
sudo ln -s /etc/nginx/sites-available/radawear.conf /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx

# 3. HTTPS certificates through nginx
sudo apt-get install -y certbot python3-certbot-nginx
sudo certbot --nginx -d radawear.com -d www.radawear.com -d api.radawear.com --redirect
```

Your other nginx sites are not touched. `update.sh` keeps using this mode because it is set in `.env`.

## 5. Bring over your current content (products, images, settings)

**On your PC** (PowerShell), from `D:\NewStore\store-backend` while the local backend is running:

```powershell
docker compose exec -T db pg_dump -U store -Fc --no-owner -f /tmp/store.dump store
docker compose cp db:/tmp/store.dump ..\store.dump
tar -czf ..\media.tar.gz -C media .
scp ..\store.dump ..\media.tar.gz root@YOUR_SERVER_IP:/srv/radawear/
```

**On the server**, from `/srv/radawear/deploy`. Replace `store` if you changed `POSTGRES_USER` / `POSTGRES_DB`:

```bash
docker compose stop web celery beat
docker compose cp ../store.dump db:/tmp/store.dump
docker compose exec db pg_restore -U store -d store --clean --if-exists --no-owner /tmp/store.dump
docker compose run --rm --no-deps -v /srv/radawear:/import web sh -c "tar -xzf /import/media.tar.gz -C /app/media"
docker compose up -d
rm ../store.dump ../media.tar.gz
```

Your admin login (09124077041 and its password) is now the same as on your PC.

## 6. Publishing changes later

Commit and push on your PC:

```powershell
cd D:\NewStore
git add .
git commit -m "describe the change"
git push
```

Then on the server:

```bash
sh /srv/radawear/deploy/update.sh
```

## 7. After going live: checklist in the admin panel (https://api.radawear.com/admin/)

- **روش‌های پرداخت:** activate Zarinpal (and Digipay or SnappPay) with your real merchant details. The test gateway is hidden in production.
- **تنظیمات پیامک:** switch to Melipayamak, then enter the pattern codes in **پیامک‌های خودکار**. Add the server's IP in the Melipayamak panel's allowed IP list.
- The SEP merchant website is `https://radawear.com/` and its registered callback is `https://radawear.com/account/orders`.

## Daily backup (recommended)

```bash
crontab -e
# add this line: database backup every night at 03:00, kept 14 days, in /srv/radawear/deploy/backups
0 3 * * * cd /srv/radawear/deploy && COMPOSE_FILE=docker-compose.yml sh ../store-backend/scripts/backup_db.sh >> /var/log/radawear-backup.log 2>&1
```

Copy backups off the server from time to time. The uploaded images are in the Docker volume `radawear_media`.

## Useful commands (in `/srv/radawear/deploy`)

| What | Command |
|---|---|
| Status | `docker compose ps` |
| Logs of the site / API / SMS | `docker compose logs -f frontend` / `web` / `celery` |
| Restart everything | `docker compose restart` |
| Change admin password | `docker compose exec web python manage.py changepassword 09124077041` |
| Stop | `docker compose down` (data is kept) |

## TorobPay checkout

TorobPay starts disabled. Set the merchant credentials in Django admin under Payment Methods. Enter the merchant code in **Client ID** and the key in **Client Secret**. The production API defaults to `https://cpg.torobpay.com`. Sandbox mode requires the separate HTTPS API URL and credentials supplied by TorobPay.

Test on staging before enabling production checkout. Use TorobPay sandbox access or its approved test procedure. Verify that the checkout shows TorobPay only for eligible totals, TorobPay redirects back through the configured `PAYMENT_POST_CALLBACK_URL`, and a verified and settled payment marks the correct order paid. Include shipping and a campaign discount in the test and compare the amount in both systems.

Keep the Celery worker and beat services running. The reconciliation task checks pending TorobPay payments if the shopper never returns or the settlement response times out. Before enabling the method, confirm the scheduled task is running and that an interrupted callback can be recovered. Review unresolved transactions in the TorobPay panel before issuing a refund or accepting a second payment.

## Campaign release

### Pricing and stock

- An enabled campaign applies from its start time through the instant before its end time. Admin uses Asia/Tehran and the API sends timezone-aware timestamps.
- Eligibility requires an active product, campaign membership and enough remaining campaign quota for the requested product quantity. A cart combines quantities across product variants for this check.
- Violet's overlap rule selects the highest priority and then the smallest campaign ID. An explicit special price replaces the percentage rule and is capped at the normal sell price. Otherwise a nonzero product extra percentage replaces the campaign percentage. The selected percentage applies to the already-discounted sell price and rounds down to the nearest 1,000 Toman. With zero percent the normal sell price is kept exactly. The target store has no coupon calculation today.
- Checkout holds cart, variant and product locks while pricing and creating order lines. Quantity limits count all orders that reserved the campaign, including cancelled and expired orders, matching Violet. Physical stock follows the existing release and late-payment workflow. If a quota is unavailable, the next eligible campaign or the normal price applies. The storefront submits the displayed payable total. A changed total returns HTTP 409 with the cart available for review.
- Shipping uses the discounted items total. Payments use the persisted order total. A zero-total campaign order completes without a payment gateway. The order line retains its final unit price and a snapshot of its campaign slug, title, type and prior sell price.
- The homepage uses the existing configured Django cache lifetime, shortened at scheduled campaign transitions. Admin edits and quota reservations invalidate it after commit. Next.js retains its existing 60-second catalog and homepage revalidation. Campaign detail and cart quotes fetch current data. An already-open campaign detail hides the offer grid at expiry.

### Before rollout

1. Rehearse on isolated PostgreSQL with the same major version, a fake payment provider and sanitized representative records. Confirm backup restoration, migration duration and locks with an order-item table comparable to production. Run the backend suite against PostgreSQL as well as SQLite. The campaign concurrency test requires PostgreSQL.
2. Use a staging admin account with campaign/type permissions, relevant campaign-product permissions and product view permission for the autocomplete. Create and rename a custom type, add a product manually, save with category selection and repeat with **افزودن همه محصولات فعال**. Confirm that existing overrides survive and that inactive products are skipped. This store has categories and collections. It has no brand model.
3. Enable a staging campaign and verify the landing page, product grid, cart and order line. Complete a fake payment and compare its amount against the order total. Verify the campaign expires, the cart reprices, and old orders and payments retain their amounts.

### Deployment after production approval

1. Record the deployed backend and frontend revisions, take a PostgreSQL backup and retain the media backup. Review `migrate --plan` and the order migration SQL against the reviewed release. Confirm there are no long-running database transactions and set a short lock timeout for the migration session. Run during a low-traffic window.
2. Run the new backend image's migrations once before switching application traffic or starting other processes with that image. Create the catalog tables, immutable-slug type records and nullable order-item metadata. PostgreSQL takes a table lock when adding the order-item columns and scans the table to validate the foreign key and build its index. The migration has no order-item backfill. Estimate the lock duration on staging and abort the rollout if the migration exceeds the approved maintenance window.
3. Verify that only the eight campaign type records were seeded and that the campaign list is empty. Switch the backend and workers, then the frontend. Verify storefront and catalog prices, admin permissions, checkout totals and the existing payment callback with the agreed non-destructive production checks. Enable a campaign only after its products, schedule and prices are reviewed.

### Disable or roll back

1. Clear **فعال** on the affected campaigns and save. This stops eligibility for subsequent checkout transactions and invalidates the Django homepage cache. Verify the campaign detail returns 404, a saved cart reprices, and cached storefront content refreshes. If an immediate public refresh is required, invalidate the frontend cache using the deployment's cache controls or recycle its instances.
2. For code rollback, redeploy the previous app and worker images with the additive schema still installed. Roll back the frontend with the backend. Leave campaign tables and order-item snapshot columns in place. Existing order and payment totals, stock reservations, and callback processing use their recorded amounts. A later redeploy can read campaign metadata from those same order lines.
3. Avoid reversing the campaign migrations after any campaign orders exist. Schema reversal would remove attribution. Restoring a pre-release database would also discard subsequent customer and payment activity.
