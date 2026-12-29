# A short demo

One question, from installing the server to an answer that can be checked. It needs [uv](https://docs.astral.sh/uv/), Git and [Claude Code](https://code.claude.com/docs), signed in; [Clients](clients.md) has the steps for VS Code.

**1. Install.** This builds the server and prints its version:

```
uvx --from git+https://github.com/MUmairAB/ckan-reader-mcp ckan-reader-mcp --version
```

**2. Connect.** In a folder of your choice:

```
claude mcp add ckan-reader -- uvx --from git+https://github.com/MUmairAB/ckan-reader-mcp ckan-reader-mcp
```

**3. Ask.** Start `claude` in the same folder and type:

> How many drinking water sources in Toronto's parks are open? Cite the dataset's page.

Claude Code asks before it uses each tool for the first time. The model then finds its way from words to a number:

| Call | What it learns |
|---|---|
| `search_datasets` | there is a dataset "Parks Drinking Water Sources" |
| `get_dataset` | it has one table that can be queried |
| `describe_table` | the column `Status` holds a number, and the publisher's remark beside it says that 1 means open |
| `aggregate_table` | how many rows have each status |

**4. Check the answer.** On 29 December 2026 it was 25 of 802, with a link to [the dataset's page](https://open.toronto.ca/dataset/parks-drinking-fountains/). The number is the city's and changes: its dataset says that drinking water is turned on in May and off in October.

That day Claude Haiku 5.5 made these four calls and answered in 12 seconds, asked with `claude -p` and with the tools allowed before.

To remove the server again: `claude mcp remove ckan-reader`.

## The same without a portal

The repository holds a copy of Toronto's catalogue, recorded on 20 December 2026. The server can read that instead, and then contacts no portal:

```
git clone https://github.com/MUmairAB/ckan-reader-mcp
cd ckan-reader-mcp
uv run ckan-reader-mcp --version
claude mcp add ckan-recorded -- uv run ckan-reader-mcp --snapshot eval/snapshot/toronto
```

Start `claude` in that folder. The right answer to the same question is then 30 of 802, whatever the day.
