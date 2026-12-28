# The demo inventory

Puffin Rock lighthouse: 13 containers and 45 items, all of them made up, the
photos too. From a checkout of the repository:

```bash
make quickstart     # the first time: install, parse the demo, serve it
make serve-demo     # later: parse it again and serve it
```

Then open <http://localhost:8000/search.html>. Without `make`, it is an
inventory like any other: `inventory-md parse -d example` and
`inventory-md serve example`.

## What to look for

| Feature | Where |
|---|---|
| Categories | The category tree on the page: Food → Preserved food finds chickpeas, marmalade and sardines. The names can be shown in Norwegian. They come from `local-vocabulary.json`. |
| Expiry | `inventory-md expiring --today 2027-01-01 --all`, and `--limit 10`, `--food` or `--container Pantry` instead of `--all`. The best-before dates are written for that day; without `--today`, more and more has expired. The fire extinguisher and the first aid kit have dates too. The page does not show dates. |
| Search | "voltmeter" finds the multimeter and "lommelykt" the head torch, through `aliases.json`. |
| Tags | The tag buttons: "wool" and "children" together leave one box. |
| Labels | `inventory-md labels generate --ids AA0,AA1,AB0,AB1,AC0,AC1,AC2` makes a PDF with a QR code for each box. |
| Photos | Gallery View, or the camera next to the hammer. `photos/<container ID>/` belongs to a container, `photo-registry.md` ties photos to items. |
| Shopping list | Shopping List on the page: `wanted-items.md` compared with the stock. Rice, pasta, oats and flour count together as `food/grains`. |
| Containers in containers | Tins (AA1) are in the pantry, which is in the kitchen: `inventory-md container Pantry`. |
| Amounts, estimates, notes | The fridge in `inventory.md`: `mass:900g/6`, `:EST` and the text after ` -- `. |

Run the commands in this directory, after a `parse`. Labels need the `labels` extra:
`pip install "inventory-md[labels]"`.

## Hosting it

The page is static, and nothing in it depends on the date, so it only has to be
parsed once per change. After `inventory-md parse -d example`, a web server
needs these from `example/`: `search.html` (a link here, so copy what it points
to), `inventory.json`, `vocabulary.json`, `aliases.json`, `photo-registry.json`,
`shopping-list.md`, `photos/` and `resized/`.

## What is left out

There are no barcodes: `inventory-md parse` shares what it knows about an
`EAN:` with [tingbok](https://tingbok.plann.no), a public database, and made-up
products do not belong there. `inventory-md-check-quality --no-tingbok` finds
nothing to complain about, and `tests/test_example.py` keeps it that way.

The photos are drawn by `scripts/draw_demo_photos.py`.
