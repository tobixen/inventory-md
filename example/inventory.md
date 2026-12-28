# Intro

Puffin Rock is a lighthouse that does not exist, and neither do the keepers or anything they own. It is here to show what an inventory can look like: food with best-before dates in the kitchen, tools in the workshop, and boxes in the attic.

The best-before dates are written for 2027-01-01.

Try searching for "voltmeter" or "hammer", or for the Norwegian "lommelykt". Click a tag or a category to filter on it, and the camera next to an item to see its photo.

# Numbering scheme

Rooms and furniture have names. Boxes have a label with two letters and a digit: AA for the kitchen, AB for the workshop and AC for the attic.

# ID:Kitchen Kitchen

Ground floor. What is used every day stands on the counter.

* category:kettle ID:kettle-copper tag:condition:used Copper kettle -- whistles in B flat
* category:fire-extinguisher ID:extinguisher-kitchen bb:2027-02-28 mass:2kg Fire extinguisher, powder -- the date is the next inspection
* category:first-aid-kit ID:first-aid-kitchen bb:2026-10-31 First aid kit -- the plasters have expired

## ID:Fridge Fridge

Small, and mostly full of milk.

* category:milk ID:milk-2026-12-28 bb:2027-01-04 qty:2 volume:1l price:EUR:1.40/pcs Whole milk
* category:yogurt ID:yogurt-2026-12-10 bb:2026-12-29 mass:500g Plain yogurt
* category:brie ID:brie-2026-12-28 bb:2027-01-19 mass:200g price:EUR:3.20 Brie
* category:carrots ID:carrots-2026-12-28 bb:2027-01-25:EST qty:6 mass:900g/6 Carrots
* category:soup ID:soup-2026-12-31 bb:2027-01-03:EST volume:1.5l:EST Fish soup -- leftovers, in the blue tub

## ID:Pantry Pantry

Cool and dry, behind the kitchen door. The boxes stand on the lower shelf.

* category:marmalade ID:marmalade-2026-09-14 bb:2027-09-14:EST tag:homemade qty:4 mass:350g Orange marmalade
* category:potatoes ID:potatoes-2026-12-01 bb:2027-03:EST mass:5kg:EST Potatoes -- in the sack on the floor

### ID:AA0 Dry goods

Lid closed, because of the mice.

* category:rice ID:rice-2026-11-02 bb:2028-03 mass:1kg Long-grain rice
* category:pasta ID:spaghetti-2026-11-02 bb:2028-06 qty:2 mass:500g Spaghetti
* category:oats ID:oats-2026-12-01 bb:2027-08 mass:1kg Rolled oats
* category:flour ID:flour-2026-12-01 bb:2027-04 mass:2kg Wheat flour
* category:tea ID:tea-2025-05-20 bb:2026-11 mass:125g Black tea -- still good

### ID:AA1 Tins

Rotated twice a year, oldest in front.

* category:chickpeas ID:chickpeas-2026-06-05 bb:2029-02 qty:4 mass:240g Chickpeas
* category:chopped-tomatoes ID:tomatoes-2026-06-05 bb:2028-09 qty:3 mass:400g Chopped tomatoes
* category:sardines ID:sardines-2026-06-05 bb:2030-05 qty:5 mass:90g Sardines in oil
* category:peaches ID:peaches-2023-08-11 bb:2026-08 mass:410g Peach halves in syrup

# ID:Workshop Workshop

The old oil store, across the yard.

* category:ladder ID:ladder-aluminium tag:shared Aluminium ladder, 3 m
* category:rope ID:rope-spare tag:condition:new Hemp rope, 20 m

## ID:Workbench parent:Workshop Workbench

Under the window. The drill hangs on the wall behind it.

* category:drill ID:drill-cordless tag:condition:used value:EUR:60 Cordless drill, 18 V
  * category:drill-bit ID:drill-bits-wood tag:wood Wood drill bits, 3-10 mm
  * category:drill-bit ID:drill-bits-masonry tag:masonry Masonry drill bits, 5-12 mm
* category:wood-glue ID:wood-glue-white bb:2027-06 tag:wood volume:250ml White wood glue

## ID:AB0 parent:Workshop Hand tools

Red box with a handle.

* category:hammer ID:hammer-claw tag:condition:used Claw hammer, 450 g
* category:screwdriver ID:screwdrivers-set tag:condition:new qty:6 Screwdriver set
* category:saw ID:saw-hand tag:wood,condition:used Hand saw -- needs sharpening
* category:tape-measure ID:tape-measure-5m Tape measure, 5 m

## ID:AB1 parent:Workshop Electrical

Everything with a wire, except the lamp itself.

* category:multimeter ID:multimeter-digital Digital multimeter
* category:soldering-iron ID:soldering-iron-60w Soldering iron, 60 W
* category:extension-cord ID:extension-cord-10m tag:shared Extension cord, 10 m
* category:battery ID:batteries-aa bb:2031-12 qty:12 AA batteries

# ID:Attic Attic

Up the spiral stairs. What is only needed for part of the year.

* category:binoculars ID:binoculars-old tag:shared value:EUR:150 Binoculars 7x50
* category:suitcase ID:suitcase-leather Leather suitcase -- empty

## ID:AC0 parent:Attic Winter clothes

Comes down in October.

* category:sweater ID:sweater-grey tag:size:L,wool Grey fisherman's sweater
* category:mittens ID:mittens-red tag:size:S,wool,children qty:2 Red mittens, pair
* category:boots ID:boots-winter tag:size:42,condition:used Winter boots

## ID:AC1 parent:Attic Camping

For the summer trips to the mainland.

* category:tent ID:tent-two tag:summer Two-person tent
* category:sleeping-bag ID:sleeping-bags tag:summer qty:2 Sleeping bag, comfort 5 °C
* category:headlamp ID:headlamp-1 Head torch
* category:camping-stove ID:stove-gas tag:summer Gas stove, one burner

## ID:AC2 parent:Attic Books and games

For the long evenings.

* category:book ID:book-knots Knots for Every Occasion
* category:book ID:book-fairy-tales tag:children Fairy Tales from the Skerries
* category:board-game ID:game-smugglers tag:children Smugglers' Bay -- one die is missing
