# InsightIQ demo script: "From alert to action"

A 3-minute recorded demo for heads of fraud and heads of data at banks and fintechs.

**The one thing to remember:** your team and AI can work on your lakehouse data safely, because AI
proposes and a person decides.

**Status:** the screens, buttons and demo data exist today. The object model, the analyst user and the guard
still have to be made: do the [setup](#setup-before-recording) first.

## The story

Nina Novak's account receives four transfers just under 10,000 in two days, and almost all of the money
is withdrawn in cash. A guard flags the account, an analyst investigates it, AI proposes a freeze, and the
analyst approves.

## Script

| Time | On screen | Say |
|---|---|---|
| 0:00–0:20 | Nina's account page, still. Title over it: *From alert to action, on your own lakehouse* | "An account gets flagged. Is it a customer moving savings, or money that needs stopping? Today that answer often means several systems, a few SQL queries, and a wait for the data team. Here it is in one place." |
| 0:20–0:45 | **Object Model**: the graph of Customer, Account and Transaction. Point along the two links | "This is InsightIQ. It sits on the Delta tables you already have, and turns them into things your business recognizes: customers, accounts, transactions, and how they connect. The tables are read in place. You don't migrate your lakehouse." |
| 0:45–1:10 | **Entity Guard** → **Activity**. Point at the row *Flag for review: status → under review*, then click the account | "Entity Guard watches for patterns you define. This one looks for incoming transfers just under ten thousand. It found one, marked the account for review, and recorded what it did and why." |
| 1:10–1:40 | The account's **links** tab: **transactions**, then **customer**. Open Nina; point at the masked email and phone | "The analyst sees the whole picture without writing a query. Four transfers in two days. Then cash withdrawals. One click, and here is the customer. Email and phone are masked, because this analyst doesn't need them." |
| 1:40–2:20 | Back to the account. In **AI Assist** ask: *Summarize this account's transactions. Should it be frozen?* Cut the wait. Show the answer, then the proposed action card | "Now ask AI. It works with this analyst's permissions, and fields marked sensitive are hidden from it. It reads the transactions, explains what it found, and proposes freezing the account. Proposes. Nothing has changed yet." |
| 2:20–2:45 | Pause on the card's reason. Click **Apply**. Open the **history** tab: *Change status* and *Flag for review* | "The analyst reads the reason, and decides. Apply. And the history shows it all: what changed, when, under whose name, and why. When an auditor asks, the answer is already there." |
| 2:45–3:00 | End card: logo, *Your lakehouse. Your rules. AI that asks first.*, contact address | "InsightIQ. Your data stays in your lakehouse, and people stay in charge. Bring us one use case, and let's try it on your data." |

### If the AI answers differently

Its wording changes every time, so rehearse and keep the best take. If it gives no proposal, ask: *Propose
freezing this account, with the reason.* Don't edit the recording to show an answer it didn't give.

## Setup before recording

Use the **demo workspace** (`prooflix-assets-bundle/workspace/demo`, listed as *demo* in Workspace → Switch
workspace), so your own objects, guards and history stay as they are.

**1. Demo data**

Run the pipeline **Demo 1 - reset data**. It builds `demo.silver.customers` (200), `accounts` (300) and
`transactions` (5,000), all synthetic, with nothing suspicious in them. Later, **Demo 2 - load a case** adds one
customer's transactions, dated over the two days before you run it:

| When (UTC) | Type | Amount (EUR) |
|---|---|---|
| Day 1, 09:12 | transfer_in | 9,850 |
| Day 1, 11:40 | withdrawal | -9,500 |
| Day 1, 15:05 | transfer_in | 9,700 |
| Day 1, 17:30 | withdrawal | -9,800 |
| Day 2, 08:55 | transfer_in | 9,900 |
| Day 2, 10:20 | withdrawal | -9,400 |
| Day 2, 13:15 | transfer_in | 9,600 |
| Day 2, 16:45 | withdrawal | -8,900 |

In: 39,050. Out: 37,600. The balance goes from 1,240 to 2,690. No other transfer is above 2,000, so the guard
finds only the loaded cases. Case 1 is Nina Novak (account 5001); cases 2 (Leo Moreau, 5002) and 3 (Clara
Fischer, 5003) have the same amounts, for retakes.

**2. Object Model**

- Sources: the three `demo.silver` tables. Titles: `full_name`, `account_name` and `transaction_id`.
- Customer → **accounts** → Account → **transactions** → Transaction, with reverse links `customer` and `account`.
- Keep the properties in the tables' column order: the links tab shows only the first four after the title, and
  for Transaction those are time, type, amount and description.
- Mark email, phone and date of birth as sensitive.
- Turn on **Open to AI Assist** for all three types.
- Two actions on Account, both allowed for the analyst and both requiring a reason:
  **Flag for review** (`status`: *under review*) and **Change status** (*active*, *frozen*, *closed*).

**3. Analyst user**

- Not an admin, because admins see sensitive values. Needs the Objects and Object Model tabs.

**4. Guard**, created while signed in as the analyst (users see only their own guards)

- Name: *Transfers just under 10,000*. Kind: **Objects enter a set**.
- Set: Transaction where type is `transfer_in`, amount is at least 9,000 and below 10,000 → **account**.
- Action: **Flag for review**. Reason: *Incoming transfer between 9,000 and 10,000*.
- Click **Check now** once **before** loading a case: the first check only notes what is already there. Run
  **Demo 2 - load a case** with `case` 1, then click **Check now** again.
- For a retake, load case 2, then 3. Resetting the data doesn't undo an action: an account's status and history
  stay in the object model's database.

**5. Recording**

- 1920×1080, light theme, browser zoom 125%, notifications off, no bookmarks bar.
- Record the screen first and the voice after. Add captions: many people will watch without sound.

## What not to claim

| Avoid | Why | Say instead |
|---|---|---|
| "It detects fraud" | The guard matches a rule you define | "It flags the patterns you define" |
| "It spots repeated transfers" | This guard fires on a single matching transfer | "Transfers just under ten thousand" |
| "Your data never leaves" | AI Assist sends the non-sensitive values it reads to Claude, and fast search keeps a copy in OpenSearch | "Your tables stay in your lakehouse" |
| "It freezes the bank account" | The change is recorded in InsightIQ; nothing is written to the core banking system | "It marks the account as frozen", and explain the integration |

## Questions to expect

- **What does the AI see?** Only types an admin opened to it, with the user's permissions. Sensitive fields are
  masked, but other values it reads are sent to Claude.
- **Can AI act alone?** No. AI Assist only proposes. Guards do run actions automatically, but those are rules a
  person wrote, not AI.
- **Does Apply freeze it in our core system?** Not today. Writeback to outside systems isn't built.
- **How is this different from Palantir Foundry?** It's a smaller ontology layer on your own lakehouse. See
  [the comparison](../insightiq-vs-palantir-ontology.md).

## Live version (15 minutes)

1. Ask for 3 minutes on how they investigate a flagged account today.
2. Run the same story in 7 minutes, letting them choose the AI question.
3. Spend 5 minutes on: *Which case would you try this on first, and who would need to approve a pilot?*
