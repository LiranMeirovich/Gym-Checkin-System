# Gym Check-In & Subscription System — Design Doc

Oct 7, 2026 · @Liran · Updated Oct 14, 2026 (health form, punch cards, hosting under review)

## Overview

A check-in and subscription system that runs on the gym's front-desk PC: customers scan one QR code on the wall with their own phone, the visit is logged, and a month-end report goes to the billing section.

The phone opens the gym's check-in page, which is served from the gym PC through a secure tunnel. The page recognises the phone from a login cookie saved the first time, logs the visit, and shows the customer their status. Staff (the manager and instructors) manage customers on the gym PC itself, each with their own login and permissions.

**Decisions made**

- Check-in: customers scan a fixed wall QR with their own phone (no personal QR codes, no desk scanner).
- Hosting: the system runs on the gym PC; Cloudflare Tunnel makes the customer check-in page reachable from phones. No cloud server. **Under review:** the manager wants the system always on, so it will probably move to a server (the village's server or a paid VPS). See Open questions.
- Plans: customers choose their own plan (monthly or single entry; tri-monthly was removed, decision 0058) on their phone at their first check-in of each month, which also confirms they're continuing. Punch cards are a fourth option (see Punch cards; decision 0042).
- Health form: every customer must have a valid signed health form before any check-in. It's filled in on the phone, or on a gym device at the desk (see Health form).
- Prices: the manager keeps an editable price table with one price for every plan, the same for every customer (decision 0036), and lower ones for special groups (decision 0069).
- Report: generated automatically on the 1st, emailed to the manager, and sent on to the other recipients once the manager approves it.

**Goals**

- Record every arrival (date and time) with one scan and one tap, in a few seconds.
- Keep customers logged in on their phone, so after the first visit a check-in is just a scan.
- Let customers pick and confirm their plan themselves each month, so the instructor doesn't have to.
- Let instructors handle desk work (new customers, linking phones, manual check-ins) while plan corrections, prices, reports and settings stay with the manager.
- Make sure no one trains without a valid health form, because the gym isn't insured otherwise.
- Produce and deliver the month-end report without anyone having to remember it.
- Keep data safe with automatic, encrypted, off-site backups.

**Non-goals**

- No payment processing or payment tracking. The report is send-and-go; billing is handled by a separate section.
- No app install. Customers use their phone's browser.
- No access while the gym PC is off. Customers see their status when they check in; the site is offline when the gym is closed.
- No admin access from outside the gym. Admin screens are only reachable on the gym PC itself.

## Users and roles

There are three roles. Staff (the manager and instructors) each have their own login on the gym PC, and what they can do depends on their role. Customers have no username or password and are identified by a login cookie on their phone.

| Role | How they use it | Can do |
| --- | --- | --- |
| Manager | Admin app on the gym PC, own login | Everything, including prices, reports, settings and staff accounts. One manager is the **owner** (the gym's main manager): only the owner manages other managers' accounts (decision 0039) |
| Instructor | Admin app on the gym PC, own login | Day-to-day desk work: check-ins, new customers, linking phones (see table below) |
| Customer | Own phone browser, via the wall QR | Sign themselves up; see their own status; choose their own plan once a month |

**Permissions** (*proposed*; the manager confirms the final split)

| Action | Instructor | Manager |
| --- | --- | --- |
| See the dashboard, today's check-ins, customer list and customer pages | Yes | Yes |
| See an earlier day's check-ins (a date field on the dashboard) | No | Yes |
| Manual check-in (with no plan this month, an instructor's check-in records single entry, or asks them to pick for a special group's member, decision 0069) | Yes | Yes |
| Pick a plan for a customer who has none this month | No (only for a special group's member, at a check-in) | Yes |
| See a customer's special group | Yes | Yes |
| Set a customer's special group; add and rename groups (decision 0069) | No | Yes |
| Add a customer; edit name, phone and notes (a new customer can also sign up on their own phone, decision 0035) | Yes | Yes |
| Link or unlink a customer's phone | Yes | Yes |
| See whether a customer's health form is valid and when it expires | Yes | Yes |
| Open the health form on a gym device for a customer | Yes | Yes |
| See that an under-18's form waits for a parent, and send the parent's link again or to another address (decision 0067) | Yes | Yes |
| See which forms with a "yes" wait for review; accept one without a doctor's note (decision 0041) | No | Yes |
| Add a doctor's note to a form waiting for review (the server allows instructors; only the manager's screens offer it, decision 0041) | Yes | Yes |
| View the contents of a health form | No | Yes |
| Edit a customer's date of birth (decides who signs the health form) | No | Yes |
| Change or clear a plan already chosen | No | Yes |
| Add, change or remove a guest's host after the check-in, until the month's report is approved (decision 0074) | No | Yes |
| Deactivate a customer (customers are never deleted; adding their phone again brings them back) | No | Yes |
| See prices, upcoming changes and the price history | Yes | Yes |
| Edit prices | No | Yes |
| View, edit, regenerate, approve and send reports | No | Yes |
| Settings, backups and restore | No | Yes |
| Manage staff accounts and reset their PINs (managers' accounts: the owner only; anyone may reset their own PIN; nobody else changes the owner's account, decision 0039) | No | Yes |
| View the activity log | No | Yes |

Permissions are defined in code as named permissions (e.g. `prices.edit`, `plans.correct`) mapped to roles in one place, so moving an action from one role to the other is a one-line change. Every action is checked on the server; hiding a button in the interface is never the only protection.

**Staff login and lock screen.** The admin app opens on a lock screen: tap your name, enter your PIN (at least 6 digits). The app locks again when someone presses "Lock", and on its own after a stretch without activity: 5 minutes for a manager, 60 for an instructor (instructors mostly watch the desk screen and check people in). Both times are settings the manager can change. Any session ends after 12 hours. Staff should still lock or log in as themselves, since the activity log records whoever is logged in. The header always shows who is logged in and their role. Menus and buttons a role can't use are hidden.

**Activity log.** Every change made by staff (who, what, when, before and after) is recorded, so the manager can see what instructors did. It records changes and the few sensitive reads the doc calls out (opening a health form's contents), not logins (`staff_sessions` is the login history), and it is append-only: entries are never changed or deleted, also because it may be needed as evidence, for example by the insurer (decision 0021).

**First run.** The app asks for the first manager account, which becomes the **owner**; the owner then creates instructor accounts, and may add other managers to help. There can be more than one manager but only one owner, whose account nobody else can demote, deactivate or reset (decision 0039).

**Windows account.** The PC itself has a Windows password and locks after 10 minutes idle. This is separate from the staff logins in the app.

## Architecture

One codebase runs as two web apps on a dedicated Linux server (decision 0046), first on its own and later in the town's shared server room: an admin app for staff and a public app with just the customer pages. Both listen only on the server's own `127.0.0.1`; a Cloudflare Tunnel is the one way in. The gym's front-desk PC is just a browser.

&#91;embedded content: system architecture · one server, two apps, one tunnel\]

The tunnel is an outbound connection from the server, so no ports are opened, at the gym or in the server room. Phones only ever reach the public app, at `checkin.<gym-domain>`; admin routes do not exist on that app. Staff reach the admin app from any computer at its own hostname, `admin.<gym-domain>`, behind Cloudflare Access: an email sign-in (a one-time code) for a list of addresses, lasting a month, before the staff PIN login; phones aren't supported for it for now.

| Part | Choice | Why |
| --- | --- | --- |
| Backend | Python 3.12 + FastAPI | Simple, well supported, easy for Claude Code to build and test |
| Database | SQLite (single file, WAL mode), encrypted with SQLCipher (decision 0048) | No database server; two local apps can share it safely |
| Apps | Same codebase, two instances: admin on `127.0.0.1:8000`, public on `127.0.0.1:8001` | Admin routes are never mounted on the public instance |
| Frontend | React + TypeScript (Vite), two builds (admin and public) served by each FastAPI app from the same domain, talking to a JSON API under `/api`; customer pages mobile-first | Typed end to end (types generated from the OpenAPI spec); no Node needed at runtime; works in any phone browser (decision 0020) |
| Server | Ubuntu 26.04 LTS with LUKS disk encryption and automatic security updates (decision 0053) | Long support; the disk is unreadable if the machine is stolen |
| Running | One Docker image, run by Docker Compose as `admin`, `public` and `cloudflared` on the host network, restarted automatically; data in a mounted `data/` folder (decisions 0052, 0053) | One command starts, stops or updates everything; the image never holds secrets or data |
| Tunnel | Cloudflare Tunnel (`cloudflared` as the third compose service), free plan | HTTPS handled by Cloudflare; no open ports; no static IP needed |
| Domain | A gym domain on Cloudflare, e.g. `checkin.<gym-domain>` | Needed for the named tunnel, https, Cloudflare Access and a stable QR URL; about $10–15/year |
| Scheduled jobs | A thread inside the admin app runs at startup and every hour; each job checks what's due (decision 0045) | Monthly report on or after the 1st, daily backup; catches up if the server was off |
| Off-site backups | `rclone` (a compose service) copies each night's encrypted backup to the gym's Google Drive, run by a systemd timer at midnight (decision 0053) | A copy survives a dead disk or a stolen machine; Google holds only encrypted zips |
| Email | SMTP through the gym's Google account with an app password | The admin app sends the report to the manager and, after approval, to the recipients; both apps send parents the link to sign an under-18's health form (decision 0067) |
| Admin window | Any browser on the desk PC (or another computer), at the admin app's hostname | No software to install at the desk |
| Updates | `scripts/deploy.sh` on the server: pull, build, stop, migrate, start (decision 0053) | No step skipped or reordered |
| Reports | openpyxl (Excel) + fpdf2 (PDF) | Standard, offline |

The setup itself is in `docs/server-setup.md` and `docs/docker.md`.

**Availability**: check-ins, on the phone or at the desk, work only while the server is up and both the gym and the server have internet, since the desk PC reaches the admin app through the tunnel too. If the internet is down, staff note who came in and enter them in the admin app once it's back, the same day if possible; a check-in with an earlier date and time is planned (decision 0054). After a reboot or power cut, the server waits for its LUKS passphrase before anything starts.

**Webcam (optional, not planned for now: photos are left out, decision 0022)**: browsers allow camera access on https pages, so the admin could take a customer photo from the registration screen without extra software.

## Check-in flow

A linked phone checks in with one scan of the wall QR and a tap on "כניסה" (opening the page records nothing, decision 0065); a new phone is linked once with a short code from the desk, and the first check-in of each month also asks the customer to choose a plan.

&#91;embedded content: check-in flow · link once, choose a plan once a month\]

Every check-in runs the same checks in order: **linked phone → the gym is open → valid health form → an active punch card, or else a plan for this month → checked in** (the card comes first, decision 0057). The gym is open from 15 minutes before a shift opens until it closes, by the opening hours entered on the server; outside them the check-in is refused, phone and desk alike, with no staff override, and the phone shows when it opens next and the week's hours picture (decision 0064). If the customer has no valid health form (never filled in, or expired), the phone shows the health form before anything else (see Health form).

The plan page lists the three plans with their prices; see Plans, prices and billing. A missing plan never blocks entry: a customer who backs out of the plan page can still talk to the instructor, who can check them in manually. **A missing health form always blocks entry**, by phone and manually; an under-18's form waiting for a parent's signature doesn't (decision 0067).

**The wall QR**

- Encodes one fixed URL, `https://<GYM_PUBLIC_HOSTNAME>/c` (e.g. `https://checkin.<gym-domain>/c`), printed and mounted at the entrance. It's never a setting: it always matches the hostname the public app answers on (decision 0051).
- Printed from the admin app: Settings → "Print the wall QR" (owner and managers) shows the logo or gym name, the QR, one line of text and the address, sized for one A4 page. A new domain means printing a new one.
- Anyone can open it, but only a linked phone gets checked in.
- Customers should scan with the phone's built-in Camera app, which opens the link in the main browser. Third-party scanner apps often use an in-app browser with separate storage, so the phone would look unlinked.

**Linking a phone (first visit, new phone, lost login)**

1. On the customer's page, a staff member (instructor or manager) clicks "Link a phone". The admin app shows a 6-digit code, valid for 15 minutes and usable once. Only the customer's newest code works.
2. The customer scans the wall QR. The phone isn't recognised, so the link page opens; they enter their phone number and the code.
3. The server checks both, creates a device session and sets the login cookie; the phone then shows the "כניסה" button that checks the customer in.

A customer can have up to 3 linked phones; linking a 4th unlinks the least recently used one. The customer page lists them (device, last used) with an "Unlink" button for each.

**Signing up on the phone (a new customer, decision 0035)**

1. A phone that isn't linked opens on sign-up; a customer who already has an account taps "Already a customer? Link the phone with a code from the desk" for the link page. A new customer enters their first name, last name, phone number and date of birth (the same rules as at the desk).
2. The server creates the customer and a device session and sets the login cookie, all at once. The phone then continues as a linked phone: health form, plan, check-in.
3. A number that already belongs to a customer, active or not, is refused with "go to the desk", where staff link the phone with a code. Only staff bring back an inactive customer.

The number isn't verified, and the refusal shows that a number is a customer's; both are accepted risks (decision 0035). The sign-up isn't in the activity log, since no staff member made it.

**Login cookie**

- Name `gym_device`, set by the server in the HTTP response: `HttpOnly`, `Secure`, `SameSite=Lax`, `Path=/`, `Max-Age` of 1 year, refreshed on every check-in.
- Value: a random 32-byte token. Only its SHA-256 hash is stored in the database.
- Never store the login in `localStorage`, `sessionStorage` or IndexedDB: Safari deletes script-written storage after 7 days without a visit. Server-set first-party cookies are not subject to that rule ([WebKit](https://bugs.webkit.org/show_bug.cgi?id=237350), [WebKit blog](https://webkit.org/?p=10218)).
- Customers do not need to change any Safari settings.

**Fake check-ins**

A photo of the wall QR opens the page from anywhere, so a linked phone could check in from home. Opening the page alone records nothing (the customer taps "כניסה", decision 0065), so an old tab reopened at home doesn't check anyone in; a deliberate tap from home is an accepted risk: the instructor sees every check-in live on the dashboard, and there's no benefit to the customer. If it becomes a problem, a later version can show a rotating code on the desk screen instead of a printed QR.

**Manual check-in**

From the customer list or the customer's page, a staff member clicks "Check in". The dialog shows only the name, whether the health form is valid, and this month's plan. The check-in records who did it, is logged with method `manual`, and works even when the internet is down. It follows the phone's order: the opening hours, health form, the 4-hour repeat, then a plan. If the customer has no valid health form (missing or expired), there's no check-in button: the dialog links to the health form on the desk PC, and the customer is checked in after signing (decisions 0031, 0033, 0041). With no plan this month, the manager picks one in the dialog; an instructor's check-in records single entry, and is refused if the single-entry price isn't set. For a special group's member the instructor picks too (decision 0069).

**Cancelling a check-in made by mistake** (decision 0065)

On the customer's page, the check-in history shows "ביטול" beside each check-in the owner or a manager may still cancel (`checkins.cancel`): this month's, and last month's until its report is approved and sent. After the browser asks to confirm, the check-in is cancelled: a new row, never a change, logged. It then counts nowhere: not as a single entry, not as a punch-card entry (the entry comes back), not in the report or the 4-hour repeat. It stays in the history and on the dashboard, marked "בוטלה". If last month's report was already prepared, the screen asks to prepare it again before sending. A plan chosen or a card bought with the check-in stays; the manager corrects the plan separately.

## Plans, prices and billing

Customers choose their own plan on their phone at their first check-in of each month; the system works out what each customer owes from those choices and the manager's price table. Rules marked *assumption* need the manager's confirmation (see Open questions).

*Decided in November 2026:* tri-monthly plans are removed (decision 0058) and a punch card has 15 entries and lasts the month it was bought plus two more (decision 0059), both built in December 2026; a card can be shared with one partner (decision 0057), built in December 2026. This section describes the decided rules.

| Plan | Covers | Payment in the report | Subscription end in the report |
| --- | --- | --- | --- |
| Monthly | The calendar month it's chosen in | Monthly price | Last day of that month |
| Single entry | Each visit in the month it's chosen in | Number of visits × single-entry price | Empty |

**The monthly choice**

- At a customer's first check-in in a calendar month, if no plan covers that month, the phone shows the plan page: monthly, single entry and the punch card, with their prices. Tapping one confirms it and completes the check-in. The choice doubles as the customer's confirmation to keep training that month.
- While a punch card is active there's nothing to choose; each check-in uses one of its entries. A card comes before the month's plan: a partner linked to a card during a single-entry month (decision 0057) uses the card from then on, and the visits before stay single entry.
- Once chosen, the plan is fixed for that month on the phone. Corrections are manager-only, and the row records who made them.
- Instructors never choose or change plans, except to pick one for a special group's member at a check-in (see Special groups). If an instructor checks in someone who has no plan for the month, the check-in records single entry for that month (chosen by staff, with the instructor recorded), so the visit is counted and the month is never left without a plan. A customer who wants a different plan asks the manager, who corrects it (a new row; the single-entry row is kept). Because the month now has a plan, the phone doesn't show the plan page for it.
- If the manager checks in someone who has no plan for the month, the check-in dialog asks them to pick one.
- The manager can also choose a plan on the customer page, for the current month only, if no plan covers it. The price comes from the price table; a price that isn't set refuses the choice rather than guessing one.
- With single entry chosen, every visit that month counts as one paid entry.
- A customer who doesn't check in during a month chooses nothing and doesn't appear in that month's report (*assumption*).

**Prices**

- The manager keeps one price table: each plan has one price, the same for every customer (decision 0036: the under-18 prices were dropped in November 2026), and monthly and the punch card also have a group price (see Special groups). All staff can see it on the Prices screen; only the manager can edit it.
- Each price change has a "valid from" month: the current month or up to 24 months ahead, never a past one. New prices apply from that month on; earlier months keep their old prices, so past reports never change.
- Changes are only ever added. Correcting a price or cancelling an upcoming change is another row for the same month, and the newest row for a month wins.
- The price is copied onto the customer's choice when it's made, so later price changes don't affect it.
- The system ships with no prices: a placeholder could be copied onto a real customer's choice and charged. The manager enters the real ones before launch, and a price that isn't set shows as "not set".

**Freezes** (*dropped for now*, decision 0022)

The manager probably doesn't want freezes, so none are built. A monthly customer who doesn't come in simply isn't charged anyway. If they come back, they're a feature of their own.

**History**

Choices are never overwritten. Each one is a row with plan, months covered, price and who made it, which keeps every past report reproducible. A correction is another row that names the choice it replaces (decision 0025).

**Corrections** (manager only, decision 0026)

- The manager can change or clear a choice that started in the current month. A choice that started earlier is in a past month's report and can't be changed.
- A change is a new row from the same start month, priced from the current price table like a new choice. Changing single entry to monthly covers the whole month, visits already made included.
- Clearing is a "no plan" row: it replaces the choice, has no plan or price, and covers nothing, so the months can be chosen again.
- The customer page's history shows every row and which ones were replaced.

**Punch cards** (decisions 0042, 0043; size, expiry and sharing changed by 0057 and 0059)

A punch card is 15 entries bought for one price; each check-in uses one entry, and the customer pays again only when they buy a new card.

- **Buying**: chosen like a plan, on the phone's plan page or by the manager at a manual check-in (an instructor's check-in falls back to single entry, decision 0017). The price at that moment is copied onto the card; a later price change never touches it.
- **Expiry**: fixed by the month it was bought. Bought on any day of month X, it's valid until the end of month X+2 and expired on the 1st of month X+3 (bought on 1 or 28 January, it counts through 31 March). Unused entries are lost. Before the launch (the pilot, decision 0060), a card stops counting at the end of the month before the launch month.
- **One at a time**: no new card while one is active, and never a card alongside a monthly plan.
- **Across months**: an active card covers the following months too; the check-in uses an entry with no plan page. When it runs out or expires mid-month, the next check-in shows the plan page, as at the start of a month.
- **Storage**: its own table (`punch_cards`), not `plan_choices`, because a card isn't tied to calendar months. The remaining balance is never stored: it's 15 minus the check-ins charged to the card (`checkins.punch_card_id`), so history stays intact and reports stay reproducible.
- **Report**: the card's price in the month it was bought, with its last valid day as the end date; 0 in each following month it still had entries on the 1st (decision 0044).
- **Sharing** (decision 0057): the manager or owner (`punch_cards.share`) can link one partner to an active card at the desk, from the buyer's customer page, picking them from a search. Both people's check-ins use its entries, the same day included; each needs their own valid health form; the partner chooses no plan and buys no card while it's active, and the partner's page shows the buyer's card. Linking is refused if the partner has a monthly plan this month, their own active card, or is the partner on another; single entry is allowed (the card pays from the link on). The partner can be removed only before their first check-in on the card, then the link is fixed until the card ends; both are logged. "Family only" is a gym policy the manager applies, not a system rule. On the report the partner gets a 0 row, "Punch card (shared with <buyer>)", with the card's end date, in each month they checked in on it.
- Single entry stays as it is.

**Special groups** (אוכלוסיות מיוחדות, decision 0069)

- The owner and managers name the groups in Settings and put a customer in at most one, on the customer page. Nothing about them ships in the code.
- Every group pays the same group prices, set on the Prices screen: one for monthly and one for the punch card. Until one is set, that option can't be chosen; the regular price is never used instead.
- Members have no single entry, on the phone or at the desk. When an instructor checks in a member with no plan and no active card, the dialog asks them to pick monthly or the punch card.
- Joining or leaving a group doesn't touch what's already bought. The manager can correct this month's plan; a punch card keeps its price.
- The report lists each group in its own section (see Monthly report).

**Guests** (כניסת אורח, decision 0074)

A guest is an ordinary customer on single entry, at the ordinary price, with the name of the member who brought them kept beside it.

- **On the phone**, "כניסת אורח" sits right under single entry on the plan page. It opens a screen that asks for the host's name (required) and says that all the month's visits count under this host; confirming checks the guest in. Special groups' members don't see it, since they have no single entry.
- **At the desk**, the check-in dialog has an optional host field when the check-in records a new single entry, for a guest without a phone. Instructors have it too.
- **The name is free text**, up to 60 characters. Nothing checks that the host is a member, the host isn't told, and a guest can't look members up.
- **One host for the month**, because the plan is chosen once a month.
- Every role sees the host on the guest's page, beside this month's plan and in the plan history. The owner and managers can add, change or remove it there until that month's report is approved; each change is logged. If the report was already prepared, the page asks to prepare it again.
- **Changed to monthly**, the guest has no host any more; it stays in the plan history. Changed back to single entry, the host is typed again. A correction that only updates the single-entry price keeps it.
- The report names the host in its note column (see Monthly report).

## Health form

Every customer needs a valid signed health declaration before they can train. Without one the gym isn't insured, so this is the one thing that blocks a check-in.

**On the phone**

- After linking, and whenever the form is missing or expired, the phone shows the health form before the plan page: the declaration questions, a confirmation checkbox, the customer's full name and a finger-drawn signature.
- Customers under 18 (from their date of birth) answer the questions and give a parent's email instead of signing (see "Under 18: a parent signs" below).
- The questions are the gym's official health declaration. A form with any "yes" answer still lets the customer in, and the phone shows plain success; the manager reviews it afterwards (decision 0041, replacing 0031's block until a doctor's note).
- On submit, the system stores the answers, the form version, and a PDF snapshot of exactly what was signed, so the form stays readable even after the questions change.

**On the desk PC**

- For customers without a smartphone, or who have trouble with it, staff open the same form in the admin app on the front-desk PC, and the customer fills it in and signs there (decisions 0031, 0033). There are no paper forms, and for now no gym tablet.
- Adding a customer with the "no smartphone" box ticked goes straight to the form; while the form is missing, the customer page and the check-in dialog link to it. The form screen has no staff header, and goes back to the customer page once signed.
- Signing on the PC is written to the activity log with the staff member who opened the form (never the answers). The PC never becomes the customer's device: it gets no `gym_device` cookie.

**Under 18: a parent signs** (decision 0067)

Before the launch (the pilot, decision 0071) none of this applies: an under-18 signs like an adult, no form waits for a parent, and links sent earlier stop working. From the launch month everything below applies.

1. The child fills in the questions, on the phone or at the desk PC, and gives a parent's email. They don't sign, and go straight on to check in.
2. The parent gets an email with a personal link, never an answer or the child's name. The page needs no login and shows the whole form, read-only; the parent confirms, writes their name and signs. If something is wrong they don't sign: staff have the child fill it in again at the desk, which replaces the waiting form.
3. Signing creates the form and its PDF, valid until 31 December of the year the parent signs. A "yes" reaches the manager's review only now.

- While it waits, the child may check in, until 31 December of the year the form was filled in. After that a new form is needed.
- Every staff member sees it: the child's check-ins are amber with "חתימת הורה דרושה", on earlier days too, until the parent signs. The customer page shows the parent's email, when the link was sent and whether sending failed.
- After 2 days without a signature, the child's next visit on the phone first asks them to check the address and send it again. Staff can send it again from the customer page: to the same address after 2 days or if sending failed, to another at any time (logged). Each new email cancels the older link; otherwise a link works until the form is signed, replaced or past its last day.
- The address the parent signed from is kept with the signed form, and the manager sees it there. Nothing proves it's really a parent's.
- The server refuses an under-18's own signature, on the phone and at the desk. If a child signed as an adult and staff then correct the birth date, that form stops counting: no check-in until the form is filled in again with a parent's email.

**The manager's review and doctor's notes**

- A form with a "yes" waits for the manager's review. The dashboard shows the owner and managers a "forms to review" panel; on the customer's page they open the form, then either accept it as it is or add a doctor's note. Either makes it count in full. An acceptance is recorded (who, when), logged, and never undone (decision 0041).
- Staff can add a doctor's note (a photo or scan) to a form waiting for review; the form then counts. The image is shrunk in the browser, then re-encoded on the server as a JPEG with its metadata removed. Notes are never edited or deleted (decision 0033).
- Only the manager can open a note, and every opening is logged, as with forms.

**Validity and access**

- Each form stores its own expiry date, so changing the rule never rewrites old forms. A form counts until 31 December of the year it was signed, like the official form's "valid for <year>", wherever in the year that is: one signed on 31 December lasts that day (decision 0062, replacing 0031's 12 months). So every customer signs a new form on their first visit of the year. The next scan after expiry asks for a new form; nobody needs to watch for it (decision 0041 took the expiring list off the dashboard).
- Before the launch (the pilot, decision 0060), a form stops counting at the end of the month before the launch month, whatever date it was stored with (decision 0062). The screens show that date; the signed PDF keeps its own.
- Instructors see only "valid until …" or "missing / expired"; a form waiting for the manager's review shows them as valid, and one waiting for a parent as waiting. Only the manager can open a form's contents, and every opening is written to the activity log.
- Old forms are kept (never overwritten); the newest valid one counts.
- The exact questions follow the official health declaration form the manager provides.

## Data model

One SQLite file (`gym.db`, WAL mode) with twenty-eight tables (`punch_cards` added in milestone 5, decisions 0042, 0043; its two partner tables by decision 0057; `checkin_cancellations` by decision 0065; `parent_forms` and `parent_form_emails` by decision 0067; `customer_groups` and `customer_group_changes` by decision 0069; `guest_hosts` by decision 0074). All timestamps are stored in UTC and shown in Israel local time, so daylight-saving switches never shift a check-in. Money is stored in whole agorot (integers), never as floats.

| Table | Key columns | Notes |
| --- | --- | --- |
| `customers` | id, first\_name, last\_name, phone (unique, normalised), date\_of\_birth, notes, created\_at, active | Date of birth decides whether a parent signs the health form; deactivate instead of delete (decision 0023). No photo column for now (decision 0022) |
| `customer_groups` | id, name (unique), created\_at | The special groups, named by the gym (decision 0069). Renamed, never deleted |
| `customer_group_changes` | id, customer\_id, group\_id (NULL for none), staff\_user\_id, created\_at | Append-only; a customer's newest row is their group now, and the newest before a month's end is their group in that month's report |
| `device_sessions` | id, customer\_id, token\_hash (unique), user\_agent, created\_at, last\_seen\_at, revoked\_at | One row per linked phone; at most 3 active per customer |
| `link_codes` | id, customer\_id, code\_hash, created\_by, created\_at, expires\_at, used\_at | 6-digit code, 15-minute expiry, single use; only the customer's newest code counts |
| `plan_choices` | id, customer\_id, plan (monthly / single\_entry; NULL for "no plan"), start\_month, end\_month, unit\_price\_agorot (nullable), chosen\_at, chosen\_by (customer / staff), staff\_user\_id (nullable), replaces\_id (nullable, unique) | Every choice covers one month (end\_month = start\_month, decision 0058). Append-only (triggers refuse UPDATE and DELETE): a correction is a new row pointing at the one it replaces, from the same start month, and a choice is active while nothing replaces it (decision 0025). A "no plan" row (no plan or price) clears the choice it replaces and covers nothing (decision 0026) |
| `guest_hosts` | id, plan\_choice\_id, host\_name (NULL: removed), staff\_user\_id (nullable: the customer's phone), created\_at | Whose guest a single-entry customer is (decision 0074). Append-only; the newest row for a choice counts, and a trigger refuses one on another plan |
| `prices` | id, plan (monthly / tri\_monthly / single\_entry / punch\_card), for\_groups, amount\_agorot, valid\_from\_month, created\_at | The manager's price table and its history; rows are only added. `for_groups` marks the special groups' prices; a CHECK refuses one for single entry (decision 0069). The row with the latest valid\_from\_month up to a month applies, and the newest row among those for the same month wins |
| `punch_cards` | id, customer\_id, price\_agorot, bought\_month, expires\_on, bought\_at, bought\_by (customer / staff), staff\_user\_id (nullable) | One row per card bought (decisions 0042, 0043). The price is copied in; `expires_on` is the 1st of the third month after it was bought (decision 0059; a CHECK ties it to bought\_month). Append-only; the balance is never stored |
| `punch_card_partners` | id, punch\_card\_id, customer\_id (the partner), staff\_user\_id, created\_at | A card shared with one partner, linked by staff (decision 0057). Append-only; triggers refuse the buyer as partner and a second link while one isn't removed |
| `punch_card_partner_removals` | id, partner\_id (unique), staff\_user\_id, created\_at | A link removed by mistake, at most once each. Append-only; a trigger refuses it once the partner has checked in on the card |
| `checkins` | id, customer\_id, checked\_in\_at, method (phone / manual), device\_session\_id (nullable, phone only), staff\_user\_id (nullable, manual only), punch\_card\_id (nullable) | Single-entry payments count these, leaving out those charged to a punch card. Append-only (triggers refuse UPDATE and DELETE); no link to a plan choice, since a correction changes which one is active (decision 0032). Triggers refuse a card that isn't the customer's own or shared with them (decision 0057), and a 16th entry on one card (cancelled check-ins don't count). A cancelled check-in counts nowhere (decision 0065) |
| `checkin_cancellations` | id, checkin\_id (unique), staff\_user\_id, created\_at | A check-in cancelled by the owner or a manager, at most once (decision 0065). Append-only; logged |
| `reports` | id, month, generated\_at, staff\_user\_id (nullable: the scheduled job), rows\_json | One row per generation, append-only (decision 0044): the newest row for a month is its report. `rows_json` is the snapshot the preview and both files come from; the files' paths follow from the month. The delivery steps (emailed, approved, sent) are rows of their own in `report_deliveries` |
| `report_edits` | id, month, customer\_id, amount\_agorot (NULL: back to the calculated amount), calculated\_agorot (at the time), reason (NULL only with the amount), staff\_user\_id, created\_at | What a customer pays in a month's report instead of the calculated amount (decision 0070). Append-only; the newest row per month and customer counts, applied at every generation; logged |
| `report_deliveries` | id, report\_id, kind (manager\_email / approval / recipients\_email), outcome (sent / failed, emails only), recipients\_json (the addresses at the time), staff\_user\_id (nullable: the scheduled job), at | One row per delivery step of a generation, append-only (decision 0045): the newest step of each kind for a month's newest generation is where its report stands. A regeneration has no steps, so it starts unapproved |
| `settings` | key, value | Gym name, manager email, recipient emails, lock-screen minutes (manager and instructor). The backup folder is deployment config (`GYM_BACKUPS_DIR`, decision 0049) |
| staff\_users | id, display\_name, role (owner / manager / instructor; at most one owner), pin\_hash, failed\_attempts, last\_failed\_at, locked\_until, active, created\_at | One row per staff member; deactivate instead of delete |
| staff\_sessions | id, staff\_user\_id, token\_hash (unique), created\_at, last\_seen\_at, ended\_at | One row per staff login; the `gym_staff` cookie holds the token, only its SHA-256 hash is stored. Ends on Lock, a new login, the role's idle time or 12 hours; ended, never deleted |
| activity\_log | id, staff\_user\_id, action, target\_type, target\_id, before\_json, after\_json, at | Written for every staff change, in the same transaction; append-only (database triggers refuse UPDATE and DELETE). Never holds PINs, hashes or tokens |
| `doctor_notes` | id, health\_form\_id, image (blob, JPEG), content\_type, staff\_user\_id, created\_at | The note that makes a form with a "yes" answer count (decision 0033). Append-only; re-encoded on upload; opening one is manager-only and logged |
| `health_form_acceptances` | id, health\_form\_id (unique), staff\_user\_id, created\_at | The manager accepting a form with a "yes" without a doctor's note (decision 0041). Append-only; logged |
| `health_forms` | id, customer\_id, form\_version, answers\_json, needs\_doctor\_note, signer\_name, signed\_by\_guardian, signed\_on, expires\_on, document (blob: PDF snapshot), created\_at | Never overwritten; the newest unexpired row counts, and one with `needs_doctor_note` lets the customer in but waits for the manager's review: a doctor's note (`doctor_notes`) or an acceptance (`health_form_acceptances`, decision 0041). The document is stored inside the database, not as a loose file, so it gets the same encryption and backups |
| `parent_forms` | id, customer\_id, form\_version, answers\_json, needs\_doctor\_note, filled\_on, expires\_on, created\_at | An under-18's answers waiting for a parent's signature (decision 0067). Append-only; the customer's newest one counts, and filling in again adds a row |
| `parent_form_emails` | id, parent\_form\_id, address, token\_hash (unique), staff\_user\_id (nullable: the child's phone), created\_at, outcome (sent / failed; NULL until known), health\_form\_id (nullable, unique) | One row per email to a parent; only a form's newest link works. `health_form_id` is the form signed from it, at most one per waiting form. Those last two are filled in once each; triggers refuse any other change and DELETE |

**Rules the code and database enforce**

- At most one active plan choice covers any customer-month (checked in the plan code and by a database trigger). "No plan" rows cover nothing.
- A phone number belongs to one customer, active or not, stored as E.164 (`+972…`) after the Israeli normalising rules (decision 0023).
- Login tokens, link codes and the tokens in parents' links are stored only as hashes; the plain values exist only in the cookie, on the admin screen or in the email.
- Linking has no wrong-code lockout: a code is single use, lasts 15 minutes and is replaced by the next one. Guessing is limited by rate limiting at the edge (Cloudflare), not in the app (decisions 0029, 0068).
- No check-in (phone or manual) is recorded for a customer without a valid health form on that day, or for an under-18 one waiting for a parent (decision 0067).
- A second check-in by the same customer within 4 hours of their last recorded one, in the same month, is ignored (shown as "already checked in") and doesn't count as an extra single entry or punch-card entry: leaving and coming back is one visit. The window runs from the last recorded visit, so a repeat doesn't extend it. The first visit of a month is never a repeat of the evening before (decisions 0032, 0063).
- A check-in is cancelled only by the owner or a manager, only from this month or from last month until its report is approved, and never changed: a `checkin_cancellations` row is added (decision 0065).
- A report's amounts are edited only until any generation of its month is approved, always with a reason, and a report missing an edit can't be approved (decision 0070).
- A guest's host is changed only until any generation of its month is approved, and a report with an outdated host can't be approved (decision 0074).
- Staff PINs (6–12 digits) are stored as Argon2id hashes, and 5 wrong PINs in a row (each within 15 minutes of the last) lock that account for 5 minutes; the SMTP password is kept in the OS secret store or an environment variable (TBD), not in the database.

## Monthly report

On the 1st of each month the system builds the previous month's report and emails it to the manager; the manager checks it and, if it's right, approves it, which sends it on to the other recipients.

**Steps**

1. **Generate**: on the 1st, the app builds the report for the previous month (the manager can also generate any finished month from the Reports screen). Generation runs outside any request's transaction, so check-ins aren't held up. If the PC is off on the 1st, it does this at the first startup on or after the 1st. It never generates the same month twice on its own.
2. **Email the manager**: the report goes to the manager's address with the Excel and PDF attached. Only the scheduled job's own generation is emailed; a regeneration from the Reports screen isn't (the manager is looking at it).
3. **Review**: the manager opens the report on the admin Reports screen. If something is wrong, the manager fixes the data (a plan choice, or cancels a check-in made by mistake, decision 0065) and clicks "Regenerate". Or the manager changes what a customer pays, with a reason, from the row's edit button (decision 0070): the report is generated again with it, and "Regenerate" keeps it. Once the month was approved, its amounts are locked.
4. **Approve and send**: the manager clicks "Approve and send", and the app emails the report to the recipient list in Settings. Forwarding the email by hand also works.

The dashboard shows where last month's report stands (generated, emailed, approved, sent) and flags a failed email so it can be retried.

**Columns** (one row per customer who had a plan or a punch card that month; decision 0044)

| First name | Last name | Plan | Payment (₪) | Subscription ends | Note |
| --- | --- | --- | --- | --- | --- |
| Dana | Levi | Monthly | Monthly price | 31 Oct 2026 | (empty) |
| Yossi | Cohen | Single entry | 3 × single-entry price (check-ins not charged to a card) | (empty) | (empty) |
| Maya | Katz | Punch card | Punch card price (month it was bought) | 28 Feb 2027 (bought in December: the card's last valid day) | (empty) |
| Noa | Friedman | Punch card (shared card of Maya Katz) | 0 | 28 Feb 2027 | (empty) |
| Avi | Peretz | Punch card + Monthly | Card price + monthly price (the card ran out mid-month) | 31 Oct 2026 (the latest plan's end) | (empty) |
| Tal | Mizrahi | Single entry | 1 × single-entry price | (empty) | Guest of Dana Levi |
| Rina | Shalev | Monthly | The amount a manager entered | 31 Oct 2026 | The manager's reason |

Payment uses the price saved on each customer's choice or card, never the price table. A customer with two plans in one month gets one row: the plans in the order they were made, the payments added up, and the latest plan's end date. There's no total row, on the screen or in the files (the developer's call). Special groups' members come after everyone else, in a section under each group's name, by the group they were in when the month ended (decision 0069). An amount a manager changed shows on the screen with the calculated amount crossed out, the reason and who changed it; the files have the final amount, with the reason in the note column, and never the calculated amount or who changed it (decisions 0070, 0073). The edit window tells the manager that the reason is sent, so nothing private belongs in it. A guest's note names their host ("אורח של …"), before the reason if there is one; the screen shows it under the plan (decision 0074). Everyone else's note is empty.

**Format and storage**

- Excel (.xlsx) and PDF, saved to a `reports/` folder (included in backups) and named `report-2026-10.xlsx`.
- Regenerating a past month gives the same result, because it's calculated from history, not from current state; the managers' edits are part of that history, and locked once the month was approved (decision 0070).
- Email goes out through SMTP from the gym's Google account, using an app password. It needs internet; if sending fails, the app retries at startup and every hour, and the manager can press "Send again" on the Reports screen. The SMTP settings are deployment config (`GYM_SMTP_*`) until hosting is decided (decision 0045).

## Security and backups

The public app's check-in pages are open to phones; the admin app is reachable only behind Cloudflare Access. Everything else stays on the server, protected by disk encryption and passwords, with encrypted backups off-site.

**Public app (reachable through the tunnel)**

- Mounts only the customer routes: the check-in page, the link and sign-up pages, the page where a parent signs, and static files. Admin routes are not registered on this instance, so they can't be reached even by guessing URLs.
- Listens on `127.0.0.1:8001` only; `cloudflared` is the one thing that connects to it. No router ports are opened. Both apps refuse any request that reaches them on another address, even if started on `0.0.0.0` (decision 0050).
- Shows a customer only their own name, plan and visit count, never other customers' data.
- The parent's page has no login: the link is the key, and whoever holds it can read that one child's form until it's signed, replaced or expired (decision 0067). Its token comes after the `#`, so it never reaches a server or proxy log; every link that doesn't work gets the same answer.
- Is rate-limited by IP at the edge (a Cloudflare rule in front of the tunnel; check-in isn't, since the gym's Wi-Fi shares one IP). The app itself limits only the emails to parents asked for from phones: 50 in 24 hours, 5 to one address; past that the form is saved and staff send the email (decisions 0029, 0068).
- Sends security headers (HTTPS-only in prod, no framing, a content security policy allowing only its own origin; the admin app sends them too) and, in prod, rejects requests that don't name the tunnel's hostname (`GYM_PUBLIC_HOSTNAME`) (decision 0050).
- Dependencies (Python packages, the Docker base images, `cloudflared`, `rclone`) are kept up to date; Ubuntu's automatic security updates stay on (they cover Docker too, installed from Ubuntu's packages).

**On the server**

- **LUKS** encrypts the whole disk (set up when Ubuntu is installed), protecting the data if the machine or its drive is stolen. Its passphrase is typed at the server on every boot.
- **SSH by key only**, no passwords; reachable on the local network and, from anywhere, over Tailscale, a VPN agent on the host that connects outward, so no port is open to the internet (decision 0056). Only the person running the server is in the `docker` group, which is as powerful as root.
- **Claude Code on the server** does operations only (deploys, logs, Docker, updates); code reaches the server through git. Its settings there deny reading `.env`, `data/`, the backups and the tunnel token, so customer data and keys stay out of it (decision 0056).
- **The apps run in containers** as their own non-root user, writing only to the mounted `data/` folder; `cloudflared` and `rclone` each see only their own token or config, never `.env` (decisions 0052, 0053).
- **Staff logins with roles**: every action is checked against the logged-in staff member's role, and the app locks after a few idle minutes, longer for instructors (see Users and roles).
- **Admin app** listens on `127.0.0.1:8000` only, so nothing on the local network can reach it; from outside, only through the tunnel at its own hostname (`GYM_ADMIN_HOSTNAME`) and Cloudflare Access. Access lets in only the listed email addresses, after a one-time code by email. The app itself also checks the token Access signs on every request (team, application, expiry) and refuses any request without one, so a mistake in the Cloudflare dashboard can't leave it behind the staff PIN alone. In prod it answers no other hostname, and the staff cookie is `Secure`.
- **No field-level encryption** of names or phones: it would break name search and the key would sit on the same machine anyway.
- **Whole-database encryption (SQLCipher)**: because the system now stores health forms, the whole database file is encrypted at rest, whichever hosting is chosen. Search keeps working. It protects against the file or a disk snapshot leaking; it does not protect against someone with full access to the running machine, so who has access to the host matters as much as the encryption.

**Backups**

Decision 0049 has the details.

1. On every admin app startup, and in the scheduled job's first hourly run at or after 22:00, the app makes a consistent copy of `gym.db` using SQLite's backup API (not a plain file copy while in use). The copy stays encrypted with the database key.
2. The copy, the `reports/` folder and a small manifest go into a zip encrypted with the backup password (`GYM_BACKUP_PASSWORD`, AES-256), named `gym-backup-2026-10-07-220714.zip` (local date and time). It's checked before it gets that name.
3. It's written to the backups folder (`GYM_BACKUPS_DIR`). Every night at midnight, `rclone` copies the new backups to a folder on the gym's Google Drive (decision 0053). It only adds files, never deletes or overwrites, so a wiped or tampered backups folder never reaches the off-site copy; its Google access is limited to the files it uploads.
4. The app keeps the newest backup of each of the last 30 days that have one, plus the newest of each month, and deletes the rest.
5. The dashboard shows "Last backup: 16.11.2026 09:02" to the owner and managers, and turns red if no backup succeeded in 2 days.

**Keys to keep off the server** (printed in the manager's office or in a password manager; the full table is in `docs/server-setup.md`)

- The LUKS passphrase.
- The database key (`GYM_DATABASE_KEY`, decision 0048). Without it, the database and every backup of it can't be read.
- The backup encryption password. Without it, backups can't be restored.
- The owner's PIN. Nobody else can reset it in the app; if it's forgotten, `python -m app.reset_owner_pin` on the server sets a new one (decision 0050).
- The Cloudflare account login (domain and tunnel), the tunnel token, the gym's Google account login (email, the Drive and rclone's client), and the Tailscale account login.

**Restore** is a command run on the server with both apps stopped (`python -m app.restore_backup <backup file>` in the admin container, decision 0049; `docs/docker.md`), not a menu action: swapping the database while both apps have it open isn't safe. It asks for the backup password, checks the whole backup first (password, checksums, the database key, integrity, the migration), keeps the current database and reports under a `.before-restore-` name, and swaps the backup in. Test a full restore once before going live. If the server's own backups are lost, the newest zip is downloaded from the Drive and restored the same way.

**Privacy**: store only name, phone, notes, an optional photo, the health form and, for an under-18, the parent's email address. Health information belongs only in the health form, never in the free-text notes; the notes field says so in the interface. Customers are archived, never deleted: their data, visits and activity-log history are kept, since the gym may need them later (for example for its insurer). This was decided on the advice that Israeli law allows keeping such records; confirm it with the manager before launch (decision 0021).

## UI demos

Five views cover the whole system: the customer's phone pages, the admin dashboard, the customer page, the prices screen, and the report preview. Names and numbers below are sample data.

The built screens share one look (decision 0034): the gym's logo (kept outside the repo, in each install's `branding/` folder, served at `/branding/logo`; the gym's name from settings stands in when it's missing, via `GET /api/branding`), colours taken from it as theme tokens, the Heebo font, Hebrew right-to-left, and mobile-first phone pages. The logo is also the browser tab's icon in both apps. On the phone it stands alone in the top bar and large over the check-in result (the top bar is hidden there, so it shows once). An optional background picture, `branding/background.jpg` (a tile served at `/branding/background`, reported by `GET /api/branding`), repeats faintly behind the phone pages; the admin screens don't use it yet. The demos below show content and layout, not the final look.

### Customer: phone pages

&#91;embedded content: customer phone pages · link, choose a plan, status, sample prices\]

Sign-up (with the link page as the second option, for a customer with a code from the desk) appears only on a phone that isn't linked yet; the plan page only at the first check-in of a month with no plan. Every other scan opens the "כניסה" page and, after the tap, the status page (or "Already checked in"); both show the gym's logo large, over the greeting. Pages are mobile-first, with large text and no login form.

### Admin: dashboard

&#91;embedded content: admin dashboard · sample data\]

The home screen, as the manager sees it. Instructors don't get the Reports, Staff or Settings menus or the report card, and can only view Prices. The report card shows where the latest month's report stands (generated, emailed to the manager, approved, sent); the backup card turns red if no backup succeeded in 2 days. "Locked · Unlock" opens the PIN prompt for edit mode.

A day's check-ins are split into two tabs, morning (בוקר) and evening (ערב), each with its number of check-ins; the heading keeps the whole day's number, and cancelled check-ins count in neither. The evening starts 15 minutes before the evening shift opens, by the opening hours and their changes for the date; everything earlier is the morning. Today opens on the current shift and moves to the evening by itself; an earlier day opens on the morning. A day without both shifts, or a gym with no hours entered, shows one list. Past regular hours aren't kept, so an earlier day is split by today's.

### Admin: customer page

&#91;embedded content: admin customer page · sample data\]

Everything about one customer in one place. Buttons that change data (check in, link a phone, unlink, change or clear a plan, edit profile) appear according to the logged-in staff member's role (see Users and roles). "Link a phone" shows the 6-digit code for the customer to enter on their phone; "Linked phones" lists each device with an Unlink button.

### Admin: prices

The price table, one row per plan with its price (sample prices; the real ones come from the manager). All staff see it; only the manager gets the edit form:

| Plan | Price (₪) | Special groups (₪) |
| --- | --- | --- |
| Monthly | 250 (from Nov 2026) | 150 (from Nov 2026) |
| Single entry (per visit) | 40 (from Nov 2026) | none |
| Punch card (15 entries) | 450 (from Nov 2026) | 300 (from Nov 2026) |

Editing a price asks which month it applies from and keeps the old row, so past months are unaffected. The screen also shows upcoming changes and the price history.

### Admin: report preview

&#91;embedded content: monthly report preview · sample prices\]

The Reports screen opens on the latest month with its status line. Each row's edit button changes what that customer pays, until the month is approved; "Regenerate" rebuilds it after a data fix; "Approve and send" emails it to the recipients in Settings. Any past month can be opened and regenerated with the same figures (plan names follow the current names, decision 0061).

## Open questions

Each answer replaces an *assumption* above; none of them changes the architecture, so building can start before they're settled.

**For the manager**

- [ ] Prices: the price of each plan (entered on the Prices screen before launch; none are set until then).
- [ ] A customer who doesn't come in at all during a month: really not charged?
- [x] Tri-monthly: removed (decision 0058).
- [x] Freezes: the manager probably doesn't want them; dropped for now (decision 0022).
- [ ] Report: the manager's email, and the recipients who get it after approval.
- [x] Should the report show the plan type as an extra column? Yes; two plans in one month are joined, "Punch card + Monthly" (decision 0044).
- [ ] Photos: do we want them at all? (Left out for now, decision 0022; a nullable column can be added later.)
- [x] Health form: the official declaration the gym uses (decision 0031), valid until 31 December of the year signed (decision 0062); a parent signs for a minor, from an emailed link (decision 0067).
- [ ] Health form: confirm that instructors see only valid / expired, and only the manager opens the contents.
- [x] Punch cards: 15 entries, one price, valid through the end of the month bought plus two (decision 0059), shareable with one partner (decision 0057), bought like a plan, unused entries lost, single entry stays (decision 0042).

**Setup**

- [ ] Hosting: the village's server or a paid VPS (about ₪200/year) instead of the gym PC. Waiting on the village's server manager: own VM or shared machine, root and Docker, SSH access, open ports, uptime, and who else can access the data. If it moves to a server, the Architecture, Security and Operations sections change (Docker, a reverse proxy, admin access through Cloudflare Access, off-server backups).
- [ ] Which domain to buy for the check-in address, and who owns the Cloudflare account.
- [ ] Does the gym PC have Windows Pro (for BitLocker)? Which Google account owns the backup folder and sends the report emails?
- [ ] How reliable is the gym's internet? Frequent outages would mean more manual check-ins and delayed report emails.

**Roles**

- [ ] Confirm the instructor/manager permission split in Users and roles. Anything missing that instructors should or shouldn't do?

## Implementation plan

Build in six milestones, each usable and testable on its own; hand them to Claude Code one at a time.

1. **Foundation**: project layout, settings, SQLite schema and migrations, first manager account on first run, staff accounts with roles and server-side permission checks, the activity log, and the two app entry points (admin and public) sharing one core package. It ends with the frontend foundation: the React + TypeScript project with its admin and public builds, served by the two apps, with the first screens (setup, login) moved to React (decision 0020).
2. **Customers, prices and plans**: customer create/edit/archive with date of birth, the price table with valid-from months, plan choices and corrections, and the monthly plan logic, with unit tests for every rule in Plans, prices and billing. Split into four features (decision 0022): Customers, Prices, Plan choices and monthly status, Plan corrections. Each ships its core logic, admin JSON routes and a plain, unstyled React page; freezes are dropped for now.
3. **Phone linking and check-in**: link codes, device sessions and the login cookie, the public check-in, link, health form and plan-choice pages, status pages, the health-form block, double-check-in guard, and manual check-in with plan selection and the health form on the desk PC. Split into four features, phone path first (decision 0028): Phone linking, Health forms on the phone (the official form's questions, decision 0031), Phone check-in and plan page, Manual check-in, doctor's notes and the form on the desk PC (decision 0033); then self sign-up on the phone (decision 0035).
4. **Admin screens**: dashboard with live check-ins and the manager's forms to review (decision 0041), customer list with search, customer page with linked phones, health-form status and plan history, prices screen, settings, staff accounts, lock screen, menus filtered by role, building on the pages from milestones 2 and 3. The styling pass comes first, before milestone 3's last feature (decision 0034): the look is designed once with the `frontend-design` skill and applied to every existing screen, admin and customer (including the milestone 3 phone pages); the new screens here use it. Test every manager-only action as an instructor and confirm it's refused. Split into five features (decision 0037): Activity log screen and role-filtered menus, Staff accounts, Settings, Customer list search and filters, Dashboard; no "customer mode" for the form on the desk PC (staff stay with the customer).
5. **Punch cards and report** (decision 0042): punch cards first (the card, buying it on the phone or at the desk, check-ins using its entries), then the report: payment calculation from plan choices and check-ins, Excel and PDF export, automatic generation on or after the 1st, email to the manager, Approve and send to recipients, regenerate. Unit tests with fixed sample data for each plan and edge case. Split into three features (decision 0043): punch cards; the report (calculation, the manager's Reports screen with a preview and Regenerate, Excel and PDF); report delivery (generation on or after the 1st, email, Approve and send, the dashboard's report card).
6. **Operations**: database encryption (SQLCipher), encrypted backups and restore, hardening, a printable wall-QR page, Docker packaging, then on the server: its setup (Ubuntu with LUKS, the named Cloudflare tunnel on the gym domain, email, off-site backups to the gym's Google Drive, a deploy script and the setup guide), remote access to the admin app behind Cloudflare Access, remote access to the server over Tailscale, and the launch checks (decisions 0046, 0047, 0052, 0053, 0056). All deployment testing happens here, through the chosen host: proxy headers, https and the login cookie on real phones, and edge rate limiting (decisions 0029, 0030).

**Notes for Claude Code**

- Suggested layout: `app/core` (database, models, plan and price rules, reports, email), `app/admin` (JSON routes), `app/public` (JSON routes), `frontend/` (React + TypeScript, admin and public builds), `tests/`.
- Run locally: admin with `uvicorn app.admin.main:app --host 127.0.0.1 --port 8000`, public with `uvicorn app.public.main:app --host 127.0.0.1 --port 8001`.
- Test on a real phone before the domain exists with a temporary quick tunnel: `cloudflared tunnel --url http://127.0.0.1:8001`.
- Never bind either app to `0.0.0.0`, and never register admin routes on the public app.
- Keep the login only in the server-set `gym_device` cookie; no `localStorage`.

**Testing priorities**: the report calculation, the subscription status logic, and the linking and cookie flow carry the real risk, so they get the most tests. Test the cookie on an iPhone with Safari specifically. Run a two-week pilot alongside the current process and compare the first real report by hand before switching over.

## Alternatives considered

Two other setups were weighed and set aside; both reuse the same data model, plan and price rules, and report.

| Option | How it works | Why not chosen |
| --- | --- | --- |
| Personal QR + desk scanner | Each customer carries their own QR (phone screenshot or card); a USB scanner at the desk reads it; the status shows on the desk screen | Works fully offline and needs no domain, but customers get no status on their own phone |
| Cloud server | The whole system runs on a rented server; the gym PC uses it in a browser | Customers could check from home, but it costs about $5–6/month, the admin also needs internet, and the system must be hardened as a public server |

If the personal-QR option is ever revisited: QR tokens must be digits only. A keyboard-mode scanner types characters as keystrokes, and with the Hebrew keyboard layout active, letters arrive as Hebrew characters.
