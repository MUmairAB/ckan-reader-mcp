# Notice for the recorded portal data

The files in this directory are a copy of part of the City of Toronto Open Data catalogue. They were recorded from the portal's public CKAN API at <https://ckan0.cf.opendata.inter.prod-toronto.ca/api/3/action> between 2026-12-20 14:39 and 2026-12-20 14:56 UTC.

Contains information licensed under the Open Government Licence – Toronto.

Licence: Open Government Licence – Toronto, <https://open.toronto.ca/open-data-licence/>.

The licence of this repository's code does not apply to these files. The City of Toronto has not reviewed or endorsed this project. The copy is frozen and will fall out of date; for current data, use the portal itself.

## What was changed

- Only datasets whose licence is open-government-licence-toronto are included.
- The fields author, author_email, maintainer, maintainer_email, owner_email, creator_user_id are removed from every dataset record.
- E-mail addresses in the remaining dataset text are replaced with [email address removed].
- A table is included with all of its rows or not at all. Left out are tables with more than 5000 rows, tables larger than 500000 bytes as JSON, tables with a column whose name suggests contact details or a named person, tables whose rows contain e-mail addresses, tables whose rows are records about individual people, households or homes, and tables the portal could not serve.
- Columns that name people, or that would show which single homes are subsidized, are left out of three tables (tobids-non-competitive-contracts: Supplier Name, Supplier Address; toronto-community-housing-data: PSTL_CODE, MRKT_UNIT, RGI_UNITS, geometry; traffic-control-devices: WARD_1_COUNSELLOR, WARD_2_COUNSELLOR, WARD_3_COUNSELLOR, WARD_4_COUNSELLOR, WARD_COUNSELLORS).
- A resource is marked datastore_active only if its table is included.

The copy holds 528 dataset records and 188 tables; 313 tables were left out. `manifest.json` lists every table, with the reason for each one left out.

## What was kept

The tables were screened by the names of their columns, by what their dataset is about and for e-mail addresses, not cell by cell. A name can still stand in a cell: in `chemical-tracking-chemtrac` some workplaces carry what reads as a person's name, as the City publishes them. Statistics are kept as published, including counts of a single death.
