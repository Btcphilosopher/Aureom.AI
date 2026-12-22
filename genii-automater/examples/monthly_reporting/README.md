# Monthly reporting

Consolidates workbooks that use different column names and number formats, calculates performance against target and
writes a management report in Word and PDF with charts. This version runs on the first of each month and waits for your
approval before the report counts as final.

Once, from sample files:

```bash
genii-automater samples sales ./sales
genii automate "prepare a sales report from these workbooks" -f ./sales
```

Every month, from a folder that people keep up to date:

```bash
genii automate "create a recurring monthly management report" -f ./sales --timezone Europe/London
genii-automater serve
```

Schedules run while `genii-automater serve` (or a worker) is running. `workflow.json` holds the scheduled version;
change `schedule` in it or open it in the workflow builder.

Demonstration C runs it on three regions and checks the totals independently: `genii-automater demo c --approve`.
