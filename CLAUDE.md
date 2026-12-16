# Working in this repository

`README.md` (Russian) explains what the tracker does, its files and its commands. Field
reference: the docstrings at the top of `deals/hunt.py` (interests, analysis),
`deals/match.py` (filters) and `deals/storefront.py` (shops read page by page). This file holds
what a maintainer needs beyond those.

## Who does what

The cloud job (`.github/workflows/daily.yml`) only tracks prices and builds the page. It uses
no model and no API key. The judgment is done in a chat session and committed:

- the shortlist of models for each interest (`interests.json`);
- the analysis of every shortlisted model (`analysis/<interest>.json`);
- the look-alikes judged and left out (`reviewed/<interest>.json`).

A model never enters a shortlist without an analysis entry. The tests check only the other
direction (every analysis belongs to a shortlisted model), so this one is on the maintainer.

## Routine

1. The page or the message says products are "не просмотрено": fetch the data
   (`gh release download data -p deals.sqlite.gz -D data --clobber && gunzip -f data/deals.sqlite.gz`),
   run `python3 -m deals review <interest>`, research and shortlist the ones worth it, record
   the rest with `--mark`.
2. After changing a filter, run `python3 -m deals models <interest>` and read what each model
   now matches.
3. `python3 -m unittest discover -s tests`, commit to `main`, push. A push starts nothing;
   `gh workflow run daily.yml` publishes, `gh run watch <id> --exit-status` waits for it. Then
   read the run's report in its log and look at the live page.

## Things that bite

- **Shop feeds cannot be fetched from a developer's machine.** Shopify rate-limits by address
  across all shops, and a home address is quickly refused (429). Scans and `probe` belong in
  the cloud job; locally, work from the downloaded database.
- **Shops that are not on Shopify can be read from here.** Try a change to `deals/storefront.py`
  on the live site before pushing. Their pages change without notice: "pages make no sense" in
  the log means the reader needs mending, and until then the shop keeps its last prices.
- **robots.txt is obeyed in code** (`fetch.Robots`). A shop behind a bot check is left out, not
  worked around.
- **A shop with `sections` or `sitemap` is read only there.** A new interest needs its own
  sections, or those shops will silently have nothing for it.
- **A new shop is scanned before the others on its first run**, as one never scanned. Read that
  run: a brand's own shop spells titles differently from retailers (trademark signs, vendor
  codes such as "PA" for Patagonia, the range name on gloves and pants). `test_shortlist_filters_tell_real_shop_titles_apart` holds real titles; add the
  new spellings there.
- **Each shop is read once a day, by the user's choice.** A later run on the same day only
  rebuilds the page from the morning's prices. The page shows when each price was read; before
  telling the user to buy something, look at the shop's own page.
- **A model filter stands alone.** It is not combined with the interest's `candidates` filter,
  so it needs its own brand and its own garment word ("jacket").
- **Changing a model's filter restarts its price history.**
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
  model needs a `good_price`; at 2 and below it must not have one.
- **Confidence** says how much the rating rests on: 3 for several independent tests read in
  full plus owner reports, 1 for one test, a test of another version, or fragments.
- **`summary`** is at most 120 characters and stays true whatever today's prices and stock are.
- **`but`** is the one catch, at most 40 characters: all the words a model gets in the table.
  For a model rated 2 or below it is the reason not to buy. A model rated 4 or above also needs
  a **`choice`**: what it is the choice for, in two or three words beside its name.
- All models are lines of one table, grouped under their rating. Cards for the best two were
  tried and turned down by the user.
- The page is for a computer screen only, by the user's choice; no phone layout. They found
  a table full of phrases hard to read: compare with figures and signs, not with words.
- **Disagreeing evidence goes in**, with its source, next to the claim it contradicts.

Marks for the rain jacket interest (3 strong, 2 fine, 1 weak, 0 unknown):

| Aspect | 3 | 2 | 1 |
|---|---|---|---|
| rain | dry through long rain in tests or owner reports | holds ordinary rain, gives up in long heavy rain | soak-through within about an hour, or under 10,000 mm |
| vents | pit zips, no complaints of clamminess | pit zips, but clammy or untested | no vents |
| weight | up to 250 g | 251–350 g | over 350 g |
| ageing | three-layer or proven over years | some evidence of years of use | known flaking, early failure or old stock |

`fit` and `practical` are judged per model. A mark of 0 means there was nothing to learn it
from, which is different from weak.

## Reaching pages

Many review and shop sites refuse automated fetchers. Such a page may be read in the user's
own browser, where it opens as for any visitor. Never disguise a script as a browser, use a
proxy or "reader" service, solve a CAPTCHA, or go behind a login or paywall: mark the source
as a fragment or use another one.

## Local working files

`work/` is not tracked. When present it holds the research behind the analyses
(`work/research/`, with the brief given to research agents) and `work/tools/preview.py`,
which renders the page from a copy of the local database without touching it:
`python3 work/tools/preview.py . /tmp/page.html`.

The repository is public. Nothing personal and no secrets go into it.
