# Notice for the recorded portal answers

`answers.jsonl` holds trimmed copies of 437 answers from the City of Toronto Open Data catalogue. They were recorded from the portal's public CKAN API at <https://ckan0.cf.opendata.inter.prod-toronto.ca/api/3/action> on 2026-12-20 and 2026-12-23 with the requests listed in `probes.json`.

Contains information licensed under the Open Government Licence – Toronto.

Licence: Open Government Licence – Toronto, <https://open.toronto.ca/open-data-licence/>.

The licence of this repository's code does not apply to these answers. The City of Toronto has not reviewed or endorsed this project.

## What was changed

- A dataset search keeps the count, the facets and the names of the datasets under the licence above, with their scores where they were asked for.
- Contact fields are removed from dataset records, and e-mail addresses in the remaining text are masked.
- A refusal keeps its messages; the database or search query that the portal quotes is removed.
- An HTML error page is reduced to its title.
