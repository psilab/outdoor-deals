# Working in this repository

The project is two modules joined only by files in the repository, and its documents (Russian)
follow that split:

- `README.md`: the overview, the commands, what lies where;
- `.claude/skills/assess/`: the order of work for module 1, with the brief for research agents;
- `docs/assessment.md`: module 1, judging products: the scales, the rules of evidence, the files,
  how to add an interest or a model;
- `docs/monitoring.md`: module 2, watching prices: the daily run, what counts as a deal, shops,
  storage, what to do when something breaks.

Field reference: the docstrings at the top of `deals/hunt.py` (interests, analysis),
`deals/match.py` (filters) and `deals/storefront.py` (shops read page by page). This file holds
what a maintainer needs beyond those. A change in behaviour updates its document in the same commit.

## Who does what

The cloud job (`.github/workflows/daily.yml`) only tracks prices and builds the page. It uses
no model and no API key. The judgment is done in a chat session and committed:

- the shortlist of models for each interest (`interests.json`);
- the analysis of every shortlisted model (`analysis/<interest>.json`);
- what the models cost in earlier years (`past/<interest>.json`);
- what stands behind each maker's name: warranty, repair here, record (`makers.json`); it never lifts a
  rating by itself;
- the sales shops had before we watched them (`sales.json`);
- the models judged and left out, each with the reason (`passed/<interest>.json`).

A model never enters a shortlist without an analysis entry, and the tests hold that both ways.

## Routine

1. The page or the service message says products are "не просмотрено": fetch the data
   (`gh release download data -p deals.sqlite.gz -D data --clobber && gunzip -f data/deals.sqlite.gz`),
   run `python3 -m deals review <interest>`, research and shortlist the ones worth it, pass over
   the rest with `--find "…" --mark "<reason>"`.
2. After changing a filter, run `python3 -m deals models <interest>` and read what each model
   now matches.
3. `python3 -m unittest discover -s tests`, commit to `main`, push. A push runs only the tests;
   `gh workflow run daily.yml` publishes, `gh run watch <id> --exit-status` waits for it. Then
   read the run's report in its log and look at the live page.

## Finding what is sold

The best prices are on last pieces: ends of lines in one size, gone in days. The archive does not see them;
the prices shops keep on sold-out sizes do.

The user found a jacket we had missed, and they were right that more was missing. A shortlist starts from
the full list of what the shops sell, read to the end, not from a search by words or on the web. "How to
search" in `docs/assessment.md` has the steps. When the user names a product, answer from
`python3 -m deals why "<name>"`, and if it finds nothing, find out why before saying anything else.

## Things that bite

- **Shop feeds cannot be fetched from a developer's machine.** Shopify rate-limits by address
  across all shops, and a home address is quickly refused (429). Scans and `probe` belong in
  the cloud job; locally, work from the downloaded database.
- **Shops that are not on Shopify can be read from here.** Try a change to `deals/storefront.py`
  on the live site before pushing. Their pages change without notice: "pages make no sense" in
  the log means the reader needs mending, and until then the shop keeps its last prices.
- **robots.txt is obeyed in code** (`fetch.Robots`). A shop behind a bot check is left out, not
  worked around.
- **A shop with `sections` or `sitemap` is opened only there.** The rest of it comes from its lists
  (`catalogue`), mostly without sizes, so a new interest still needs its own sections, or those shops
  will silently have nothing for it.
- **Finds are not judged** (`finds.json`, `finds.html`): no mail and no rating, by the user's choice. When they ask
  about one, research it like any other product. After a change run `python3 -m deals finds` and read the list.
- **A shop's sale is told from prices falling together, never from its banners** (`deals/shops.py`, page `shops.html`,
  no mail, agreed with the user on 27 December 2026). It is worked out anew from the price log on every run.
  `sales.json` holds only what came before the tracker, read by a person from archived first pages.
- **Macpac's sales are in its club prices.** Its Boxing Day sale of 2026 moved nothing else. They are logged
  (`prices.member`) only since 28 December 2026.
- **A new shop is scanned before the others on its first run**, as one never scanned. Read that
  run: a brand's own shop spells titles differently from retailers (trademark signs, vendor
  codes such as "PA" for Patagonia, the range name on gloves and pants). `test_shortlist_filters_tell_real_shop_titles_apart` holds real titles; add the
  new spellings there.
- **cron-job.org starts the daily run** at 06:00 New Zealand time, through `workflow_dispatch`, with a
  token of the user's that only it holds. The workflow has no schedule of its own: GitHub never
  fired it, and the user had it removed.
- **A message with the label `health` is not about deals.** It says what keeps the tracker from watching
  (`deals/health.py`): a shop unread for three days, models nobody judged, a shop's habit drifted, the
  Monday audit. When the user shows one, mend the cause; it comes again every two weeks until then. Models
  to judge are collected for Monday; only one at half price is named the same day (the user's choice,
  27 December 2026).
- **A shop taken out of `stores.json` is forgotten a week after its last scan**, history and all. A changed
  domain is another shop to the code. The release keeps a copy of the database for each day of the week.
- **Each shop is read once a day, by the user's choice.** One that did not answer is asked once more at the
  end of the run. A later run on the same day only rebuilds the page from the morning's prices. The page shows when each price was read; before
  telling the user to buy something, look at the shop's own page.
