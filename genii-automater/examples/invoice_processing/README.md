# Invoice processing

Reads every invoice in a folder (PDF, Word, Excel, images and scans), checks the arithmetic, dates and duplicates,
and writes a consolidated workbook and a report. Your invoices are only read.

```bash
genii-automater samples invoices ./invoices
genii automate "extract every invoice from this folder and produce an Excel summary" -f ./invoices
```

Eight sample invoices use different layouts, currencies and number formats, and one is a scan. Three hold a seeded
problem: a total that does not add up, a duplicate, and text that tries to instruct an automated reader. The report
names each one; none is corrected silently. Give `known_suppliers` in the workflow a list of approved names to have
others flagged as well.

To keep it as a saved automation, import the workflow and run it on any folder:

```bash
genii-automater import examples/invoice_processing/workflow.json
genii-automater run AUTOMATION_ID -f folder=./invoices
```

Demonstration B does the same and then checks the files outside the engine: `genii-automater demo b --approve`.
