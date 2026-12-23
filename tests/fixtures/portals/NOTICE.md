# Notice for the portals' recorded answers

`canada.jsonl` holds 12 answers of Government of Canada Open Data, recorded from its public CKAN API at <https://open.canada.ca/data/api/3/action> on 2026-12-23. Contains information licensed under the Open Government Licence – Canada. Licence: Open Government Licence – Canada, <https://open.canada.ca/en/open-government-licence-canada>.

`toronto.jsonl` holds 13 answers of City of Toronto Open Data, recorded from its public CKAN API at <https://ckan0.cf.opendata.inter.prod-toronto.ca/api/3/action> on 2026-12-23. Contains information licensed under the Open Government Licence – Toronto. Licence: Open Government Licence – Toronto, <https://open.toronto.ca/open-data-licence/>.

The licence of this repository's code does not apply to these answers. Neither the City of Toronto nor the Government of Canada has reviewed or endorsed this project.

## What was changed

- Dataset and resource records keep only the fields the server reads. Contact fields are not among them.
- An HTML error page is reduced to its title, and a refusal loses the database query the portal quotes.
- Rows are as the portal sent them.
