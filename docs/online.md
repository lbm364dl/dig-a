# The viewer online (R31)

Outside reviewers use the dig-a viewer in a browser. Nothing runs on the maintainer's computer, and it costs nothing on free plans.

## How it fits together

| Part | Where | What it holds |
|---|---|---|
| Static site | Cloudflare Pages (default), Vercel or Netlify | `index.html` (viewer_page/ plus `static.js`), `site.json`, `data/` (the JSON the viewer reads) |
| The function | the same host, at `/fn/` | logins, writes, reads of comments; images too, if they are kept behind the login |
| The store: an R2 bucket (Cloudflare, default) or a Nextcloud folder | Cloudflare R2, or your Nextcloud | `images/`, `books.json`, `<slug>/comments.json`, `<slug>/reviews/*.json` (one file per reviewer write), optional `users.txt` |
| `dig-a publish` | your computer, when you choose | writes the site and the Nextcloud tree |
| `dig-a reviews pull` | your computer, when you choose | brings the reviewers' files into the books |

```
reviewer ── static site (data/*.json) ──────────────── host CDN
   │  └─ images ── Nextcloud share link (or /fn/img)
   └─ /fn/login, /fn/write, /fn/comments ── function ── WebDAV (app password) ── Nextcloud folder
dig-a publish ──> OUT/site (deploy it)  +  OUT/cloud (copy into the folder)
dig-a reviews pull <── the folder's <slug>/reviews/
```

- The viewer is unchanged. `static.js` answers its `/api/...` and `/img?...` requests from `data/` and the image URLs, and sends writes to `/fn/`.
- Each write is one new JSON file, `<slug>/reviews/<UTC time>-<user>-<id>.json`. Nothing is ever appended to or overwritten (`If-None-Match: *`), so reviewers working at the same time never conflict.

## What is public, and what needs a login

| | Default | Options |
|---|---|---|
| Page, script, `data/` (tables, readings, doubts, history) | public: anyone who has the site URL | `DIGA_PRIVATE=1`: `data/` needs a login too (the middleware), or Cloudflare Access in front of the whole site |
| Page images | `--images share`: public to anyone who has the share link | `--images proxy`: served by the function, login needed |
| Comments and their answers | login (read through the function) | |
| Writes | login | |
| Users file, reviews, comments.json | private (outside the shared `images/` folder) | |

## Images: the zoom levels

- Each published page has a fixed set of zoom levels:
  - `pNNNN.jpg`: 1400 px wide (q75), or the scan's own width if that is narrower (at least 900 px). This is the first view.
  - `pNNNN-hi.jpg`: the scan's own width, capped at 3000 px (q72). It exists only when it is more than 1.2 times the first view.
  - `pNNNN-max.jpg`: the scan's full width, capped at 6000 px (q75), for deep zoom. It exists only when the scan is more than 1.15 times the 3000 px cap (Indisch, Mulhall 1903). The viewer asks for it only when the zoom needs more than the sharp level.
- The local viewer renders crops at up to 600 dpi, but those are only enlarged from the scan's own pixels. A level at the scan's own width is as sharp as any crop can be, so it is used on zoom.
- The crop window cuts its region from that level in the browser, so no dpi setting is needed online. One image per level keeps each URL cacheable and needs no tile logic.
- Pages with a vector text layer have no scan width. They get a sharp level at the cap.
- Estimated sizes for all six read books (917 pages), sampled on 6 pages per book:

| Book | Read pages | Levels (sample) | Images | JSON |
|---|---|---|---|---|
| fao-crops-1949 | 84 | 1400 + 1765 | 47 MB | 7 MB |
| iia-1938-39 | 125 | 1400 + ~1950 | 95 MB | 16 MB |
| indisch-verslag-1940 | 320 | 1400 + ~2020 | 271 MB | 33 MB |
| mulhall-dictionary-1899 | 146 | 1400 + ~2010 | 151 MB | 23 MB |
| mulhall-dictionary-1903 | 34 | 1400 + 3000 | 54 MB | 1 MB |
| tabgencom-fr-1928-p1 | 208 | 1400 only | 74 MB | 31 MB |
| **all** | **917** | | **~690 MB** (Nextcloud) | **~112 MB in ~10,800 files** (site; served compressed) |

