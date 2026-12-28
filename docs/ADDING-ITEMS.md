# Adding Items to the Inventory

This guide covers the data format and field conventions for inventory items, and
how to add a single found item and (optionally) contribute it upstream — without
going through the full shopping pipeline. For the bulk, receipt-driven workflows
(processing a shopping trip, processing a batch of container photos) see the skill
files under `claude-skills/`.

## Adding an item from the CLI

The preferred way to add an item is `inventory-md add`, which appends a
correctly-formatted line to a container's section and runs the quality checks
(duplicate `ID:`, food-without-`bb:`, category resolution) as part of the write:

```bash
inventory-md add food1 --category milk --bb 2026-07 --volume 1l "Whole milk 1l"
inventory-md add food1 --category potatoes --bb 2026-09 --est --mass 1200g Potatoes
inventory-md add A2 --category hammer --id bosch-hammer "Bosch hammer"
```

- `--id` is optional; if omitted a readable ID is generated from the category
  leaf, with the date appended for food (e.g. `milk-2026-06-14`).
- Food items without a `--bb` are rejected (pass `--no-bb-check` to override, e.g.
  for fresh produce that will be dated later via `inventory-md lookup`).
- An unresolved category is a warning; `--strict` turns it into an error.

These commands work on the inventory given with `-d DIR`; without it, on the
one in the current directory, or, if there is none there, on the
`inventory_file` in the configuration (see "Where the inventory is" in the
README).

The rest of this document describes the underlying line format, for reference and
for hand-editing.

## Correcting an existing item line

`add` is append-only, so use `inventory-md edit ID` to change a field on a line
that is already in the file — a mistyped EAN, a best-before that turned up on a
label photo after the import, a shop-local barcode that needs its chain prefix:

```bash
inventory-md edit bacon-2026-07-09 --ean 4056489080510 --bb 2026-07-24
inventory-md edit yogurt-2026-07-21 --est          # the date was a guess, not printed
inventory-md edit milk-2026-07-21 --no-est         # …and back again
inventory-md edit pork-belly-2026-07-21 --mass 800g --dry-run
inventory-md edit drill-bosch --tag condition:used --price EUR:89/pcs
```

