---
name: assess
description: Judge outdoor gear for this tracker - find out what the user needs, build a shortlist from New Zealand shops, research every model, rate it and publish. Use it whenever the user wants something new to buy or to watch ("хочу флиску", "оцени ботинки", "what tent should I get", a link to a product), wants a model added to a shortlist, asks whether a product is worth buying, or wants the "не просмотрено" list gone through, even if they do not say "assess".
---

# Assess products

This is module 1 of the project. The daily job only watches prices; everything it says about what
is worth buying comes from here.

Read first: `docs/assessment.md` (scales, rules of evidence, files, recipes) and `CLAUDE.md`. They
hold the rules; this file holds the order of work. Talk to the user in their language; everything
on the page is Russian and says «вы».

Pick the mode:

- something new to buy: **New interest**;
- one product, or a link: **One model**;
- "не просмотрено": **Look-alikes**.

## New interest

### 1. Understand the need

Look before asking: the product the user named (its page gives weight, fabric, price), and what the
database already has that is like it. Good questions come from knowing what the choice is about.

Then ask, at most four questions, only what changes the result: what it is for and when next, what
to trade for what (weight, warmth, price, life), must-haves, budget. Men's, size M and New Zealand
shops are known unless they say otherwise.

### 2. Agree the criteria

Propose four to six criteria, the most important first, with a threshold for each mark (3, 2, 1) as
in the rain jacket table. Make them follow from the use: a criterion that would come out the same
for every candidate is no use. The first one matters most, because a model about which it is
unknown cannot get more than 3.

### 3. Build the shortlist

The list comes from the catalogues, all of them, read to the end. Searching by words or on the web is how
the first two lists missed whole ranges. Follow "Как искать, чтобы не пропустить" in
`docs/assessment.md`:

1. Get the current database (README has the command) and run `python3 -m deals audit`. A shop read in part
   is mended first.
2. Write `candidates` for the kind of garment, not for its fabric or maker: titles seldom name the fabric.
   Rule out by words only what is certainly something else. Shops with `sections` or `sitemap` in
   `stores.json` know nothing outside them: add the right sections, and look there by hand until the next
   scan. Read the new sections once with `storefront.fetch_store`: a reader made for clothes may stumble on
   goods without sizes. What they bring needs a decision too, before the next scan shows it as unseen.
3. Read all of `python3 -m deals review <interest>`, hundreds of models if need be. Each gets a decision:
   the shortlist, or a reason (`--find "…" --mark "<reason>"`). Then come from the other side: take the
   winners of several independent comparisons and the ranges of the makers sold here, and ask
   `python3 -m deals why "<model>"` about each. "NOT REVIEWED" or silence means the list is not finished.
4. Ask of every finalist whether this year's version has replaced it. Shops sell both under one name; a
   filter keeps them apart by what the title says (lumens, year) or leaves out the shops that do not say.
5. Look for good models no shop on the list sells; they go to `outside` with the reason.

Before showing anything, ask `why` about every finalist: some were judged already, in `outside` or under
another name. Twice in one list that was missed, and the user was offered jackets long rejected.

Show the user the list as a table (model, weight, lowest price in their size, why it is in) and, in a
line each, what was left out and why. Say how many models would be researched and with how many
agents. **Wait for their yes**: research is the expensive part, and a wrong shortlist wastes it all.

### 4. Research

Fill in `references/research-brief.md` for this interest and save it under `work/research/<interest>/`
(not tracked). Split the models among agents, four or five each, rivals together so that one agent
compares them. Pass `model` explicitly on every Agent call. Give every agent the brief's path, its
models with their priority, and its output file.

Collect YouTube first, yourself: web search hardly ever finds its videos, and the comments are often
worth more than the video. `scripts/youtube/youtube.py search "<model> review"` lists them, `get
work/research/youtube <id> ...` saves the comments. It uses the YouTube Data API: a hundred
videos take two minutes, so take every video of the model that has comments, shops' presentations too,
and pick out what owners say about the criteria. `search` is the dear part (about 90 a day for all
sessions together). What is said in the videos themselves comes only from `speech`, which YouTube often
refuses with a check for bots. Then go without it: look for no way round the check, and do not read the
videos in the user's Chrome instead, they do not want that. Write in the analysis when only the
comments were read.

Give the models most likely to be bought the highest priority: an error there costs the most.

When they return, check the claims that decide a rating yourself, on the page they come from. Agents
report guesses in the same voice as facts.

### 5. Rate and write

Mark every criterion before choosing a rating, then look at the models side by side: two with the same
marks and different ratings need a reason. The price does not raise a rating; it belongs in
`good_price`.

Collect what the models cost before (`scripts/past_prices.py <interest>`, in the background: up to an
hour, one run at a time) and set every `good_price` from it, as "Хорошая цена" in `docs/assessment.md`
says. Most shops here are always on sale, so a percentage off proves nothing. A price the archive does
not show in two months is a guess: say in `good_price_why` what it rests on, or the tests fail.

Where tests or buyers say a model runs small or large, give it its own `sizes` in `interests.json`
(`["M", "L"]`), so that a deal in the size the user will end up buying is not missed.

Write `interests.json`, `analysis/<interest>.json` and the new sections in `stores.json`. Check each
filter with `python3 -m deals models <interest>`. A model with 0 listings has a misspelt filter until
`why` shows it is only sold out: the shortlist had "Macpac Aelous" while the shop sold the Aeolus, and its
price went unwatched for days.

### 6. Publish

Run the tests, look at the page with `work/tools/preview.py` when it is there, commit, push, publish
as in `docs/monitoring.md`. Shops are read once a day: new sections fill in at the next morning's scan,
so say that instead of starting an extra one. No model may be left
without a decision by then.

### 7. Report

Answer the question they came with: what to buy, at what price, where it is now, and what is uncertain.
Then one line on what is worth waiting for. Open the shop's own page before telling them to buy today.

## One model

Start with `python3 -m deals why "<name>"`: on a shortlist, passed over with a reason, or unseen. Unseen
means a hole in the search: find the hole, it has swallowed more than this one. Check `outside` too. Say what is
known of it in two lines. If it deserves an analysis, research it without agents, to the same standard
as the rest, and compare it with the best of the list; if not, put it in `outside` with the reason. Then
steps 5 to 7.

## Look-alikes

Follow "Не просмотрено" in `docs/assessment.md`. Show the user only the ones worth an analysis, then
treat each as **One model**. `--mark "<reason>"` passes over everything it lists, so look at the list without it first.

## Afterwards

What this run taught about the process goes into this file, the brief or the docs in the same commit.
