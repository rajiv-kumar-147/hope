# Oracle Always Free: Hope + credential scanner

Measured on the production VPS `152.67.7.116` on 2026-12-06 (Asia/Kolkata
evening). The host runs two Dokku apps and one Postgres service:

| Component | Image | Memory | Network since boot (4 weeks) |
| --- | --- | ---: | --- |
| `hope.web.1` | `dokku/hope:latest` | 62.7 MiB | 357 kB in / 112 kB out |
| `unsecuredapikeys.web.1` | `dokku/unsecuredapikeys:latest` | 17.3 MiB | 22.1 GB in / 3.9 GB out |
| `dokku.postgres.unsecuredapikeys-db` | `postgres:17` | 23.0 MiB | 4.87 GB in / 4.41 GB out |

Host: 2 vCPU, **956 MiB RAM**, 4 GB swap (671 MiB in use), 45 GB boot disk
(**16 GB used, 30 GB free**).

## Always Free envelope

Oracle's Always Free tier includes:

* **10 TB/month outbound transfer** (ingress is free).
* **200 GB total block storage** (boot volume + additional volumes).
* Always Free compute (the VM shape in use is within the free allocation).

## Egress

The uploads Hope performs (Facebook, Instagram, TikTok, YouTube, Telegram)
are outbound traffic. Reels are ~5-20 MB; a 15 MB reel is a conservative
average.

| Reels published | Egress at 15 MB each | Percent of 10 TB |
| ---: | ---: | ---: |
| 100 / day (3,000 / month) | 45 GB / month | 0.45% |
| 1,000 / day (30,000 / month) | 450 GB / month | 4.5% |
| 22,000 / day | 10 TB / month | 100% |

The scanner's validation probes are tiny JSON requests (a few KB each), and
the measured scanner egress is ~4 GB over four weeks. Media downloads from
movie sources are ingress and do not consume the 10 TB allowance.

**Only material egress risk:** exposing large movie files at guessable
`/media/...` URLs. Retention deletes a source as soon as it has been clipped
and is no longer referenced by an active sequence/workflow, so finished
movies do not stay downloadable. Filenames also carry a random prefix.

## Storage

| Item | Size |
| --- | ---: |
| Hope media volume | 2.4 MB |
| Dokku services (`/var/lib/dokku/services`) | 864 MB |
| Docker images | 4.5 GB (2.35 GB not used by a running container) |
| Docker build cache | 1.5 GB (only ~3 MB currently reclaimable) |
| Boot disk used | 16 GB of 45 GB |

The 200 GB block-storage allowance is not close to being consumed: the only
volume is the 45 GB boot disk. With 30 GB free, Hope can hold roughly
**15 concurrent 2 GB movie sources** before disk pressure, and retention
keeps steady-state usage near a few hundred MB of clips awaiting upload.

Retention rules that bound growth:

* a movie source is deleted only after it has clips and no active
  `MovieSequence`, retrying/failed `WorkflowJob`, or running clip job points
  at it;
* a clip is deleted only after every `ScheduledPost` is `done`/`cancelled`,
  at least one real upload succeeded, and no publish record is
  `uploading`/`unknown`;
* a 10-15 minute movie part is additionally kept while its reel is pending,
  awaiting review, approved, or rejected within the last 24 hours, because
  Regenerate cuts a new reel from that file;
* orphans are removed only after 48 hours and only when no row references
  them.

## What actually limits this host

Egress and block storage are comfortably inside Always Free. The binding
constraint is **RAM**: 956 MiB total with 671 MiB of swap already in use.

* All three containers currently use only ~103 MiB combined, so the apps fit.
* ffmpeg renders, image/voice fan-out, and the scanner's large DB reads are
  bursty. Keep faceless/movie work at one job at a time (the scheduler already
  uses `max_instances=1`), and avoid running a large movie render while the
  scanner is doing a full key import/validation sweep.
* If swap pressure grows, the cheapest fix is a larger Always Free Ampere
  shape (up to 4 OCPU / 24 GB in the free allowance where available), not
  more block storage.

## Verdict

Running both Hope and the credential scanner on this VM **does not cross the
Always Free egress or storage limits**. The current measured usage is roughly
5 GB/month egress and ~21 GB of the 200 GB storage allowance. Disk growth is
bounded by the retention policy. Monitor RAM/swap first; storage and egress
have large headroom.

Useful checks:

```bash
sudo docker stats --no-stream
free -h
df -h /
curl -s http://hope.152.67.7.116.sslip.io/api/ops/status
curl -s http://hope.152.67.7.116.sslip.io/api/ops/retention/preview
```

## Private credential-database link

When Hope and `unsecuredapikeys-db` run on this Dokku VPS, do not use the
Windows SSH-tunnel URL (`127.0.0.1:5433`) inside Hope. Inside Hope's container,
`127.0.0.1` means the Hope container itself.

Link the database over Dokku's private per-service Docker network. This sets
`CREDENTIALS_DATABASE_URL` while leaving Hope's application `DATABASE_URL`
unchanged:

```bash
sudo dokku postgres:start unsecuredapikeys-db
sudo dokku config:unset --no-restart hope CREDENTIALS_DATABASE_URL
sudo dokku postgres:link unsecuredapikeys-db hope \
  --env-var CREDENTIALS_DATABASE_URL \
  --database unsecuredapikeys_db
```

The link command restarts Hope and injects a private hostname such as
`dokku-postgres-unsecuredapikeys-db:5432`. Do not run `postgres:expose`; Hope
does not need a public PostgreSQL port. The repository helper performs the
same setup but refuses to overwrite an existing URL:

```bash
sudo sh scripts/link-credential-db.sh
```

The Windows tunnel remains optional for local development only:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/db-tunnel.ps1
```

`dokku cleanup` plus `docker builder prune -f` is safe and was run on
2026-12-06. The remaining ~2.35 GB of unused images can be reclaimed later
with `docker image prune -a` if disk ever gets tight; Docker will re-pull
base images on the next build.