- The first full publish takes about 16 minutes. After that, a publish writes only the elements, pages and images that changed.

## Free-plan limits

These were not checked online for this write-up. Confirm them on each host's pricing page.

| Host | Static site | Function |
|---|---|---|
| Cloudflare Pages | 20,000 files per deployment, 25 MiB per file, unlimited bandwidth | Workers free plan: 100,000 requests a day, 10 ms CPU per request, 50 subrequests per request |
| Vercel Hobby | non-commercial use only; about 100 GB of bandwidth a month; a limit on the number of files per deployment | edge function invocations count against the Hobby quota |
| Netlify | about 100 GB of bandwidth a month | functions: an adapter is not written yet |

How the function keeps inside those limits:

- A login hashes with PBKDF2 at 20,000 iterations. `dig-a reviews user` makes random 20-character passwords, so the low count is safe, and a login stays within the CPU limit.
- A comments read fetches at most 40 new files per call. The page asks again (`more: true`).
- Files are cached by name, since they never change. The listing and `comments.json` are cached for 10 s.

## Deploy: Cloudflare Pages with an R2 bucket (default)

The function keeps everything (reviewer writes, comments, `books.json`, users, images) in an R2 bucket bound to it as
`DIGA_BUCKET`: no WebDAV, no app password. R2's free tier (about 10 GB stored, no charge for downloads; confirm on Cloudflare's
pricing page) holds every book's images (~690 MB). Cloudflare asks for a payment card on file before R2 can be turned on.

1. **Once**: `npx wrangler login`, then `npx wrangler r2 bucket create BUCKET` (e.g. `dig-a-store`).
2. **Publish**: `dig-a publish OUT --project PROJECT --r2-bucket BUCKET --images proxy` (images behind the login), or
   `--images share --image-url 'https://pub-….r2.dev/images/{path}'` after turning on the bucket's public URL
   (R2 → bucket → Settings → Public access). Public is faster and costs the function nothing; it makes the scans public.
   `OUT/site/wrangler.toml` then names the project and binds the bucket.
3. **Copy `OUT/cloud` into the bucket** with rclone (an S3 remote `r2`: R2 → Manage API tokens → a token with Object Read & Write on
   this bucket; `rclone config` → s3 → provider Cloudflare, its key, secret and `https://ACCOUNT_ID.r2.cloudflarestorage.com`):
   `rclone copy OUT/cloud r2:BUCKET`. `copy`, never `sync`: sync would delete the reviewers' files.
4. **Users**: `dig-a reviews user anna` lines in `DIGA_USERS` (separated by `;`), or in a `users.txt` copied into the bucket with
   `DIGA_USERS_FILE=users.txt`.
5. **Deploy**: `cd OUT/site && npx wrangler pages deploy`. Secrets: `npx wrangler pages secret put DIGA_SECRET` (`dig-a reviews secret`),
   `DIGA_USERS` or `DIGA_USERS_FILE`, `DIGA_IMAGES` (`proxy` or `share`), optionally `DIGA_PRIVATE`.
