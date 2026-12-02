# The upload service

Finished areas reach the maintainers through a Cloudflare Worker (`src/index.mjs`) at `upload.isoworld.xyz`, which
writes into the private R2 bucket `isoworld-incoming`. Nothing in that bucket is public. An area is copied out and
published only after the maintainers have checked it.

## Who may upload

GitHub decides, not the Worker. `isoworld submit` comments `/upload <hash>` on the claim issue;
`.github/workflows/upload.yml` checks that the author is the claim's contributor and that the pilot is approved, and
answers with a signed grant (72 hours, one area). The Worker checks the signature, the expiry and that the request
carries the secret behind the hash. The contributor's GitHub token never leaves their machine.

The signing secret `UPLOAD_SECRET` lives in two places and nowhere else: the repository's Actions secrets and the
Worker's secrets. To replace it (every open grant stops working):

    SEC=$(openssl rand -hex 32)
    printf %s "$SEC" | npx wrangler secret put UPLOAD_SECRET
    printf %s "$SEC" | gh secret set UPLOAD_SECRET -R DanielOu1208/isoworld
    unset SEC

## What it accepts

| Request | What it does |
| --- | --- |
| `GET /v1/files` | lists what is already stored for the area, with sizes and hashes |
| `PUT /v1/files/run.json` | the receipt, at most 8 MB |
| `PUT /v1/files/tiles/<x>_<y>.webp` | one tile inside the granted rectangle, at most 8 MB; `X-Sha256` is required and R2 refuses bytes that do not match |
| `POST /v1/finish` | checks that every tile of the rectangle is stored with the hash `run.json` gives, then writes `upload.json` |

The maintainers read the bucket through `GET /v1/admin/files?prefix=` and `GET /v1/admin/file/<key>`, with the
Worker secret `ADMIN_SECRET` (`tools/intake.py` uses them; the secret is `ISOWORLD_ADMIN_SECRET` in the maintainer's
`work/.env`). These two are read-only.

Objects are stored as `<city>/<area>/...`. A later upload of the same area overwrites the earlier one.

## Running it

    npx wrangler deploy                      # from this folder; creates the hostname and its certificate
    npx wrangler deploy --var UPLOADS_OFF:1  # off switch: every request answers 503 and nothing is stored

Local test: put `UPLOAD_SECRET=test` in `.dev.vars`, run `npx wrangler dev`, and point the tool at it with
`ISOWORLD_UPLOAD=http://127.0.0.1:8787`.

Cost: R2 stores the first 10 GB free and has no download fee; a 2,500-tile area is about 4 GB before it is checked
and moved out. Delete an area's objects from the bucket once it is published or declined.