- Supported fields: `--category`, `--name`, `--note`, `--ean`, `--isbn`, `--bb` (with
  `--est`/`--no-est`), `--qty`, `--mass`, `--volume`, `--price`, `--value` and
  `--tag` (repeatable — the given tags *replace* the item's existing ones).
- An empty value removes a field: `--bb ''` drops the best-before (rejected for
  food unless `--no-bb-check`). `--category` cannot be removed.
- `--est`/`--no-est` on their own flip the `:EST` marker on the date already on
  the line; with `--bb`, a date may also carry its own suffix (`--bb 2026-08:EST`).
  A suffix that contradicts `--no-est` is an error, never a silent pick.
- Fields already on the line are substituted where they stand, so the line's own
  field order survives; new fields are inserted at their canonical position.
  Indented sub-bullets and the rest of the file are untouched.
- The ID must match exactly one item bullet: an unknown ID, or a duplicated one,
  is an error rather than a guess.
- The same QA as `add` applies (category resolution, `--strict`,
  food-without-`bb:`), and `--dry-run` shows the before/after line without writing.

## Moving an item between containers

When you repack physical storage — emptying a shelf into a crate, consolidating
boxes — use `inventory-md move` instead of hand-editing, which risks duplicating a
line or orphaning its sub-bullets:

```bash
inventory-md move wd40-200ml TB-23            # relocate the item into TB-23
inventory-md move sealant-soudal TB-24 --dry-run   # preview source → destination
```

- The destination container must already exist (create the section first).
- Only items that exist as a single `ID:` bullet can be moved; free-text list
  entries without an ID are not addressable. Any indented sub-bullets under the
  item move with it.
- `--dry-run` reports the source and destination container and the line that would
  move, without writing.

## Removing an item

When something is used up, thrown away or given away, delete its line with
`inventory-md remove` rather than by hand:

```bash
inventory-md remove milk-2026-07-21                 # delete the line and its sub-bullets
inventory-md remove eggs-2026-07-21 --all --dry-run # preview removing a qty>1 item
```

- Anything not in the inventory counts as consumed. There is no separate log:
  the git history of `inventory.md` records when each `ID:` disappeared, and
  purchase-pipeline's `ledger.py consumed` joins that to the purchase. Commit
  after removing.
- An item with `qty` above 1, or a `qty` that is not a plain number (`qty:4-5`),
  is refused unless `--all` is given. To use up part of it, use
  `inventory-md edit ID --qty N`.
- A bullet with other `ID:` items nested under it is a container, and is refused
  outright: move or remove those items first, or they would all be counted as
  consumed.
- Unknown or duplicated IDs are errors; `--dry-run` shows what would go.

## Looking up a barcode (EAN)

Before adding a barcoded item, check whether the product is already known. Ask
**tingbok** — it is the single source: it answers from its own records and
transparently delegates to Open Food Facts when it doesn't know, so there is no
need to query OFF directly. This is **product/EAN** lookup — distinct from the
`/api/lookup/LABEL` *category* resolution described under
[Categories](#categories); do not use the category endpoint for an EAN.

```bash
inventory-md ean EAN                 # inventory first, then tingbok
inventory-md ean EAN --json
inventory-md ean EAN --no-tingbok    # offline: do we already have one?
```

Prefer this over a raw `curl`: it needs no hostname, is one less permission
prompt in an unattended run, and it answers *both* questions — "what is this
product" and "do I already have one, and how old is it". Matching ignores
separators and the shop-name prefix on
[shop-local codes](#shop-local-codes-prefix-with-the-shop-name), so `40853712`
finds `lidl-40853712`. Exit status is 1 when a barcode is known neither locally
nor to tingbok.

Search by receipt name has no subcommand yet:
```bash
curl -s "https://tingbok.plann.no/api/ean/search?receipt_name=NAME"
```

From a photo, extract the barcode and look it up in one step:
```bash
scripts/extract_barcodes.py --lookup EAN
scripts/extract_barcodes.py --best-before PHOTO.jpg --json   # also OCRs the best-before
```

A photo can decode to **more than one checksum-valid EAN**, because an EAN-13
misdecode recomputes the check digit — a valid checksum is not evidence of a
correct read. The extractor decodes each image several ways and discards reads
that don't corroborate; when it cannot tell which candidate is real it emits a
single `tag:TODO … -- needs review: conflicting barcode reads` block listing
them, rather than two item lines that both look legitimate. Never pick one of
those candidates by eye — resolve it with `inventory-md ean` on each.

A `tag:TODO -- barcode-like pattern detected, but nothing decoded` block means
the photo has a barcode that zbar could not read at all (torn, occluded,
blurred, or missing the quiet zone). Read the digits by hand and use
`inventory-md ean`. Only EAN/UPC barcodes are spotted, and not one blurred so
far that its thin bars merge, so no such block does not prove the photo has no
barcode.

If tingbok returns "not found" (it found nothing and OFF has nothing either), the
product is new: add it to the inventory now (above), and consider contributing it
upstream ([below](#publishing-a-found-item-upstream)).

### Shop-local codes: prefix with the shop name

Not every code in the `EAN:` field is a global GTIN. Many shops sell items that
carry a shop-local identifier and no global barcode. Any such code must be
namespaced as `EAN:<shop>-<code>` (lowercase shop name). Two common patterns —
both apply to *any* shop, not just the examples given:

* **Shop catalogue / article numbers** — not scannable barcodes at all. E.g.
  Biltema `Art. 46-3491` → `EAN:biltema-463491` (drop the internal hyphen);
  likewise Clas Ohlson, Praktiker, etc.
* **In-store barcodes** in the GS1 restricted range (first digit `2`), used by
  many retailers for by-weight / loose goods. E.g. a Lidl weighed-goods code
  `20241988` → `EAN:lidl-20241988`.

Use whichever shop the item actually came from as the prefix (`biltema-`,
`lidl-`, `kaufland-`, `praktiker-`, …).

Why prefix: these numbers are **not globally unique** — different chains reuse
the same number for different products — so the shop name is needed to
disambiguate. (The bare code may still resolve in Open Food Facts; many in-store
codes do. That is *why* the prefix matters.) tingbok stores such codes under the
same shop-prefixed key; a real GTIN never contains a hyphen. `check_quality.py`
warns about any un-prefixed shop-local code.

## Item Line Format

Items are bullet points inside a container section in `inventory.md`:

```markdown
## ID:container-id Container description

* category:CONCEPT ID:item-id EAN:EANCODE bb:YYYY-MM qty:N mass:Xg PRODUCT NAME -- NOTE
```

Fields may appear in any order but the product name, and the note if any, should
come last.

### The text is the product's name, and it is published

On a line with an `EAN:`, the free text is the **name of the product**, not a
description of your copy of it. Where tingbok has no name for that EAN,
`inventory-md parse` sends the text there, and tingbok is a public database
shared by everyone.

Write what would be true of any copy in any shop: brand, product, variety, size,
in the original language and/or English. `Tastino wheat & rye rusks 360g` is a
name; `rusks (3 packs opened, spread over food1)` is not. The same rule makes
items without a barcode easier to find, so follow it there too.

What another field can hold never goes in the text:

| About your copy | Goes in |
|---|---|
| how many, "2 packs", "5 of 16 bought" | `qty:` |
| best-before date, "expired", "date not legible" | `bb:` (`:EST` when not read off the product) |
| used, opened, rusty, broken | `tag:condition:…` |
| where it is, or was moved from | the container it is listed under; git has the history |
| price, discount | `price:` |
| date bought or added | the ID (`rusks-2026-10-28`) |
| shop, order number, text on the receipt | the shopping staging file and the purchase ledger |
| anything else: "left by a guest", "for the genoa sheets" | a note after ` -- ` |

A note goes last, after ` -- ` with a space on both sides. It is shown and
searched like the name, but never sent to tingbok. It is plain text: `EAN:`,
`mass:` and the like are only read before the ` -- `. `inventory-md add` and
`edit` take it as `--note`, and `edit --name` leaves it alone.

```markdown
* category:rope ID:seastar-12 EAN:4046882008310 Liros Seastar 12 mm -- for the genoa sheets
```

## Field Reference

| Field | Required | Description |
|-------|----------|-------------|
| `category:` | Yes | What the item IS (see [Categories](#categories)) |
| `ID:` | Yes | Unique identifier for cross-referencing |
| `tag:` | Optional | Attributes: condition, ownership, colour, etc. |
| `qty:` | Optional | Count of identical items. Omit it when the count is unknown — do **not** write `qty:1` as a placeholder. `qty:1` asserts *exactly one* (one carrot); a missing `qty` means "an unknown/unspecified amount" (a bag of carrots, count not recorded). See the [divisor convention](#quantities-and-measurements) for weighed goods. |
| `mass:` | Food: this or `volume:` | Net mass per unit (e.g. `mass:500g`, `mass:1.2kg`) |
| `volume:` | Food: this or `mass:` | Volume per unit (e.g. `volume:1l`, `volume:400ml`) |
| `bb:` | Food/perishables | Best-before date (see [Best-before dates](#best-before-dates)) |
| `price:` | Optional | Price at purchase point (e.g. `price:EUR:2.49/pcs`) |
| `value:` | Optional | Sujective value estimate |
| `EAN:` | When known | Product barcode |
| `ISBN:` | When known | For books |

An item line may cover multiple identical items (e.g. six cans of beans). If items on the same line differ in expiry date or purchase price, split them onto separate lines.

Each line should have a unique ID.  If none is given, then use something readable (i.e. `id:dads-yellow-jacket`.  For food items, consider postfixing the ID with purchase/discovery date.  `id:carrots-2026-05-09`.

## Categories

A **category** classifies what an item IS — `milk`, `hammer`, `trousers`, `multimeter`. Every item should have at least one.  Tags rather than categories should be used for properties like ownership, color, condition, etc) can be

Use the `category:` prefix.

```markdown
* category:milk
* category:hammer
* category:potatoes
```

**Syntax details:**
- Simple label: `category:potatoes` — preferred
- Full path: `category:food/vegetables/potatoes` — allowed
- Multiple categories: `category:oatmeal,breakfast` — comma-separated
- Hierarchical disambiguation: use `category:hardware/nut` or `category:food/nuts` rather than `category:nuts`

All categories should be resolvable through Tingbok:
```
https://tingbok.plann.no/api/lookup/LABEL
```

**Be as specific as possible**.

**Examples:**
- **Don't use:** `category:vegetables`, `category:fruits`, `category:hardware`
- Dairy: `category:milk`, `category:cheese`, `category:yogurt`
- Vegetables: `category:potatoes`, `category:onions`, `category:carrots`
- Bread: `category:bread`, `category:baguette`
- Condiments: `category:soy sauce`, `category:ketchup`, `category:mayonnaise`
- Seafood: `category:salmon`, `category:tuna`, `category:shrimp`
- Tools: `category:hammer`, `category:drill`
- Clothes: `category:clothes/winter`, `category:trousers`

## Tags

Tags describe attributes of an item — condition, ownership, colour, size, intended user, etc. Use `tag:` prefix. Multiple tags are allowed.

```markdown
* category:trousers tag:old tag:children Winter trousers, size 128
* category:drill tag:brand:makita tag:condition:used Makita drill
```

Common cross-cutting tags: `tag:TODO` (needs review), `tag:condition:new`, `tag:condition:used`.

## Quantities and Measurements

- `qty:N` — number of identical items (e.g. `qty:6` for six tins)
- `mass:Xg` / `mass:Xkg` — **net mass per unit**. Use `mass:total/qty` for non-uniform items.
- `volume:Xl` / `volume:Xml` — volume per unit. Use for liquids; rarely combined with mass.

**Divisor convention** for non-uniform items: if 1.2 kg of onions were bought, counted as six, and four remain, write `qty:4 mass:1200g/6` — the average mass per onion is 200 g, giving ~800 g estimated total.  If the quantity of onions is unknown, then use just `mass:1200g`.

The divisor is for non-uniform items only.  Uniform, packed goods are written per unit — `qty:3 mass:100g`, never `mass:300g/3` — and a divisor on an item with an `EAN:` is flagged by `inventory-md-check-quality`.  `inventory.json` marks an averaged amount with `mass_averaged` or `volume_averaged`, and such an amount is not reported to tingbok, whose quantity is the size of one pack.

Do not round weights down to zero (e.g. 43 g of garlic → `mass:43g`, not omitted).

**Estimated amounts** take the same `:EST` suffix as an estimated best-before
(see below): `mass:300g:EST` for a cabbage nobody weighed, `qty:20:EST` for a bag
of tea lights not counted one by one.  The suffix goes last, after any divisor
(`mass:1200g/6:EST`).  An estimate still counts in the shopping list — it is the
best number there is — but `inventory.json` marks it with `mass_inferred`,
`volume_inferred` or `qty_inferred`.  With `inventory-md add`/`edit`, pass the
suffix inline: `--mass 300g:EST`.

## Best-before Dates

Food and perishable items should include a `bb:` field.

**Formats:** `bb:YYYY-MM`, `bb:YYYY-MM-DD`, `bb:YYYY-MM-DDTHH:MM`

If the date is estimated rather than printed on the product, append `:EST`:

```markdown
* category:milk bb:2026-06-12 Whole milk 1l
* category:potatoes bb:2026-08:EST qty:4 mass:1200g/6 Potatoes
```

In a staging file the estimate may be spelled either way — `bb: 2026-08:EST`, or
`bb: 2026-08` plus a separate `bb_est: true` — and both produce a `bb:…:EST`
line. A `:EST` suffix contradicted by `bb_est: false` is a hard error, never a
silent pick: recording a guess as a hard date is the outcome that must not happen
quietly. To flip the marker on a line that is already in the inventory, use
`inventory-md edit ID --est` / `--no-est`.

Note: Norwegian law distinguishes a soft "best before (often still good)" from a hard "use by (safety deadline)". No convention exists yet in this system to distinguish them.

**Typical shelf-life estimates** (for `:EST` use):
- Fresh milk: ~10 days from purchase
- Potatoes (cool/dark): ~3 months
- Chocolate: ~6–8 months
- Fresh bread: 3–5 days
- Bananas: 5–7 days

To find expiring items:
```bash
cd $INVENTORY_DIR
inventory-md parse --auto
inventory-md expiring             # items already expired
inventory-md expiring --limit 10  # top 10 soonest to expire
inventory-md expiring --before 2026-06
inventory-md expiring --today 2026-06-20  # count from that day, not from today
inventory-md expiring --food      # food only (uses vocabulary.json)
inventory-md expiring --all       # everything with a best-before date
inventory-md expiring --container food4 --before 2027-01  # in food4 and all below it
inventory-md expiring -C food4 -C fridge --limit 5        # first 5 to expire in either
```

`--container`/`-C` takes in sub-containers at every level (kitchen > fridge >
drawer), whereas `inventory-md container` lists only the direct ones;
`--no-children` leaves them out in both. An unknown container ID is an error.

To resolve specific items (including fresh produce with no best-before date yet),
use `inventory-md lookup`:
```bash
inventory-md lookup --id bacon-pikok --match onion --match tomato
```

The `scripts/find_expiring_items.py` and `scripts/lookup_items.py` wrappers accept
the same arguments and call these subcommands.

## Price and Value

- `price:CURRENCY:AMOUNT/UNIT` — what was paid (e.g. `price:EUR:2.49/pcs`, `price:NOK:49.90/kg`)
- `price:CURRENCY:AMOUNT` — The `/pcs` is optional.  It's informative if the avocadoes are sold per piece, but not so much if buying a bathtub, laptop or winter jacket.
- `value:CURRENCY:AMOUNT` — a subjective value estimate

When buying a bundle, record the **net per-unit price** (total paid ÷ quantity), not the list price.

A price that was not read off a receipt or price tag — remembered, or looked up
afterwards — gets the `:EST` suffix: `price:EUR:2.49/pcs:EST`.  It is marked
`price_inferred` in `inventory.json`.  No `price:` tag is reported to tingbok
by `parse`: it carries no date or shop, so it is not an observation tingbok can
use.

The value of an item is of course non-trivial.  The real value may even be negative if it's difficult to discard the item.  The subjective value may be higher than the market value, nobody may want to buy your old sleeping bag, but if you use it often it may be almost as valuable as a new sleeping bag, as the alternative to using the old one may be to buy a new one.

## Publishing a found item upstream

You do **not** need the `/process-shopping` skill to record a single item you
found. After `inventory-md add`, optionally share the product so future lookups
resolve. Both targets are **public / irreversible-ish** — only post data you have
verified against the physical product.

### tingbok — for any barcoded product

The shopping pipeline's pusher, `tingbok-push` (from purchase-pipeline), is not coupled to the
rest of the pipeline — it reads a staging YAML and PUTs a merge (existing
prices/receipt_names are appended to, not overwritten). For a single found item,
hand-write a minimal staging file and run it directly:
```yaml
# found-item.yaml
session: 2026-06-15
shop: ""                 # found at home — no shop/price/receipt
currency: EUR
items:
  - ean: "3800214924577"
    to_tingbok: true
    tingbok_name: <name>
    tingbok_categories: [meats, dry sausages]
    tingbok_quantity: 550g
```
```bash
tingbok-push found-item.yaml            # dry run
tingbok-push found-item.yaml --commit   # actually PUT
```
An item with no `receipt_name`/`price` pushes only name/categories/quantity (no
empty receipt or price rows). Drop in `receipt_name`, `price` and `unit` if you do
have a receipt.

### Open Food Facts — food only, when tingbok didn't have the EAN

Curate a YAML and run `off_upload.py` (dry run first, then `--commit`):
```bash
off-upload --products off-products.yaml            # dry run
off-upload --products off-products.yaml --commit   # writes to OFF
```
```yaml
products:
  - code: "3800214924577"          # EAN, as a string
    lang: bg                       # product's own language
    product_name_bg: <name as printed>
    product_name_en: <English name>
    brands: <brand>
    quantity: 550 g
    categories: Meats, Prepared meats, Sausages, Dry sausages
    stores: <shop>
    countries: Bulgaria
    images:
      front:       /path/to/front.jpg
      ingredients: /path/to/ingredients.jpg
      nutrition:   /path/to/nutrition.jpg
      packaging:   /path/to/packaging.jpg
```
For a **new** OFF product, photograph **front, ingredients, nutrition and
packaging/recycling** info — legible and upright (OCR honours EXIF orientation
but can't read faint/sideways print). For a product that **already exists** in
OFF, one barcode photo plus one best-before photo is enough (a single photo if
both are legible in one frame). Auth uses your logged-in OFF browser-session
cookie — no password in the script.
