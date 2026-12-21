# Configuration

[← Back to README](../README.md)

There are two places for settings:

- **Environment variables** in the Compose file (or in `.env`) hold the few things needed before the app runs: the database password and optional values such as `ALLOWED_HOSTS`. After a change, apply it with `sudo docker compose up -d` (Container Manager: Project › Action › Build). All variables: [environment variables](variables.md).
- **Administration** in the app (superusers only) holds email, single sign-on, the AI assistant and Paperless. Changes apply immediately, without a restart.

Since 0.9.0 email, single sign-on, the AI assistant and Paperless are read **only** from Administration. Older installations that still set them in `.env` get the values copied into Administration once on the first start of 0.9.0; afterwards the variables are ignored ([archived variables](variables.md#archived)).

- [First administrator](#first-administrator)
- [Users and sharing](#users-and-sharing)
- [Administration in the web interface](#administration-in-the-web-interface)
- [Email and reminders](#email-and-reminders)
- [Single sign-on with the Synology SSO Server](#single-sign-on-with-the-synology-sso-server)
- [Payment methods](#payment-methods)
- [Contract status](#contract-status), [term and notice period](#term-and-notice-period)
- [Notes with Markdown](#notes-with-markdown)
- [Documents](#documents)
- [Paperless-ngx](#paperless-ngx)
- [AI assistant](#ai-assistant)
- [Version and updates](#version-and-updates)
- [Language](#language)
- [Reverse proxy](#reverse-proxy)
- [Security](#security)

## First administrator

The app has no preset account. On the **first visit in the browser**, a new installation (no user yet) shows the page **Create administrator**: choose a user name, an email address (optional, needed for a forgotten password and for reminders) and a password. The usual password rules apply (at least 8 characters, not too common, not only digits). You are then signed in as administrator (superuser), and the page disappears for good.

> [!IMPORTANT]
> Create the administrator right after the first start, before you make the app reachable from the internet: until then, whoever opens the page first becomes administrator.

- **Existing installations** are not affected: an administrator created earlier (also via `ADMIN_USERNAME`/`ADMIN_PASSWORD` in `.env`) keeps working.
- `ADMIN_USERNAME`, `ADMIN_PASSWORD` and `ADMIN_EMAIL` are **no longer used** since 0.8.0. The log of the `app` container mentions it if they are still set; you can remove them from `.env`.
- On the command line, an administrator can still be created at any time:

```bash
sudo docker compose exec app python manage.py createsuperuser
```

Further users and groups are managed in the web interface, see below.

## Users and sharing

Every object (contract, contract partner, category, consumer, payment method) has an **owner** and can be shared with further users or groups:

| Role | May |
|---|---|
| Owner | view, edit, delete, change sharing and owner |
| Editor | view and edit |
| Reader | view |

Cost entries and reminders follow their contract. Superusers may do everything.

Default groups, created automatically:

| Group | Meaning |
|---|---|
| **Benutzer** | may create own contracts and master data; without it, a user only sees what was shared with them |
| **Alle** | contains every user automatically; sharing with “Alle” makes an object visible to everyone |
| **Administratoren** | may manage users and groups in the web interface |
| **KI** | may use the [AI assistant](#ai-assistant): ask questions about the contracts they can see, upload documents and have new contracts proposed. The assistant always acts with the rights of the user. The group only controls access to the assistant, so it is not offered when sharing objects. |
| **Systemmail** | receives [system emails](#system-emails): a summary of what's new after each update, superusers also an email when a new version is available. Not offered when sharing objects. |

**Sharing an object:** on the page of a contract, contract partner, category, consumer or payment method, open **Sharing** and choose exactly one role per user and group: no access, reader or editor. Readers of master data can select it in their own contracts. Sharing a main category does not share its subcategories. Only the owner and superusers see and change sharing. When ownership is handed over, the previous owner automatically becomes an editor (the role can be removed afterwards).

**Sharing several entries at once:** in the lists of contracts, contract partners, categories, consumers and payment methods, tick the entries (only those you may share have a box) and click **Share selection**. On the next page choose per user and group: **Unchanged** (default), no access, reader or editor, and optionally a **new owner**. Only what you change is applied; everything left on *Unchanged* stays as it is for each entry. Entries you may not share are skipped and listed. When ownership is handed over, the previous owner becomes an editor unless you choose another role for them on the same page; an entry whose name the new owner already uses keeps its owner. Changing the search or filters in a list clears the selection.

Tip: share categories everybody should use with the group **“Alle”** as readers.

## Administration in the web interface

In the sidebar under **Administration** (`/manage/`), visible to superusers and members of **Administratoren**:

| Area | Content | Who |
|---|---|---|
| Users | search, create with an email invitation, edit, send invitation or password reset link, deactivate, delete | Administrators, superusers |
| Users › Transfer | transfer all objects of a user to another user | superusers only |
| Groups | create, rename, edit members, delete | Administrators, superusers |
| Reminders | reminders of all contracts | superusers only |
| System | version, worker status, email settings, test email, single sign-on | Administrators, superusers |
| AI settings | provider, model, API key and system prompt of the AI assistant, with a test | superusers only |
| Email settings | SMTP server, sender, address of the app and time of the reminders, with a test email | superusers only |
| Single sign-on | on/off, SSO server, client ID and secret, endpoints, with a test | superusers only |

**Safeguards for administrators**, so they cannot grant themselves more rights: they cannot edit superusers; only superusers grant the group “Administratoren” and the superuser flag; nobody changes their own groups or active status; default groups cannot be renamed or deleted. Note that whoever manages users and groups can still grant indirect access to shared objects via group membership – give the role to trusted people only.

**New users** are created without a local password. With **Send invitation by email** (default) they receive a link to choose their password; links for invitations and password reset are valid for 7 days. Without an invitation, a user can only sign in via single sign-on. Every user is automatically in “Alle”.

**Removing users:** deactivate at any time (data and sharing are kept, sign-in is blocked). A user who owns objects can only be deleted after a superuser has transferred the objects.

The Django admin (`/admin/`) remains available to superusers only.

## Email and reminders

Priscoma sends emails via SMTP: reminders, invitations and password reset links. Without SMTP settings, emails are only written to the log.

### SMTP in the app

A superuser enters the SMTP server under **Administration › Email settings**: server, port, encryption (STARTTLS, SSL/TLS or none), user, password, sender address and the public address of the app. Changes apply immediately, also for the worker.

- The page shows which values are currently in use.
- The **password** is stored in the database, never shown again and never written to a backup file. Leave the field empty to keep it. An import keeps the password of the installation.
- **Test** sends an email to your own address with the values you entered, *before* saving them.

**Example IONOS:** server `smtp.ionos.de`, port `587` with STARTTLS (or port `465` with SSL/TLS), the mailbox as user. The sender must belong to the mailbox.

The **address of the app** on the same page is needed for links in reminders, which are created in the background without a browser request.

Send a test email from **Administration › System**, or on the command line:

```bash
sudo docker compose exec app python manage.py sendtestemail you@example.com
```

Every user maintains their own email address under **Settings** (unique per account).

### Password reset

On the login page via **Forgot password?**. The link is valid for 7 days and works once. The page does not reveal whether an address exists. Users without a local password (single sign-on only) receive no email.

### Reminders

On a contract page under **Reminder › Set up** (edit rights on the contract required; readers only see it):

| Field | Meaning |
|---|---|
| Reminder active | on/off switch |
| Remind about | **Fixed date** or **Notice period of the contract** (since 0.13.0) |
| Reminder date | key date for *Fixed date*, e.g. the last day of the notice period |
| First email | 0–180 days before the date |
| Then every | days between the emails (1 = daily) |
| At most | number of emails; empty = until the date |
| Reason | cancellation, contract review or other |
| Recipients | users who may view the contract (owner preselected) |
| Note | free text included in the email |

The form shows the next send dates while you type. Example: 29 days before 30 June, then every 7 days, at most 3 emails – emails on 1, 8 and 15 June. No email is sent after the date.

**Fixed date:** after the date the reminder switches itself off and is shown as done; set a new date to reuse it.

**Notice period of the contract:** the date is the last day to cancel, calculated from start date, term and notice period of the contract (see [Term and notice period](#term-and-notice-period)). After an automatic renewal the reminder applies to the next period by itself. It waits while the contract is *Notice sent*, *Cancelled* or *Archived*, and is done when the notice period has passed and the contract does not renew.

Reminders created before 0.13.0 keep working as before: fixed date, an email every day from the lead time up to and including the date. Recipients without an email address or without (continued) read access are skipped. Emails use the recipient's language.

The **worker** service (django-q2) sends reminders daily at the time set under **Administration › Email settings**, by default at `07:00`. If the worker is down at that time, the run happens once after it starts; missed days are not caught up. **Administration › System** shows the last and next run. To trigger a run manually:

```bash
sudo docker compose exec app python manage.py send_reminders
```

### System emails

Since 0.11.0 Priscoma sends system emails to the members of the group **Systemmail** (with an email address, active accounts only):

| Email | Who | When |
|---|---|---|
| **New version available** | superusers in the group | once per version, after the daily [update check](#version-and-updates) finds it (not when the check is switched off) |
| **What's new** | all members | once per update, a few minutes after the new version has started; the same content as the window *What's new* (at most three versions). Versions without news (only bug fixes) send nothing. |

Administrators decide who is in the group (Administration › Groups or the user form); users cannot join or leave it themselves. On the update to 0.11.0 all superusers and members of **Administratoren** were added. In a new installation the first administrator is added; later users are not. A new installation does not send a *What's new* email. Without [SMTP settings](#smtp-in-the-app) the emails only go to the log.

## Single sign-on with the Synology SSO Server

Users can optionally sign in with their Synology account (OpenID Connect via the **SSO Server** package). Local sign-in with a password always remains available, e.g. for the superuser.

### 1. Set up the SSO Server (DSM)

1. Open the **SSO Server** package and enable **OIDC** under the services. The server URL must be reachable via HTTPS, e.g. `https://nas.example.com`.
2. Add an application (type OIDC):
   - Name: e.g. `Priscoma`
   - Redirect URI: `https://contracts.example.com/oidc/callback/` (exactly like this, with a trailing slash)
3. Note the **application ID** (client ID) and **application secret** (client secret).

### 2. Enter the settings in the app

Under **Administration › Single sign-on** (superusers only) switch single sign-on on and enter the address of the SSO server (e.g. `https://nas.example.com`), the client ID and the client secret. The page shows the **redirect URI** to enter at the provider. Changes apply immediately, without a restart.

- The **client secret** is stored in the database, never shown again and never written to a backup file.
- **Test** checks the values you entered before saving them: whether everything is filled in and whether the container reaches the key, token and user info endpoints. Whether client ID and secret are correct only shows when a user signs in – try the SSO button in a private browser window and stay logged in as superuser in the other one.
- Single sign-on can only be switched on with complete settings. The local login always stays available, so a wrong setting cannot lock you out.
- **Other providers** (Authentik, Keycloak, …): open *Advanced* and enter the four endpoints, the scopes, the signing algorithm and the claim with the user name (often `preferred_username`).

The login page then shows the button **SSO Login**. Its label can be changed on the same page or under **Administration › System** (e.g. “Log in with Synology”); leave the field empty to go back to “SSO Login”.

The SSO Server endpoints (`/webman/sso/…`) are derived from the address of the SSO server. The token, user info and key endpoints are called by the container itself, so it must be able to reach that address. If it cannot, enter them individually with an internal address under *Advanced*. The authorization endpoint must be reachable from the browser.

### Rules

- Users are matched by **user name** (claim `username` of the SSO Server), case-insensitive: Synology user `anna` signs in as Priscoma user `anna`.
- With *Create unknown users* off (default) only users created beforehand may sign in; others see an error on the login page.
- With *Create unknown users* on unknown users are created on first sign-in: groups “Benutzer” and “Alle”, no local password, never superuser or staff.
- Deactivated users cannot sign in via SSO either.
- **Log out** ends the Priscoma session only, not the SSO Server session.

## Payment methods

A contract can have a **payment method** (optional), for example PayPal or direct debit. Payment methods are master data like contract partners, categories and consumers: maintain them under **Master data › Payment methods**. Do not confuse them with the *payment interval* of a cost entry (monthly, yearly, …).

- **Create and edit:** users of the group “Benutzer” may create payment methods; the creator becomes the owner. The name is unique per owner.
- **Sharing** works as for all master data: readers may select the payment method in their own contracts, editors may also change it. The contract page links the payment method only for users who may view it; others see just the name.
- **Icon** (optional): PNG, JPEG or WebP up to 2 MB, no SVG. It is reduced to 256 pixels and stored without metadata. Icons are only delivered to users who may view the payment method.
- **Delete:** only possible while no contract uses the payment method.
- **Contract list:** the filter “Payment method” appears as soon as a visible contract has one.

**Defaults.** *PayPal*, *American Express*, *Visa* and *Lastschrift* (direct debit) are created once, as soon as there is a superuser: on the first start of a new installation, after the update from 0.1.0, and after importing a backup that has no payment methods yet. They are ordinary records: the first superuser owns them and the group “Alle” may read them, so every user can select them. Superusers can rename them, replace the icon or delete them like any other value; a deleted default is not created again. The icons are simple tiles drawn for this project, not the logos of the companies.

## Contract status

Every contract has a **status**, shown as a coloured dot in the contract lists (like a traffic light) and next to the name on the contract page:

| Dot | Status | Meaning |
|---|---|---|
| 🟢 | Active | The contract runs (default) |
| 🟠 | Notice sent | You have sent the cancellation and wait for the confirmation |
| 🔴 | Cancelled | The cancellation is confirmed; the contract ends on the date in *Cancelled as of* |
| ⚪ | Archived | The contract has ended and is only kept for reference |

**Cancelled as of** is the date on which the cancellation takes effect. Set it together with the status in the contract form.

Archived contracts are at rest:

- the **overview** does not show them and does not count them;
- the **contract list** hides them by default – choose *Archived* or *All, including archived* in the status filter;
- **totals** (contract list, contract partners, categories, consumers) never include them, even when they are shown;
- **reminders** of archived contracts are not sent. Set the status back to *Active* and they are sent again.

Contracts that are cancelled but not yet archived still count, because you usually pay until the end. Archive them once they have ended.

### Term and notice period

In the contract form under **Term** (since 0.13.0):

| Field | Meaning |
|---|---|
| Start date, term | e.g. 1 July 2025 and 24 months – the first term runs until 30 June 2027 |
| Notice period | e.g. 1 month (days, weeks or months) |
| Automatic renewal | e.g. 12 months: by how much the contract renews itself after the term if it is not cancelled |

From these the contract page shows **Current term until** and **Cancel by** (end of the term minus the notice period), also after any number of renewals. Months are counted by calendar: a day that does not exist in the target month becomes the last day of that month. The calculation goes back exactly by the notice period – check your contract for special rules (e.g. “to the end of the month”) and cancel early if in doubt. A [reminder](#reminders) can use the *Cancel by* date.

### Predecessor and successor

When a contract replaces another one (new tariff, new insurer), link them in the contract form under **Predecessor and successor**. Type a few letters of the name, the reference or the contract partner into the search field to narrow the list, then choose the contract.

- Linking works in both directions: choose a successor at the old contract, and the new one shows the old contract as its predecessor – and the other way round.
- Each contract has at most one predecessor and one successor, and a contract can never follow itself.
- Only contracts you can **edit** can be linked, because the link changes both of them. A link to a contract you cannot edit stays as it is.
- The contract page shows both links with their status; contracts you cannot see are not shown.

## Notes with Markdown

The notes of a contract, a contract partner and a consumer support [Markdown](https://commonmark.org/help/):

| You type | You get |
|---|---|
| `# Heading`, `## Smaller heading` | headings |
| `**bold**`, `*italic*`, `~~struck through~~` | **bold**, *italic*, ~~struck through~~ |
| `- item` or `1. item` | lists |
| `[text](https://example.com)` | a link (opens in a new tab) |
| `\| A \| B \|` with a line `\|---\|---\|` below | a table |

A single line break stays a line break, so notes written before 0.4.0 look the same as before. For safety, HTML in a note is shown as text and not executed, and images are not embedded (they would contact other servers when the page is opened). The short notes of cost entries and documents remain plain text.

## Documents

Every contract has a **Documents** card listing both kinds of documents together. An icon shows where each one is:

| Icon | Source | Content |
|---|---|---|
| Hard drive (blue) | **Upload** | A file stored in Priscoma |
| Archive box (green) | **Paperless** | A document in Paperless-ngx (name and document ID), see [Paperless-ngx](#paperless-ngx) |

- **Allowed files:** PDF, JPG, PNG, WebP, DOCX, XLSX, ODT, ODS, TXT and EML, up to **20 MB** each. PDFs and images open in a new tab, other files are downloaded.
- **Storage:** `data/media/documents/<year>/<reference>/<file name>`, e.g. `documents/2026/20260001/invoice.pdf`. The year is the year the contract was created (first four digits of its reference). The original file name is kept; if it already exists in the folder, a counter is added (`invoice_2.pdf`, `invoice_3.pdf`, …).
- **Access** follows the contract: readers may open and download documents, editors may add, rename and delete them. Files are only delivered after this check, never as public files.
- Deleting a document of type Upload also deletes its file. Deleting a Paperless link leaves the document in Paperless untouched.
- **Cost entries** can be linked to one document of the same contract (e.g. the invoice or the notice of a price change).

If uploads of larger files fail with error **413**, the reverse proxy limits the request size; allow at least 21 MB there.

## Paperless-ngx

Contract partners and contract documents can point to [Paperless-ngx](https://docs.paperless-ngx.com/):

- **Contract partner:** correspondent ID
- **Document of a contract:** document ID, e.g. the policy, the invoice or the price adjustment letter (see [Documents](#documents)). Since 0.9.0 an uploaded document can also have a Paperless ID, when the same file is in both places.

The IDs appear in the Paperless address bar, e.g. `…/documents/123/details` for document 123. For correspondents, filter the document list by the correspondent and read the ID from the address.

Under **Administration › Paperless** (superusers) choose how Priscoma uses Paperless:

| Mode | What happens |
|---|---|
| **Off** (default) | No links and no requests. Paperless documents keep their ID but cannot be opened from here. |
| **Links only** | IDs become links that open Paperless in a new tab, where you sign in as usual. Priscoma does not access Paperless. |
| **API** | Priscoma talks to Paperless with an API token: Paperless documents open **inside Priscoma** and uploads can be **transferred to Paperless**. |

Installations that had `PAPERLESS_URL` in `.env` start in **Links only** with that address; the variable is copied once and ignored afterwards.

### Setting up the API

1. In Paperless, create a user, e.g. **Priscoma**, and give it permission to *view* and *add* documents and tags, to *view* correspondents and – recommended – to *view* tasks. It must also be allowed to **see the documents you link** – documents owned by other Paperless users are only visible if they are shared with it (for example through a group).
2. Sign in to Paperless as that user and create an **API token** (profile › API token).
3. In Priscoma open **Administration › Paperless**, choose **API**, enter the address of Paperless and the token, and click **Test**. The test checks the connection and the tags without creating anything.

The token is stored in the database, never shown again and not part of a backup.

### Opening Paperless documents

With the API, a Paperless document opens in Priscoma: by default the PDF version Paperless created (with text recognition), or the original via **Download original**. Only the rights in Priscoma count – everyone who may read the contract can open the document, even without an account in Paperless. **Open in Paperless** next to it leads to the Paperless web interface.

### Transferring uploads to Paperless

Uploaded documents without a Paperless ID get a button **Transfer to Paperless** (editors of the contract). The background worker uploads the file with:

- the **name** of the document as title,
- the **tags** from Administration › Paperless (comma separated; missing tags are created),
- optionally a **user tag**: prefix plus user name, e.g. `CM-anna`, so you can see in Paperless who transferred it,
- the **correspondent**, if the contract partner has a Paperless correspondent ID.

Paperless processes the file in the background; Priscoma waits for the result and then stores the ID of the new Paperless document. If the same file is already in Paperless (same checksum), that document is linked without uploading it again – also when you click **Try again** after an error. Without the permission to view tasks, Priscoma finds the new document by its checksum; errors in Paperless (e.g. an unreadable file) are then only reported after an hour. Errors are shown below the document, with a button to try again. The file in Priscoma stays.

## AI assistant

Priscoma has an optional chat assistant that answers questions about your contracts (“How much do I pay for insurance per month?”). It is switched off until you configure a provider.

A superuser sets it up under **Administration › AI settings**. Then add the users who may use the assistant to the group **“KI”** (Administration › Groups); superusers can always use it. The assistant appears in the sidebar, and **Administration › System** shows its status.

**Claude specifics:** current Claude models always think before answering. Priscoma stores these thinking blocks with the conversation and sends them back unchanged, keeps the system prompt of a conversation fixed, and never changes the tool list within a conversation – Claude rejects changed histories otherwise. When calling Anthropic directly (no own address of the API), a request the model declines for safety reasons is automatically retried on Anthropic's recommended fallback model where possible; otherwise the chat shows that the request was declined.

### Mistral AI

[Mistral AI](https://mistral.ai) offers its models via an OpenAI-compatible API. Choose the provider **Mistral AI** under **Administration › AI settings**, enter your API key (from the Mistral console) and a model that supports tool calls, e.g. `mistral-medium-latest` or `mistral-large-latest`. The address `https://api.mistral.ai/v1` is used automatically.

For scans and photos, set up the [document AI](#scans-and-photos-document-ai) with the type **Mistral OCR** and the model `mistral-ocr-latest`; the same key is used. Mistral OCR reads PDF files directly (at most 8 pages) and returns Markdown.

### Ollama (local models)

With [Ollama](https://ollama.com) the model runs on your own hardware and no data leaves your network. Choose the provider **Ollama (local models)** under **Administration › AI settings**, enter the model name as Ollama knows it (`ollama list`) and leave the API key empty.

| Where Ollama runs | Address of the API |
|---|---|
| On the Docker host (e.g. the Synology) | leave empty – the default `http://host.docker.internal:11434/v1` is used (the Compose file maps this name to the host since 0.5.0; download the current `docker-compose.yml`) |
| On another computer in your network | `http://<address of that computer>:11434/v1` |
| As another container in the same Compose project | `http://<service name>:11434/v1` |

Things to check:

- **Ollama must listen on the network.** By default it only accepts connections from its own computer. Set `OLLAMA_HOST=0.0.0.0` where Ollama runs (see the Ollama documentation) and allow port `11434` only for your local network. Ollama has no login of its own; never expose it to the internet.
- **Use a model that supports tools** (function calling), for example `qwen3` or `llama3.1`; the assistant does not work without. The **Test** button shows whether the model calls the test tool.
- **Pull the model first** (`ollama pull <model>`). A model that is not loaded yet makes the first answer slow; raise `AI_TIMEOUT` ([advanced variable](variables.md#advanced)) if the first request times out.
- In **Administration › AI settings**, each AI profile can override the request timeout (1–280 seconds); an empty value keeps the global `AI_TIMEOUT` fallback. Ollama profiles also offer **Disable thinking**. Priscoma sends `reasoning_effort: none` through the OpenAI-compatible endpoint when enabled. Ollama documents its OpenAI-compatible endpoint, but does not currently list this parameter in its compatibility reference; confirm support with your Ollama version or proxy.
- **Load available models** queries the provider's model-list endpoint with the address and credentials currently entered in the profile form. You can search the returned list through the model field or type a model ID manually. Discovery is optional and has an eight-second timeout.
- Small models answer more simply and make more mistakes with documents than Claude or GPT. Uploaded files are not sent to the main model; the assistant uses the recognised text. For scans and photos you can let a vision model in Ollama read them, see [Scans and photos](#scans-and-photos-document-ai).

### Scans and photos (document AI)

Files without a text layer – scanned PDFs, photos of letters or invoices – are read with the local text recognition (Tesseract) by default. That works for clean prints, but often fails on photos, tables or skewed pages. A model that can see images reads them much better. Under **Administration › AI settings › Scans and photos (document AI)** you can set up such a model in addition to the main model:

| Field | Meaning |
|---|---|
| Model | The model that reads the pages. Empty: no document AI, only local text recognition. |
| Type of model | **Vision model**: gets an instruction with each page (most models). **OCR model**: gets only the image (e.g. LightOnOCR). **Mistral OCR**: the OCR service of Mistral, reads PDFs directly. |
| Provider | Mistral AI, OpenAI-compatible (e.g. IONOS) or Ollama. Empty: same as the main model. |
| Address of the API, API key | Empty: the address and key of the main model, if it uses the same provider. The key is stored like the main key (never shown, never in a backup). |

How it works: when an uploaded file has no text, the worker turns its pages into images (at most 8 pages, 200 dpi, scaled down to 2400 pixels), sends each page to the document AI and stores the returned text with the file. The assistant then reads that text like any other. PDFs with a text layer, text files and emails are read locally as before and cost nothing. If the document AI fails (not reachable, model cannot read images), the local text recognition takes over.

**Mistral AI** – choose the type **Mistral OCR** and the model `mistral-ocr-latest`. With Mistral as main model, provider, address and key can stay empty. PDFs go to Mistral as they are (no conversion into images, at most 8 pages); photos as images.

**IONOS AI Model Hub** – the main model stays as it is (e.g. a Llama model for tool calls); the same key works for the document AI:

- `lightonai/LightOnOCR-2-1B` with type **OCR model** – a model made for reading documents; it returns Markdown.
- Or a model whose model card lists **image input**, with type **Vision model**. IONOS rejects images for other models with error 400.
- IONOS does not accept PDF files, only images; Priscoma converts the pages. Limits per request: 12 MiB per image, 16 MiB in total – the scaled pages stay well below.

**Ollama** – pull a vision model, e.g. `ollama pull qwen3-vl:8b`, and enter it with type **Vision model**. Ollama only accepts images embedded in the request (base64), which Priscoma does. On a computer without a graphics card, reading a page can take a minute or more; reading stops after about four minutes and notes which pages were read.

**Test** has a step *Document AI*: it sends a generated image with a number and checks whether the model reads it.

**Privacy:** only the pages of files without text are sent to the document AI, nothing else. Choose a provider you trust with your documents – Mistral AI processes data in the EU, IONOS in Germany, Ollama on your own hardware.

### Settings in the app

Under **Administration › AI settings** – without a restart:

- **Connection:** on/off, provider (Claude, Mistral AI, OpenAI, Ollama or an OpenAI-compatible provider such as the IONOS AI Model Hub), model, address of the API and API key.
- Multiple profiles are supported. Set timeout and (for Ollama) thinking behavior separately for language and document AI. In the assistant chat, choose a profile for the next message; changing it preserves the conversation, and an in-flight answer is not switched.
- **API key:** it is stored in the database, never shown again and never written to a backup file. Leave the field empty to keep the stored key. An import keeps the key of the installation.
- **System prompt:** the window shows the text that tells the assistant who it is and how it should answer. Change it as you like; *Reset system prompt to default* brings back the built-in text. A few fixed rules are always added and cannot be edited (answer in the language of the user, never delete anything, changes only as proposals the user approves); the page shows them. A changed prompt applies to new conversations, existing ones keep theirs.
- **Test:** checks the selected default profiles without saving settings. It runs in the background, uses each profile's request timeout, and shows progress while a slow local model responds. A step uses at most 280 seconds per provider request so it stays within the worker limit; the Claude file upload check uses up to 140 seconds for each of its two requests.

| Test step | What it checks |
|---|---|
| Connection and answer | address, API key and model: the model answers |
| Tool call | the model can call tools (function calling); the assistant does not work without it |
| Local text recognition | reading a PDF and an image inside the container (pypdf, Tesseract) |
| Document AI | the document AI reads a generated test image (only if set up) |
| File upload to the model | a PDF is sent to the model and read – only with Claude; other providers always work with the locally recognised text |

Only the fine tuning stays an environment variable ([advanced](variables.md#advanced); apply with `sudo docker compose up -d` after a change):

| Variable | Default | Purpose |
|---|---|---|
| `AI_EFFORT` | model default | Claude only: how much the model thinks before answering (`low`, `medium`, `high`). `low` or `medium` is usually enough for questions and costs less. |
| `AI_MAX_TOKENS` | `16000` | Maximum length of one answer, including the model's thinking |
| `AI_MAX_TOOL_ROUNDS` | `8` | Maximum number of tool rounds per answer |
| `AI_TIMEOUT` | `120` | Seconds to wait for the provider |

**What it can do:** search contracts, read details, cost history, documents and reminders, calculate totals, and look up contract partners, categories and consumers – always only what the user is allowed to see.

**New contracts from documents (0.8b):** attach a file in the chat (paper clip; PDF, JPG, PNG, WebP, TXT or EML, up to 20 MB). The assistant

1. reads the text – PDF text layer, otherwise for scans and photos the [document AI](#scans-and-photos-document-ai) if set up, or the local text recognition with Tesseract (German and English); for emails the subject, sender, text and attached PDFs;
2. stores the relevant facts it found (partner, numbers, dates, amount, term …) with the file in your database;
3. checks whether a matching contract or contract partner already exists and tells you;
4. proposes what to do: attach the document to the existing contract, or create the missing partner, category or consumer and then the new contract with its first cost entry and the document.

Every proposal appears as a card listing **all values** that would be stored, with **Approve** and **Reject**. Nothing is saved before you approve; the values are checked again at that moment, with your permissions, and you become the owner of new objects. The assistant has no tools to delete anything.

Only if no text can be recognised at all is the file itself sent to the main model (Claude only, PDF and images up to 10 MB). The file stays in the conversation until you delete it; once attached to a contract, a copy is stored as a regular contract document. The assistant cannot search the internet; it tells you when data such as the partner's address is missing.

**Privacy:** the question and the contract data needed for the answer are sent to the configured provider. Conversations are stored in your own database; each user sees only their own and can delete them. If you want to keep data in Germany or on your own hardware, use a provider hosted there (e.g. IONOS) or a local model (Ollama) – for the main model and the document AI.

Answers are generated by the background worker, so the `worker` container must be running.

## Version and updates

Superusers see the installed version in the sidebar, and a hint “Update 0.x.y” with a link to the release notes when a newer version exists. **Administration › System** shows the same with the time of the last check and a button **Check now**.

Once a day the worker asks GitHub for the newest release and stores the result. Pages never ask by themselves, so they stay fast and work without internet access. GitHub sees the IP address of your server, but no data from the app. To switch the check off, use **Switch off update check** on the same page.

Updating itself stays manual: [Operations](operations.md#update).

After an update, **every user** sees a short window **What's new** once, on the first page after logging in. It lists the new features of the versions since their last visit (at most three); closing it counts as read. Users read it again under **What's new** in the user menu. New users don't see it. Members of the group **Systemmail** also get it by email ([system emails](#system-emails)). The texts are part of the app (no internet access needed); the full release notes are linked.

## Language

The interface is available in German (default) and English. Each user chooses the language under **Settings**; it applies on all devices, in the Django admin and in emails. The login page uses German.

## Reverse proxy

The app runs fine behind a reverse proxy, e.g. for HTTPS and access from the internet. The [Synology guide](installation-synology.md#6-reverse-proxy-with-https) covers the reverse proxy of DSM; this section is for other proxies. The app needs **no WebSockets** and no extra paths – the whole app is proxied as it is, at the root of its own (sub)domain. Serving it under a sub-path such as `https://example.com/contracts/` is not supported.

### What matters

| Setting | Value |
|---|---|
| **Target** | Proxy on the host: `http://<host>:8010` (the port from `ports:` in the Compose file). Proxy as a container in the same Docker network: `http://priscoma-app:8000` – the internal port **8000**, not 8010. |
| **Headers** | Pass on `Host` (the address the browser used) and set `X-Forwarded-Proto` (`https`) and `X-Forwarded-For`. Caddy, Traefik and Nginx Proxy Manager do this by themselves; plain Nginx needs the lines below. |
| **`USE_HTTPS: "True"`** | In the Compose file as soon as the app is reached via HTTPS. Without it, logging in fails with a CSRF error. |
| **`ALLOWED_HOSTS`** | Optional. If set, it must contain the domain of the proxy, e.g. `contracts.example.com`. |
| **`CSRF_TRUSTED_ORIGINS`** | Only if the proxy changes the address or the scheme, e.g. `https://contracts.example.com` (with `https://`, without a trailing slash). |
| **Request size** | Allow at least **21 MB** for uploads (documents up to 20 MB). |
| **Address of the app** | Under **Administration › Email settings** enter the public address, e.g. `https://contracts.example.com`, so links in emails are correct. |

Block port 8010 for access from outside (firewall), so the app can only be reached through the proxy. If the proxy runs as a container in the same Docker network, you can remove `ports:` from the Compose file altogether.

### Same Docker network

The Compose file creates a network named after its folder, e.g. `priscoma_default`. A proxy from another Compose project joins it like this (in the proxy's Compose file):

```yaml
services:
  proxy:
    # …
    networks: [default, priscoma]

networks:
  priscoma:
    name: priscoma_default
    external: true
```

Check the exact name with `docker network ls`.

### Examples

**Nginx**

```nginx
server {
    listen 443 ssl;
    server_name contracts.example.com;
    # ssl_certificate …; ssl_certificate_key …;

    client_max_body_size 25m;

    location / {
        proxy_pass http://priscoma-app:8000;   # or http://<host>:8010
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_read_timeout 120s;
    }
}
```

**Caddy** (`Caddyfile`, HTTPS certificate included)

```
contracts.example.com {
    reverse_proxy priscoma-app:8000
}
```

**Traefik** (labels on the service `app` in the Compose file of Priscoma; Traefik must be in the same network)

```yaml
    labels:
      - traefik.enable=true
      - traefik.http.routers.contracts.rule=Host(`contracts.example.com`)
      - traefik.http.routers.contracts.entrypoints=websecure
      - traefik.http.routers.contracts.tls.certresolver=letsencrypt
      - traefik.http.services.contracts.loadbalancer.server.port=8000
```

Traefik passes uploads of any size by default.

**Nginx Proxy Manager:** new proxy host with the domain, scheme `http`, forward hostname `priscoma-app` and port `8000` (same Docker network) or the address of the host and port `8010`. On the tab SSL request a certificate and enable *Force SSL*. Under *Advanced* add `client_max_body_size 25m;`. WebSockets support is not needed.

### Troubleshooting

| Symptom | Cause |
|---|---|
| No connection, *502 Bad Gateway* or timeout | Wrong target: in the same Docker network use `priscoma-app:8000`; from the host use port `8010`. A proxy in another Docker network cannot reach the container by name. Check that the app runs: `docker compose ps` (state *healthy*). |
| *400 Bad Request* | `ALLOWED_HOSTS` is set but does not contain the domain, or the proxy does not pass on `Host`. |
| *403 CSRF verification failed* when logging in | `USE_HTTPS` is missing, the proxy does not set `X-Forwarded-Proto`, or it changes the address: set `CSRF_TRUSTED_ORIGINS`. |
| *413* when uploading | The proxy limits the request size; allow at least 21 MB. |
| Links in emails point to the wrong address | Enter the public address under **Administration › Email settings**. |
| No connection although the app is *healthy* (Synology: “Sorry, the page you are looking for is not found”) | The port under `ports:` is bound to one IP address, e.g. `"192.168.1.10:18080:8000"`, but the proxy targets `localhost`. Use that IP address as the target, or write `ports` without an IP (`"18080:8000"`). |

Errors of the app (e.g. *400* or *403*) are logged: `docker compose logs app`. If a request does not reach the app at all, the problem lies in the proxy or the network.

## Security

- **Failed logins:** after 5 wrong passwords for the same user name from the same IP address, logging in is locked for 15 minutes ([django-axes](https://github.com/jazzband/django-axes)). Configurable with `AXES_FAILURE_LIMIT` and `AXES_COOLOFF_MINUTES`; locks can be lifted in the Django admin (see [operations](operations.md#locked-login)). Behind the reverse proxy (`USE_HTTPS=True`) the client address is taken from `X-Forwarded-For`.
- **HTTPS:** with `USE_HTTPS=True`, session and CSRF cookies are only sent via HTTPS. HSTS can be enabled with `SECURE_HSTS_SECONDS` or in the Synology reverse proxy.
- **Containers** run as a non-root user (`APP_UID`/`APP_GID`, default `1000`); the code in the image is read-only.
- **Uploads:** logos are checked (PNG, JPEG, WebP, max. 2 MB), re-encoded without metadata and only delivered to users who may view the contract partner.
- **Secrets** only in the Compose file, `.env` or the app (Administration; never shown again, never written to a backup file), never in the repository. The generated `SECRET_KEY` lives in the folder `config` (readable only by the app user) and is not part of a backup.