- **Do not filter out ski jackets by tags or description**: shops call Patagonia Granite Crest and R1 Ultralight
  ski wear too, and both are on shortlists. Cotton is dropped by the description (`none_about`).
- **A model filter stands alone.** It is not combined with the interest's `candidates` filter,
  so it needs its own brand and its own garment word ("jacket").
- **Changing a model's filter restarts its price history.**
- **30% off is not a bargain in a shop that always has it** (the user's point). Each shop's ordinary
  discount is `"discount"` in `stores.json`; a price counts as a deal only well under the fair one. The
  run's log says when a shop's habit has drifted; change the number by hand.
- **The user is a member of Macpac's club**, so `"member": true` in `stores.json` makes the club price
  the price. Good prices are compared with it; do not write "join the club" into an analysis.
- **What a shop takes off for buying two things is a note, never the price** (agreed with the user on
  17 December 2026, when Macpac's "buy 2+, 40% off" put the Nitro at its good price unseen). It is read
  only where a shop prints it beside the product, so far Macpac (`storefront.macpac_offer`); `hunt.several`
  works out a figure only for wording it knows and passes other words on as they are. No message is sent.
  Sign-up codes and vouchers at other shops are not read at all.
- **A new `checked` date in an analysis sends the whole overview again.** Change it only when
  the opinion was researched anew.
- Python 3.9, standard library only.

## Writing an analysis

Everything on the page is Russian and speaks to the buyer as «вы».

- **Evidence.** For each model: the maker's page, the local shop's page, independent tests,
  buyer ratings, and reports from owners after years of use. Say which version and which
  generation a test covered. A source seen only as a search fragment gets `"read": "fragment"`.
  Reviews are retold in Russian with a link; no verbatim quotes.
- **Rating** is for the use named in the analysis, not for the jacket in general. From 4 up a
  model needs a `good_price`; at 2 and below it must not have one. While the first aspect has
  mark 0, the rating is at most 3 (agreed with the user; a test holds it), and no price makes the
  model a thing to buy: at its good price the page says "не проверено" in grey, and no message is
  sent (the user's choice, 17 December 2026: the first page had told them to buy a jacket nobody
  had tested in rain).
- **A `good_price` is a past sale price**, reached more than once (`past/<interest>.json`, written by
  `past_prices.py`), and under what the shop asks on an ordinary day, the club price included. The user
  turned down $145 for a fleece that is $144 with the card all year and $100-120 in sales. A price the
  archive does not show in two months is a guess and needs a `good_price_why` (a test holds it): on
  17 December 2026 only 4 of 37 good prices were backed. `python3 -m deals prices <interest>` shows what
  each rests on (`stove` is the exception: about 35% under the full price, by the user's choice, however rare);
  set the guesses anew from the tracker's own weeks of prices when there are enough.
- **The model the user waits for has `"waited": true`** in `interests.json`, and its `good_price` is the price
  they named (Petzl Actik, $50): do not set it anew from the archive.
- **A model that runs small or large is watched in its own `sizes`** (`interests.json`), only where tests
  or buyers say so. The user's size is M; their chest measure is not known.
- **Confidence** says how much the rating rests on: 3 for several independent tests read in
  full plus owner reports, 1 for one test, a test of another version, or fragments.
- **`summary`** is at most 120 characters and stays true whatever today's prices and stock are.
- **`but`** is the one catch, at most 40 characters: all the words a model gets in the table.
  For a model rated 2 or below it is the reason not to buy. A model rated 4 or above also needs
  a **`choice`**: what it is the choice for, in two or three words beside its name.
- **`brief`** is the choice in at most three lines above the table, each `why` at most 80
  characters; like `summary`, it stays true whatever today's prices and stock are.
- All models are lines of one table, grouped under their rating. Cards for the best two were
  tried and turned down by the user. A chart of the cheapest price across models was removed: it
  followed the cheapest model, not a good one.
- Each interest has its own page, `<id>.html`, by the user's choice; `index.html` only says what to buy
  now and leads to them.
- Green on the page means "buy now" and nothing else.
- The page is for a computer screen only, by the user's choice; no phone layout. They found
  a table full of phrases hard to read: compare with figures and signs, not with words.
- **Disagreeing evidence goes in**, with its source, next to the claim it contradicts.

What each mark means, with the thresholds for the rain jacket, is in `docs/assessment.md`
("Шкалы"). A mark of 0 means there was nothing to learn it from, which is different from weak.

## Reaching pages

Many review and shop sites refuse automated fetchers. Such a page may be read in the user's
own browser, where it opens as for any visitor. Never use a proxy or "reader" service, solve a
CAPTCHA, or go behind a login or paywall: mark the source as a fragment or use another one.

YouTube is read with `.claude/skills/assess/scripts/youtube/youtube.py`: search and
comments through the YouTube Data API, with the user's key in `~/.config/outdoor-deals/youtube-key`
(never in the repository, never printed); speech with yt-dlp in Docker, by the user's choice, until
YouTube refuses.

## Local working files

`work/` is not tracked. When present it holds the research behind the analyses
(`work/research/`, with the brief given to research agents) and `work/tools/preview.py`,
which renders the page from a copy of the local database without touching it:
`python3 work/tools/preview.py . <folder>`.

The repository is public. Nothing personal and no secrets go into it.