6. Open the site, sign in, leave a test comment: it is an object `<slug>/reviews/….json` in the bucket.
7. **Bringing reviewers' work in**: `rclone copy r2:BUCKET REVIEWS --include '*/reviews/*.json'`, then `dig-a reviews pull --from REVIEWS`.

Tested locally (2026-11-14) with `wrangler pages dev` and its local R2: login, a write, comments read back, images behind the login.

## Deploy: Cloudflare Pages with a Nextcloud folder

1. **Nextcloud**
   1. Make a folder, e.g. `diga-online`.
   2. Copy `OUT/cloud/` into it, or publish straight into a synced folder.
   3. Settings → Security → Devices & sessions: make an app password named `diga-online`.
      - Best: a separate service account that only this folder is shared with.
2. **Share link** (`--images share` only)
   1. Share the `images` subfolder, not the whole folder, as a public link, read only.
   2. Note its token (`https://HOST/s/TOKEN`).
   3. Image URL template:
      - Nextcloud 29 and later: `https://HOST/public.php/dav/files/TOKEN/{path}`
      - older versions: `https://HOST/s/TOKEN/download?path={dir}&files={file}`
3. **Users**
   - Run `dig-a reviews user anna >> users.txt`. It prints the line on stdout and the password on stderr.
   - Give each person their password. It is not kept anywhere.
   - Put `users.txt` in the Nextcloud folder, outside `images/`. Removing a line ends that user's session within a minute.
   - Or put the lines in the `DIGA_USERS` env var, separated by `;`.
4. **Publish**: `dig-a publish OUT --images share --image-url 'https://HOST/public.php/dav/files/TOKEN/{path}'`
5. **Cloudflare**
   1. Make a free account, then Workers & Pages → Create → Pages → Direct Upload, or use wrangler:
      `cd OUT/site && npx wrangler pages deploy` (needs `npx wrangler login` once).
   2. Set these env vars as encrypted secrets, under Settings → Variables, or with `npx wrangler pages secret put NAME`:

| Variable | Value |
|---|---|
| `DIGA_SECRET` | `dig-a reviews secret` (signs the session cookie) |
| `NC_DAV_URL` | `https://HOST/remote.php/dav/files/SERVICEUSER/diga-online` |
| `NC_USER` | the service account's login name |
| `NC_APP_PASSWORD` | the app password |
| `DIGA_USERS_FILE` | `users.txt` (and/or `DIGA_USERS`) |
| `DIGA_IMAGES` | `share` or `proxy` |
| `DIGA_PRIVATE` | `1` to keep `data/` behind the login (optional) |

6. Open the site, sign in, and leave a test comment. Check that it appears in `diga-online/<slug>/reviews/`.

## Deploy: Vercel

1. Make a free Hobby account and install the CLI: `npm i -g vercel`.
2. `cd OUT/site && vercel deploy --prod`. `vercel.json` sets `public/` as the site and rewrites `/fn/*` to `api/fn.js` (edge runtime).
3. Set the same env vars under Project → Settings → Environment Variables, then deploy again.
4. `middleware.js` (for `DIGA_PRIVATE`) is Vercel Routing Middleware. It is untested on Vercel itself.

## Before each `dig-a publish`: the reviewers' work comes in first

A publish writes each book's `comments.json` from this computer. What reviewers wrote online since the last publish lives in the store (`<slug>/reviews/*.json`, one file a write) and must be brought in before, or the published copy would not show it and nobody here would answer it.

1. List the store's `*/reviews/*.json` and fetch the new ones (R2: `rclone copy r2:BUCKET REVIEWS --include '*/reviews/*.json'`, or `npx wrangler r2 object get BUCKET/KEY --file … --remote` for each).
2. `dig-a reviews pull --from REVIEWS --dry-run`, then without `--dry-run`: comments, proposed fixes and doubts enter the books under the reviewer's name; `dig-a comments --queued` lists what waits for an agent or the coordinator.
3. Fetch each `<slug>/comments.json` of the store and compare the comment ids with the local ones: an id only online means step 2 missed something. Do not publish over it.
4. Publish, deploy, then upload `images/` (new files), `books.json` and each `<slug>/comments.json` (now a superset of what is online).

## After each `dig-a publish`

| What changed | What to do |
|---|---|
| Books (readings, fixes, doubts) | deploy `OUT/site` again (`wrangler pages deploy`, `vercel deploy --prod`, or the dashboard upload) |
| Images, comments, agents' answers | copy or sync `OUT/cloud` into the folder. No deploy is needed: the function reads `comments.json` and the reviews live |

Keep `<slug>/reviews/` in the folder. Do not delete it when syncing.

## Bringing reviewers' work in

- Run `dig-a reviews pull --webdav https://HOST/remote.php/dav/files/SERVICEUSER/diga-online` with `NC_USER` and `NC_APP_PASSWORD` set.
  - Or use `--from DIR`, a synced copy of the folder.
- Then `dig-a publish` and sync `OUT/cloud`, so the online copy shows the answers.

| Reviewer write | Becomes |
|---|---|
| comment (cell, row, element, region, several targets) | a `comment` event in `comments.jsonl`, by `reviewer NAME` |
| …with "raise a doubt" | also an open doubt, `found_by` `reviewer NAME comment` |
| …with "send" / Send to agent | a `send` event: `dig-a comments --queued` lists it |
| answer, close, reopen | those events on the comment |
| edit, delete | only on the reviewer's own comment; otherwise skipped, with the reason |
| propose a fix (value, what the scan shows) | an open doubt on the cell, `found_by` `reviewer NAME`, with `detail.proposed`, `detail.seen`, `detail.value_then`; agents settle it against the print |
| settle a figure (R48: right as printed, take the suggested value, or another value as printed; or a line's or table's doubt right as printed) | settled as the local viewer settles it (the same code: `/api/settle`), by `reviewer NAME`, when the book still holds what the reviewer saw. Otherwise nothing is overwritten: an open comment on the cell, by `reviewer NAME`, says what they chose and what the cell holds now |
| take a settle back (unsettle) | before the pull: the settle is never applied. After it: not undone by itself (others may have built on it); an open comment on the cell says the reviewer takes it back |

- Pull is idempotent. `library/sources/<slug>/reviews-imported.jsonl` records each file and what it became.
- `dig-a publish` puts the imported file names and the online id to comment id map into `comments.json`, so nothing shows twice online.
- Pull checks every file again (kind, user, sizes, that the cell exists). Anyone who could write into the folder could have put a file there.

### Settling a figure online (R48)

The site's data is static, so a decision made online is a reviewer write like a comment, and comes into the book at the next pull.

- The page asks `POST /api/settle` as it does locally (`{slug, ref, row, col, action, value, ocr_differs}`, or `{slug, ref, issue, action: "as_printed"}` for a doubt on a line or the table). `static.js` adds what the reviewer saw (`held`: the cell's value; `issues`: the doubts open on it) and writes `{kind: "settle", page, ref, row, col | issue, action, value, held, issues, ocr_differs, label, column}`; the function adds `user`, `at`, `file`, `wid`. Signed in only.
- The answer is in the local shape, plus `pending: true`, `wid`, `at`, `by`: as printed `{ok, settled: [doubt ids], value}`; another value `{ok, before, value}` (no sums are worked out online); the suggested value `{ok, decided, use}`. Refused as locally when the table holds another value than the one confirmed, or a suggested value has no open doubt.
- Until the next publish, every answer not yet brought in is merged by `static.js` into `/api/element` (the cell's value, its doubts moved to `settled` with outcome `corrected` / `as printed`, a `corrected` entry, a decided `use`), `/api/cells` (value, `checked`, its doubts gone) and `/api/attention` (the entry moved to `decided`), each marked `pending` (the settle: `wid, user, by, mine, at, action, value, held, issues`); `/api/element` and `/api/cells` also carry the list `pending` (a settle whose cell no longer holds `held` is listed with `stale: true` and changes nothing). `GET /api/settle/pending?slug=&page=&ref=` lists them. Only a signed-in reviewer sees pending answers (the reviewer files are behind the login).
- Take back: `POST /api/settle/cancel {slug, wid}`, one's own only: a write `{kind: "unsettle", id: wid}`. The pull never applies a settle with a later unsettle by the same reviewer.
- `confidence: "low"` (R123.4), optional on any settle: the reviewer is not sure. The function keeps it (anything else is refused), the pull passes it to `viewer.settle_cell`, which settles nothing then (docs/review.md: the reviewer's value is a candidate, the doubt stays open); until the pull, `static.js` shows the doubt still open, marked `confidence: "low"` with its `candidate`.
- **Not told on this copy (R155).** `action: "untold"` with `value` the held form (`3?8`), optional `note` (200 characters) and `count_differs: true`: checked by `static.js` as the book checks it (`element.held_form_error`, refused at once), written `{kind: "settle", action: "untold", value, held, issues, note, count_differs}`; the function refuses it without a `?`, on a doubt with no cell, or with `confidence`. Answer `{ok, untold, before, decided, pending, wid, at, by}`. Until the pull the cell shows the held form, its doubts the reviewer's answer (`person.untold`), `/api/element` `restored`, `/api/cells` `untold`, and `/api/attention` moves the entry to `decided` (`waits_on: nobody`, `group: decided`). The pull applies it with `viewer.settle_cell` (ledger: `untold`, `before`, `proposal`), keeps it as a comment when the cell changed, and an unsettle before the pull cancels it. "Nothing printed there" on a cell that holds a figure: `action: "fix"`, `value: ""`, `nothing: true`.
- A printed line no part holds (R123.2), answered by its key: `POST /api/settle {slug, page, line: KEY, answer: "held" | "not_table", text?}` locally (`viewer.settle_line`) and online (written as `{kind: "settle", page, line, answer, text}`; the pull records it the same way, or keeps it as a comment on the page when the line is no longer waiting).
- The pull applies a settle only if the cell still holds `held` and none of the `issues` was settled since (a line's doubt: still open); a suggested value needs an open doubt. Then `viewer.settle_cell` with `by: "reviewer NAME"`, `expect: held`. Otherwise the decision is kept as a comment on the cell, and the ledger says why (`kept`).

## What only the local viewer does

| Local | Online |
|---|---|
| crop at any dpi | cut from the sharpest published level; the dpi selector is greyed out |
| coverage worked out on demand | as it was at publish time |
| "the record changed on disk" while agents work | changes appear after the next publish (comments and answers after the next sync) |
| every page of a book | the pages that have been read (`--all-pages` for all) |

## Security notes

- **No secrets in the site.**
  - The app password, `DIGA_SECRET` and the users are host env vars, or files in the private part of the folder.
  - `publish` never writes a `.dev.vars`, and `OUT/site/.gitignore` lists it.
- **Session.** An HMAC-SHA256 signed cookie: `HttpOnly; Secure; SameSite=Strict`, valid 14 days.
  - Changing `DIGA_SECRET` signs everyone out.
  - Removing a user ends their session within a minute (a users file) or at once (env).
- **Writes.**
  - They need `content-type: application/json` and a same-origin `Origin`, besides SameSite=Strict.
  - The body is capped at 16 KB.
  - Each field is checked (ids, permille boxes, text at most 4000 characters, value at most 200).
  - The user comes from the session, never from the body.
- **Rate limits** are per running instance, so they are best effort:
  - 30 writes a minute and 600 a day per user; decisions on figures (settle, unsettle: one write a figure) count apart, 90 a minute and 5000 a day;
  - 10 login tries per user and 20 per IP in 10 minutes.
- **The service account** can only reach what is shared with it. Give it this folder only.
- **A share link** is public to anyone who has it. Use `--images proxy` if the scans must stay private. Proxying costs function requests and bandwidth.

## Local test (no account)

```
dig-a publish OUT --books slugA:1-3 slugB:10-12 --image-url 'http://127.0.0.1:8796/{path}'
# stand-in for Nextcloud: wsgidav serving OUT/cloud with basic auth, and images/ anonymously read-only
cd OUT/site && printf 'DIGA_SECRET=...\nDIGA_USERS=...\nNC_DAV_URL=...\nNC_USER=...\nNC_APP_PASSWORD=...\nDIGA_INSECURE_COOKIE=1\n' > .dev.vars
node dev.mjs --port 8788            # same handler under node
npx wrangler pages dev --port 8789  # or the real Workers runtime (wrangler 3, no login needed)
```

`DIGA_INSECURE_COOKIE=1` drops `Secure` from the cookie, on plain http only. Never set it on a real site.

## The originals (self-contained)

The store holds the books' original files too, beside the site's tree: `blobs/<sha256>.pdf`, as in `library/blobs/` (which git ignores). A new machine gets every registered book back by its hash.

- `dig-a blobs status`: which originals are on this machine.
- `dig-a blobs push STORE`: copies into the store every original it lacks; never replaces a file.
- `dig-a blobs pull STORE`: brings back every missing original, kept only when its sha256 is the one the source records.
- STORE is an rclone remote (`myremote:dig-a-online`, `r2:BUCKET`) or a folder.
- The site's function serves `images/` only, never `blobs/`: some books are not free to publish. Keep the store private (the Nextcloud folder shared only with the service account; the R2 bucket without a public URL).
